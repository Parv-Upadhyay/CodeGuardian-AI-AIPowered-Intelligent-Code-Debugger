"""Run the curated 30-case Gemini evaluation in an isolated output directory."""
import argparse
import asyncio
import json
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from backend.analysis.static_analyzer import StaticAnalysisEngine
from backend.agents.semantic_analyzer import SemanticAnalyzerAgent
from backend.agents.orchestrator import DebuggingOrchestrator
from backend.core.config import settings
from backend.providers.factory import get_ai_provider, get_provider_label, get_provider_model
from backend.validation.patcher import CodePatcher
from backend.validation.sandbox import SandboxEnvironment
from backend.validation.test_runner import TestRunner
from shared.taxonomy.categories import ValidationStatus

from run_evaluation import CASES, REFERENCE_TESTS, issue_record, unique_findings, error_kind

EVAL = Path(__file__).resolve().parent


class RecordingProvider:
    def __init__(self, provider, folder):
        self.provider, self.folder = provider, folder
        existing = folder / "model_diagnostics.json"
        self.events = json.loads(existing.read_text(encoding="utf-8")) if existing.exists() else []

    async def generate_completion(self, system_prompt, user_prompt, temperature=0.2, response_schema=None):
        started = time.perf_counter()
        row = {"system_prompt": system_prompt, "user_prompt": user_prompt, "temperature": temperature}
        try:
            reply = await self.provider.generate_completion(system_prompt, user_prompt, temperature, response_schema)
            row["reply"] = str(reply)
            return reply
        except Exception as exc:
            row.update({"error_type": type(exc).__name__, "error": str(exc)})
            raise
        finally:
            row["seconds"] = round(time.perf_counter() - started, 3)
            secret = settings.GEMINI_API_KEY
            if secret:
                row = json.loads(json.dumps(row).replace(secret, "[REDACTED]"))
            self.events.append(row)
            self.folder.mkdir(parents=True, exist_ok=True)
            (self.folder / "model_diagnostics.json").write_text(json.dumps(self.events, indent=2), encoding="utf-8")


async def retry(call, attempts=6):
    for n in range(attempts):
        try:
            return await call()
        except Exception as exc:
            kind = error_kind(exc)
            if kind != "temporary" or n == attempts - 1:
                raise
            delay = min(60, 2 ** n)
            print(f"Temporary provider failure ({type(exc).__name__}); retry {n+1}/{attempts-1} in {delay}s")
            await asyncio.sleep(delay)


