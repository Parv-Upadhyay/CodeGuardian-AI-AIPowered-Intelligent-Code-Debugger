# CodePilotGuardian AI Audit Report

**Audit basis:** checked the working tree on 2026-11-27. Findings are labeled **Verified** when observed in source or reproduced by a command/test, and **Suspected** when behavior is inferred but was not executed end to end. No source, configuration, or test files were changed. The only created project file is this report. Existing uncommitted changes in `extension/README.md`, `extension/package.json`, `extension/src/commands/actions.ts`, `extension/src/extension.ts`, `extension/src/providers/panelViewProvider.ts`, and `extension/src/services/apiClient.ts` were present before the audit and were left intact.

The problem list in the request contains examples/placeholders, not concrete reproductions. I therefore used the repository’s existing benchmark fixtures and analyzer entry points. The audit did not read `.env` or report any secret values.

## 1. Overview

**Verified — purpose and stack.** This is a VS Code extension backed by a FastAPI service. The extension sends document text to the backend; static analysis returns issue records, and a separate repair endpoint calls an AI provider, generates tests, and validates a patch in a sandbox. The principal stack is TypeScript/JavaScript + VS Code API in `extension/`, and Python 3.11+ + FastAPI/Pydantic/SQLAlchemy + Tree-sitter in `backend/` and `shared/`.

**Verified — important folders and files.** This is a code-derived map, not a README summary:

| Path | Role |
|---|---|
| `extension/package.json` | VS Code contribution points, settings, commands, supported activation languages, and compile/build scripts. |
| `extension/src/extension.ts` | Registers features, starts the backend manager, debounces analysis, handles stale requests, updates diagnostics/panel, and optionally requests repair for one finding. |
| `extension/src/services/apiClient.ts` | HTTP payload construction for analyze, repair, feedback, completion, and other API calls. |
| `extension/src/services/backendManager.ts` | Backend startup/health lifecycle. It was not modified during this audit. |
| `extension/src/diagnostics/diagnosticsProvider.ts` | Converts backend locations into VS Code diagnostics and retains issue objects by ID. |
| `extension/src/commands/actions.ts` | Code actions, preview/apply commands, fix-range mapping, and navigation. |
| `extension/src/providers/` | CodeLens, inline completion, and webview panel rendering/interaction. |
| `backend/api/v1/analyze.py` | Static analysis request, optional semantic scan, persistence, filtering, and response ranking. |
| `backend/analysis/ast_parser.py` | Python AST checks. |
| `backend/analysis/tree_sitter_engine.py` | Tree-sitter parser setup, multi-language structural checks, and structural context extraction. |
| `backend/analysis/static_analyzer.py` | Dispatches Python/Tree-sitter/legacy JavaScript/runtime/custom-rule analysis. |
| `backend/context/collector.py` | Extracts target line, enclosing scope, imports, nearby code, symbols/callers, and optional git diff context. |
| `backend/rules/` | Loads/evaluates declarative custom rules and fix hints. |
| `backend/agents/` | Root-cause, fix, test, semantic, and orchestration prompts/logic. |
| `backend/providers/` | Mock, Gemini, OpenAI-compatible, Anthropic, local, and factory/auto-fallback providers. |
| `backend/validation/` | Patch mapping, temporary sandbox, and language-specific test runners. |
| `backend/database/` | SQLAlchemy schema/session/CRUD for issues, fixes, validation, and feedback. |
| `shared/schemas/models.py` and `shared/taxonomy/categories.py` | API contracts and issue/severity/validation enums. |
| `tests/` | Analyzer, repair-validation, and multi-language benchmark tests. |

**Verified — configured supported language IDs:** `python`, `javascript`, `typescript`, `javascriptreact`, `typescriptreact`, `java`, `cpp`, `c`, `go`, `rust`, and `csharp` (extension manifest and analyzer dispatch). These IDs include JSX/TSX variants in addition to the nine named languages.

## 2. How it works

**Verified — analysis route.** On document edits/saves, `extension/src/extension.ts` debounces for 600 ms, cancels the prior request, captures document version, and calls `apiClient.analyze`. The default call uses `deepScan=false`. The extension discards a response if the document changed while the request was running. The backend calls `StaticAnalysisEngine.analyze` first. Only an explicit deep-scan request invokes the semantic LLM agent; exceptions from that optional stage are logged and the static results are still returned. The backend ranks and persists findings, and the extension maps each returned line/column into diagnostics, CodeLens, and panel state.

