"""CodeGuardian AI - Centralized Custom Rule-Pack Loader & Evaluator.

Loads declarative rules and fix hints from `backend/rules/custom_rules.json`
(or `CODEGUARDIAN_CUSTOM_RULES_PATH`), safely falls back on missing or invalid files,
auto-reloads when the rule file changes on disk, evaluates source code across
supported languages, and feeds matching `fix_hint` / rewrite templates into fix synthesis.
"""
from dataclasses import dataclass, field
import difflib
import json
import logging
from pathlib import Path
import re
from typing import Any, Dict, List, Optional
import uuid

from backend.core.config import settings
from shared.schemas.models import DetectedIssue, IssueLocation, FixGuidance
from shared.taxonomy.categories import BugCategory, ConfidenceLevel, SeverityLevel

logger = logging.getLogger("codeguardian.rules")

DEFAULT_RULES_PATH = settings.BASE_DIR / "backend" / "rules" / "custom_rules.json"


def _resolve_enum(enum_cls, raw_val: Any, default_val):
    if raw_val is None:
        return default_val
    key = str(raw_val).strip().upper()
    for member in enum_cls:
        if member.name == key or member.value.upper() == key:
            return member
    return default_val


def _is_comment_line(stripped: str, norm_lang: Optional[str]) -> bool:
    if not stripped:
        return True
    if norm_lang == "python":
        return stripped.startswith("#")
    return (
        stripped.startswith("//")
        or stripped.startswith("/*")
        or stripped.startswith("*")
        or stripped.startswith("#")
    )


def _expand_replacement(template: str, match: re.Match) -> str:
    """Expand ${group_name} and ${1} placeholders safely against a regex match."""
    def _replace_token(token_match: re.Match) -> str:
        key = token_match.group(1)
        try:
            if key.isdigit():
                val = match.group(int(key))
            else:
                val = match.group(key)
            return "" if val is None else str(val)
        except IndexError:
            return token_match.group(0)

    return re.sub(r"\$\{([A-Za-z0-9_]+)\}", _replace_token, template)


@dataclass
class CustomRule:
    id: str
    name: str
    description: str
    severity: SeverityLevel = SeverityLevel.WARNING
    category: BugCategory = BugCategory.CODE_QUALITY
    confidence: ConfidenceLevel = ConfidenceLevel.MEDIUM
    languages: List[str] = field(default_factory=lambda: ["*"])
    pattern_type: str = "regex"  # "regex" | "substring"
    pattern: str = ""
    fix_hint: str = ""
    fix_guidance: Optional[FixGuidance] = None
    rewrite_replacement: Optional[str] = None
    case_sensitive: bool = True
    match_comments: bool = False
    enabled: bool = True
    compiled_pattern: Optional[re.Pattern] = field(default=None, repr=False)

    def matches_language(self, norm_lang: Optional[str]) -> bool:
        if "*" in self.languages or "all" in self.languages:
            return True
        if not norm_lang:
            return False
        lang_lower = norm_lang.lower()
        return lang_lower in self.languages or (lang_lower == "c" and "cpp" in self.languages)