def run_reference(case, fix, folder):
    test = REFERENCE_TESTS.get(case["id"])
    if not test:
        return {"status": "NO_REFERENCE", "reason": "No handwritten oracle is defined."}
    test_name = "test_reference.py" if case["language"] == "python" else "reference.test.js"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "handwritten_reference_test.txt").write_text(test, encoding="utf-8")
    with SandboxEnvironment(case["file"], case["source"]) as sandbox:
        sandbox.write_file(test_name, test)
        baseline = TestRunner.run_tests(sandbox.temp_dir, test_name, case["language"], sandbox.source_file_name)
        ok, patched, patch_error = CodePatcher.apply_patch_or_fixed(
            case["source"], fix.original_code, fix.replacement_code, fixed_code=fix.fixed_code or ""
        )
        if ok:
            sandbox.write_file(sandbox.source_file_name, patched)
            after = TestRunner.run_tests(sandbox.temp_dir, test_name, case["language"], sandbox.source_file_name)
        else:
            after = {"status": "PATCH_REJECTED", "output": patch_error, "tests_passed": 0}
    baseline_failed = (baseline.get("status") == ValidationStatus.FAILED
                       and baseline.get("tests_failed", 0) > 0
                       and baseline.get("failing_tests_reached_target", True))
    after_passed = (after.get("status") == ValidationStatus.VERIFIED and after.get("tests_passed", 0) > 0)
    result = {
        "status": "CORRECT" if baseline_failed and after_passed else "INCORRECT_OR_INCONCLUSIVE",
        "baseline": str(baseline.get("status")), "patched": str(after.get("status")),
        "baseline_tests_failed": baseline.get("tests_failed", 0), "patched_tests_passed": after.get("tests_passed", 0),
        "baseline_output": baseline.get("output", ""), "patched_output": after.get("output", ""),
        "patch_error": patch_error if not ok else None, "test_file": test_name,
    }
    (folder / "reference_result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result


def reference_only(folder, checkpoint, results):
    """Re-run all handwritten oracles locally and check every saved candidate fix."""
    state = json.loads(checkpoint.read_text(encoding="utf-8"))
    case_map = {c["id"]: c for c in CASES}
    events_path = folder / "model_diagnostics.json"
    model_events = json.loads(events_path.read_text(encoding="utf-8")) if events_path.exists() else []
    baseline_summary = {}
    for case in CASES:
        if not case["expected_bug_line"]:
            continue
        test = REFERENCE_TESTS[case["id"]]
        target = folder / "cases" / case["id"]
        target.mkdir(parents=True, exist_ok=True)
        (target / "handwritten_reference_test.txt").write_text(test, encoding="utf-8")
        test_name = "test_reference.py" if case["language"] == "python" else "reference.test.js"
        with SandboxEnvironment(case["file"], case["source"]) as sandbox:
            sandbox.write_file(test_name, test)
            run = TestRunner.run_tests(sandbox.temp_dir, test_name, case["language"], sandbox.source_file_name)
        baseline_summary[case["id"]] = {
            "status": str(run.get("status")), "tests_failed": run.get("tests_failed", 0),
            "failing_tests_reached_target": run.get("failing_tests_reached_target"),
            "output": run.get("output", ""),
        }
        case_row = state["cases"].get(case["id"], {})
        for idx, fixrow in enumerate(case_row.get("fix_records", []), 1):
            if not fixrow.get("fix_returned"):
                continue
            fix_dir = target / f"fix_{idx:02d}"
            fix_path = fix_dir / "fix.json"
            if not fix_path.exists():
                attempt_path = fix_dir / "attempt.json"
                if attempt_path.exists():
                    attempt = json.loads(attempt_path.read_text(encoding="utf-8"))
                    value = attempt.get("fix") or {}
                else:
                    case_pos = next(i for i, item in enumerate(CASES) if item["id"] == case["id"])
                    prior = 0
                    if case_pos:
                        prior = state["cases"].get(CASES[case_pos - 1]["id"], {}).get("model_event_count", 0)
                    limit = case_row.get("model_event_count", len(model_events))
                    fix_event = next((event for event in model_events[prior:limit]
                                      if "Minimal Code Repair" in event.get("system_prompt", "") and event.get("reply")), None)
                    if not fix_event:
                        continue
                    try:
                        value = json.loads(fix_event["reply"])
                    except json.JSONDecodeError:
                        continue
                    fix_dir.mkdir(parents=True, exist_ok=True)
                    fix_path.write_text(json.dumps(value, indent=2), encoding="utf-8")
            else:
                value = json.loads(fix_path.read_text(encoding="utf-8"))
            fix = SimpleNamespace(**value)
            fixrow["reference"] = run_reference(case, fix, fix_dir)
    (folder / "reference_baselines.json").write_text(json.dumps(baseline_summary, indent=2), encoding="utf-8")
    save_state(state, checkpoint)
    report(state, results)
    return state


def save_state(state, path):
    path.write_text(json.dumps(state, indent=2), encoding="utf-8")


def report(state, path):
    reference = lambda f: (f.get("reference") or {})
    event_path = path.parent / "model_diagnostics.json"
    events = json.loads(event_path.read_text(encoding="utf-8")) if event_path.exists() else []
    recovered_by_case = {}
    cursor = 0
    for case in CASES:
        case_row = state["cases"].get(case["id"], {})
        end = case_row.get("model_event_count", cursor)
        batch = events[cursor:end]
        recovered_by_case[case["id"]] = sum(error_kind(RuntimeError(event.get("error", ""))) == "temporary" for event in batch if event.get("error"))
        cursor = end
    entries = [(c, state["cases"][c["id"]]) for c in CASES if c["id"] in state["cases"]]
    lines = ["# Gemini evaluation results", "",
             f"Model: {state.get('model') or 'unresolved'}. Corpus: 20 bug cases, 10 correct cases. The previous results are retained; corpus changes make detection totals not directly comparable.", "",
             "Handwritten reference tests were executed locally and were never included in model prompts. Static and deep findings for the same line were repaired once.", "",
             "| Case | Lang | Expected line | Static findings | Deep findings | Fixes returned | VERIFIED | Reference correct | Verified but wrong | Correct but unverified | Errors | Time (s) |",
             "|---|---|---:|---|---|---:|---:|---:|---:|---:|---|---:|"]
    for c, r in entries:
        fixes = r.get("fix_records", [])
        static_text = ", ".join("{}@{}".format(x["title"], x["line"]) for x in r.get("static", [])) or "—"
        deep_text = ", ".join("{}@{}".format(x["title"], x["line"]) for x in r.get("deep", [])) or "—"
        error = r.get("provider_error") or "—"
        lines.append(f"| {c['id']} | {c['language']} | {c['expected_bug_line'] or 'correct'} | {static_text} | {deep_text} | {sum(x['fix_returned'] for x in fixes)} | {sum(x['validation']=='VERIFIED' for x in fixes)} | {sum(reference(x).get('status')=='CORRECT' for x in fixes)} | {sum(x['validation']=='VERIFIED' and reference(x).get('status')=='INCORRECT_OR_INCONCLUSIVE' for x in fixes)} | {sum(reference(x).get('status')=='CORRECT' and x['validation']!='VERIFIED' for x in fixes)} | {error} | {r.get('seconds',0):.2f} |")
    lines += ["", "## Summary by language", "", "| Language | Bugs found | Bugs on exact line | False alarms | Fixes returned | VERIFIED | Correct by reference | Verified but wrong | Correct but unverified | Unrecovered errors | Recovered temporary errors | Time (s) |", "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for lang in ("python", "javascript"):
        group = [(c, r) for c, r in entries if c["language"] == lang]
        bugs = [(c, r) for c, r in group if c["expected_bug_line"]]
        correct = [(c, r) for c, r in group if not c["expected_bug_line"]]
        found = [(c, r) for c, r in bugs if r.get("static") or r.get("deep")]
        exact = [(c, r) for c, r in bugs if any(i["line"] == c["expected_bug_line"] for i in r.get("static", []) + r.get("deep", []))]
        false = sum(bool(r.get("static") or r.get("deep")) for c, r in correct)
        fixes = [f for c, r in group for f in r.get("fix_records", [])]
        returned = sum(f["fix_returned"] for f in fixes)
        verified = sum(f["validation"] == "VERIFIED" for f in fixes)
        refcorrect = sum(reference(f).get("status") == "CORRECT" for f in fixes)
        bug_fixes = [f for c, r in group if c["expected_bug_line"] for f in r.get("fix_records", [])]
        verified_wrong = sum(f["validation"] == "VERIFIED" and reference(f).get("status") != "CORRECT" for f in bug_fixes)
        correct_unverified = sum(reference(f).get("status") == "CORRECT" and f["validation"] != "VERIFIED" for f in fixes)
        errors = sum(bool(r.get("provider_error")) for c, r in group)
        recovered = sum(recovered_by_case.get(c["id"], 0) for c, r in group)
        elapsed = sum(r.get("seconds", 0) for c, r in group)
        lines.append(f"| {lang} | {len(found)}/{len(bugs)} | {len(exact)}/{len(bugs)} | {false}/{len(correct)} | {returned} | {verified} | {refcorrect} | {verified_wrong} | {correct_unverified} | {errors} | {recovered} | {elapsed:.1f} |")
    fixes = [f for c, r in entries for f in r.get("fix_records", [])]
    lines += ["", f"Completed cases: {len(entries)}/30. Unrecovered provider-error cases: {sum(bool(r.get('provider_error')) for c, r in entries)}. Recovered temporary provider failures: {sum(recovered_by_case.values())}. Total measured case time: {sum(r.get('seconds',0) for c,r in entries):.1f}s.",
              f"Overall fixes returned: {sum(f['fix_returned'] for f in fixes)}; VERIFIED: {sum(f['validation']=='VERIFIED' for f in fixes)}; correct by reference: {sum(reference(f).get('status')=='CORRECT' for f in fixes)}; verified but wrong: {sum(f['validation']=='VERIFIED' and reference(f).get('status')!='CORRECT' for c,r in entries if c['expected_bug_line'] for f in r.get('fix_records',[]))}; correct but unverified: {sum(reference(f).get('status')=='CORRECT' and f['validation']!='VERIFIED' for f in fixes)}.", "",
              "Each unique finding at an annotated bug line was repaired once, even when both analyzers reported it. VERIFIED uses the orchestrator's generated-test evidence; reference correctness uses a separate handwritten oracle.", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-dir", help="folder under evaluation/; default creates a timestamped folder")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--reference-only", action="store_true", help="re-run local handwritten tests without Gemini")
    parser.add_argument("--pause", type=float, default=2.0)
    args = parser.parse_args()
    if settings.AI_PROVIDER.strip().lower() not in ("gemini", "auto") or not settings.GEMINI_API_KEY.strip():
        raise SystemExit("Configured provider is not Gemini or credentials are unavailable; no evaluation calls made.")
    folder = EVAL / (args.run_dir or ("gemini_" + datetime.now().strftime("%Y%m%d_%H%M%S")))
    folder.mkdir(parents=True, exist_ok=True)
    checkpoint, results = folder / "checkpoint.json", folder / "RESULTS.md"
    if args.reference_only:
        if not checkpoint.exists():
            raise SystemExit(f"No checkpoint found in {folder}")
        reference_only(folder, checkpoint, results)
        print(f"Reference checks complete: {results}")
        return
    state = json.loads(checkpoint.read_text(encoding="utf-8")) if args.resume and checkpoint.exists() else {"cases": {}, "provider": "gemini", "model": None}
    real_provider = get_ai_provider()
    if get_provider_label(real_provider) != "gemini":
        raise SystemExit("Provider factory did not select Gemini; refusing to evaluate with another provider.")
    trace = RecordingProvider(real_provider, folder)
    semantic, repair = SemanticAnalyzerAgent(trace), DebuggingOrchestrator(trace)
    for case in CASES:
        if case["id"] in state["cases"]:
            continue
        started = time.perf_counter()
        row = {"static": [], "deep": [], "fix_records": [], "provider_error": None}
        state["cases"][case["id"]] = row
        try:
            static = StaticAnalysisEngine.analyze(case["source"], case["file"], "eval", language_id=case["language"])
            row["static"] = [issue_record(i) for i in static]
            await asyncio.sleep(args.pause)
            deep = await retry(lambda: semantic.analyze(case["source"], case["file"], "eval", language_id=case["language"]))
            row["deep"] = [issue_record(i) for i in deep]
            state["model"] = get_provider_model(real_provider)
            for issue in unique_findings(static + deep, case["expected_bug_line"]):
                await asyncio.sleep(args.pause)
                try:
                    fix, validation, generated_tests, _ = await retry(lambda: repair.execute_repair_loop(issue, case["source"], mode="technical"))
                    status = validation.status.value if hasattr(validation.status, "value") else str(validation.status)
                    has_fix = fix is not None and bool(fix.original_code or fix.replacement_code or fix.fixed_code)
                    fixrow = {"finding": issue_record(issue), "fix_returned": has_fix, "validation": status, "reference": None}
                    row["fix_records"].append(fixrow)
                    diag = folder / "cases" / case["id"] / f"fix_{len(row['fix_records']):02d}"
                    diag.mkdir(parents=True, exist_ok=True)
                    def dump_model(value):
                        if hasattr(value, "model_dump"):
                            value = value.model_dump(mode="json")
                        elif hasattr(value, "value"):
                            value = value.value
                        raw = json.dumps(value, default=str, indent=2)
                        secret = settings.GEMINI_API_KEY
                        return json.loads(raw.replace(secret, "[REDACTED]")) if secret else json.loads(raw)
                    (diag / "attempt.json").write_text(json.dumps({"finding": issue_record(issue), "fix": dump_model(fix), "validation": dump_model(validation), "generated_tests": dump_model(generated_tests)}, indent=2), encoding="utf-8")
                    if has_fix and case["expected_bug_line"] and issue.location.line_start == case["expected_bug_line"]:
                        fixrow["reference"] = run_reference(case, fix, diag)
                except Exception as exc:
                    kind = error_kind(exc)
                    message = str(exc)
                    secret = settings.GEMINI_API_KEY
                    if secret: message = message.replace(secret, "[REDACTED]")
                    row["fix_records"].append({"finding": issue_record(issue), "fix_returned": False, "validation": "PROVIDER_ERROR" if kind != "other" else "ERROR", "error": type(exc).__name__ + ": " + message[:500], "reference": None})
                    if kind == "rate_limit":
                        row["provider_error"] = "HTTP 429 rate limit"
                        break
                    if kind != "other":
                        row["provider_error"] = type(exc).__name__ + ": " + message[:500]
            if row.get("provider_error") == "HTTP 429 rate limit":
                row["seconds"] = round(time.perf_counter() - started, 2)
                row["model_event_count"] = len(trace.events)
                save_state(state, checkpoint); report(state, results)
                print(f"Rate limit at {case['id']}; checkpoint saved at {checkpoint}. Resume later with --resume --run-dir {folder.name}.")
                return
        except Exception as exc:
            kind = error_kind(exc)
            message = str(exc)
            secret = settings.GEMINI_API_KEY
            if secret: message = message.replace(secret, "[REDACTED]")
            row["provider_error"] = ("HTTP 429 rate limit" if kind == "rate_limit" else type(exc).__name__ + ": " + message[:500])
            if kind == "rate_limit":
                row["seconds"] = round(time.perf_counter() - started, 2)
                save_state(state, checkpoint); report(state, results)
                print(f"Rate limit at {case['id']}; checkpoint saved. Resume after quota permits.")
                return
        row["seconds"] = round(time.perf_counter() - started, 2)
        row["model_event_count"] = len(trace.events)
        save_state(state, checkpoint); report(state, results)
        print(f"Saved {case['id']} ({len(state['cases'])}/30)")
    report(state, results)
    print(f"Complete: {results}")


if __name__ == "__main__":
    asyncio.run(main())