**Verified — repair route.** The extension requests repair for the selected finding or the first ranked finding when the active document has findings and `agenticAutoFix` is enabled. This is one issue per analysis response, not an automatic repair pass over every finding. Backend `generate_and_validate_fix` reconstructs/looks up the issue, extracts context, calls the root-cause agent and fix agent, generates or accepts tests, demonstrates that the test fails on original code, patches a temporary source copy, and runs tests on the patched copy. A fix is `VERIFIED` only when it passes with a demonstrated regression test. The result is sent to the panel. It is not silently written into the editor: the explicit Apply Fix command asks for confirmation if validation is not `VERIFIED`, maps a range, and applies a VS Code `WorkspaceEdit`.

**Verified — what validation status means.** `NOT_ENOUGH_EVIDENCE` is an intentional status, not necessarily a crash. The orchestrator emits it when no concrete replacement exists, tests are empty/non-executable, the generated test also passes on the original source, or the runner cannot establish positive test evidence. Unsupported local compilers use a separate `NOT_SUPPORTED_IN_SANDBOX` status. Details are populated in several branches, although an outer fallback can still say only “No validation completed.”

## 3. Model setup

**Verified — provider/model selection.** `backend/core/config.py` defaults to provider `mock`. `backend/providers/factory.py` supports mock, auto, local/local-finetuned, Gemini, OpenAI-compatible (also Ollama/Groq routing), and Anthropic. In `auto`, a missing Gemini key or an unreachable Gemini TCP endpoint selects mock; reachable Gemini gets a network-error mock fallback. Model defaults in code are Gemini `gemini-3.5-flash-lite`, OpenAI `gpt-4o-mini`, Anthropic `claude-3-5-sonnet-20241022`, and Ollama `qwen3.8:27b`. Configured model names may be overridden by environment variables. No actual key is included here.

**Verified — model-call parameters.** Gemini sends system and user prompts through `generateContent`, with `temperature` defaulting to `0.2` and `response_mime_type: application/json`; its HTTP timeout is 60 seconds and it tries configured then fallback model names on HTTP 400/404. OpenAI-compatible sends system/user messages to `/chat/completions`, uses `temperature` default `0.2`, JSON-object response mode, and a 90-second timeout. Anthropic has its own provider implementation. The local provider reads a 1024-token default and 4096-context default from config. The extension’s API calls do not impose a prompt character/token cap. Repair context is roughly a 20-line window on either side plus the enclosing AST function/class (which may be much larger), up to 10 imports, 5 callers, 15 symbols, and up to 500 characters of git diff. Test prompt surrounding context is sliced to 1200 characters and validation feedback to 600; no global repair-prompt truncation was found.

**Verified — exact prompt construction.** FixAgent builds a prompt with these literal sections and values (below is the complete prompt expression from `backend/agents/fix_agent.py`; interpolations use values extracted from context):

```python
prompt = (
    "You are CodeGuardian's Automated Code Repair Specialist.\n"
    "Synthesize a safe, minimal, targeted fix for the following issue.\n"
    "Preserve formatting, variable names, and existing behavior while eliminating the bug.\n\n"
    f"Issue Title: {issue_title}\n"
    f"Root Cause: {root_cause}\n"
    f"File: {code_context.get('file_path', 'unknown')}\n"
    f"Language: {language_id} (use this language's syntax; do not translate the code)\n"
    f"Target Line: {target_line}\n"
    f"Target Line Text: {target_line_text}\n"
    f"Fix Guidance Summary: {structured_guidance.get('summary', '')}\n"
    f"Fix Strategy: {structured_guidance.get('strategy', '')}\n"
    f"Example Fix Direction: {structured_guidance.get('example_fix') or 'No safe example is known; explain missing context rather than guessing.'}\n"
    f"Do Not Change: {structured_guidance.get('do_not_change', 'Preserve unrelated behavior and interfaces.')}\n"
    f"Enclosing Scope: {enclosing_scope}\n"
    f"Active Imports: {', '.join(imports) if imports else 'None'}\n\n"
    f"{rule_guidance}"
    f"Enclosing Code Block to Repair:\n{enclosing_block}\n\n"
    f"Previous Validation Feedback (if any):\n{validation_feedback or 'None (first attempt)'}\n\n"
    "Requirements for Output:\n"
    "1. 'original_code': Exact, unique contiguous source lines to replace, copied verbatim from the context.\n"
    "2. 'replacement_code': The clean, corrected replacement lines with exact indentation.\n"
    "3. 'fixed_code': The complete updated enclosing function/block; never return the whole file unless the context is the whole file.\n"
    "4. 'diff_patch': A unified diff representation (--- original.py \\n +++ fixed.py \\n @@ ... @@).\n"
    "5. 'explanation': Plain English explanation of why the fix works and why it is safe.\n"
    "6. 'side_effects': Any downstream effects, or 'None'.\n"
    "7. 'unit_tests': Executable tests in the target language and indicated framework. They must fail on the original code and pass on the replacement. If a sound test cannot be written, return an empty string and explain why.\n\n"
    "Return JSON matching:\n"
    "{\n"
    '  "original_code": "exact lines to replace",\n'
    '  "replacement_code": "new replacement lines",\n'
    '  "fixed_code": "full corrected enclosing function/block",\n'
    '  "diff_patch": "--- original.py\\n+++ fixed.py\\n@@ ... @@\\n-old\\n+new",\n'
    '  "explanation": "clear reasoning for the patch",\n'
    '  "side_effects": "potential consequences or None",\n'
    '  "unit_tests": "def test_normal(): ...\\ndef test_edge_case(): ..."\n'
    "}"
)
```

