"""CodeGuardian AI - Isolated Sandbox & Shadow Workspace Engine."""
import shutil
import tempfile
from pathlib import Path
from backend.core.config import settings


class SandboxEnvironment:
    def __init__(self, source_file: str, source_code: str):
        self.source_file_name = Path(source_file).name
        self.source_code = source_code
        self.temp_dir: Path = None

    def __enter__(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="cg_sandbox_", dir=settings.SANDBOX_DIR))
        target_file = self.temp_dir / self.source_file_name
        target_file.write_text(self.source_code, encoding="utf-8")
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self.temp_dir and self.temp_dir.exists():
            shutil.rmtree(self.temp_dir, ignore_errors=True)

    def write_file(self, rel_name: str, content: str) -> Path:
        p = self.temp_dir / rel_name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return p

    def read_file(self, rel_name: str) -> str:
        p = self.temp_dir / rel_name
        if p.exists():
            return p.read_text(encoding="utf-8")
        return ""
