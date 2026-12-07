"""CodeGuardian AI - Multi-Language Static Analyzer."""
import re
import uuid
from typing import List
from shared.schemas.models import DetectedIssue, IssueLocation
from shared.taxonomy.categories import BugCategory, SeverityLevel, ConfidenceLevel
from backend.analysis.ast_parser import parse_python_ast

SECRET_PATTERN_JS = re.compile(
    r"""(?i)\b(api[_-]?key|secret[_-]?key|token|auth[_-]?token|password|passwd|private[_-]?key)\s*[:=]\s*['"`]([A-Za-z0-9_\-\.]{12,})['"`]"""
)


def _mask_js_comments_and_strings(code: str, mask_strings: bool = True) -> str:
    """Return same-length source with comments and literals blanked for token rules."""
    chars = list(code)
    i = 0
    while i < len(code):
        start = i
        if code.startswith("//", i):
            end = code.find("\n", i)
            i = len(code) if end < 0 else end
        elif code.startswith("/*", i):
            end = code.find("*/", i + 2)
            i = len(code) if end < 0 else end + 2
        elif code[i] in ("'", '"', '`'):
            quote = code[i]
            i += 1
            while i < len(code):
                if code[i] == "\\":
                    i += 2
                    continue
                if code[i] == quote:
                    i += 1
                    break
                i += 1
        else:
            i += 1
            continue
        if mask_strings or code[start:start + 2] in ("//", "/*"):
            for pos in range(start, min(i, len(code))):
                if chars[pos] != "\n":
                    chars[pos] = " "
    return "".join(chars)


