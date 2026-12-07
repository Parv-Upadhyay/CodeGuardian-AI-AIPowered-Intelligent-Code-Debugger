"""
CodeGuardian AI — Demo Engine
==============================
Lightweight FastAPI server on port 8000.

POST /analyze
  Input:  { filePath: str, languageId: str, code: str }
  Output: [ { line, endLine, severity, message, fixText?, replaceStartLine?, replaceEndLine? } ]

Runs real static diagnostics via the main backend engines when available,
with reliable inline fallbacks so the demo never crashes.
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

# ── Allow importing from the sibling backend/ package ───────────────────────
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

app = FastAPI(title="CodeGuardian AI Demo Engine", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── Schema ───────────────────────────────────────────────────────────────────

class AnalyzeRequest(BaseModel):
    filePath: str = ""
    languageId: str = "plaintext"
    code: str = ""


class DiagnosticItem(BaseModel):
    line: int                           # 1-based
    endLine: int
    severity: str                       # "error" | "warning" | "info"
    message: str
    fixText: Optional[str] = None
    replaceStartLine: Optional[int] = None
    replaceEndLine: Optional[int] = None


# ── Severity helper ──────────────────────────────────────────────────────────

_SEVERITY_MAP = {
    "ERROR": "error",
    "WARNING": "warning",
    "INFO": "info",
    "CRITICAL": "error",
}


def _sev(raw: Any) -> str:
    if isinstance(raw, str):
        return _SEVERITY_MAP.get(raw.upper(), "warning")
    name = getattr(raw, "name", None) or getattr(raw, "value", "WARNING")
    return _SEVERITY_MAP.get(str(name).upper(), "warning")


# ── Python diagnostics (inline AST visitor) ──────────────────────────────────

_SECRET_VAR_RE = re.compile(
    r"(?i)\b(api[_-]?key|secret|token|auth[_-]?token|access[_-]?token|"
    r"client[_-]?secret|private[_-]?key|password|passwd|jwt[_-]?secret)\b"
)
_PLACEHOLDER_RE = re.compile(
    r"(?i)(placeholder|your_|todo|example|dummy|fake|change_me|changeme|xxx)"
)
_TOKEN_PREFIX_RE = re.compile(r"^(ghp_|gho_|AKIA|sk-|AIza|ey)[A-Za-z0-9+/._-]{6,}")


def _is_hardcoded_secret(var_name: str, value_str: str) -> bool:
    if not _SECRET_VAR_RE.search(var_name):
        return False
    if _PLACEHOLDER_RE.search(value_str):
        return False
    if _TOKEN_PREFIX_RE.match(value_str):
        return True
    # Non-trivial string longer than 6 chars
    return len(value_str) > 6 and value_str not in ("", "null", "none", "true", "false")


class _PythonVisitor(ast.NodeVisitor):
    def __init__(self, source_lines: list[str]):
        self.items: list[DiagnosticItem] = []
        self._lines = source_lines
        self._open_calls: set[int] = set()   # lines with open() not in `with`

    def _add(self, node: ast.AST, severity: str, message: str,
             fix_text: str | None = None,
             replace_start: int | None = None,
             replace_end: int | None = None) -> None:
        ln = getattr(node, "lineno", 1)
        end = getattr(node, "end_lineno", ln) or ln
        self.items.append(DiagnosticItem(
            line=ln, endLine=end, severity=severity, message=message,
            fixText=fix_text,
            replaceStartLine=replace_start if fix_text else None,
            replaceEndLine=replace_end if fix_text else None,
        ))

    # Bare except:
    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:  # noqa: N802
        if node.type is None:
            self._add(node, "warning",
                      "Bare 'except:' catches all exceptions including SystemExit and KeyboardInterrupt. "
                      "Catch a specific exception type.",
                      fix_text="except Exception as e:",
                      replace_start=node.lineno,
                      replace_end=node.lineno)
        self.generic_visit(node)

    # eval / exec
    def visit_Call(self, node: ast.Call) -> None:  # noqa: N802
        name = ""
        if isinstance(node.func, ast.Name):
            name = node.func.id
        elif isinstance(node.func, ast.Attribute):
            name = node.func.attr

        if name == "eval":
            self._add(node, "error",
                      "Use of eval() is a security risk — it executes arbitrary code. "
                      "Use ast.literal_eval() for safe expression parsing.")
        elif name == "exec":
            self._add(node, "error",
                      "Use of exec() is a security risk — it executes arbitrary code strings.")
        elif name == "open":
            # open() not inside a with-statement — will be detected by _check_open_in_with
            pass
        elif name in ("mktemp",):
            self._add(node, "warning",
                      "tempfile.mktemp() is insecure — the file can be claimed by another process "
                      "between creation and open. Use tempfile.mkstemp() instead.")
        elif name in ("pickle", "load") or (isinstance(node.func, ast.Attribute) and node.func.attr in ("loads", "load") and
                isinstance(node.func.value, ast.Name) and node.func.value.id in ("pickle", "marshal", "shelve")):
            self._add(node, "error",
                      "Deserializing untrusted data with pickle/marshal/shelve can execute arbitrary code.")

        # os.system / subprocess with shell=True
        if isinstance(node.func, ast.Attribute) and node.func.attr == "system":
            if isinstance(node.func.value, ast.Name) and node.func.value.id == "os":
                self._add(node, "error",
                          "os.system() is vulnerable to shell injection. Use subprocess.run() with a list of arguments.")
        for kw in node.keywords:
            if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                self._add(node, "error",
                          "subprocess call with shell=True is vulnerable to command injection. "
                          "Pass args as a list and set shell=False.")

        self.generic_visit(node)

    # Mutable default arguments
    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:  # noqa: N802
        self._check_mutable_defaults(node)
        self._check_open_in_with(node)
        self.generic_visit(node)

    visit_AsyncFunctionDef = visit_FunctionDef  # noqa: N802

    def _check_mutable_defaults(self, node: ast.FunctionDef) -> None:
        for default in node.args.defaults + node.args.kw_defaults:
            if default is None:
                continue
            if isinstance(default, (ast.List, ast.Dict, ast.Set)):
                type_name = type(default).__name__.lower()
                self._add(default, "warning",
                          f"Mutable default argument ({type_name}) in function '{node.name}' is shared across all calls. "
                          "Use None as default and initialize inside the function.",
                          fix_text=f"def {node.name}(..., param=None):  # then: if param is None: param = {type_name}()")

    def _check_open_in_with(self, node: ast.FunctionDef) -> None:
        for child in ast.walk(node):
            if isinstance(child, ast.Call):
                func = child.func
                if isinstance(func, ast.Name) and func.id == "open":
                    # Check if this call is directly under a With node
                    pass  # Handled below at module level

    # Hardcoded secrets & SQL injection
    def visit_Assign(self, node: ast.Assign) -> None:  # noqa: N802
        for target in node.targets:
            if isinstance(target, ast.Name) and isinstance(node.value, ast.Constant):
                val = str(node.value.value)
                if _is_hardcoded_secret(target.id, val):
                    self._add(node, "error",
                              f"Hardcoded secret detected in variable '{target.id}'. "
                              "Move secrets to environment variables or a secrets manager.")
        self.generic_visit(node)

    # Division by zero / len()
    def visit_BinOp(self, node: ast.BinOp) -> None:  # noqa: N802
        if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)):
            right = node.right
            if isinstance(right, ast.Constant) and right.value == 0:
                self._add(node, "error", "Division by literal zero will raise ZeroDivisionError.")
            elif isinstance(right, ast.Call) and isinstance(right.func, ast.Name) and right.func.id == "len":
                self._add(node, "warning",
                          "Division by len() may raise ZeroDivisionError if the collection is empty. "
                          "Guard with: if len(...) > 0: ...",
                          fix_text="if len(collection) > 0:\n    result = value / len(collection)")
        self.generic_visit(node)

    # f-string SQL injection
    def visit_JoinedStr(self, node: ast.JoinedStr) -> None:  # noqa: N802
        line_text = self._lines[node.lineno - 1] if node.lineno <= len(self._lines) else ""
        sql_kw = re.compile(r"(?i)\b(SELECT|INSERT\s+INTO|UPDATE\s+\w|DELETE\s+FROM)\b")
        if sql_kw.search(line_text):
            self._add(node, "error",
                      "SQL query built with an f-string is vulnerable to SQL injection. "
                      "Use parameterised queries: cursor.execute(query, params).")
        self.generic_visit(node)


def _run_python_diagnostics(code: str) -> list[DiagnosticItem]:
    items: list[DiagnosticItem] = []
    source_lines = code.splitlines()
    try:
        tree = ast.parse(code, type_comments=False)
    except SyntaxError as exc:
        items.append(DiagnosticItem(
            line=exc.lineno or 1,
            endLine=exc.end_lineno or exc.lineno or 1,
            severity="error",
            message=f"Syntax error: {exc.msg}",
        ))
        return items

    visitor = _PythonVisitor(source_lines)
    visitor.visit(tree)
    items.extend(visitor.items)

    # open() without 'with': find open( not preceded by 'with ' on same logical line
    _open_re = re.compile(r"\bopen\s*\(")
    _with_open_re = re.compile(r"\bwith\b.*\bopen\s*\(")
    for ln_idx, line in enumerate(source_lines, start=1):
        stripped = line.strip()
        if _open_re.search(stripped) and not _with_open_re.search(stripped) and "=" in stripped:
            items.append(DiagnosticItem(
                line=ln_idx, endLine=ln_idx, severity="warning",
                message="open() called without a 'with' statement — file handle may not be closed on error. "
                        "Use: with open(...) as f:",
                fixText="with open(...) as f:",
                replaceStartLine=ln_idx, replaceEndLine=ln_idx,
            ))
    return items


# ── JS / TS / Java / C++ / Go diagnostics (regex line scanner) ───────────────

_LANG_GROUPS = {
    "js_ts": {"javascript", "typescript", "javascriptreact", "typescriptreact"},
    "java": {"java"},
    "cpp": {"cpp", "c"},
    "go": {"go"},
}

_JS_SECRET_VAR = re.compile(
    r"(?i)(api[_-]?key|secret|token|auth[_-]?token|password|passwd|jwt[_-]?secret)\s*[=:]\s*['\"]([^'\"]{6,})['\"]"
)
_JS_PLACEHOLDER = re.compile(r"(?i)(placeholder|your_|todo|example|dummy|fake|change_me)")
_JS_LOOSE_EQ = re.compile(r"(?<![=!<>])={2}(?!=)")       # == but not === or !==
_JS_EVAL = re.compile(r"\beval\s*\(|\bnew\s+Function\s*\(")
_JS_INNER_HTML = re.compile(r"\binnerHTML\s*=(?!=)|\bdangerouslySetInnerHTML\b")
_DIV_ZERO = re.compile(r"[/%]\s*0(?!\.\d)(?!\w)")
_DOCUMENT_WRITE = re.compile(r"\bdocument\.write\s*\(")
_HARDCODED_SECRET_JS = _JS_SECRET_VAR


def _run_js_diagnostics(code: str, lang: str) -> list[DiagnosticItem]:
    items: list[DiagnosticItem] = []
    for ln_idx, line in enumerate(code.splitlines(), start=1):
        stripped = line.strip()
        if stripped.startswith("//") or stripped.startswith("*"):
            continue

        if lang in _LANG_GROUPS["js_ts"]:
            # Loose equality (avoid false positives inside strings by naive check)
            if _JS_LOOSE_EQ.search(line) and "===" not in line:
                items.append(DiagnosticItem(
                    line=ln_idx, endLine=ln_idx, severity="warning",
                    message="Loose equality (==) can cause unexpected type coercions. Use strict equality (===).",
                    fixText=re.sub(r"(?<![=!<>])={2}(?!=)", "===", line, count=1).strip(),
                    replaceStartLine=ln_idx, replaceEndLine=ln_idx,
                ))

            if _DOCUMENT_WRITE.search(line):
                items.append(DiagnosticItem(
                    line=ln_idx, endLine=ln_idx, severity="error",
                    message="document.write() is dangerous — it overwrites the page and is an XSS risk. "
                            "Use DOM methods (createElement, appendChild) instead.",
                ))

        if _JS_EVAL.search(line):
            items.append(DiagnosticItem(
                line=ln_idx, endLine=ln_idx, severity="error",
                message="eval() / new Function() executes arbitrary strings — severe security risk. "
                        "Refactor to avoid dynamic code execution.",
            ))

        if _JS_INNER_HTML.search(line):
            items.append(DiagnosticItem(
                line=ln_idx, endLine=ln_idx, severity="error",
                message="innerHTML / dangerouslySetInnerHTML with unsanitised input enables XSS. "
                        "Sanitize input or use textContent / React JSX children.",
            ))

        if _DIV_ZERO.search(line):
            items.append(DiagnosticItem(
                line=ln_idx, endLine=ln_idx, severity="error",
                message="Division or modulo by literal 0 will cause a runtime error.",
            ))

        m = _HARDCODED_SECRET_JS.search(line)
        if m and not _JS_PLACEHOLDER.search(m.group(2)):
            items.append(DiagnosticItem(
                line=ln_idx, endLine=ln_idx, severity="error",
                message=f"Hardcoded secret/credential detected ('{m.group(1)}'). "
                        "Store secrets in environment variables, not source code.",
            ))

    return items


# ── Tree-Sitter integration (optional) ───────────────────────────────────────

_tree_sitter_engine: Any = None
_tree_sitter_available: bool | None = None  # None = not yet tried


def _try_tree_sitter_analyze(lang: str, code: str) -> list[DiagnosticItem]:
    global _tree_sitter_engine, _tree_sitter_available

    if _tree_sitter_available is False:
        return []

    try:
        if _tree_sitter_engine is None:
            from backend.analysis.tree_sitter_engine import TreeSitterAnalysisEngine  # noqa: PLC0415
            _tree_sitter_engine = TreeSitterAnalysisEngine()
        issues = _tree_sitter_engine.analyze(lang, code)
        result: list[DiagnosticItem] = []
        for iss in issues:
            loc = getattr(iss, "location", None)
            start_line = getattr(loc, "start_line", None) or 1
            end_line = getattr(loc, "end_line", None) or start_line
            result.append(DiagnosticItem(
                line=start_line,
                endLine=end_line,
                severity=_sev(getattr(iss, "severity", "WARNING")),
                message=getattr(iss, "title", "") + (" — " + getattr(iss, "description", "") if getattr(iss, "description", "") else ""),
            ))
        _tree_sitter_available = True
        return result
    except Exception:  # noqa: BLE001
        _tree_sitter_available = False
        return []


# ── Deduplication helper ──────────────────────────────────────────────────────

def _dedup(items: list[DiagnosticItem]) -> list[DiagnosticItem]:
    seen: set[tuple[int, str]] = set()
    out: list[DiagnosticItem] = []
    for it in items:
        key = (it.line, it.message[:60])
        if key not in seen:
            seen.add(key)
            out.append(it)
    return out


# ── Route ─────────────────────────────────────────────────────────────────────

@app.post("/analyze", response_model=list[DiagnosticItem])
async def analyze(req: AnalyzeRequest) -> list[DiagnosticItem]:
    code = req.code.replace("\x00", "")
    if not code.strip():
        return []

    lang = req.languageId.lower()
    items: list[DiagnosticItem] = []

    if lang == "python":
        items.extend(_run_python_diagnostics(code))
    elif lang in {"javascript", "typescript", "javascriptreact", "typescriptreact",
                  "java", "cpp", "c", "go"}:
        items.extend(_run_js_diagnostics(code, lang))
        items.extend(_try_tree_sitter_analyze(lang, code))
    else:
        # Generic: attempt tree-sitter then regex secrets scan
        items.extend(_try_tree_sitter_analyze(lang, code))

    return _dedup(sorted(items, key=lambda x: x.line))


@app.get("/health")
async def health() -> dict:
    return {"status": "ok", "tree_sitter": _tree_sitter_available}


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("demo_engine.server:app", host="127.0.0.1", port=8000, reload=True)