**Verified — common exact system prompt and parser.** `BaseAgent.execute` calls the provider with this system prompt and the agent prompt, removes markdown fences, attempts JSON parsing, then tries the outermost brace substring and a trailing-comma cleanup. The complete implementation is reproduced in section 9. There is no schema validation after parsing. A malformed response returns an error object, which downstream `.get(...)` calls treat as missing fix/test fields; this commonly leads to a manual-review/`NOT_ENOUGH_EVIDENCE` outcome rather than a useful parsing error in the UI.

## 4. Feature status

| Feature | Status | Evidence |
|---|---|---|
| Issue highlighting and issue navigation | **Working** | Diagnostics retain backend IDs and map line/column; panel/CodeLens consume issue records. Verified by source inspection. |
| Deterministic Python analysis | **Partial** | Python AST checks run; they are a hand-built rule set, not a complete type checker/runtime analyzer. No baseline against a broad labeled corpus was available. |
| Structural checks for the other eight named languages | **Partial** | Tree-sitter parser setup and rule branches exist; the nine-language boundary benchmark passed. This does not establish broad bug coverage. |
| JavaScript legacy/rule analysis | **Partial** | Tree-sitter plus regex checks are combined. Masking/comment and same-line tests passed. Other idioms and framework/type errors remain outside the test corpus. |
| Deep semantic/model analysis | **Partial** | Exists only when `deep_scan=true`; default extension path sends false. Failure is caught and static findings still return, so user may not see that semantic scanning failed. |
| Structured fix guidance | **Working** | `DetectedIssue` supplies fallback guidance and benchmark asserts fields for findings. This guarantees non-empty direction text, not that the direction is correct for every rule. |
| AI fix generation | **Partial** | Prompt/schema-like contract exists, but parsed JSON is not validated against a schema and mock provider is heuristic. |
| Fix validation | **Partial** | Baseline-failing + patched-passing test policy is sound, but depends on generated tests compiling/discovering correctly and on tools installed locally. |
| Automatic fix-all | **Partial** | A `fixAll` command exists, but background auto-repair requests only the selected/top issue after each analysis. Verified in `extension/src/extension.ts`. |
| Automatic application to editor | **Missing by design** | Background repair displays result; only explicit Apply Fix edits the document. It may apply an unverified result after an explicit warning/confirmation. |
| Safe exact patch mapping | **Partial** | Backend patcher refuses duplicate exact snippets. Extension resolver chooses nearest repeat and can fall back to issue line or whole-file replacement; see root causes and code in section 9. |
| Lint script | **Missing** | No `lint` script/config was found in `extension/package.json` or root `pyproject.toml`. |
| Broad accuracy guarantee (“mostly all errors”) | **Missing** | No compiler/linter integration in the analysis route and no labeled benchmark broad enough to substantiate this. Static rules can only detect known patterns. |

## 5. Build health

**Verified — safe TypeScript compile check:** `extension` local TypeScript compiler with `tsc -p ./ --noEmit`: exit 0, no output. This checks compilation without writing to `extension/out`.

**Verified — relevant backend tests without workspace artifacts:**

```text
python -B -m pytest -p no:cacheprovider tests\test_multilanguage_benchmark.py tests\test_repair_validation.py tests\test_javascript_analysis.py -k "not offline_provider" --basetemp <system-temp>\cg-audit-pytest
collected 57 items / 2 deselected / 55 selected
55 passed, 2 deselected in 1.02s
```