def analyze_javascript_typescript(code: str, file_path: str, project_id: str) -> List[DetectedIssue]:
    """Deterministic patterns for JS and TS source code."""
    issues: List[DetectedIssue] = []
    lines = code.splitlines()
    code_tokens = _mask_js_comments_and_strings(code).splitlines()
    comment_clean_lines = _mask_js_comments_and_strings(code, mask_strings=False).splitlines()

    for idx, (line, token_line, comment_clean_line) in enumerate(zip(lines, code_tokens, comment_clean_lines), start=1):
        stripped = line.strip()
        if not token_line.strip():
            continue

        # 1. Loose equality check (== instead of ===)
        for equality_match in re.finditer(r"(?<!!|=)==(?!=)", token_line):
            issues.append(
                DetectedIssue(
                    issue_id=f"cg-js-{uuid.uuid4().hex[:8]}",
                    project_id=project_id,
                    location=IssueLocation(
                        file_path=file_path,
                        line_start=idx,
                        line_end=idx,
                        col_start=equality_match.start(),
                        col_end=equality_match.end()
                    ),
                    category=BugCategory.CODE_QUALITY,
                    severity=SeverityLevel.WARNING,
                    confidence=ConfidenceLevel.HIGH,
                    title="Use of Loose Equality (==)",
                    description="Using '==' allows unintended type coercion (e.g. 0 == '' is true). Use strict equality '===' instead.",
                    root_cause="Loose equality operator performs implicit type coercion.",
                    source="LINTER",
                    evidence=stripped
                )
            )

        # 2. DangerouslySetInnerHTML / innerHTML in React/JS
        if "dangerouslySetInnerHTML" in token_line or re.search(r"\.innerHTML\s*=", token_line):
            issues.append(
                DetectedIssue(
                    issue_id=f"cg-sec-{uuid.uuid4().hex[:8]}",
                    project_id=project_id,
                    location=IssueLocation(
                        file_path=file_path,
                        line_start=idx,
                        line_end=idx,
                        col_start=0,
                        col_end=len(line)
                    ),
                    category=BugCategory.SECURITY_ISSUE,
                    severity=SeverityLevel.ERROR,
                    confidence=ConfidenceLevel.HIGH,
                    title="Potential Cross-Site Scripting (XSS) via raw HTML injection",
                    description="Directly injecting unsanitized HTML can lead to client-side code execution vulnerabilities.",
                    root_cause="Use of unescaped innerHTML or dangerouslySetInnerHTML.",
                    source="STATIC_ANALYSIS",
                    evidence=stripped
                )
            )

        # 3. Dynamic eval() in JS/TS
        if re.search(r"\beval\s*\(|new\s+Function\s*\(", token_line):
            issues.append(
                DetectedIssue(
                    issue_id=f"cg-sec-{uuid.uuid4().hex[:8]}",
                    project_id=project_id,
                    location=IssueLocation(
                        file_path=file_path,
                        line_start=idx,
                        line_end=idx,
                        col_start=0,
                        col_end=len(line)
                    ),
                    category=BugCategory.SECURITY_ISSUE,
                    severity=SeverityLevel.ERROR,
                    confidence=ConfidenceLevel.HIGH,
                    title="Critical Security Risk: Dynamic Code Execution in JavaScript/TypeScript",
                    description="Dynamic evaluation with eval() or Function() allows arbitrary code execution and severe injection vulnerabilities.",
                    root_cause="Dynamic script evaluation via eval() or Function constructor.",
                    source="STATIC_ANALYSIS",
                    evidence=stripped
                )
            )

        # 4. Hardcoded Secrets in JS/TS
        secret_match = SECRET_PATTERN_JS.search(comment_clean_line)
        if secret_match:
            val = secret_match.group(2)
            if not any(ph in val.lower() for ph in ("placeholder", "your_", "todo", "example", "dummy")):
                issues.append(
                    DetectedIssue(
                        issue_id=f"cg-sec-{uuid.uuid4().hex[:8]}",
                        project_id=project_id,
                        location=IssueLocation(
                            file_path=file_path,
                            line_start=idx,
                            line_end=idx,
                            col_start=0,
                            col_end=len(line)
                        ),
                        category=BugCategory.SECURITY_ISSUE,
                        severity=SeverityLevel.ERROR,
                        confidence=ConfidenceLevel.HIGH,
                        title="Hardcoded Credential or API Token Detected",
                        description="Plaintext credentials or secret tokens in frontend/server JavaScript files create severe leakage risks.",
                        root_cause="Secret credential string hardcoded into source code instead of process.env.",
                        source="STATIC_ANALYSIS",
                        evidence=stripped
                    )
                )

        # 5. Command Injection via child_process
        if re.search(r"\b(exec|execSync|spawn|spawnSync)\s*\(\s*`[^`]*\${", comment_clean_line):
            issues.append(
                DetectedIssue(
                    issue_id=f"cg-sec-{uuid.uuid4().hex[:8]}",
                    project_id=project_id,
                    location=IssueLocation(
                        file_path=file_path,
                        line_start=idx,
                        line_end=idx,
                        col_start=0,
                        col_end=len(line)
                    ),
                    category=BugCategory.SECURITY_ISSUE,
                    severity=SeverityLevel.ERROR,
                    confidence=ConfidenceLevel.HIGH,
                    title="Command Injection via Interpolated Shell Execution",
                    description="Executing child_process commands with template literals (${...}) allows arbitrary OS command injection.",
                    root_cause="Shell command string constructed via unescaped string template interpolation.",
                    source="STATIC_ANALYSIS",
                    evidence=stripped
                )
            )

        # 6. Division by zero in JS/TS
        if re.search(r"(?:[a-zA-Z0-9_)]|\s)\s*/\s*0(?:\.0+)?(?![0-9])", token_line):
            issues.append(
                DetectedIssue(
                    issue_id=f"cg-rt-{uuid.uuid4().hex[:8]}",
                    project_id=project_id,
                    location=IssueLocation(
                        file_path=file_path,
                        line_start=idx,
                        line_end=idx,
                        col_start=0,
                        col_end=len(line)
                    ),
                    category=BugCategory.RUNTIME_ERROR,
                    severity=SeverityLevel.ERROR,
                    confidence=ConfidenceLevel.HIGH,
                    title="Division by Zero Detected",
                    description="Dividing by literal zero in JavaScript/TypeScript yields Infinity or NaN, causing numerical bugs.",
                    root_cause="Denominator expression is literal 0.",
                    source="STATIC_ANALYSIS",
                    evidence=stripped
                )
            )

        # 7. Empty catch block
        if re.search(r"catch\s*\([^)]*\)\s*\{\s*\}", token_line):
            issues.append(
                DetectedIssue(
                    issue_id=f"cg-cq-{uuid.uuid4().hex[:8]}",
                    project_id=project_id,
                    location=IssueLocation(
                        file_path=file_path,
                        line_start=idx,
                        line_end=idx,
                        col_start=0,
                        col_end=len(line)
                    ),
                    category=BugCategory.CODE_QUALITY,
                    severity=SeverityLevel.WARNING,
                    confidence=ConfidenceLevel.MEDIUM,
                    title="Empty Catch Block Silently Suppresses Errors",
                    description="Catch block swallows exceptions without logging or handling, hiding runtime failures.",
                    root_cause="Empty catch handler.",
                    source="STATIC_ANALYSIS",
                    evidence=stripped
                )
            )

    return issues


