"""CodeGuardian AI - Security, Path Sanitization, & Command Safety."""
from pathlib import Path
import re
from typing import Tuple


BLOCKED_COMMAND_PATTERNS = [
    r"\brm\s+-rf\b",
    r"\bformat\b",
    r"\bdel\s+/[sfq]\b",
    r"\brmdir\s+/[sq]\b",
    r"\bdrop\s+database\b",
    r"\bchmod\s+777\b",
    r"\bshutdown\b",
    r"\breboot\b",
    r"\bwget\b",
    r"\bcurl\b.*\|\s*(?:bash|sh|powershell)",
]


def is_safe_command(cmd: str) -> Tuple[bool, str]:
    """Validate that an execution command is not destructive or malicious."""
    lower_cmd = cmd.lower()
    for pattern in BLOCKED_COMMAND_PATTERNS:
        if re.search(pattern, lower_cmd):
            return False, f"Command contains blocked destructive pattern: {pattern}"
    return True, "Safe"


def sanitize_relative_path(base_dir: Path, target_path: str) -> Path:
    """Ensure path cannot escape the base directory (directory traversal protection)."""
    resolved_base = base_dir.resolve()
    target = (base_dir / target_path).resolve()
    if not str(target).startswith(str(resolved_base)):
        raise ValueError(f"Path traversal detected: {target_path} escapes {base_dir}")
    return target