class RulePackLoader:
    """Thread-safe / stateless-per-call rule loader with mtime auto-reload and safe fallback."""

    def __init__(self, rules_path: Optional[Path] = None):
        configured = getattr(settings, "CUSTOM_RULES_PATH", "") or ""
        if rules_path is not None:
            self._rules_path = Path(rules_path)
        elif configured.strip():
            self._rules_path = Path(configured.strip())
        else:
            self._rules_path = DEFAULT_RULES_PATH

        self._rules: List[CustomRule] = []
        self._last_mtime_ns: Optional[int] = None
        self._loaded: bool = False
        self._last_error: Optional[str] = None

    @property
    def rules_path(self) -> Path:
        return self._rules_path

    @property
    def last_error(self) -> Optional[str]:
        return self._last_error

    def set_rules_path(self, rules_path: Path) -> List[CustomRule]:
        self._rules_path = Path(rules_path)
        self._last_mtime_ns = None
        self._loaded = False
        return self.load(force=True)

    def load(self, force: bool = False) -> List[CustomRule]:
        """Load rules from disk, automatically preserving resilience on missing/invalid files."""
        path = self._rules_path
        if not path.exists():
            if not self._loaded or force:
                logger.warning("Custom rule pack not found at '%s'; continuing with 0 custom rules.", path)
            self._rules = []
            self._last_mtime_ns = None
            self._loaded = True
            self._last_error = f"Rule file not found: {path}"
            return self._rules

        try:
            stat = path.stat()
            if not force and self._loaded and self._last_mtime_ns == stat.st_mtime_ns:
                return self._rules
        except OSError as exc:
            logger.warning("Unable to stat custom rule pack '%s': %s", path, exc)
            self._last_error = str(exc)
            return self._rules

        try:
            raw_text = path.read_text(encoding="utf-8")
            suffix = path.suffix.lower()
            if suffix in (".yaml", ".yml"):
                try:
                    import yaml  # type: ignore
                except ImportError:
                    msg = f"PyYAML is not installed to read '{path.name}'; use JSON or install pyyaml."
                    logger.warning(msg)
                    self._last_error = msg
                    self._loaded = True
                    return self._rules
                data = yaml.safe_load(raw_text)
            else:
                data = json.loads(raw_text)
        except Exception as exc:
            msg = f"Failed to parse custom rule pack '{path}': {exc}"
            logger.warning("%s (using safe fallback)", msg)
            self._last_error = msg
            self._loaded = True
            return self._rules

        raw_rules: Any
        if isinstance(data, dict):
            raw_rules = data.get("rules", [])
        elif isinstance(data, list):
            raw_rules = data
        else:
            msg = f"Invalid root structure in '{path}': expected JSON object with 'rules' array or list."
            logger.warning("%s (using safe fallback)", msg)
            self._last_error = msg
            self._loaded = True
            return self._rules

        if not isinstance(raw_rules, list):
            msg = f"Invalid 'rules' field in '{path}': expected a list."
            logger.warning("%s (using safe fallback)", msg)
            self._last_error = msg
            self._loaded = True
            return self._rules

        parsed: List[CustomRule] = []
        for idx, entry in enumerate(raw_rules):
            if not isinstance(entry, dict):
                logger.warning("Skipping non-object custom rule entry at index %d in '%s'.", idx, path)
                continue
            rule = self._parse_rule(entry, idx, path)
            if rule is not None:
                parsed.append(rule)

        self._rules = parsed
        self._last_mtime_ns = stat.st_mtime_ns
        self._loaded = True
        self._last_error = None
        enabled_count = sum(1 for r in parsed if r.enabled)
        logger.info("Loaded %d custom rule(s) (%d enabled) from '%s'.", len(parsed), enabled_count, path)
        return self._rules

    def _parse_rule(self, entry: Dict[str, Any], idx: int, path: Path) -> Optional[CustomRule]:
        rule_id = str(entry.get("id") or f"CUSTOM-RULE-{idx + 1}").strip()
        name = str(entry.get("name") or entry.get("title") or rule_id).strip()
        description = str(entry.get("description") or name).strip()
        pattern = entry.get("pattern")
        if not isinstance(pattern, str) or not pattern:
            logger.warning("Skipping custom rule '%s' in '%s': missing or empty 'pattern'.", rule_id, path)
            return None

        pattern_type = str(entry.get("pattern_type") or entry.get("match_type") or "regex").strip().lower()
        if pattern_type not in ("regex", "substring"):
            logger.warning("Custom rule '%s' uses unknown pattern_type '%s'; defaulting to 'regex'.", rule_id, pattern_type)
            pattern_type = "regex"

        raw_langs = entry.get("languages", ["*"])
        if isinstance(raw_langs, str):
            languages = [raw_langs.strip().lower()]
        elif isinstance(raw_langs, list):
            languages = [str(x).strip().lower() for x in raw_langs if str(x).strip()]
        else:
            languages = ["*"]
        if not languages:
            languages = ["*"]

        case_sensitive = bool(entry.get("case_sensitive", True))
        match_comments = bool(entry.get("match_comments", False))
        enabled = bool(entry.get("enabled", True))
        fix_hint = str(entry.get("fix_hint") or entry.get("hint") or "").strip()
        raw_guidance = entry.get("fix_guidance")
        try:
            fix_guidance = FixGuidance.model_validate(raw_guidance) if isinstance(raw_guidance, dict) else None
        except Exception:
            logger.warning("Ignoring incomplete fix_guidance for custom rule '%s'.", rule_id)
            fix_guidance = None

        rewrite_replacement: Optional[str] = None
        rewrite_obj = entry.get("rewrite")
        if isinstance(rewrite_obj, dict) and isinstance(rewrite_obj.get("replacement"), str):
            rewrite_replacement = rewrite_obj["replacement"]
        elif isinstance(entry.get("replacement"), str):
            rewrite_replacement = entry["replacement"]

        compiled: Optional[re.Pattern] = None
        if pattern_type == "regex":
            flags = 0 if case_sensitive else re.IGNORECASE
            try:
                compiled = re.compile(pattern, flags)
            except re.error as exc:
                logger.warning("Skipping custom rule '%s' due to invalid regex '%s': %s", rule_id, pattern, exc)
                return None

        return CustomRule(
            id=rule_id,
            name=name,
            description=description,
            severity=_resolve_enum(SeverityLevel, entry.get("severity"), SeverityLevel.WARNING),
            category=_resolve_enum(BugCategory, entry.get("category"), BugCategory.CODE_QUALITY),
            confidence=_resolve_enum(ConfidenceLevel, entry.get("confidence"), ConfidenceLevel.MEDIUM),
            languages=languages,
            pattern_type=pattern_type,
            pattern=pattern,
            fix_hint=fix_hint,
            fix_guidance=fix_guidance,
            rewrite_replacement=rewrite_replacement,
            case_sensitive=case_sensitive,
            match_comments=match_comments,
            enabled=enabled,
            compiled_pattern=compiled,
        )

    def get_rules(self, include_disabled: bool = False) -> List[CustomRule]:
        rules = self.load()
        if include_disabled:
            return list(rules)
        return [r for r in rules if r.enabled]

    def evaluate(
        self,
        code: str,
        file_path: str,
        project_id: str,
        language_id: Optional[str] = None,
    ) -> List[DetectedIssue]:
        """Run all enabled custom rules matching the file language and return DetectedIssue list."""
        rules = self.get_rules(include_disabled=False)
        if not rules or not code:
            return []

        from backend.analysis.tree_sitter_engine import normalize_language_id

        norm_lang = normalize_language_id(language_id, file_path)
        active_rules = [r for r in rules if r.matches_language(norm_lang)]
        if not active_rules:
            return []

        issues: List[DetectedIssue] = []
        lines = code.splitlines()

        for idx, line in enumerate(lines, start=1):
            stripped = line.strip()
            if not stripped:
                continue
            is_comment = _is_comment_line(stripped, norm_lang)

            for rule in active_rules:
                if is_comment and not rule.match_comments:
                    continue

                match_span = self._match_line(rule, line)
                if match_span is None:
                    continue

                col_start, col_end = match_span
                root_cause = f"[{rule.id}] {rule.description}"
                issues.append(
                    DetectedIssue(
                        issue_id=f"cg-rule-{uuid.uuid4().hex[:8]}",
                        project_id=project_id,
                        location=IssueLocation(
                            file_path=file_path,
                            line_start=idx,
                            line_end=idx,
                            col_start=col_start,
                            col_end=col_end,
                        ),
                        category=rule.category,
                        severity=rule.severity,
                        confidence=rule.confidence,
                        title=rule.name,
                        description=rule.description,
                        root_cause=root_cause,
                        source="CUSTOM_RULE",
                        evidence=stripped,
                        rule_id=rule.id,
                        fix_hint=rule.fix_hint or None,
                        fix_guidance=rule.fix_guidance,
                    )
                )

        return issues

    def _match_line(self, rule: CustomRule, line: str) -> Optional[tuple[int, int]]:
        if rule.pattern_type == "substring":
            haystack = line if rule.case_sensitive else line.lower()
            needle = rule.pattern if rule.case_sensitive else rule.pattern.lower()
            pos = haystack.find(needle)
            if pos == -1:
                return None
            return pos, pos + len(rule.pattern)

        if rule.compiled_pattern is not None:
            m = rule.compiled_pattern.search(line)
            if m:
                return m.start(), m.end()
        return None

    def find_rule_by_id(self, rule_id: Optional[str]) -> Optional[CustomRule]:
        if not rule_id:
            return None
        target = rule_id.strip().lower()
        for rule in self.get_rules(include_disabled=True):
            if rule.id.lower() == target:
                return rule
        return None

    def find_matching_rule_for_issue(
        self,
        issue: DetectedIssue,
        source_code: str = "",
    ) -> Optional[CustomRule]:
        """Resolve custom rule metadata for an issue (works even when loaded from SQLite)."""
        by_id = self.find_rule_by_id(getattr(issue, "rule_id", None))
        if by_id:
            return by_id

        # Also extract [RULE-ID] prefix from root_cause if saved in DB
        if issue.root_cause:
            m = re.match(r"^\[([A-Za-z0-9_.\-]+)\]", issue.root_cause.strip())
            if m:
                matched = self.find_rule_by_id(m.group(1))
                if matched:
                    return matched

        title_lower = (issue.title or "").strip().lower()
        for rule in self.get_rules(include_disabled=True):
            if rule.name.strip().lower() == title_lower:
                return rule

        # Last-resort pattern match on target line
        if source_code and issue.location and issue.location.line_start:
            lines = source_code.splitlines()
            line_idx = issue.location.line_start - 1
            if 0 <= line_idx < len(lines):
                target_line = lines[line_idx]
                for rule in self.get_rules(include_disabled=False):
                    if self._match_line(rule, target_line) is not None:
                        return rule

        return None

    def build_rewrite_suggestion(
        self,
        rule: CustomRule,
        source_code: str,
        target_line: int,
        file_path: str = "file",
    ) -> Optional[Dict[str, str]]:
        """Apply a rule's declarative rewrite template to the target line if possible."""
        if not rule or rule.rewrite_replacement is None or not source_code:
            return None

        lines = source_code.splitlines()
        line_idx = max(0, min(target_line - 1, len(lines) - 1)) if lines else -1
        if line_idx < 0:
            return None

        orig_line = lines[line_idx]
        new_line: Optional[str] = None

        if rule.pattern_type == "substring":
            if rule.case_sensitive and rule.pattern in orig_line:
                new_line = orig_line.replace(rule.pattern, rule.rewrite_replacement, 1)
            elif not rule.case_sensitive:
                m = re.search(re.escape(rule.pattern), orig_line, flags=re.IGNORECASE)
                if m:
                    new_line = orig_line[: m.start()] + rule.rewrite_replacement + orig_line[m.end() :]
        elif rule.compiled_pattern is not None:
            m = rule.compiled_pattern.search(orig_line)
            if m:
                replaced_span = _expand_replacement(rule.rewrite_replacement, m)
                new_line = orig_line[: m.start()] + replaced_span + orig_line[m.end() :]

        if new_line is None or new_line == orig_line:
            return None

        patched_lines = list(lines)
        patched_lines[line_idx] = new_line
        fixed_code = "\n".join(patched_lines)
        if source_code.endswith("\n"):
            fixed_code += "\n"

        name = Path(file_path).name if file_path else "source"
        diff_lines = list(
            difflib.unified_diff(
                [orig_line],
                [new_line],
                fromfile=f"a/{name}",
                tofile=f"b/{name}",
                lineterm="",
            )
        )
        return {
            "original_code": orig_line,
            "replacement_code": new_line,
            "fixed_code": fixed_code,
            "diff_patch": "\n".join(diff_lines),
        }


# Singleton rule loader initialized automatically on module import and refreshed on startup/edits
rule_loader = RulePackLoader()