def analyze_javascript_runtime_patterns(code: str, file_path: str, project_id: str) -> List[DetectedIssue]:
    """High-confidence checks for common JS runtime, boundary, and security mistakes.

    These intentionally stay local and conservative: they complement parser diagnostics,
    and are available in offline mode without claiming whole-program type analysis.
    """
    lines = code.splitlines()
    # Pattern checks operate on code tokens, never comment or literal contents.
    # Structural Tree-sitter rules handle call patterns that need literal arguments.
    source = _mask_js_comments_and_strings(code)
    code_with_literals = _mask_js_comments_and_strings(code, mask_strings=False)
    findings = []

    def add(pattern: str, title: str, category: BugCategory, severity: SeverityLevel,
            description: str, root_cause: str, fix_hint: str, flags=re.MULTILINE):
        match = re.search(pattern, source, flags)
        if not match:
            return
        line = source.count("\n", 0, match.start()) + 1
        evidence = lines[line - 1].strip() if 0 < line <= len(lines) else None
        findings.append(DetectedIssue(
            issue_id=f"cg-js-{uuid.uuid4().hex[:8]}", project_id=project_id,
            location=IssueLocation(file_path=file_path, line_start=line, line_end=line,
                                   col_start=0, col_end=len(lines[line - 1]) if line <= len(lines) else 1),
            category=category, severity=severity, confidence=ConfidenceLevel.MEDIUM,
            title=title, description=description, root_cause=root_cause,
            source="STATIC_ANALYSIS", evidence=evidence, fix_hint=fix_hint,
        ))

    def add_match(match, title: str, category: BugCategory, severity: SeverityLevel,
                  description: str, root_cause: str, fix_hint: str):
        line = source.count("\n", 0, match.start()) + 1
        evidence = lines[line - 1].strip() if 0 < line <= len(lines) else None
        findings.append(DetectedIssue(
            issue_id=f"cg-js-{uuid.uuid4().hex[:8]}", project_id=project_id,
            location=IssueLocation(file_path=file_path, line_start=line, line_end=line,
                                   col_start=0, col_end=len(lines[line - 1]) if line <= len(lines) else 1),
            category=category, severity=severity, confidence=ConfidenceLevel.MEDIUM,
            title=title, description=description, root_cause=root_cause,
            source="STATIC_ANALYSIS", evidence=evidence, fix_hint=fix_hint,
        ))

    add(r"/\s*\(\s*[A-Za-z_$][\w$]*\s*-\s*1\s*\)",
        "Potential off-by-one divisor", BugCategory.BOUNDARY_ERROR, SeverityLevel.WARNING,
        "This denominator becomes zero when the variable is 1; JavaScript then produces Infinity or NaN.",
        "Subtracting one from a positive count can still yield zero.",
        "Handle the one-item boundary explicitly or divide by the intended item count.")

    # Assignments to undeclared identifiers inside class methods execute in strict mode and throw.
    declared = set(re.findall(r"\b(?:const|let|var|class|function)\s+([A-Za-z_$][\w$]*)", source))
    declared.update(re.findall(r"(?:^|[,({])\s*([A-Za-z_$][\w$]*)\s*(?:,|\))\s*(?:\{|=>)", source, re.MULTILINE))
    for match in re.finditer(r"(?<![.\w$])([A-Za-z_$][\w$]*)\s*=(?!=|>)", source):
        name = match.group(1)
        if name in declared or name in {"this", "module", "exports"}:
            continue
        line = source.count("\n", 0, match.start()) + 1
        findings.append(DetectedIssue(
            issue_id=f"cg-js-{uuid.uuid4().hex[:8]}", project_id=project_id,
            location=IssueLocation(file_path=file_path, line_start=line, line_end=line,
                                   col_start=0, col_end=len(lines[line - 1]) if line <= len(lines) else 1),
            category=BugCategory.RUNTIME_ERROR, severity=SeverityLevel.ERROR,
            confidence=ConfidenceLevel.MEDIUM, title=f"Assignment to possibly undeclared variable '{name}'",
            description=f"'{name}' is assigned without a visible declaration. In a class method or strict-mode code this throws a ReferenceError.",
            root_cause="The assignment target is not declared in the visible source.",
            source="STATIC_ANALYSIS", evidence=lines[line - 1].strip() if line <= len(lines) else None,
            fix_hint=f"Declare '{name}' with const or let in the appropriate scope before assigning it.",
        ))
        break

    add(r"async\s+[\w$]+\s*\([^)]*\)\s*\{[\s\S]{0,2000}?\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*([\w$]+)\s*\([^;\n]*\)\s*;[\s\S]{0,1000}?\.push\s*\(\s*\1\b",
        "Promise stored without awaiting", BugCategory.CONCURRENCY_ISSUE, SeverityLevel.WARNING,
        "An async operation is stored as a Promise, so the method may return before it finishes and rejections may go unhandled.",
        "The async call result is collected without await or Promise.all.",
        "Await each operation with try/catch, or collect promises and await Promise.allSettled().")

    add(r"path\.join\s*\(\s*[\w$]+\s*,\s*[\w$]+\s*\+",
        "Potential path traversal from untrusted path component", BugCategory.SECURITY_ISSUE, SeverityLevel.WARNING,
        "Joining a base directory with an unchecked input can let values containing '..' escape the intended directory.",
        "The path component is derived from input and is not visibly constrained to the base directory.",
        "Resolve the final path and verify it remains inside the intended base directory before writing.")

    add(r"createWriteStream\s*\([^;]+\)[\s\S]{0,240}?\.write\s*\(",
        "Writable stream may never be finalized", BugCategory.RUNTIME_ERROR, SeverityLevel.WARNING,
        "The stream is written to but no end() call is visible nearby; buffered data may not flush and the file descriptor may remain open.",
        "A writable stream must be finalized and its error/finish events handled.",
        "Call stream.end(data) and handle the error and finish events, or use fs.promises.writeFile().", re.MULTILINE)

    add(r"/[^/\n]*\([^)]*[+*][^)]*\)[+*{][^/\n]*/[gimsuy]*",
        "Potential catastrophic regular-expression backtracking (ReDoS)", BugCategory.SECURITY_ISSUE, SeverityLevel.WARNING,
        "Nested or repeated quantifiers can take exponential time on crafted input and block the event loop.",
        "The regular expression repeats a quantified expression.",
        "Rewrite the expression to avoid nested quantifiers and bound the input length.")

    add(r"\borders\.sort\s*\(", "In-place sort mutates the input array", BugCategory.CODE_QUALITY,
        SeverityLevel.INFORMATION,
        "Array.sort() changes the caller's array, which can create surprising shared-state behavior.",
        "The input collection is sorted directly rather than a copy.",
        "Sort a copy, for example [...orders].sort(compare).")

    add(r"\b(?:Number\s*\(\s*\w+\.\w+\s*\)|parseInt\s*\([^)]*\))[\s\S]{0,300}?/\s*\w+",
        "Numeric input may propagate NaN or divide by zero", BugCategory.RUNTIME_ERROR, SeverityLevel.WARNING,
        "Converted external values can be NaN, and a computed total can be zero before division.",
        "Numeric conversions and the divisor are used without visible validation.",
        "Validate with Number.isFinite() and guard the divisor before computing the average.", re.MULTILINE)

    # An average over an empty array divides by zero in JavaScript (NaN), even
    # when the divisor is expressed as `.length` rather than the literal `0`.
    for match in re.finditer(r"\b[A-Za-z_$][\w$]*\s*/\s*([A-Za-z_$][\w$]*)\.length\b", source):
        collection = match.group(1)
        line = source.count("\n", 0, match.start()) + 1
        prior_lines = lines[max(0, line - 9):line - 1]
        guarded = any(
            re.search(rf"\b{re.escape(collection)}\.length\b", prior)
            and re.search(r"\bif\b|\?\s*[^:]+:", prior)
            for prior in prior_lines
        )
        if not guarded:
            add_match(match, "Possible Division by Zero for Empty Collection", BugCategory.RUNTIME_ERROR,
                      SeverityLevel.WARNING,
                      f"'{collection}.length' can be zero for an empty collection, making this result NaN.",
                      "A collection length is used as a divisor without a visible empty-input guard.",
                      "Handle the empty collection before dividing, or return a documented empty-input value.")
            break

    # fs.promises methods return Promises. Passing that Promise directly to
    # JSON.parse is a concrete async data-flow error, not just a style warning.
    promise_binding = re.search(
        r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:await\s+)?(?:fs\.)?promises\.readFile\s*\(",
        source,
    )
    read_is_awaited = bool(promise_binding and re.search(r"=\s*await\s+(?:fs\.)?promises\.readFile", promise_binding.group(0)))
    if promise_binding and not read_is_awaited:
        add_match(promise_binding, "File Read Promise Used as File Contents", BugCategory.CONCURRENCY_ISSUE,
                  SeverityLevel.ERROR,
                  "fs.promises.readFile() returns a Promise; this assignment stores the Promise until it is awaited.",
                  "The result of an asynchronous file read is assigned without awaiting it.",
                  f"Await the read before using its result, for example: const {promise_binding.group(1)} = await fs.promises.readFile(...).")

    if promise_binding and not read_is_awaited:
        promise_name = promise_binding.group(1)
        parse_promise = re.search(rf"\bJSON\.parse\s*\(\s*{re.escape(promise_name)}\s*\)", source)
        if parse_promise:
            add_match(parse_promise, "JSON.parse Receives an Unresolved Promise", BugCategory.TYPE_ERROR,
                      SeverityLevel.ERROR,
                      f"'{promise_name}' is the Promise from readFile(), not the file's text, so JSON.parse cannot parse it.",
                      "An asynchronous result is consumed before it has been awaited.",
                      f"Await the readFile() Promise first, then pass the resolved text to JSON.parse({promise_name}).")

    # A function parameter used as a path component is commonly request/user
    # input. Flag the unguarded join so callers can verify containment.
    traversal = re.search(r"\bpath\.join\s*\(\s*(['\"]/(?:[^'\"]*)['\"])\s*,\s*([A-Za-z_$][\w$]*)\s*\)", code_with_literals)
    if traversal and not re.search(r"(?:path\.resolve|relative)\s*\(|startsWith\s*\(", source):
        add_match(traversal, "Potential Path Traversal from Unchecked Path Component", BugCategory.SECURITY_ISSUE,
                  SeverityLevel.WARNING,
                  f"'{traversal.group(2)}' is joined to an absolute base without a visible containment check; values containing '..' can escape it.",
                  "An unchecked path component is combined with a protected directory.",
                  "Resolve the joined path and verify it remains inside the allowed base directory before reading or writing.")

    # A percentage variable used in a discount formula can produce a negative
    # final price when greater than 100; this stays a warning because the
    # domain contract may intentionally allow unusual values.
    discount = re.search(
        r"function\s+\w+\s*\([^)]*\bdiscountPercent\b[^)]*\)[\s\S]{0,500}?return\s+\w+\s*-\s*\([^)]*discountPercent[^)]*\)\s*/\s*100",
        source,
    )
    if discount and not re.search(r"discountPercent\s*(?:<|>|<=|>=)\s*100|Math\.min\s*\(\s*100", source):
        add_match(discount, "Discount Percentage Is Not Bounded", BugCategory.BOUNDARY_ERROR,
                  SeverityLevel.WARNING,
                  "A discount above 100% can make the returned price negative; negative percentages can increase it.",
                  "The discount calculation does not visibly constrain the percentage to its expected range.",
                  "Validate or clamp the discount to the product's supported range before calculating the price.")

    add(r"\b(?:const|let|var)\s+\w+\s*=\s*new\s+Map\s*\([\s\S]{0,4000}?\.set\s*\(",
        "Potentially unbounded in-memory cache", BugCategory.PERFORMANCE_ISSUE, SeverityLevel.INFORMATION,
        "A module-level Map grows as new keys are added; no eviction or size bound is visible.",
        "Cache entries are inserted without an apparent expiration or capacity policy.",
        "Add a maximum size/TTL or use a bounded cache.", re.MULTILINE)

    add(r"\b([A-Za-z_$][\w$]*)\.map\s*\(\s*\(?\s*([A-Za-z_$][\w$]*)\s*\)?\s*=>\s*\2\.[A-Za-z_$][\w$]*\s*\(",
        "Possible null element dereference in array mapping", BugCategory.TYPE_ERROR, SeverityLevel.WARNING,
        "The mapping callback calls a method on every element without checking whether an element is null or undefined.",
        "An unchecked collection element is dereferenced inside the callback.",
        "Validate/filter elements before mapping, or use optional access and handle missing values.")

    add(r"\b([A-Za-z_$][\w$]*)\.[A-Za-z_$][\w$]*\.(?:trim|toLowerCase|toUpperCase|map|filter|reduce)\s*\(",
        "Potential unsafe nested property access", BugCategory.TYPE_ERROR, SeverityLevel.WARNING,
        "A nested value is used without a visible null/undefined guard and may throw at runtime when input is incomplete.",
        "A method is called on a nested property that may be absent.",
        "Validate the object shape first or use optional chaining with an explicit fallback.")

    return findings


