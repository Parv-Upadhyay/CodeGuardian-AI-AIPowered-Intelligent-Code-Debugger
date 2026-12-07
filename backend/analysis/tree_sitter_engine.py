"""CodeGuardian AI - Multi-Language Tree-Sitter AST & Static Analysis Engine.
Supports Java, JavaScript, TypeScript, C++, and Go alongside Python.
"""
import re
import uuid
from typing import List, Optional, Dict, Any, Set, Tuple
from pathlib import Path

from shared.schemas.models import DetectedIssue, IssueLocation
from shared.taxonomy.categories import BugCategory, SeverityLevel, ConfidenceLevel

# Language parser cache
_PARSERS: Dict[str, Any] = {}
_LANGUAGES: Dict[str, Any] = {}
_FAILED_PARSERS: Set[str] = set()
_TREE_SITTER_IMPORT_FAILED = False

SQL_KEYWORDS = re.compile(
    r"(?i)\b(SELECT|INSERT\s+INTO|UPDATE|DELETE\s+FROM|DROP\s+TABLE|ALTER\s+TABLE|CREATE\s+TABLE)\b"
)

SECRET_KEY_PATTERNS = re.compile(
    r"(?i)\b(api[_-]?key|secret|secret[_-]?key|token|auth[_-]?token|access[_-]?token|client[_-]?secret|"
    r"private[_-]?key|password|passwd|db[_-]?password|bearer[_-]?token|jwt[_-]?secret)\b"
)

PLACEHOLDER_SUBSTRINGS = {
    "placeholder", "your_", "todo", "example", "dummy", "fake",
    "change_me", "changeme", "xxx"
}

TOKEN_PREFIXES = ("ghp_", "gho_", "AKIA", "sk-", "AIza", "ey")


def _init_tree_sitter():
    """Lazily load Tree-Sitter language parsers."""
    global _PARSERS, _LANGUAGES, _FAILED_PARSERS, _TREE_SITTER_IMPORT_FAILED
    import logging
    logger = logging.getLogger("codeguardian.treesitter")
    if _TREE_SITTER_IMPORT_FAILED:
        return
    try:
        from tree_sitter import Language, Parser
    except Exception as exc:
        _TREE_SITTER_IMPORT_FAILED = True
        logger.warning("Tree-sitter is unavailable; parser diagnostics are disabled (%s).", type(exc).__name__)
        return

    parser_factories = {
        "java": lambda: Language(__import__("tree_sitter_java").language()),
        "javascript": lambda: Language(__import__("tree_sitter_javascript").language()),
        "typescript": lambda: Language(__import__("tree_sitter_typescript").language_typescript()),
        "typescriptreact": lambda: Language(__import__("tree_sitter_typescript").language_tsx()),
        "cpp": lambda: Language(__import__("tree_sitter_cpp").language()),
        "go": lambda: Language(__import__("tree_sitter_go").language()),
        "rust": lambda: Language(__import__("tree_sitter_rust").language()),
        "csharp": lambda: Language(__import__("tree_sitter_c_sharp").language()),
    }
    for lang_name, factory in parser_factories.items():
        if lang_name in _PARSERS or lang_name in _FAILED_PARSERS:
            continue
        try:
            language = factory()
            _LANGUAGES[lang_name] = language
            _PARSERS[lang_name] = Parser(language)
        except Exception as exc:
            _FAILED_PARSERS.add(lang_name)
            logger.warning("Tree-sitter parser for %s is unavailable (%s).", lang_name, type(exc).__name__)

    if "javascript" in _PARSERS:
        _LANGUAGES["javascriptreact"] = _LANGUAGES["javascript"]
        _PARSERS["javascriptreact"] = Parser(_LANGUAGES["javascript"])
    if "cpp" in _PARSERS:
        _LANGUAGES["c"] = _LANGUAGES["cpp"]
        _PARSERS["c"] = Parser(_LANGUAGES["cpp"])


