"""CodeGuardian AI - Patch Applicator & Diff Formatter."""
from typing import Tuple


class CodePatcher:
    @staticmethod
    def _indent(line: str) -> str:
        return line[: len(line) - len(line.lstrip(" \t"))]

    @classmethod
    def apply_replacement(cls, full_code: str, original_snippet: str, replacement_snippet: str) -> Tuple[bool, str, str]:
        """Apply a replacement only when its source span has one unique match."""
        if not original_snippet:
            return False, full_code, "Original code snippet is empty"

        newline = "\r\n" if "\r\n" in full_code else "\n"
        source_lines = full_code.replace("\r\n", "\n").split("\n")
        original_lines = original_snippet.replace("\r\n", "\n").strip("\n").split("\n")
        replacement_lines = replacement_snippet.replace("\r\n", "\n").strip("\n").split("\n")
        meaningful = [line.strip() for line in original_lines if line.strip()]
        if not meaningful:
            return False, full_code, "Original code snippet is empty"

        # Preserve partial-line matching for single-line fixes, but still demand uniqueness.
        normalized_source = "\n".join(source_lines)
        normalized_original = original_snippet.replace("\r\n", "\n")
        if "\n" not in normalized_original.strip("\n"):
            exact_count = normalized_source.count(normalized_original)
            if exact_count == 1:
                updated = normalized_source.replace(normalized_original, replacement_snippet.replace("\r\n", "\n"), 1)
                return True, updated.replace("\n", newline), ""
            if exact_count > 1:
                return False, full_code, "Target snippet matches multiple source locations; provide a unique, wider code span"

        starts = []
        for i in range(len(source_lines) - len(original_lines) + 1):
            candidate = source_lines[i:i + len(original_lines)]
            if [line.strip() for line in candidate if line.strip()] == meaningful and len([line for line in candidate if line.strip()]) == len(meaningful):
                starts.append(i)
        if len(starts) > 1:
            return False, full_code, "Target snippet matches multiple source locations; provide a unique, wider code span"
        if not starts:
            return False, full_code, "Target snippet not found in source text"

        start = starts[0]
        target_indent = cls._indent(source_lines[start])
        non_empty_replacement = [line for line in replacement_lines if line.strip()]
        min_indent = min((len(cls._indent(line)) for line in non_empty_replacement), default=0)
        adjusted = [
            (target_indent + line[min_indent:]) if line.strip() else ""
            for line in replacement_lines
        ]
        updated_lines = source_lines[:start] + adjusted + source_lines[start + len(original_lines):]
        return True, "\n".join(updated_lines).replace("\n", newline), ""

    @classmethod
    def apply_patch_or_fixed(
        cls,
        source_code: str,
        original_snippet: str,
        replacement_snippet: str,
        fixed_code: str = "",
        enclosing_block: str = ""
    ) -> Tuple[bool, str, str]:
        """Apply a mapped snippet or mapped enclosing block; never replace the whole file implicitly."""
        if original_snippet and replacement_snippet:
            ok, updated, err = cls.apply_replacement(source_code, original_snippet, replacement_snippet)
            if ok:
                return True, updated, ""
            return False, source_code, err
        if enclosing_block and fixed_code:
            return cls.apply_replacement(source_code, enclosing_block, fixed_code)
        return False, source_code, "Unable to map patch or fixed code to source text"