The two deselected tests are end-to-end repair tests that create temporary files under the repository sandbox directory. They were not run because the audit instruction permits creating only this report. Thus full `pytest` was **not run**. No pytest lint script/config exists in project metadata.

**Verified — package scripts:** `compile` runs `tsc -p ./`; `build` runs `node esbuild.js` and writes `extension/out/extension.js` and source map. I did not run those exact scripts because they write generated workspace files, which would violate the audit restriction. The no-emit compile above is the non-writing equivalent for compilation. `watch` is not a one-shot check. No `lint` script is defined.

**Verified — whitespace check:** `git diff --check` exited 0. It printed one existing line-ending warning: `warning: in the working copy of 'extension/src/commands/actions.ts', LF will be replaced by CRLF the next time Git touches it`. Git status showed the six pre-existing modified files listed at the top; no additional project file was modified by the audit.

**Suspected / not run:** a complete extension bundle build and full pytest suite may reveal additional issues not found by no-emit compile and the selected safe tests. Tests that execute compilers or use the sandbox were intentionally not run.

## 6. Accuracy test

The user-provided problem list had placeholders rather than concrete examples. The following ten checks were run directly through the current `StaticAnalysisEngine` using the repository benchmark fixtures. The expected defect is an inclusive upper boundary (`<=` where an exclusive bound is required). Results below are observed, not inferred.

| # | Language/example | Expected | Actual | Result/counters |
|---:|---|---|---|---|
| 1 | Python `range(len(xs) + 1)` at line 2 | Detect off-by-one | `Off-by-One Loop Boundary: 'range(len(...) + 1)'` at line 2 | **Verified pass**; missed bugs 0, false alarms 0, wrong lines 0, bad fixes 0 (analysis-only). |
| 2 | JavaScript `i <= xs.length` at line 1 | Detect off-by-one | `Off-by-One Loop Boundary in JAVASCRIPT` at line 1 | **Verified pass**; same counters. |
| 3 | TypeScript `i <= xs.length` at line 1 | Detect off-by-one | `Off-by-One Loop Boundary in TYPESCRIPT` at line 1 | **Verified pass**; same counters. |
| 4 | Java `i <= xs.length` at line 1 | Detect off-by-one | `Off-by-One Loop Boundary in JAVA` at line 1 | **Verified pass**; same counters. |
| 5 | Go `i <= len(xs)` at line 2 | Detect off-by-one | `Off-by-One Loop Boundary in GO` at line 2 | **Verified pass**; same counters. |
| 6 | C++ `i <= xs.size()` at line 1 | Detect off-by-one | `Off-by-One Loop Boundary in CPP` at line 1 | **Verified pass**; same counters. |
| 7 | C `i <= length` at line 1 | Detect off-by-one | `Potential Off-by-One C Array Loop Boundary` at line 1 | **Verified pass**; same counters. |
| 8 | Rust `0..=xs.len()` at line 1 | Detect inclusive boundary | `Off-by-One Inclusive Rust Range` at line 1 | **Verified pass**; same counters. |
| 9 | C# `i <= xs.Length` at line 1 | Detect off-by-one | `Off-by-One Loop Boundary in CSHARP` at line 1 | **Verified pass**; same counters. |
| 10 | JavaScript comment/string containing `eval(...)` and `==`, plus safe `===` | No findings | 0 findings | **Verified pass**; missed bugs 0, false alarms 0, wrong lines 0, bad fixes 0. |

Across this deliberately narrow 10-case benchmark: **missed bugs 0, false alarms 0, wrong lines 0**. **Bad fixes are not applicable** because this specific run measured analyzer output only. The committed unit suite also passed a test preserving two distinct same-line equality findings at different columns, plus a JS seven-finding sample test. These results establish only those fixture cases; they do not estimate real-world recall/precision or validate all repair paths.

**Verified host tool gap:** the Rust compiler was not found on PATH and `dotnet --list-sdks` returned no SDKs. Their validation paths therefore cannot be verified end to end on this host. The two integration repair tests were excluded as noted above.

## 7. Root causes

