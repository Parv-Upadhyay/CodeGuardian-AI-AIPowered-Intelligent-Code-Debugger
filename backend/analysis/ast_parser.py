"""CodeGuardian AI - General-Purpose Deterministic AST & Static Analysis Engine.
Implements Stage 1 of the Hybrid Analysis Pipeline:
- Security: Hardcoded secrets, SQL injection, command injection, insecure deserialization, weak crypto, eval/exec
- Reliability & Safety: Unreachable code, collection mutation in loops, unclosed resources, bare except, mutable defaults, division by zero/len, range(len+1) off-by-one
- Code Quality & Performance: Built-in shadowing, dead/redundant elif conditions, O(n^2) loop lookups
"""
import ast
import re
import uuid
from typing import List, Optional, Set, Dict, Any
from shared.schemas.models import DetectedIssue, IssueLocation
from shared.taxonomy.categories import BugCategory, SeverityLevel, ConfidenceLevel

# Common Python built-in identifiers that should not be shadowed
PYTHON_BUILTINS: Set[str] = {
    "list", "dict", "set", "id", "type", "str", "int", "float", "bool",
    "len", "input", "min", "max", "sum", "dir", "file", "object", "hash",
    "filter", "map", "range", "format", "open", "vars", "iter", "next"
}

# Variable name patterns indicating secret tokens / credentials
SECRET_KEY_PATTERNS = re.compile(
    r"(?i)(api[_-]?key|secret[_-]?key|auth[_-]?token|access[_-]?token|client[_-]?secret|"
    r"private[_-]?key|password|passwd|db[_-]?password|bearer[_-]?token|jwt[_-]?secret)"
)

# Placeholders or safe demo strings to ignore for secret detection
PLACEHOLDER_SUBSTRINGS = {
    "placeholder", "your_", "todo", "example", "dummy", "fake",
    "change_me", "changeme", "xxx"
}

# Known high-entropy token prefixes
TOKEN_PREFIXES = ("ghp_", "gho_", "AKIA", "sk-", "AIza", "ey")

SQL_KEYWORDS = re.compile(r"(?i)\b(SELECT|INSERT\s+INTO|UPDATE|DELETE\s+FROM|DROP\s+TABLE|ALTER\s+TABLE|CREATE\s+TABLE)\b")


