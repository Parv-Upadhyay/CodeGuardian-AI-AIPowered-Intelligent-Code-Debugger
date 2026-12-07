"""CodeGuardian AI - Context Engine & Code Slicing.
Extracts enclosing function/class AST blocks, imports, symbol definitions, and local callers.
"""
import ast
import re
from pathlib import Path
from typing import Dict, Any, List, Optional
import subprocess


class ContextEngine:
    @staticmethod
    def extract_context(
        code: str,
        file_path: str,
        target_line: int,
        window: int = 20,
        language_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """Extract focused local context around target_line with enclosing AST blocks."""
        lines = code.splitlines()
        total_lines = len(lines)
        target_line = max(1, min(target_line, total_lines)) if total_lines > 0 else 1

        # 1. Scope window
        start_line = max(1, target_line - window)
        end_line = min(total_lines, target_line + window)
        snippet = "\n".join(
            f"{i:4d} | {lines[i - 1]}" for i in range(start_line, end_line + 1)
        )

        # 2. Extract enclosing function / class AST block (Python)
        enclosing_name = "Global Scope"
        enclosing_type = "module"
        function_name = ""
        enclosing_block = ""
        enclosing_start_line = start_line
        enclosing_end_line = end_line
        imports: List[str] = []
        callers: List[str] = []
        local_symbols: List[str] = []

        from backend.analysis.tree_sitter_engine import normalize_language_id
        normalized_language = normalize_language_id(language_id, file_path)
        is_python = normalized_language == "python"
        if not is_python:
            import_pattern = re.compile(r"^\s*(?:import\s+|from\s+.+\s+import\s+|#include\s+|package\s+|use\s+|using\s+)", re.MULTILINE)
            imports = [line.strip() for line in lines if import_pattern.match(line)]

        if is_python:
            try:
                tree = ast.parse(code)
                for node in ast.walk(tree):
                    if isinstance(node, (ast.Import, ast.ImportFrom)):
                        imports.append(ast.unparse(node))

                # Find the most specific enclosing function/class (deepest in tree)
                deepest_node = None
                deepest_span = float("inf")

                for node in ast.walk(tree):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        if hasattr(node, "lineno") and hasattr(node, "end_lineno") and node.end_lineno:
                            if node.lineno <= target_line <= node.end_lineno:
                                span = node.end_lineno - node.lineno
                                if span < deepest_span:
                                    deepest_span = span
                                    deepest_node = node

                if deepest_node is not None:
                    node_type = type(deepest_node).__name__
                    function_name = deepest_node.name
                    enclosing_name = f"{node_type}: {deepest_node.name}"
                    enclosing_type = "function" if "Function" in node_type else "class"
                    enclosing_start_line = deepest_node.lineno
                    enclosing_end_line = deepest_node.end_lineno or target_line
                    enclosing_block = "\n".join(lines[enclosing_start_line - 1 : enclosing_end_line])

                    # Extract parameter names
                    if isinstance(deepest_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        local_symbols.extend(arg.arg for arg in deepest_node.args.args)
                        for sub in ast.walk(deepest_node):
                            if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store):
                                if sub.id not in local_symbols:
                                    local_symbols.append(sub.id)

                    # Look for callers in the file
                    if function_name:
                        for idx, l in enumerate(lines, start=1):
                            if idx < enclosing_start_line or idx > enclosing_end_line:
                                if f"{function_name}(" in l:
                                    callers.append(f"Line {idx}: {l.strip()}")
            except Exception:
                pass
        else:
            # Multi-language AST block extraction using Tree-Sitter
            from backend.analysis.tree_sitter_engine import TreeSitterAnalysisEngine
            if TreeSitterAnalysisEngine.is_supported(normalized_language, file_path):
                try:
                    ts_ctx = TreeSitterAnalysisEngine.extract_context(code, file_path, target_line, normalized_language)
                    if ts_ctx and ts_ctx.get("enclosing_block"):
                        function_name = ts_ctx.get("function_name", "")
                        enclosing_name = ts_ctx.get("enclosing_scope", "Global Scope")
                        enclosing_type = "function" if any(k in enclosing_name.lower() for k in ("function", "method")) else "class"
                        enclosing_start_line = ts_ctx.get("enclosing_start_line", start_line)
                        enclosing_end_line = ts_ctx.get("enclosing_end_line", end_line)
                        enclosing_block = ts_ctx.get("enclosing_block", "")
                except Exception:
                    pass

        # If not Python or AST parse failed, fallback to indentation or regex
        if not enclosing_block and lines:
            enclosing_block = "\n".join(lines[start_line - 1 : end_line])

        # 3. Git diff context (optional)
        git_diff = None
        try:
            p = Path(file_path)
            if p.exists():
                res = subprocess.run(
                    ["git", "diff", "--", p.name],
                    cwd=p.parent,
                    capture_output=True,
                    text=True,
                    timeout=3
                )
                if res.returncode == 0 and res.stdout.strip():
                    git_diff = res.stdout[:500]
        except Exception:
            pass

        return {
            "target_line": target_line,
            "enclosing_scope": enclosing_name,
            "enclosing_type": enclosing_type,
            "function_name": function_name,
            "enclosing_block": enclosing_block,
            "enclosing_start_line": enclosing_start_line,
            "enclosing_end_line": enclosing_end_line,
            "context_window": {"start": start_line, "end": end_line},
            "code_snippet": snippet,
            "imports": imports[:10],
            "callers": callers[:5],
            "local_symbols": local_symbols[:15],
            "git_diff": git_diff,
            "file_path": file_path,
            "language_id": normalized_language or "unknown",
            "target_line_text": lines[target_line - 1] if lines and target_line <= total_lines else "",
            "surrounding_code": "\n".join(lines[max(0, target_line - window - 1):min(total_lines, target_line + window)])
        }