| Finding | Class | Evidence and impact |
|---|---|---|
| Two findings instead of seven on arbitrary online code | **Verified limitation** — analyzer coverage / configuration | `backend/api/v1/analyze.py:40-71` runs deterministic hand-coded rules. Model semantic scan runs only with `deep_scan`; `extension/src/extension.ts` calls analysis with default false and `apiClient.ts` forwards the flag. No general compiler/linter/diagnostic subprocess is invoked in the analysis endpoint. Therefore errors a general-purpose model/compiler sees but no rule covers are missed. |
| Auto repair does not fix every finding | **Verified** — timing/UI behavior | `extension/src/extension.ts` selects one issue (user-selected or first-ranked) and sends one repair request. `extension/src/commands/actions.ts` requires an explicit Apply Fix action; the background flow does not apply edits. |
| `NOT_ENOUGH_EVIDENCE` despite a plausible patch | **Verified policy; case-specific cause Suspected until replayed** — validation/test generation | `backend/agents/orchestrator.py:219-345` requires executable tests, a demonstrated failure on original source, and a pass after patch. Empty tests, a test that passes the original, or zero collected tests all prevent verification. This can be correct caution; malformed test syntax, missing dependencies, or generated harness mismatch can also trigger it. |
| Malformed model output becomes empty repair fields | **Verified** — response parsing | `backend/agents/base.py:16-47` returns `{"error": ..., "raw": ...}` on malformed JSON, without raising. The orchestrator reads absent `original_code`, `replacement_code`, and `fixed_code` as empty strings and produces manual-review validation. No schema check clarifies missing/invalid fields. |
| Wrong issue repaired when the DB lookup misses | **Verified** — backend issue selection/context | `backend/api/v1/fixes.py:44-46` takes `detected[0]` when the submitted issue ID does not match. This can attach repair context to the wrong finding rather than reporting an ID mismatch. |
| Persisted issue reconstruction loses some guidance/language metadata | **Verified** — persistence/context | `backend/api/v1/fixes.py:26-43` reconstructs a DB issue without `language_id`, `rule_id`, `fix_hint`, or `fix_guidance`; current enrichment restores only matching custom-rule data. `backend/database/models.py`/CRUD do not persist all those fields. Language can be inferred from path later, but rule-specific directions can be lost. |
| Extension may map patch to the wrong repeated occurrence or wrong line | **Verified risk in code; not reproduced against a live editor** — line mapping | `extension/src/commands/actions.ts:32-111` chooses nearest matching repeated `original_code`, then can replace the reported line range without confirming original text, then can replace the whole file with `fixed_code`. Backend patcher is stricter and rejects duplicate matches, so editor and backend mapping guarantees differ. |
| Diagnostics can span/clamp unexpectedly on malformed/out-of-range locations | **Suspected** — line mapping/UI | `extension/src/diagnostics/diagnosticsProvider.ts:20-27` subtracts one from line values and uses columns but does not clamp line/end-column to document bounds. Normal analyzer outputs in the benchmark are valid; malformed locations were not reproduced. |
| Semantic scan can silently disappear from the response | **Verified** — provider/context/error handling | `backend/api/v1/analyze.py:48-71` catches all exceptions, logs a warning, and returns static issues. Unless logs are inspected, the caller cannot distinguish “deep scan completed with no further issues” from “deep scan failed.” |
| Static regex findings outside code can be false positives | **Partial mitigation verified; broad status suspected** — parsing | JS masks comments/strings and the relevant false-positive fixture passes. Other languages primarily use structural rules; some custom/static rules may still be textual. No cross-language comment/string corpus was run. |
| Model accuracy/provider behavior | **Suspected** — model | No external provider was invoked during this audit. Default provider is mock. No claim is made about live Gemini/OpenAI/Anthropic output quality. |

## 8. Improvements