class CodeGuardianASTVisitor(ast.NodeVisitor):
    def __init__(self, file_path: str, project_id: str, code_lines: List[str]):
        self.file_path = file_path
        self.project_id = project_id
        self.code_lines = code_lines
        self.issues: List[DetectedIssue] = []
        self._with_open_targets: Set[int] = set()
        self._interpolated_sql_vars: Set[str] = set()

    def _evidence(self, lineno: int) -> Optional[str]:
        if 1 <= lineno <= len(self.code_lines):
            return self.code_lines[lineno - 1].strip()
        return None

    def _add_issue(
        self,
        node: ast.AST,
        category: BugCategory,
        severity: SeverityLevel,
        confidence: ConfidenceLevel,
        title: str,
        description: str,
        root_cause: str,
        source: str = "AST",
        line_start: Optional[int] = None,
        col_start: Optional[int] = None,
        col_end: Optional[int] = None
    ):
        l_start = line_start if line_start is not None else getattr(node, "lineno", 1)
        l_end = getattr(node, "end_lineno", l_start) or l_start
        c_start = col_start if col_start is not None else getattr(node, "col_offset", 0)
        c_end = col_end if col_end is not None else getattr(node, "end_col_offset", c_start + 10)

        self.issues.append(
            DetectedIssue(
                issue_id=f"cg-{source.lower()}-{uuid.uuid4().hex[:8]}",
                project_id=self.project_id,
                location=IssueLocation(
                    file_path=self.file_path,
                    line_start=l_start,
                    line_end=l_end,
                    col_start=c_start,
                    col_end=c_end
                ),
                category=category,
                severity=severity,
                confidence=confidence,
                title=title,
                description=description,
                root_cause=root_cause,
                source=source,
                evidence=self._evidence(l_start)
            )
        )

    # ──────────────────────────────────────────────────────────────────────────
    # 1. FUNCTION DEFINITIONS (Mutable Defaults, Shadowing in Params)
    # ──────────────────────────────────────────────────────────────────────────
    def visit_FunctionDef(self, node: ast.FunctionDef):
        self._check_mutable_defaults(node)
        self._check_arg_shadowing(node)
        self._check_unreachable_code_in_block(node.body)
        self._check_obvious_local_return_mistakes(node)
        self._check_annotated_string_concatenation(node)
        self._check_mismatched_none_guard(node)
        self.generic_visit(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef):
        self._check_mutable_defaults(node)
        self._check_arg_shadowing(node)
        self._check_unreachable_code_in_block(node.body)
        self._check_obvious_local_return_mistakes(node)
        self._check_annotated_string_concatenation(node)
        self._check_mismatched_none_guard(node)
        self.generic_visit(node)

    def _check_obvious_local_return_mistakes(self, node: ast.FunctionDef | ast.AsyncFunctionDef):
        """Catch a common typo such as returning built-in `list` after building `list_val`."""
        local_names = {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        likely_names = {f"{name}_val" for name in PYTHON_BUILTINS} | {f"{name}_list" for name in PYTHON_BUILTINS}
        for candidate in ast.walk(node):
            if isinstance(candidate, (ast.FunctionDef, ast.AsyncFunctionDef)) and candidate is not node:
                continue
            if isinstance(candidate, ast.Return) and isinstance(candidate.value, ast.Name):
                name = candidate.value.id
                if name in PYTHON_BUILTINS and any(n in local_names for n in (f"{name}_val", f"{name}_list", f"{name}_dict")):
                    self._add_issue(
                        node=candidate.value, category=BugCategory.RUNTIME_ERROR,
                        severity=SeverityLevel.ERROR, confidence=ConfidenceLevel.MEDIUM,
                        title=f"Return Uses Built-in '{name}' Instead of Local Result",
                        description=f"This function builds a local value such as '{name}_val' but returns the built-in '{name}' object.",
                        root_cause="The return expression names a built-in while a similarly named local result is present."
                    )

    def _check_annotated_string_concatenation(self, node: ast.FunctionDef | ast.AsyncFunctionDef):
        int_params = {arg.arg for arg in node.args.args + node.args.kwonlyargs
                      if isinstance(arg.annotation, ast.Name) and arg.annotation.id in {"int", "float"}}
        for candidate in ast.walk(node):
            if isinstance(candidate, (ast.FunctionDef, ast.AsyncFunctionDef)) and candidate is not node:
                continue
            if isinstance(candidate, ast.BinOp) and isinstance(candidate.op, ast.Add):
                string_side, other_side = (candidate.left, candidate.right)
                if isinstance(other_side, ast.Constant) and isinstance(other_side.value, str):
                    string_side, other_side = other_side, string_side
                if isinstance(string_side, ast.Constant) and isinstance(string_side.value, str) and isinstance(other_side, ast.Name) and other_side.id in int_params:
                    self._add_issue(
                        node=candidate, category=BugCategory.TYPE_ERROR,
                        severity=SeverityLevel.ERROR, confidence=ConfidenceLevel.HIGH,
                        title="String and Number Concatenation TypeError",
                        description=f"Python cannot concatenate a string and the numeric parameter '{other_side.id}' with '+'. Convert the number to text or use an f-string.",
                        root_cause="A string literal is added directly to a parameter annotated as a number."
                    )

    def _check_mismatched_none_guard(self, node: ast.FunctionDef | ast.AsyncFunctionDef):
        none_default_params = set()
        positional = node.args.args
        defaults = node.args.defaults
        for arg, default in zip(positional[len(positional) - len(defaults):], defaults):
            if isinstance(default, ast.Constant) and default.value is None:
                none_default_params.add(arg.arg)
        for arg, default in zip(node.args.kwonlyargs, node.args.kw_defaults):
            if isinstance(default, ast.Constant) and default.value is None:
                none_default_params.add(arg.arg)
        if not none_default_params:
            return
        for candidate in ast.walk(node):
            if isinstance(candidate, (ast.FunctionDef, ast.AsyncFunctionDef)) and candidate is not node:
                continue
            if not isinstance(candidate, ast.If) or not isinstance(candidate.test, ast.Compare):
                continue
            test = candidate.test
            if not (isinstance(test.left, ast.Name) and any(isinstance(op, (ast.Is, ast.Eq)) for op in test.ops)
                    and any(isinstance(value, ast.Constant) and value.value is None for value in test.comparators)):
                continue
            guarded_name = test.left.id
            if guarded_name in none_default_params or not (guarded_name in PYTHON_BUILTINS):
                continue
            for param_name in none_default_params:
                if any(isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
                       and n.value.id == param_name for n in ast.walk(node)):
                    self._add_issue(
                        node=test.left, category=BugCategory.RUNTIME_ERROR,
                        severity=SeverityLevel.ERROR, confidence=ConfidenceLevel.MEDIUM,
                        title=f"None Guard Checks '{guarded_name}' Instead of Parameter '{param_name}'",
                        description=f"Parameter '{param_name}' defaults to None, but the guard checks the unrelated built-in name '{guarded_name}'. The parameter may still be None when used.",
                        root_cause="The None check does not reference the optional parameter used later in this function."
                    )
                    break

    def _check_mutable_defaults(self, node: ast.FunctionDef | ast.AsyncFunctionDef):
        for default in node.args.defaults + node.args.kw_defaults:
            if default and isinstance(default, (ast.List, ast.Dict, ast.Set)):
                type_name = type(default).__name__.lower()
                self._add_issue(
                    node=default,
                    category=BugCategory.CODE_QUALITY,
                    severity=SeverityLevel.WARNING,
                    confidence=ConfidenceLevel.HIGH,
                    title=f"Mutable Default Argument in '{node.name}'",
                    description=(
                        f"Function '{node.name}' uses a mutable default argument of type {type_name}. "
                        "Python creates default arguments once at definition time, causing state to leak "
                        "between separate function invocations."
                    ),
                    root_cause=f"Default parameter is instantiated as a mutable {type_name} instead of None."
                )

    def _check_arg_shadowing(self, node: ast.FunctionDef | ast.AsyncFunctionDef):
        for arg in node.args.args + node.args.kwonlyargs:
            if arg.arg in PYTHON_BUILTINS:
                self._add_issue(
                    node=arg,
                    category=BugCategory.CODE_QUALITY,
                    severity=SeverityLevel.WARNING,
                    confidence=ConfidenceLevel.HIGH,
                    title=f"Shadowing Built-in Symbol '{arg.arg}'",
                    description=(
                        f"Parameter '{arg.arg}' shadows Python's built-in '{arg.arg}' function/type. "
                        "This breaks access to the built-in within the function scope."
                    ),
                    root_cause=f"Identifier '{arg.arg}' overrides built-in name in local scope."
                )

    # ──────────────────────────────────────────────────────────────────────────
    # 2. VARIABLE ASSIGNMENTS (Secrets, Shadowing)
    # ──────────────────────────────────────────────────────────────────────────
    def visit_Assign(self, node: ast.Assign):
        # 1. Hardcoded Secrets Check
        for target in node.targets:
            if isinstance(target, ast.Name):
                var_name = target.id
                # Check shadowing built-ins at module/class/function scope (allow self-alias like `open = open`)
                if var_name in PYTHON_BUILTINS and not (
                    isinstance(node.value, ast.Name) and node.value.id == var_name
                ):
                    self._add_issue(
                        node=target,
                        category=BugCategory.CODE_QUALITY,
                        severity=SeverityLevel.WARNING,
                        confidence=ConfidenceLevel.MEDIUM,
                        title=f"Variable Shadowing Built-in Symbol '{var_name}'",
                        description=f"Variable '{var_name}' shadows Python's built-in symbol.",
                        root_cause=f"Assigning to built-in '{var_name}' masks the global built-in symbol."
                    )

                # Check secrets / API keys
                if SECRET_KEY_PATTERNS.search(var_name) and isinstance(node.value, ast.Constant):
                    val_str = str(node.value.value or "")
                    lower_val = val_str.lower().strip()
                    is_placeholder = any(p in lower_val for p in PLACEHOLDER_SUBSTRINGS)
                    has_prefix = any(val_str.startswith(pref) for pref in TOKEN_PREFIXES)
                    
                    if (len(val_str) >= 12 or has_prefix) and not is_placeholder:
                        self._add_issue(
                            node=node,
                            category=BugCategory.SECURITY_ISSUE,
                            severity=SeverityLevel.ERROR,
                            confidence=ConfidenceLevel.HIGH,
                            title="Hardcoded Secret or API Key in Source Code",
                            description=(
                                f"Variable '{var_name}' is assigned what appears to be a plaintext credential or token. "
                                "Hardcoded credentials in source control create critical leakage risks."
                            ),
                            root_cause="Sensitive credential string hardcoded into source code instead of environment variables."
                        )

        # 2. SQL query string interpolation in assignment
        is_sql_interpolated = False
        if isinstance(node.value, ast.JoinedStr):
            parts = [str(p.value) for p in node.value.values if isinstance(p, ast.Constant)]
            if any(SQL_KEYWORDS.search(p) for p in parts):
                is_sql_interpolated = True
        elif isinstance(node.value, ast.BinOp) and isinstance(node.value.op, (ast.Mod, ast.Add)):
            val_unparsed = ast.unparse(node.value) if hasattr(ast, "unparse") else ""
            if SQL_KEYWORDS.search(val_unparsed):
                is_sql_interpolated = True

        if is_sql_interpolated:
            for target in node.targets:
                if isinstance(target, ast.Name):
                    self._interpolated_sql_vars.add(target.id)
            self._add_issue(
                node=node,
                category=BugCategory.SECURITY_ISSUE,
                severity=SeverityLevel.ERROR,
                confidence=ConfidenceLevel.HIGH,
                title="SQL Injection Risk via String Interpolation in Query Construction",
                description=(
                    "SQL query statement constructed using dynamic string interpolation (f-string or concatenation). "
                    "Untrusted variables interpolated into queries allow SQL injection. Use parameterized query placeholders."
                ),
                root_cause="SQL query string formatted with raw string interpolation instead of database parameterization (?, %s, :param)."
            )

        # 3. In-place list/dict mutating method result assigned (e.g., x = items.sort())
        if isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Attribute):
            if node.value.func.attr in ("sort", "reverse", "append", "extend", "insert", "clear"):
                method_name = node.value.func.attr
                obj_name = getattr(node.value.func.value, "id", "collection")
                self._add_issue(
                    node=node,
                    category=BugCategory.LOGIC_ERROR,
                    severity=SeverityLevel.WARNING,
                    confidence=ConfidenceLevel.HIGH,
                    title=f"Assigning Return Value of In-Place Method '.{method_name}()' (Always None)",
                    description=(
                        f"'{obj_name}.{method_name}()' mutates '{obj_name}' in-place and always returns None. "
                        f"Assigning it overwrites the target variable with None."
                    ),
                    root_cause=f"In-place method '.{method_name}()' returns None instead of a new collection."
                )

        # 4. File open without context manager check
        if isinstance(node.value, ast.Call):
            func = node.value.func
            if (isinstance(func, ast.Name) and func.id == "open") or (
                isinstance(func, ast.Attribute) and func.attr == "open" and not getattr(func.value, "id", "") == "os"
            ):
                # Check if this node is inside a with statement
                if id(node.value) not in self._with_open_targets:
                    self._add_issue(
                        node=node,
                        category=BugCategory.RESOURCE_LEAK,
                        severity=SeverityLevel.WARNING,
                        confidence=ConfidenceLevel.HIGH,
                        title="Unclosed File Resource ('open()' without context manager)",
                        description=(
                            "Opening a file without a 'with' context manager can cause resource leaks and lock file descriptors "
                            "if an exception occurs before .close() is called."
                        ),
                        root_cause="File handle opened via direct assignment instead of a context-managed 'with open(...) as f:' block."
                    )

        self.generic_visit(node)

    # ──────────────────────────────────────────────────────────────────────────
    # 3. CALLS (SQL Injection, Command Injection, Weak Hashes, Insecure Deserialization, eval/exec)
    # ──────────────────────────────────────────────────────────────────────────
    def visit_With(self, node: ast.With):
        for item in node.items:
            if isinstance(item.context_expr, ast.Call):
                self._with_open_targets.add(id(item.context_expr))
        self._check_unreachable_code_in_block(node.body)
        self.generic_visit(node)

    def visit_AsyncWith(self, node: ast.AsyncWith):
        for item in node.items:
            if isinstance(item.context_expr, ast.Call):
                self._with_open_targets.add(id(item.context_expr))
        self._check_unreachable_code_in_block(node.body)
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call):
        func_name = ""
        attr_name = ""
        if isinstance(node.func, ast.Name):
            func_name = node.func.id
        elif isinstance(node.func, ast.Attribute):
            attr_name = node.func.attr
            val = getattr(node.func.value, "id", "")
            func_name = f"{val}.{attr_name}" if val else attr_name

        # A. SQL Injection via string interpolation in .execute() / .executemany() / .raw()
        if attr_name in ("execute", "executemany", "raw") and node.args:
            first_arg = node.args[0]
            is_interpolated = False
            query_preview = ""

            if isinstance(first_arg, ast.JoinedStr):
                # f-string: cursor.execute(f"SELECT ... WHERE id={id}")
                is_interpolated = True
                parts = []
                for part in first_arg.values:
                    if isinstance(part, ast.Constant):
                        parts.append(str(part.value))
                    elif isinstance(part, ast.FormattedValue):
                        parts.append("{...}")
                query_preview = "".join(parts)
            elif isinstance(first_arg, ast.BinOp) and isinstance(first_arg.op, (ast.Mod, ast.Add)):
                # "SELECT ... %s" % val OR "SELECT ... " + val
                is_interpolated = True
            elif isinstance(first_arg, ast.Call) and isinstance(first_arg.func, ast.Attribute) and first_arg.func.attr == "format":
                # "SELECT ... {}".format(val)
                is_interpolated = True

            if is_interpolated:
                self._add_issue(
                    node=node,
                    category=BugCategory.SECURITY_ISSUE,
                    severity=SeverityLevel.ERROR,
                    confidence=ConfidenceLevel.HIGH,
                    title="SQL Injection Risk via String Interpolation in .execute()",
                    description=(
                        f"Database query in '.{attr_name}()' uses dynamic string interpolation (f-string or concatenation). "
                        "Untrusted input can break query syntax and execute arbitrary SQL commands. Use parameterized queries."
                    ),
                    root_cause="SQL query constructed with dynamic string interpolation rather than parameterized placeholders (?, %s, :param)."
                )
            elif len(node.args) == 1 and isinstance(first_arg, ast.Constant) and isinstance(first_arg.value, str):
                placeholders = first_arg.value.count("?")
                if placeholders:
                    self._add_issue(
                        node=node, category=BugCategory.RUNTIME_ERROR,
                        severity=SeverityLevel.ERROR, confidence=ConfidenceLevel.HIGH,
                        title="SQL Query Placeholders Have No Bound Parameters",
                        description=f"The SQL statement contains {placeholders} '?' placeholder(s), but execute() receives no parameter tuple.",
                        root_cause="The query placeholder count is nonzero while no binding arguments are supplied."
                    )

        # B. Command Injection via system calls
        is_command_call = func_name in (
            "os.system", "os.popen", "subprocess.call", "subprocess.Popen",
            "subprocess.run", "subprocess.check_output", "subprocess.check_call"
        )
        if is_command_call and node.args:
            first_arg = node.args[0]
            has_interpolation = isinstance(first_arg, (ast.JoinedStr, ast.BinOp))
            has_shell_true = any(
                isinstance(kw, ast.keyword) and kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True
                for kw in node.keywords
            )
            if has_interpolation or has_shell_true:
                self._add_issue(
                    node=node,
                    category=BugCategory.SECURITY_ISSUE,
                    severity=SeverityLevel.ERROR,
                    confidence=ConfidenceLevel.HIGH,
                    title="Command Injection Vulnerability in Subprocess / OS Call",
                    description=(
                        f"Invoking '{func_name}' with string interpolation or 'shell=True' allows command injection "
                        "if external inputs are included in the command string."
                    ),
                    root_cause="Shell command constructed dynamically or executed with shell=True."
                )

        # C. Insecure Deserialization (pickle, marshal, shelve, yaml)
        if func_name in (
            "pickle.loads", "pickle.load", "_pickle.loads", "_pickle.load",
            "marshal.loads", "marshal.load", "shelve.open"
        ):
            mod_label = func_name.split(".")[0]
            self._add_issue(
                node=node,
                category=BugCategory.SECURITY_ISSUE,
                severity=SeverityLevel.ERROR,
                confidence=ConfidenceLevel.HIGH,
                title=f"Insecure Deserialization with '{mod_label}'",
                description=(
                    f"Loading untrusted data with '{func_name}' can execute arbitrary code or corrupt state. "
                    "Use safe structured formats like JSON for untrusted payloads."
                ),
                root_cause=f"Python '{mod_label}' deserialization is unsafe for untrusted external data."
            )
        elif func_name in ("yaml.load", "yaml.load_all", "yaml.unsafe_load"):
            is_explicit_unsafe = func_name == "yaml.unsafe_load"
            safe_loader = (not is_explicit_unsafe) and any(
                isinstance(kw, ast.keyword) and kw.arg == "Loader" and "Safe" in getattr(kw.value, "attr", getattr(kw.value, "id", ""))
                for kw in node.keywords
            )
            if not safe_loader:
                self._add_issue(
                    node=node,
                    category=BugCategory.SECURITY_ISSUE,
                    severity=SeverityLevel.ERROR,
                    confidence=ConfidenceLevel.HIGH,
                    title="Insecure YAML Deserialization ('yaml.load' without SafeLoader)",
                    description="Calling 'yaml.load' without yaml.SafeLoader can lead to arbitrary object instantiation and RCE.",
                    root_cause="YAML parser invoked without SafeLoader."
                )

        # D. Weak Hashes (MD5 / SHA-1)
        if func_name in ("hashlib.md5", "hashlib.sha1", "md5", "sha1"):
            hash_type = "MD5" if "md5" in func_name else "SHA-1"
            self._add_issue(
                node=node,
                category=BugCategory.SECURITY_ISSUE,
                severity=SeverityLevel.WARNING,
                confidence=ConfidenceLevel.HIGH,
                title=f"Use of Weak Cryptographic Hash ({hash_type})",
                description=(
                    f"{hash_type} is cryptographically broken and prone to collision attacks. "
                    "Use SHA-256 (hashlib.sha256) or bcrypt/argon2 for password hashing."
                ),
                root_cause=f"{hash_type} provides insufficient collision resistance for cryptographic security."
            )

        # E. Dangerous eval() / exec()
        if func_name in ("eval", "exec"):
            self._add_issue(
                node=node,
                category=BugCategory.SECURITY_ISSUE,
                severity=SeverityLevel.ERROR,
                confidence=ConfidenceLevel.HIGH,
                title=f"Critical Security Risk: Unsafe Execution with '{func_name}()'",
                description=(
                    f"Invoking '{func_name}()' dynamically evaluates code strings. If any input is influenced "
                    "by untrusted data, this causes arbitrary code execution."
                ),
                root_cause="Use of dynamic code execution function."
            )

        self.generic_visit(node)

    # ──────────────────────────────────────────────────────────────────────────
    # 4. LOOPS (Off-by-One in range(len+1), Mutating Collection in Loop, O(n^2) Lookups)
    # ──────────────────────────────────────────────────────────────────────────
    def visit_For(self, node: ast.For):
        self._check_for_loop_patterns(node)
        self._check_unreachable_code_in_block(node.body)
        self.generic_visit(node)

    def visit_AsyncFor(self, node: ast.AsyncFor):
        self._check_for_loop_patterns(node)
        self._check_unreachable_code_in_block(node.body)
        self.generic_visit(node)

    def visit_While(self, node: ast.While):
        self._check_unreachable_code_in_block(node.body)
        # Check off-by-one while index <= len(seq):
        if isinstance(node.test, ast.Compare) and len(node.test.ops) == 1 and isinstance(node.test.ops[0], ast.LtE):
            comp = node.test.comparators[0]
            if isinstance(comp, ast.Call) and getattr(comp.func, "id", "") == "len" and comp.args:
                seq_name = getattr(comp.args[0], "id", "")
                idx_name = getattr(node.test.left, "id", "")
                if seq_name and idx_name:
                    for subnode in ast.walk(node):
                        if (
                            isinstance(subnode, ast.Subscript)
                            and getattr(subnode.value, "id", "") == seq_name
                            and getattr(subnode.slice, "id", "") == idx_name
                        ):
                            self._add_issue(
                                node=node.test,
                                category=BugCategory.BOUNDARY_ERROR,
                                severity=SeverityLevel.ERROR,
                                confidence=ConfidenceLevel.HIGH,
                                title=f"Off-by-One Loop Boundary ('{idx_name} <= len({seq_name})')",
                                description=(
                                    f"Condition '{idx_name} <= len({seq_name})' allows '{idx_name}' to reach "
                                    f"len({seq_name}), which raises IndexError when indexing '{seq_name}[{idx_name}]'."
                                ),
                                root_cause="Inclusive '<= len(...)' loop bound exceeds valid 0-based upper index."
                            )
                            break
        self.generic_visit(node)

    def _check_for_loop_patterns(self, node: ast.For | ast.AsyncFor):
        # A. range(len(...) + 1) off-by-one check
        if isinstance(node.iter, ast.Call):
            func = node.iter.func
            if isinstance(func, ast.Name) and func.id == "range":
                args = node.iter.args
                # Check single arg: range(len(x) + 1) or two args: range(0, len(x) + 1)
                for arg in args:
                    if isinstance(arg, ast.BinOp) and isinstance(arg.op, ast.Add):
                        if (isinstance(arg.left, ast.Call) and getattr(arg.left.func, "id", "") == "len") or (
                            isinstance(arg.right, ast.Call) and getattr(arg.right.func, "id", "") == "len"
                        ):
                            if (isinstance(arg.left, ast.Constant) and arg.left.value == 1) or (
                                isinstance(arg.right, ast.Constant) and arg.right.value == 1
                            ):
                                self._add_issue(
                                    node=node.iter,
                                    category=BugCategory.BOUNDARY_ERROR,
                                    severity=SeverityLevel.ERROR,
                                    confidence=ConfidenceLevel.HIGH,
                                    title="Off-by-One Loop Boundary: 'range(len(...) + 1)'",
                                    description=(
                                        "Using 'range(len(seq) + 1)' produces an index equal to len(seq). "
                                        "Because Python sequences are 0-indexed, accessing seq[len(seq)] raises IndexError."
                                    ),
                                    root_cause="Upper range bound exceeds maximum valid index (len(seq) - 1)."
                                )

        # B. Mutating collection during iteration
        if isinstance(node.iter, ast.Name):
            iter_name = node.iter.id
            mutating_methods = {
                "append", "remove", "pop", "clear", "extend", "insert",
                "add", "discard", "update", "popitem", "setdefault"
            }
            for subnode in ast.walk(node):
                if isinstance(subnode, ast.Call) and isinstance(subnode.func, ast.Attribute):
                    if (
                        getattr(subnode.func.value, "id", "") == iter_name
                        and subnode.func.attr in mutating_methods
                    ):
                        self._add_issue(
                            node=subnode,
                            category=BugCategory.RUNTIME_ERROR,
                            severity=SeverityLevel.ERROR,
                            confidence=ConfidenceLevel.HIGH,
                            title=f"Modifying Collection '{iter_name}' During Iteration",
                            description=(
                                f"Calling '{iter_name}.{subnode.func.attr}()' inside a loop iterating over '{iter_name}' "
                                "mutates collection size in-place, causing skipped elements or infinite loops."
                            ),
                            root_cause=f"Collection '{iter_name}' mutated during for-loop traversal."
                        )
                elif isinstance(subnode, ast.Delete):
                    for target in subnode.targets:
                        if isinstance(target, ast.Subscript) and getattr(target.value, "id", "") == iter_name:
                            self._add_issue(
                                node=subnode,
                                category=BugCategory.RUNTIME_ERROR,
                                severity=SeverityLevel.ERROR,
                                confidence=ConfidenceLevel.HIGH,
                                title=f"Deleting Element from '{iter_name}' During Iteration",
                                description=(
                                    f"Deleting items from '{iter_name}' while iterating over it changes indices and "
                                    "causes runtime errors or skipped elements."
                                ),
                                root_cause=f"del statement modifies '{iter_name}' during active iteration."
                            )

        # C. O(n^2) Membership Lookup in Loop
        for subnode in ast.walk(node):
            if isinstance(subnode, ast.Compare):
                for op, comp in zip(subnode.ops, subnode.comparators):
                    is_linear_seq = False
                    if isinstance(op, (ast.In, ast.NotIn)):
                        if isinstance(comp, (ast.List, ast.Tuple)) and len(comp.elts) > 3:
                            is_linear_seq = True
                        elif isinstance(comp, ast.Name):
                            name_lower = comp.id.lower()
                            if any(k in name_lower for k in ("list", "ids", "items", "records", "names", "banned", "arr", "seq", "users", "elements")):
                                is_linear_seq = True

                    if is_linear_seq:
                        self._add_issue(
                            node=subnode,
                            category=BugCategory.PERFORMANCE_ISSUE,
                            severity=SeverityLevel.WARNING,
                            confidence=ConfidenceLevel.MEDIUM,
                            title="O(n²) Linear Membership Lookup in Loop",
                            description=(
                                "Testing membership ('in' / 'not in') against a list inside a loop requires O(n) "
                                "search time per iteration, causing O(n²) quadratic runtime. Use a set or dict for O(1) lookups."
                            ),
                            root_cause="Linear list scan performed inside iterative loop construct."
                        )

    # ──────────────────────────────────────────────────────────────────────────
    # 5. UNREACHABLE CODE DETECTION
    # ──────────────────────────────────────────────────────────────────────────
    def _check_unreachable_code_in_block(self, body: List[ast.stmt]):
        for idx, stmt in enumerate(body):
            if isinstance(stmt, (ast.Return, ast.Raise, ast.Break, ast.Continue)):
                if idx + 1 < len(body):
                    next_stmt = body[idx + 1]
                    self._add_issue(
                        node=next_stmt,
                        category=BugCategory.CODE_QUALITY,
                        severity=SeverityLevel.WARNING,
                        confidence=ConfidenceLevel.HIGH,
                        title="Unreachable Code After Terminating Statement",
                        description=(
                            f"Statements following '{type(stmt).__name__.lower()}' at line {stmt.lineno} "
                            "can never be executed."
                        ),
                        root_cause=f"Control flow terminated by {type(stmt).__name__.lower()} on line {stmt.lineno}."
                    )
                break

    # ──────────────────────────────────────────────────────────────────────────
    # 6. BINARY OPERATIONS (Division by Zero or Unguarded len)
    # ──────────────────────────────────────────────────────────────────────────
    def visit_BinOp(self, node: ast.BinOp):
        if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)):
            # Literal 0
            if isinstance(node.right, ast.Constant) and node.right.value == 0:
                self._add_issue(
                    node=node,
                    category=BugCategory.RUNTIME_ERROR,
                    severity=SeverityLevel.ERROR,
                    confidence=ConfidenceLevel.HIGH,
                    title="Division by Zero Detected",
                    description="Direct division or modulo by literal zero will raise ZeroDivisionError at runtime.",
                    root_cause="Denominator expression is literal 0."
                )
            # Unguarded division by len(collection)
            elif isinstance(node.right, ast.Call) and getattr(node.right.func, "id", "") == "len":
                self._add_issue(
                    node=node,
                    category=BugCategory.RUNTIME_ERROR,
                    severity=SeverityLevel.WARNING,
                    confidence=ConfidenceLevel.MEDIUM,
                    title="Potential Division by Zero via len()",
                    description=(
                        "Dividing by 'len(...)' without verifying the collection is non-empty will raise ZeroDivisionError "
                        "if an empty collection is passed."
                    ),
                    root_cause="Denominator is len() call without preceding non-empty guard clause."
                )
        self.generic_visit(node)

    # ──────────────────────────────────────────────────────────────────────────
    # 7. EXCEPTIONS (Bare except)
    # ──────────────────────────────────────────────────────────────────────────
    def visit_ExceptHandler(self, node: ast.ExceptHandler):
        if node.type is None:
            self._add_issue(
                node=node,
                category=BugCategory.CODE_QUALITY,
                severity=SeverityLevel.WARNING,
                confidence=ConfidenceLevel.HIGH,
                title="Bare 'except:' Clause Catches All System Exceptions",
                description=(
                    "A bare 'except:' clause intercepts KeyboardInterrupt and SystemExit, masking fatal issues "
                    "and preventing clean termination. Specify explicit exceptions (e.g., 'except Exception:')."
                ),
                root_cause="Exception handler does not specify a target exception class."
            )
        self._check_unreachable_code_in_block(node.body)
        self.generic_visit(node)

    # ──────────────────────────────────────────────────────────────────────────
    # 8. CONDITIONALS & BOOLEAN EXPRESSIONS (Dead Branches, Contradictions)
    # ──────────────────────────────────────────────────────────────────────────
    def visit_BoolOp(self, node: ast.BoolOp):
        # Detect contradictory range conditions in `and` (e.g., x > 10 and x < 5)
        if isinstance(node.op, ast.And):
            bounds: Dict[str, List[tuple]] = {}
            for val in node.values:
                if (
                    isinstance(val, ast.Compare)
                    and len(val.ops) == 1
                    and isinstance(val.left, ast.Name)
                    and isinstance(val.comparators[0], ast.Constant)
                    and isinstance(val.comparators[0].value, (int, float))
                    and not isinstance(val.comparators[0].value, bool)
                ):
                    bounds.setdefault(val.left.id, []).append((val.ops[0], val.comparators[0].value))

            for var_name, checks in bounds.items():
                lower = None
                upper = None
                for op, num in checks:
                    if isinstance(op, (ast.Gt, ast.GtE)):
                        lower = num if lower is None else max(lower, num)
                    elif isinstance(op, (ast.Lt, ast.LtE)):
                        upper = num if upper is None else min(upper, num)
                if lower is not None and upper is not None and lower > upper:
                    self._add_issue(
                        node=node,
                        category=BugCategory.LOGIC_ERROR,
                        severity=SeverityLevel.WARNING,
                        confidence=ConfidenceLevel.HIGH,
                        title=f"Contradictory Boolean Condition on '{var_name}'",
                        description=(
                            f"Expression requires '{var_name}' to be > {lower} and < {upper} simultaneously, "
                            "which can never evaluate to True."
                        ),
                        root_cause="Mutually exclusive bounds combined with 'and' operator (possible 'and'/'or' inversion)."
                    )
        self.generic_visit(node)

    def visit_If(self, node: ast.If):
        self._check_unreachable_code_in_block(node.body)
        self._check_unreachable_code_in_block(node.orelse)

        # Check redundant elif conditions:
        # e.g., if x > 50: ... elif x > 60: ... (x > 60 can never be reached if x > 50 already caught it)
        if node.orelse and len(node.orelse) == 1 and isinstance(node.orelse[0], ast.If):
            elif_node = node.orelse[0]
            # Check numerical inequality contradiction: if x > 50 followed by elif x > 60
            if (
                isinstance(node.test, ast.Compare)
                and isinstance(elif_node.test, ast.Compare)
                and len(node.test.ops) == 1
                and len(elif_node.test.ops) == 1
            ):
                op1 = node.test.ops[0]
                op2 = elif_node.test.ops[0]
                left1 = getattr(node.test.left, "id", "")
                left2 = getattr(elif_node.test.left, "id", "")
                
                if left1 and left1 == left2:
                    val1 = node.test.comparators[0]
                    val2 = elif_node.test.comparators[0]
                    if (
                        isinstance(val1, ast.Constant)
                        and isinstance(val2, ast.Constant)
                        and isinstance(val1.value, (int, float))
                        and isinstance(val2.value, (int, float))
                    ):
                        # x > 50 then x > 60: unreachable!
                        if isinstance(op1, (ast.Gt, ast.GtE)) and isinstance(op2, (ast.Gt, ast.GtE)):
                            if val1.value <= val2.value:
                                self._add_issue(
                                    node=elif_node.test,
                                    category=BugCategory.LOGIC_ERROR,
                                    severity=SeverityLevel.WARNING,
                                    confidence=ConfidenceLevel.HIGH,
                                    title="Unreachable 'elif' Branch Due to Subsumed Condition",
                                    description=(
                                        f"Branch '{left1} > {val2.value}' can never execute because preceding 'if {left1} > {val1.value}' "
                                        "subsumes all values greater than it."
                                    ),
                                    root_cause=f"Inequality condition on '{left1}' is shadowed by preceding broader condition."
                                )

        self.generic_visit(node)


