"""CodeGuardian AI - Application Configuration & Settings."""
import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent.parent


class Settings:
    BASE_DIR: Path = BASE_DIR
    PROJECT_NAME: str = "CodeGuardian AI"
    VERSION: str = "1.1.3"
    API_V1_PREFIX: str = "/api/v1"
    
    # Server Host & Port
    HOST: str = os.getenv("CODEGUARDIAN_HOST", "127.0.0.1")
    PORT: int = int(os.getenv("CODEGUARDIAN_PORT", "8000"))
    
    # Database
    DATABASE_PATH: Path = BASE_DIR / "codeguardian.db"
    DATABASE_URL: str = os.getenv(
        "CODEGUARDIAN_DATABASE_URL", 
        f"sqlite+aiosqlite:///{DATABASE_PATH.as_posix()}"
    )
    
    # AI Provider Settings (Swappable: auto, mock, local, local_finetuned, gemini, openai, anthropic, ollama, groq)
    # Mock is used only when explicitly selected with CODEGUARDIAN_AI_PROVIDER=mock.
    AI_PROVIDER: str = os.getenv("CODEGUARDIAN_AI_PROVIDER", "unconfigured")
    CONNECTIVITY_TIMEOUT_SECONDS: float = float(os.getenv("CODEGUARDIAN_CONNECTIVITY_TIMEOUT", "1.5"))
    CONNECTIVITY_CACHE_TTL_SECONDS: float = float(os.getenv("CODEGUARDIAN_CONNECTIVITY_CACHE_TTL", "15.0"))
    GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "")
    GEMINI_MODEL: str = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    OPENAI_API_KEY: str = os.getenv("OPENAI_API_KEY", "")
    OPENAI_BASE_URL: str = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    OPENAI_MODEL: str = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    ANTHROPIC_API_KEY: str = os.getenv("ANTHROPIC_API_KEY", "")
    ANTHROPIC_MODEL: str = os.getenv("ANTHROPIC_MODEL", "claude-3-5-sonnet-20241022")
    OLLAMA_BASE_URL: str = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
    OLLAMA_MODEL: str = os.getenv("OLLAMA_MODEL", "qwen3.8:27b")

    # Custom Fine-Tuned Local Weights (`models/` PEFT LoRA or GGUF)
    LOCAL_MODEL_PATH: str = os.getenv("CODEGUARDIAN_LOCAL_MODEL_PATH", "")
    LOCAL_BASE_MODEL: str = os.getenv("CODEGUARDIAN_LOCAL_BASE_MODEL", "")
    LOCAL_MAX_NEW_TOKENS: int = int(os.getenv("CODEGUARDIAN_LOCAL_MAX_TOKENS", "1024"))
    LOCAL_CONTEXT_WINDOW: int = int(os.getenv("CODEGUARDIAN_LOCAL_CTX", "4096"))
    
    # Agent & Loop Constraints
    MAX_REPAIR_ITERATIONS: int = int(os.getenv("CODEGUARDIAN_MAX_ITERATIONS", "2"))
    EXECUTION_TIMEOUT_SECONDS: int = int(os.getenv("CODEGUARDIAN_EXEC_TIMEOUT", "30"))
    
    # Sandboxing directory
    SANDBOX_DIR: Path = BASE_DIR / ".codeguardian_sandbox"

    # Centralized custom rule pack
    CUSTOM_RULES_PATH: str = os.getenv(
        "CODEGUARDIAN_CUSTOM_RULES_PATH",
        str(BASE_DIR / "backend" / "rules" / "custom_rules.json")
    )


settings = Settings()
settings.SANDBOX_DIR.mkdir(parents=True, exist_ok=True)