| Priority | Problem | Proposed change | Files affected | Effort | Risk |
|---|---|---|---|---|---|
| P0 | Findings capped by heuristic coverage; deep scan off by default | Add optional compiler/linter diagnostics per language with tool-detection and explicit “not run/not installed” status; make deep scan configurable and surface skipped/failure status. Keep deterministic analysis as fast pass. | `backend/api/v1/analyze.py`, `backend/analysis/*`, `extension/src/extension.ts`, settings/manifest | High | Medium: latency, tool availability, noise |
| P0 | Repair result is for only one issue and not automatically applied | Make the UI distinction explicit: validate selected issue, batch queue, and user-approved apply. Keep safe review/approval semantics; show count/status per issue. | `extension/src/extension.ts`, `extension/src/commands/actions.ts`, panel provider, `backend/api/v1/fixes.py` | Medium | High if batch writes are not transactional/guarded |
| P0 | `NOT_ENOUGH_EVIDENCE` hard to diagnose | Use structured failure reasons (no patch, JSON invalid, tests invalid, baseline passed, tool missing, compile error, patched assertion failure); surface them in panel and logs. Preserve status distinction. | `backend/agents/base.py`, `backend/agents/orchestrator.py`, `backend/validation/test_runner.py`, shared schemas, panel | Medium | Low |
| P0 | Wrong issue fallback on stale/missing ID | Reject stale issue IDs or re-match by stable signature and verify exact title/location; never silently choose first finding. | `backend/api/v1/fixes.py`, API tests | Low | Low |
| P1 | JSON parsing accepts malformed shapes and silently degrades | Validate each agent response with Pydantic/JSON schema; distinguish transport, parse, schema, and empty-patch errors; retry only with bounded repair prompt. | `backend/agents/base.py`, agent schemas, provider tests | Medium | Low |
| P1 | Patch range fallbacks can overwrite unrelated code | Require unique exact snippet or uniquely anchored AST range; compare document version/hash with analyzed source; remove location/whole-file fallback unless explicit reviewed whole-file patch. | `extension/src/commands/actions.ts`, `backend/validation/patcher.py`, tests | Medium | Medium: may reject more fixes safely |
| P1 | Language/rule metadata drops between analysis and repair | Persist language/rule/fix guidance or send an integrity-checked issue snapshot in fix request. | `backend/database/models.py`, CRUD, `backend/api/v1/fixes.py`, shared schema | Medium | Medium: migration/compatibility |
| P1 | Context can omit cross-file and caller contracts | Add bounded project context/import resolution and preserve exact source line maps; make omitted context explicit in prompt. | `backend/context/collector.py`, `backend/analysis/tree_sitter_engine.py`, agents | High | Medium: prompt size/privacy/latency |
| P1 | Accuracy claims lack breadth | Add labeled positive/negative fixtures per rule and language, line/column assertions, fixture-level expected count, and fix tests that prove before-fail/after-pass. Track false positives and missed defects by language/rule. | `tests/`, `backend/analysis/*`, CI config | Medium | Low |
| P2 | No lint entry point and full checks are not consistently CI-enforced | Add Python and TypeScript lint scripts/configs, CI matrix, compiler availability reporting, and immutable test temp paths. | `pyproject.toml`, `extension/package.json`, CI workflow | Medium | Low |

## 9. Key code

The following are full relevant implementations copied from the audited working tree. They contain no secrets. The FixAgent prompt expression is reproduced in section 3; the code below covers provider calls, shared prompt wrapper/response parsing, line-to-range mapping, and patch application.

### Model calls — Gemini and OpenAI-compatible

`backend/providers/gemini_provider.py`:

```python
async def generate_completion(
    self,
    system_prompt: str,
    user_prompt: str,
    temperature: float = 0.2,
    response_schema: Optional[Dict[str, Any]] = None
) -> str:
    if not self.api_key:
        raise ValueError("GEMINI_API_KEY is not configured.")

    models_to_try = [self.model]
    for fallback_model in self.DEFAULT_FALLBACK_MODELS:
        if fallback_model not in models_to_try:
            models_to_try.append(fallback_model)

    last_error = None
    for model_name in models_to_try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={self.api_key}"
        payload = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": temperature,
                "response_mime_type": "application/json"
            }
        }

        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(url, json=payload)
                resp.raise_for_status()
                data = resp.json()
                raw_text = data["candidates"][0]["content"]["parts"][0]["text"]
                cleaned = re.sub(r"^```(?:json)?\s*", "", raw_text.strip(), flags=re.MULTILINE)
                cleaned = re.sub(r"\s*```$", "", cleaned.strip(), flags=re.MULTILINE)
                return cleaned
        except httpx.HTTPStatusError as e:
            last_error = e
            status_code = e.response.status_code
            err_text = e.response.text[:300]
            logger.warning("Gemini model '%s' failed with status %s: %s", model_name, status_code, err_text)
            if status_code in (400, 404):
                continue
            elif status_code in (401, 403):
                raise ValueError(
                    f"Gemini API Authentication Failed (HTTP {status_code}): Invalid or unauthorized GEMINI_API_KEY. "
                    f"Please verify your API key in .env or switch to CODEGUARDIAN_AI_PROVIDER=mock for offline evaluation."
                ) from e
            elif status_code == 429:
                raise RuntimeError(
                    "Gemini API Rate Limit Exceeded (HTTP 429). Please wait before retrying or check your quota limits."
                ) from e
            else:
                raise RuntimeError(
                    f"Gemini API returned error HTTP {status_code}: {err_text}"
                ) from e
        except Exception as e:
            last_error = e
            logger.warning("Gemini request error on '%s': %s", model_name, str(e))
            raise RuntimeError(f"Gemini API connection error on model '{model_name}': {str(e)}") from e

    raise RuntimeError(f"All configured Gemini models failed. Last error: {str(last_error)}")