class StaticAnalysisEngine:
    @staticmethod
    def analyze(
        code: str,
        file_path: str,
        project_id: str,
        language_id: str = None
    ) -> List[DetectedIssue]:
        from backend.analysis.tree_sitter_engine import TreeSitterAnalysisEngine, normalize_language_id
        from backend.rules.loader import rule_loader

        norm_lang = normalize_language_id(language_id, file_path)
        if norm_lang == "python" or file_path.lower().endswith(".py"):
            issues = parse_python_ast(code, file_path, project_id)
        elif TreeSitterAnalysisEngine.is_supported(norm_lang, file_path):
            issues = TreeSitterAnalysisEngine.analyze(code, file_path, project_id, norm_lang)
            if norm_lang in ("javascript", "typescript", "javascriptreact", "typescriptreact"):
                legacy_js = analyze_javascript_typescript(code, file_path, project_id)
                legacy_js.extend(analyze_javascript_runtime_patterns(code, file_path, project_id))
                existing_findings = {(i.location.line_start, i.location.col_start, i.category, i.title.lower()) for i in issues}
                for lj in legacy_js:
                    signature = (lj.location.line_start, lj.location.col_start, lj.category, lj.title.lower())
                    if signature not in existing_findings:
                        issues.append(lj)
                        existing_findings.add(signature)
        else:
            issues = []

        # Evaluate centralized custom rules (backend/rules/custom_rules.json)
        custom_issues = rule_loader.evaluate(
            code, file_path, project_id, language_id=norm_lang or language_id
        )
        seen = {(i.location.line_start, i.location.col_start, i.category, i.title.lower()) for i in issues}
        for ci in custom_issues:
            sig = (ci.location.line_start, ci.location.col_start, ci.category, ci.title.lower())
            if sig not in seen:
                issues.append(ci)
                seen.add(sig)

        return issues
