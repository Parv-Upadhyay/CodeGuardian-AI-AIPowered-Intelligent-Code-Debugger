"""CodeGuardian AI - Stage 2 Context-Aware LLM Semantic Scanner.
Analyzes enclosing function/class blocks for business-logic defects, race conditions,
edge-case vulnerabilities, and API misuse that static rules cannot detect.
"""
import uuid
from typing import Dict, Any, List, Optional
from backend.agents.base import BaseAgent
from backend.providers.base import AIProvider
from backend.agents.reply_schemas import SemanticScanReply
from shared.schemas.models import DetectedIssue, IssueLocation
from shared.taxonomy.categories import BugCategory, SeverityLevel, ConfidenceLevel


class SemanticAnalyzerAgent(BaseAgent):
    def __init__(self, provider: AIProvider):
        super().__init__(provider, "Semantic Deep-Scan & Logic Bug Analysis Agent")

    async def analyze(
        self,
        code: str,
        file_path: str,
        project_id: str,
        language_id: Optional[str] = None
    ) -> List[DetectedIssue]:
        """Orchestrate multi-block or full-file semantic analysis."""
        if not code or not code.strip():
            return []

        code = code.replace("\x00", "")
        lines = code.splitlines()
        total_lines = len(lines)

        imports: List[str] = []
        blocks: List[tuple] = []  # (start_line, block_text)

        is_python = file_path.lower().endswith(".py") or language_id in ("python", "py")

        if is_python:
            try:
                import ast
                tree = ast.parse(code)
                for node in ast.walk(tree):
                    if isinstance(node, (ast.Import, ast.ImportFrom)):
                        imports.append(ast.unparse(node))
                    elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        start_l = node.lineno
                        end_l = getattr(node, "end_lineno", start_l + 30) or (start_l + 30)
                        block_text = "\n".join(lines[start_l - 1 : end_l])
                        blocks.append((start_l, block_text))
            except Exception:
                pass

        # If non-Python or ast.parse failed or no functions found, extract via Tree-Sitter
        if not blocks:
            try:
                from backend.analysis.tree_sitter_engine import normalize_language_id, _PARSERS, _init_tree_sitter
                norm_lang = normalize_language_id(language_id, file_path)
                _init_tree_sitter()
                if norm_lang and norm_lang in _PARSERS:
                    parser = _PARSERS[norm_lang]
                    tree = parser.parse(code.encode("utf-8"))
                    fn_types = {
                        "function_declaration", "method_declaration", "function_definition",
                        "method_definition", "arrow_function", "class_declaration"
                    }
                    def find_blocks(n):
                        if n.type in fn_types:
                            s = n.start_point[0] + 1
                            e = n.end_point[0] + 1
                            blocks.append((s, "\n".join(lines[s - 1 : e])))
                        for c in n.children:
                            find_blocks(c)
                    find_blocks(tree.root_node)
            except Exception:
                pass

        # Fallback to whole file slices if no structured function blocks found
        if not blocks:
            chunk_size = 150
            for i in range(0, total_lines, chunk_size):
                chunk = "\n".join(lines[i : i + chunk_size])
                blocks.append((i + 1, chunk))

        # Limit to top 5 blocks to bound latency
        blocks = blocks[:5]

        all_issues: List[DetectedIssue] = []
        for start_l, block_text in blocks:
            if len(block_text.strip()) < 15:
                continue
            block_issues = await self.scan_block(block_text, file_path, project_id, start_l, imports)
            all_issues.extend(block_issues)

        return all_issues

    async def scan_block(
        self,
        code_block: str,
        file_path: str,
        project_id: str,
        start_line: int,
        imports: List[str]
    ) -> List[DetectedIssue]:
        """Deep semantic analysis using the configured LLM provider."""
        if not code_block.strip():
            return []

        prompt = (
            "You are CodeGuardian's Deep Semantic Code Auditor.\n"
            "Analyze the following code block for subtle business-logic flaws, inverted boolean/comparison conditions, "
            "off-by-one boundary defects, null/None dereferences, race conditions, type errors, state corruption, or API contract violations.\n"
            "Only report REAL defects that will cause bugs or vulnerabilities. Do NOT report style nitpicks.\n\n"
            f"File: {file_path}\n"
            f"Starting Line: {start_line}\n"
            f"Active Imports: {', '.join(imports) if imports else 'None'}\n\n"
            f"Code Block:\n{code_block}\n\n"
            "Return JSON matching:\n"
            "{\n"
            '  "issues": [\n'
            "    {\n"
            '      "relative_line": 1,\n'
            '      "title": "Concise Bug Title",\n'
            '      "description": "Clear explanation of what fails and when",\n'
            '      "root_cause": "Exact root cause",\n'
            '      "category": "LOGIC_ERROR | RUNTIME_ERROR | SECURITY_ISSUE | BOUNDARY_ERROR | TYPE_ERROR | CONCURRENCY_ISSUE",\n'
            '      "severity": "ERROR | WARNING",\n'
            '      "confidence": "HIGH | MEDIUM"\n'
            "    }\n"
            "  ]\n"
            "}"
        )

        res = await self.execute(prompt, SemanticScanReply)
        raw_issues = res.get("issues", [])
        if not isinstance(raw_issues, list):
            return []

        detected: List[DetectedIssue] = []
        for item in raw_issues:
            if not isinstance(item, dict) or not item.get("title"):
                continue

            rel_line = int(item.get("relative_line", 1))
            abs_line = max(1, start_line + rel_line - 1)

            cat_str = item.get("category", "LOGIC_ERROR").upper()
            try:
                cat = BugCategory(cat_str)
            except ValueError:
                cat = BugCategory.LOGIC_ERROR

            sev_str = item.get("severity", "ERROR").upper()
            try:
                sev = SeverityLevel(sev_str)
            except ValueError:
                sev = SeverityLevel.ERROR

            conf_str = item.get("confidence", "HIGH").upper()
            try:
                conf = ConfidenceLevel(conf_str)
            except ValueError:
                conf = ConfidenceLevel.HIGH

            detected.append(
                DetectedIssue(
                    issue_id=f"cg-ai-{uuid.uuid4().hex[:8]}",
                    project_id=project_id,
                    location=IssueLocation(
                        file_path=file_path,
                        line_start=abs_line,
                        line_end=abs_line,
                        col_start=0,
                        col_end=80
                    ),
                    category=cat,
                    severity=sev,
                    confidence=conf,
                    title=item["title"],
                    description=item.get("description", item["title"]),
                    root_cause=item.get("root_cause", "Logical or semantic defect detected by AI auditor."),
                    source="AI_SEMANTIC",
                    evidence=None
                )
            )

        return detected