```

`backend/providers/openai_provider.py`:

```python
async def generate_completion(
    self,
    system_prompt: str,
    user_prompt: str,
    temperature: float = 0.2,
    response_schema: Optional[Dict[str, Any]] = None
) -> str:
    if not self.api_key and "localhost" not in self.base_url:
        raise ValueError("OPENAI_API_KEY is not configured.")

    headers = {
        "Authorization": f"Bearer {self.api_key}",
        "Content-Type": "application/json"
    }
    payload = {
        "model": self.model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt}
        ],
        "temperature": temperature,
        "response_format": {"type": "json_object"}
    }

    async with httpx.AsyncClient(timeout=90.0) as client:
        resp = await client.post(f"{self.base_url}/chat/completions", headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()
        return data["choices"][0]["message"]["content"]
```

### Common system prompt and full response parser

`backend/agents/base.py`:

```python
async def execute(self, prompt: str, schema: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    system_prompt = (
        f"You are CodeGuardian's {self.role_description}.\n"
        "You MUST respond ONLY with valid, parseable JSON conforming to the requested schema.\n"
        "Do not include any prose, markdown code blocks, or preamble. Start with '{' and end with '}'."
    )
    response_text = await self.provider.generate_completion(system_prompt, prompt, response_schema=schema)

    cleaned = response_text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r"\s*```$", "", cleaned, flags=re.MULTILINE)
    cleaned = cleaned.strip()

    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        candidate = cleaned[start : end + 1]
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            fixed = re.sub(r",\s*([\]}])", r"\1", candidate)
            try:
                return json.loads(fixed)
            except json.JSONDecodeError:
                pass

    logger.warning("BaseAgent: Failed to parse JSON from AI response: %s", cleaned[:200])
    return {"error": "Malformed JSON from AI", "raw": cleaned}
```

### Full extension fix-range mapping

`extension/src/commands/actions.ts`:

```typescript
function resolveFixRange(
    doc: vscode.TextDocument,
    resp: FixAndValidateResponse,
    issue?: DetectedIssue,
    allowWholeFileFallback: boolean = true,
    allowLocationFallback: boolean = true
): { range: vscode.Range; replacement: string } | undefined {
    const fullText = doc.getText();
    const orig = resp.fix?.original_code;
    const repl = resp.fix?.replacement_code ?? '';
    const fixedCode = resp.fixed_code || resp.fix?.fixed_code;

    if (orig && fullText.includes(orig)) {
        let bestIdx = fullText.indexOf(orig);
        if (issue?.location?.line_start) {
            const targetOffset = doc.offsetAt(new vscode.Position(Math.max(0, issue.location.line_start - 1), 0));
            let searchFrom = 0;
            let bestDist = Infinity;
            while (true) {
                const idx = fullText.indexOf(orig, searchFrom);
                if (idx === -1) { break; }
                const dist = Math.abs(idx - targetOffset);
                if (dist < bestDist) {
                    bestDist = dist;
                    bestIdx = idx;
                }
                searchFrom = idx + orig.length;
            }
        }
        return {
            range: new vscode.Range(doc.positionAt(bestIdx), doc.positionAt(bestIdx + orig.length)),
            replacement: repl,
        };
    }

    if (orig) {
        const normFull = fullText.replace(/\r\n/g, '\n');
        const normOrig = orig.replace(/\r\n/g, '\n').trim();
        const lines = normFull.split('\n');
        const origLines = normOrig.split('\n');
        const targetLine = Math.max(0, (issue?.location?.line_start || 1) - 1);

        let bestStart = -1;
        let bestDist = Infinity;
        for (let i = 0; i <= lines.length - origLines.length; i++) {
            const windowText = lines.slice(i, i + origLines.length).map(l => l.trim()).join('\n');
            if (windowText === normOrig) {
                const dist = Math.abs(i - targetLine);
                if (dist < bestDist) {
                    bestDist = dist;
                    bestStart = i;
                }
            }
        }
        if (bestStart !== -1) {
            const endLine = bestStart + origLines.length - 1;
            return {
                range: new vscode.Range(
                    new vscode.Position(bestStart, 0),
                    new vscode.Position(endLine, doc.lineAt(endLine).text.length)
                ),
                replacement: repl,
            };
        }
    }

    if (allowLocationFallback && repl && issue?.location?.line_start) {
        const lineStart = Math.max(0, issue.location.line_start - 1);
        const lineEnd = Math.min(doc.lineCount - 1, Math.max(lineStart, (issue.location.line_end || issue.location.line_start) - 1));
        return {
            range: new vscode.Range(
                new vscode.Position(lineStart, 0),
                new vscode.Position(lineEnd, doc.lineAt(lineEnd).text.length)
            ),
            replacement: repl,
        };
    }

    if (allowWholeFileFallback && fixedCode) {
        return {
            range: new vscode.Range(new vscode.Position(0, 0), doc.positionAt(fullText.length)),
            replacement: fixedCode,
        };
    }

    return undefined;
}
```

### Full backend patch application

`backend/validation/patcher.py`:

```python
class CodePatcher:
    @staticmethod
    def _reindent_block(snippet: str, target_indent: int) -> str:
        norm = snippet.replace("\r\n", "\n")
        raw_lines = norm.split("\n")
        non_empty = [l for l in raw_lines if l.strip()]
        if not non_empty:
            return norm
        min_indent = min(len(l) - len(l.lstrip()) for l in non_empty)
        out = []
        for l in raw_lines:
            if not l.strip():
                out.append("")
            else:
                rel = l[min_indent:] if len(l) >= min_indent else l.lstrip()
                out.append((" " * max(0, target_indent)) + rel)
        return "\n".join(out)

    @classmethod
    def apply_replacement(cls, full_code: str, original_snippet: str, replacement_snippet: str) -> Tuple[bool, str, str]:
        """Apply targeted replacement safely. Returns (success, updated_code, error_message)."""
        if not original_snippet:
            return False, full_code, "Original code snippet is empty"

        norm_full = full_code.replace("\r\n", "\n")
        norm_orig = original_snippet.replace("\r\n", "\n")
        norm_repl = replacement_snippet.replace("\r\n", "\n")

        exact_matches = norm_full.count(norm_orig)
        if exact_matches > 1:
            return False, full_code, "Target snippet matches multiple source locations; provide a unique, wider code span"
        if exact_matches == 1:
            updated = norm_full.replace(norm_orig, norm_repl, 1)
            return True, updated, ""

        orig_stripped = norm_orig.strip()
        stripped_matches = norm_full.count(orig_stripped)
        if stripped_matches > 1:
            return False, full_code, "Target snippet matches multiple source locations; provide a unique, wider code span"
        if stripped_matches == 1:
            idx = norm_full.find(orig_stripped)
            line_start = norm_full[:idx].count("\n")
            base_indent = len(norm_full.split("\n")[line_start]) - len(norm_full.split("\n")[line_start].lstrip())
            adjusted_repl = cls._reindent_block(norm_repl, base_indent)
            updated = norm_full[:idx] + adjusted_repl + norm_full[idx + len(orig_stripped):]
            return True, updated, ""

        lines = norm_full.split("\n")
        orig_lines = [l.strip() for l in orig_stripped.split("\n") if l.strip()]
        if not orig_lines:
            return False, full_code, "Target snippet not found in source text"

        for i in range(len(lines) - len(orig_lines) + 1):
            window = [l.strip() for l in lines[i : i + len(orig_lines)]]
            if window == orig_lines:
                base_indent = len(lines[i]) - len(lines[i].lstrip())
                adjusted_repl = cls._reindent_block(norm_repl, base_indent)
                new_lines = lines[:i] + [adjusted_repl] + lines[i + len(orig_lines) :]
                return True, "\n".join(new_lines), ""

        return False, full_code, "Target snippet not found in source text"

    @classmethod
    def apply_patch_or_fixed(
        cls,
        source_code: str,
        original_snippet: str,
        replacement_snippet: str,
        fixed_code: str = "",
        enclosing_block: str = ""
    ) -> Tuple[bool, str, str]:
        """Attempt snippet replacement; fallback to enclosing block or fixed code."""
        if original_snippet and replacement_snippet:
            ok, updated, err = cls.apply_replacement(source_code, original_snippet, replacement_snippet)
            if ok:
                return True, updated, ""

        if enclosing_block and fixed_code:
            ok, updated, err = cls.apply_replacement(source_code, enclosing_block, fixed_code)
            if ok:
                return True, updated, ""

        if fixed_code and not enclosing_block:
            return True, fixed_code, ""

        return False, source_code, "Unable to map patch or fixed code to source text"
```

**Verified note on applying:** the editor apply command calls `resolveFixRange`, asks confirmation for a non-verified status, then `workspace.applyEdit`; the separate backend `/fixes/apply` endpoint writes a filesystem path directly after `CodePatcher.apply_patch_or_fixed`. The extension code path used by normal editor actions does not call that backend filesystem-write endpoint.