def parse_python_ast(code: str, file_path: str, project_id: str) -> List[DetectedIssue]:
    """Parse Python source code and return deterministic issues found via AST."""
    if not code or not code.strip():
        return []

    issues: List[DetectedIssue] = []
    # Strip NUL bytes defensively so in-progress / pasted snippets never raise ValueError
    sanitized_code = code.replace("\x00", "")
    lines = sanitized_code.splitlines()

    try:
        tree = ast.parse(sanitized_code, filename=file_path or "<untitled>")
    except (SyntaxError, ValueError) as e:
        line_no = getattr(e, "lineno", None) or 1
        col_offset = getattr(e, "offset", None) or 0
        err_line = lines[line_no - 1].strip() if 1 <= line_no <= len(lines) else ""
        syntax_msg = getattr(e, "msg", None) or str(e) or "Invalid syntax"
        issues.append(
            DetectedIssue(
                issue_id=f"cg-syntax-{uuid.uuid4().hex[:8]}",
                project_id=project_id,
                location=IssueLocation(
                    file_path=file_path,
                    line_start=line_no,
                    line_end=line_no,
                    col_start=col_offset,
                    col_end=col_offset + 1
                ),
                category=BugCategory.SYNTAX_ERROR,
                severity=SeverityLevel.ERROR,
                confidence=ConfidenceLevel.HIGH,
                title=f"Python Syntax Error: {syntax_msg}",
                description=f"Syntax error at line {line_no}, col {col_offset}: {syntax_msg}. '{err_line}'",
                root_cause=f"Invalid Python grammar on line {line_no}: {syntax_msg}.",
                source="AST",
                evidence=err_line or None
            )
        )
        return issues

    visitor = CodeGuardianASTVisitor(file_path, project_id, lines)
    visitor.visit(tree)
    return visitor.issues