def normalize_language_id(language_id: Optional[str], file_path: str) -> Optional[str]:
    """Map language ID or file extension to canonical language name."""
    if language_id:
        lid = language_id.lower().strip()
        if lid in ("js", "javascript"):
            return "javascript"
        elif lid in ("ts", "typescript"):
            return "typescript"
        elif lid in ("jsx", "javascriptreact"):
            return "javascriptreact"
        elif lid in ("tsx", "typescriptreact"):
            return "typescriptreact"
        elif lid in ("java",):
            return "java"
        elif lid == "c":
            return "c"
        elif lid in ("cpp", "c++", "cxx", "cc"):
            return "cpp"
        elif lid in ("go", "golang"):
            return "go"
        elif lid in ("rust",):
            return "rust"
        elif lid in ("csharp", "c#", "c_sharp"):
            return "csharp"
        elif lid in ("python", "py"):
            return "python"

    ext = Path(file_path).suffix.lower()
    ext_map = {
        ".py": "python",
        ".java": "java",
        ".js": "javascript",
        ".mjs": "javascript",
        ".cjs": "javascript",
        ".jsx": "javascriptreact",
        ".ts": "typescript",
        ".tsx": "typescriptreact",
        ".cpp": "cpp",
        ".cc": "cpp",
        ".cxx": "cpp",
        ".hpp": "cpp",
        ".h": "cpp",
        ".c": "c",
        ".go": "go",
        ".rs": "rust",
        ".cs": "csharp",
    }
    return ext_map.get(ext)


class TreeSitterAnalysisEngine:
    @classmethod
    def is_supported(cls, language_id: Optional[str], file_path: str) -> bool:
        lang = normalize_language_id(language_id, file_path)
        return lang in ("python", "java", "javascript", "typescript", "javascriptreact", "typescriptreact", "cpp", "c", "go", "rust", "csharp")

    @classmethod
    def analyze(
        cls,
        code: str,
        file_path: str,
        project_id: str,
        language_id: Optional[str] = None
    ) -> List[DetectedIssue]:
        _init_tree_sitter()
        lang = normalize_language_id(language_id, file_path)
        if not lang or lang not in _PARSERS:
            return []

        parser = _PARSERS[lang]
        code_bytes = code.encode("utf-8")
        try:
            tree = parser.parse(code_bytes)
        except Exception:
            return []

        lines = code.splitlines()
        issues: List[DetectedIssue] = []

        def get_line_text(lineno: int) -> str:
            if 1 <= lineno <= len(lines):
                return lines[lineno - 1].strip()
            return ""

        display_language = {
            "javascript": "JavaScript", "javascriptreact": "JSX",
            "typescript": "TypeScript", "typescriptreact": "TSX",
            "java": "Java", "c": "C", "cpp": "C++", "go": "Go", "rust": "Rust", "csharp": "C#",
        }.get(lang, lang)

        def add_issue(
            start_row: int,
            start_col: int,
            end_row: int,
            end_col: int,
            category: BugCategory,
            severity: SeverityLevel,
            confidence: ConfidenceLevel,
            title: str,
            description: str,
            root_cause: str,
            evidence: Optional[str] = None
        ):
            line_start = start_row + 1
            line_end = end_row + 1
            ev = evidence or get_line_text(line_start)
            issues.append(
                DetectedIssue(
                    issue_id=f"cg-{lang[:3]}-{uuid.uuid4().hex[:8]}",
                    project_id=project_id,
                    location=IssueLocation(
                        file_path=file_path,
                        line_start=line_start,
                        line_end=line_end,
                        col_start=start_col,
                        col_end=end_col
                    ),
                    category=category,
                    severity=severity,
                    confidence=confidence,
                    title=title,
                    description=description,
                    root_cause=root_cause,
                    source="TREE_SITTER",
                    evidence=ev or None
                )
            )

        # ── AST Walk & Rule Evaluation ──────────────────────────────────────────
        def collect_syntax_errors(node):
            if node.type == "ERROR" or node.is_missing:
                start_row, start_col = node.start_point
                end_row, end_col = node.end_point
                if node.is_missing:
                    end_row, end_col = start_row, start_col + 1
                add_issue(
                    start_row, start_col, end_row, end_col,
                    category=BugCategory.RUNTIME_ERROR,
                    severity=SeverityLevel.ERROR,
                    confidence=ConfidenceLevel.HIGH,
                    title=f"Syntax Error in {display_language}",
                    description="The parser found malformed or incomplete syntax at this location.",
                    root_cause="The source does not match the grammar for this language.",
                )
                return
            for child in node.children:
                if child.has_error:
                    collect_syntax_errors(child)

        collect_syntax_errors(tree.root_node)

        def visit_node(node, depth: int = 0):
            ntype = node.type

            # 1. Hardcoded Credentials / Secrets
            # Match variable declarations or assignments across languages
            if ntype in (
                "variable_declarator", "lexical_declaration", "declaration",
                "assignment_expression", "short_var_declaration", "var_spec",
                "init_declarator"
            ):
                node_text = code_bytes[node.start_byte:node.end_byte].decode("utf-8", errors="ignore")
                for m in SECRET_KEY_PATTERNS.finditer(node_text):
                    # Check if there is an assigned string literal
                    str_match = re.search(
                        r"""['"`]([-A-Za-z0-9_.]{12,}|sk-[-A-Za-z0-9_]{8,}|ghp_[-A-Za-z0-9_]{8,}|AKIA[-A-Za-z0-9_]{8,})['"`]""",
                        node_text
                    )
                    if str_match:
                        val = str_match.group(1)
                        if not any(ph in val.lower() for ph in PLACEHOLDER_SUBSTRINGS):
                            add_issue(
                                node.start_point[0], node.start_point[1],
                                node.end_point[0], node.end_point[1],
                                category=BugCategory.SECURITY_ISSUE,
                                severity=SeverityLevel.ERROR,
                                confidence=ConfidenceLevel.HIGH,
                                title=f"Hardcoded Secret / API Key in {lang.upper()}",
                                description=(
                                    f"Variable in '{lang}' assignment appears to contain a plaintext token or secret key. "
                                    "Hardcoded secrets should be loaded from environment variables or secure key vaults."
                                ),
                                root_cause="Sensitive credential string hardcoded into source code."
                            )
                            break

            # 2. SQL / Command Injection & Weak Hashes across languages
            if ntype in ("call_expression", "method_invocation", "binary_expression"):
                node_text = code_bytes[node.start_byte:node.end_byte].decode("utf-8", errors="ignore")
                # Look for calls to execute/query/system/exec with concatenation or format interpolation
                is_db_call = any(k in node_text for k in ("executeQuery", "executeUpdate", ".query(", ".execute(", "sqlite3_exec", "db.Query", "db.Exec"))
                is_sys_call = any(k in node_text for k in ("system(", "exec(", "execSync(", "spawn(", "exec.Command", "Runtime.getRuntime().exec"))
                has_sql_kw = bool(SQL_KEYWORDS.search(node_text))
                has_dynamic_sql = (
                    "+" in node_text
                    or "${" in node_text
                    or "fmt.Sprintf" in node_text
                    or "String.format" in node_text
                )

                if (is_db_call or has_sql_kw) and has_dynamic_sql:
                    if ntype in ("call_expression", "method_invocation"):
                        add_issue(
                            node.start_point[0], node.start_point[1],
                            node.end_point[0], node.end_point[1],
                            category=BugCategory.SECURITY_ISSUE,
                            severity=SeverityLevel.ERROR,
                            confidence=ConfidenceLevel.HIGH,
                            title=f"SQL Injection Vulnerability via String Concatenation in {lang.upper()}",
                            description=(
                                f"SQL query in {lang} is constructed with dynamic string concatenation or template interpolation. "
                                "Untrusted parameters can alter the query structure. Use parameterized queries with placeholders."
                            ),
                            root_cause="Database query formatted with dynamic string concatenation rather than prepared statement placeholders."
                        )

                if is_sys_call and ("+" in node_text or "${" in node_text or ("system(" in node_text and not '"' in node_text) or ("exec.Command" in node_text and '"sh"' in node_text)):
                    if ntype in ("call_expression", "method_invocation"):
                        add_issue(
                            node.start_point[0], node.start_point[1],
                            node.end_point[0], node.end_point[1],
                            category=BugCategory.SECURITY_ISSUE,
                            severity=SeverityLevel.ERROR,
                            confidence=ConfidenceLevel.HIGH,
                            title=f"Command Injection Risk via Dynamic Execution in {lang.upper()}",
                            description=(
                                f"System shell execution in {lang} incorporates dynamic command parameters. "
                                "Untrusted input can trigger arbitrary OS command execution."
                            ),
                            root_cause="OS command string constructed with unescaped dynamic parameters."
                        )

                # Weak cryptographic hash detection (MD5 / SHA-1) across JS/TS, Java, Go
                if ntype in ("call_expression", "method_invocation") and re.search(
                    r"""(?:createHash\s*\(\s*['"](?:md5|sha1)['"]\)|MessageDigest\.getInstance\s*\(\s*"(?:MD5|SHA-?1)"|\b(?:md5|sha1)\.New\s*\()""",
                    node_text
                ):
                    add_issue(
                        node.start_point[0], node.start_point[1],
                        node.end_point[0], node.end_point[1],
                        category=BugCategory.SECURITY_ISSUE,
                        severity=SeverityLevel.WARNING,
                        confidence=ConfidenceLevel.HIGH,
                        title=f"Use of Weak Cryptographic Hash (MD5/SHA-1) in {lang.upper()}",
                        description="MD5 and SHA-1 are vulnerable to collision attacks. Prefer SHA-256 or stronger.",
                        root_cause="Broken or weak cryptographic hash algorithm selected."
                    )

            # 3. Unreachable Code After return / throw / break
            if ntype in ("block", "statement_block", "compound_statement", "statement_list"):
                # Inspect children of block
                encountered_terminator = False
                terminator_name = ""
                for child in node.children:
                    ctype = child.type
                    if encountered_terminator:
                        # Skip comments and punctuation ({, })
                        if ctype not in ("}", ";", "comment", "line_comment", "block_comment"):
                            add_issue(
                                child.start_point[0], child.start_point[1],
                                child.end_point[0], child.end_point[1],
                                category=BugCategory.LOGIC_ERROR,
                                severity=SeverityLevel.WARNING,
                                confidence=ConfidenceLevel.HIGH,
                                title=f"Unreachable Code After '{terminator_name}' in {lang.upper()}",
                                description=(
                                    f"Statement will never execute because it is placed directly after a terminating '{terminator_name}' "
                                    "in the same execution block."
                                ),
                                root_cause=f"Dead code statement located after '{terminator_name}' in scope."
                            )
                            # Only report the first unreachable statement in this block
                            break
                    if ctype in ("return_statement", "throw_statement", "break_statement", "continue_statement"):
                        encountered_terminator = True
                        terminator_name = ctype.replace("_statement", "")

            # 4. Empty catch block swallowing exceptions
            if ntype == "catch_clause":
                # Find body block
                body = None
                for c in node.children:
                    if c.type in ("block", "statement_block", "compound_statement"):
                        body = c
                        break
                if body is not None:
                    # Count executable statements inside body
                    stmt_children = [
                        c for c in body.children
                        if c.type not in ("{", "}", ";", "comment", "line_comment", "block_comment")
                    ]
                    if len(stmt_children) == 0:
                        add_issue(
                            node.start_point[0], node.start_point[1],
                            node.end_point[0], node.end_point[1],
                            category=BugCategory.CODE_QUALITY,
                            severity=SeverityLevel.WARNING,
                            confidence=ConfidenceLevel.HIGH,
                            title=f"Empty Catch Block Swallowing Exceptions in {lang.upper()}",
                            description=(
                                "Catch block silently swallows exceptions without handling, logging, or re-throwing, "
                                "masking runtime failures and making debugging difficult."
                            ),
                            root_cause="Exception handler block is completely empty."
                        )

            # 5. Java String == comparison instead of .equals()
            if lang == "java" and ntype == "binary_expression":
                node_text = code_bytes[node.start_byte:node.end_byte].decode("utf-8", errors="ignore")
                has_eq_op = False
                has_str_lit = False
                has_str_id = False
                for c in node.children:
                    if c.type in ("==", "!="):
                        has_eq_op = True
                    elif c.type == "string_literal":
                        has_str_lit = True
                    elif c.type == "identifier":
                        raw_id = c.text.decode("utf-8", errors="ignore")
                        id_name = raw_id.lower()
                        if any(k in id_name for k in ("str", "name", "text", "token", "password", "email", "input", "expected", "msg")):
                            has_str_id = True
                        else:
                            # Walk up to enclosing method to check if parameter/variable is declared as String
                            curr = node.parent
                            while curr and curr.type not in ("method_declaration", "constructor_declaration"):
                                curr = curr.parent
                            if curr:
                                curr_text = curr.text.decode("utf-8", errors="ignore")
                                if f"String {raw_id}" in curr_text or f"String... {raw_id}" in curr_text or f"String[] {raw_id}" in curr_text:
                                    has_str_id = True

                if has_eq_op and (has_str_lit or has_str_id):
                    add_issue(
                        node.start_point[0], node.start_point[1],
                        node.end_point[0], node.end_point[1],
                        category=BugCategory.LOGIC_ERROR,
                        severity=SeverityLevel.ERROR,
                        confidence=ConfidenceLevel.HIGH,
                        title="Java String Comparison Using '==' (Reference Equality)",
                        description=(
                            "Comparing Java Strings with '==' checks memory object reference identity rather than value equality. "
                            "This frequently causes silent logical failures for string content. Use '.equals()' or 'Objects.equals()' instead."
                        ),
                        root_cause="Using '==' operator for String equality rather than .equals() method."
                    )

            # 6. Switch statement missing break (Fallthrough in Java, JS/TS, C++)
            if ntype in ("switch_block_statement_group", "switch_case", "case_statement"):
                # Look for statements in this group
                has_stmts = False
                has_break = False
                for c in node.children:
                    if c.type not in ("switch_label", ":", "case", "default", "number_literal", "string_literal", "identifier"):
                        has_stmts = True
                    if c.type in ("break_statement", "return_statement", "throw_statement", "yield_statement"):
                        has_break = True

                # If case has statements but lacks break/return, check if followed by another case
                if has_stmts and not has_break:
                    # Check if next sibling in parent switch is another case
                    parent = node.parent
                    if parent:
                        siblings = [s for s in parent.children if s.type in ("switch_block_statement_group", "switch_case", "case_statement", "default_statement")]
                        if node in siblings:
                            idx = siblings.index(node)
                            if idx < len(siblings) - 1:
                                add_issue(
                                    node.start_point[0], node.start_point[1],
                                    node.end_point[0], node.end_point[1],
                                    category=BugCategory.LOGIC_ERROR,
                                    severity=SeverityLevel.WARNING,
                                    confidence=ConfidenceLevel.MEDIUM,
                                    title=f"Missing 'break' in Switch Case (Unintended Fallthrough) in {lang.upper()}",
                                    description=(
                                        "Switch case contains executable logic but does not terminate with 'break' or 'return'. "
                                        "Execution will fall through into the subsequent case block."
                                    ),
                                    root_cause="Switch branch lacks terminating 'break' statement."
                                )

            # 7. Division by Zero Literal
            if ntype == "binary_expression":
                op_node = None
                right_node = None
                for c in node.children:
                    if c.type in ("/", "%"):
                        op_node = c
                    elif op_node and c.type not in ("/", "%", "comment"):
                        right_node = c
                        break
                if op_node and right_node:
                    right_text = right_node.text.decode("utf-8", errors="ignore").strip()
                    if right_text in ("0", "0.0", "0L", "0LL"):
                        add_issue(
                            node.start_point[0], node.start_point[1],
                            node.end_point[0], node.end_point[1],
                            category=BugCategory.RUNTIME_ERROR,
                            severity=SeverityLevel.ERROR,
                            confidence=ConfidenceLevel.HIGH,
                            title=f"Division by Zero in {lang.upper()}",
                            description="Division or modulo by literal zero causes an immediate runtime exception or undefined behavior.",
                            root_cause="Denominator in division or modulo operation is literal zero."
                        )

            # 8. Off-by-one loop boundary (i <= arr.length / vec.size() / len(slice))
            if ntype in ("for_statement", "for_clause", "for_expression"):
                node_text = code_bytes[node.start_byte:node.end_byte].decode("utf-8", errors="ignore")
                header = node_text.split("{", 1)[0]
                if lang == "rust":
                    rust_range = re.search(r"\bfor\s+([A-Za-z_]\w*)\s+in\s+0\.\.=\s*([A-Za-z_]\w*(?:\.[A-Za-z_]\w*\(\))?)", header)
                    if rust_range and re.search(rf"\b[A-Za-z_]\w*\s*\[\s*{re.escape(rust_range.group(1))}\s*\]", node_text):
                        add_issue(
                            node.start_point[0], node.start_point[1], node.end_point[0], node.end_point[1],
                            category=BugCategory.BOUNDARY_ERROR, severity=SeverityLevel.ERROR,
                            confidence=ConfidenceLevel.HIGH, title="Off-by-One Inclusive Rust Range",
                            description=f"Inclusive range reaches index equal to {rust_range.group(2)}, which is outside a collection indexed from zero.",
                            root_cause="An inclusive '..=' range is used to index a collection whose length is an exclusive upper bound."
                        )
                m_oob = re.search(
                    r"\b([a-zA-Z_][a-zA-Z0-9_]*)\s*<=\s*(?:([a-zA-Z_][a-zA-Z0-9_.]*)\.(?:length|size\(\)|len\(\)|Length|Count)|len\(([a-zA-Z_][a-zA-Z0-9_]*)\))",
                    header
                )
                if not m_oob and lang == "c":
                    # C arrays do not carry a runtime length property. A loop
                    # starting at zero, ending inclusively at a bound named
                    # length/count/n, and indexing an array with that loop
                    # variable is a strong off-by-one signal.
                    c_bound = re.search(
                        r"\bfor\s*\(\s*(?:int\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*0\s*;[^;]*\1\s*<=\s*([A-Za-z_][A-Za-z0-9_]*)\s*;",
                        node_text,
                    )
                    if c_bound and re.search(rf"\b[A-Za-z_][A-Za-z0-9_]*\s*\[\s*{re.escape(c_bound.group(1))}\s*\]", node_text):
                        add_issue(
                            node.start_point[0], node.start_point[1], node.end_point[0], node.end_point[1],
                            category=BugCategory.BOUNDARY_ERROR,
                            severity=SeverityLevel.WARNING,
                            confidence=ConfidenceLevel.MEDIUM,
                            title="Potential Off-by-One C Array Loop Boundary",
                            description=(f"Loop index '{c_bound.group(1)}' reaches '{c_bound.group(2)}' inclusively while indexing an array. "
                                         "If the bound is the array length, the final access is one past the valid range."),
                            root_cause="Inclusive loop bound may equal the array length while the loop indexes that value.",
                        )
                if m_oob:
                    idx_var = m_oob.group(1)
                    col_var = m_oob.group(2) or m_oob.group(3)
                    if col_var and re.search(rf"\b{re.escape(col_var)}\s*\[\s*{re.escape(idx_var)}\s*\]", node_text):
                        add_issue(
                            node.start_point[0], node.start_point[1],
                            node.end_point[0], node.end_point[1],
                            category=BugCategory.BOUNDARY_ERROR,
                            severity=SeverityLevel.ERROR,
                            confidence=ConfidenceLevel.HIGH,
                            title=f"Off-by-One Loop Boundary in {lang.upper()}",
                            description=f"Using '<=' against collection length/size while indexing '{col_var}[{idx_var}]' causes out-of-bounds access.",
                            root_cause="Inclusive '<=' comparison reaches index equal to collection size."
                        )

            # Recurse children with depth guard on incomplete/huge syntax trees
            if depth < 200:
                for child in node.children:
                    visit_node(child, depth + 1)

        visit_node(tree.root_node, 0)

        # Collapse duplicate reports for the same source span, keeping distinct
        # same-line findings when they point at different expressions/categories.
        unique_issues: List[DetectedIssue] = []
        seen = set()
        for issue in issues:
            key = (issue.location.line_start, issue.location.col_start, issue.location.col_end, issue.category, issue.title)
            if key not in seen:
                seen.add(key)
                unique_issues.append(issue)
        return unique_issues

    @classmethod
    def extract_context(
        cls,
        code: str,
        file_path: str,
        target_line: int,
        language_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """Extract enclosing function/class AST block for Java, JS, TS, C++, Go."""
        _init_tree_sitter()
        lang = normalize_language_id(language_id, file_path)
        lines = code.splitlines()

        if not lang or lang not in _PARSERS or not lines:
            return {}

        parser = _PARSERS[lang]
        code_bytes = code.encode("utf-8")
        try:
            tree = parser.parse(code_bytes)
        except Exception:
            return {}

        target_row = max(0, target_line - 1)
        deepest_node = None
        deepest_span = float("inf")

        function_node_types = {
            "method_declaration", "function_declaration", "function_definition",
            "method_definition", "arrow_function", "class_declaration", "type_declaration",
            "function_item", "closure_expression", "local_function_statement"
        }

        def find_enclosing(node):
            nonlocal deepest_node, deepest_span
            if node.type in function_node_types:
                start_row = node.start_point[0]
                end_row = node.end_point[0]
                if start_row <= target_row <= end_row:
                    span = end_row - start_row
                    if span < deepest_span:
                        deepest_span = span
                        deepest_node = node
            for c in node.children:
                find_enclosing(c)

        find_enclosing(tree.root_node)

        if not deepest_node:
            return {}

        start_line = deepest_node.start_point[0] + 1
        end_line = deepest_node.end_point[0] + 1
        enclosing_block = "\n".join(lines[start_line - 1 : end_line])

        # Extract function/class name
        name = ""
        for c in deepest_node.children:
            if c.type in ("identifier", "name", "property_identifier", "field_identifier"):
                name = code_bytes[c.start_byte:c.end_byte].decode("utf-8", errors="ignore")
                break

        return {
            "function_name": name,
            "enclosing_block": enclosing_block,
            "enclosing_scope": f"{deepest_node.type}: {name}" if name else deepest_node.type,
            "enclosing_start_line": start_line,
            "enclosing_end_line": end_line,
            "language_id": lang
        }
