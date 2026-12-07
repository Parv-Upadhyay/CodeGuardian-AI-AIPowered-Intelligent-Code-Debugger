"""CodeGuardian AI - AI Provider Abstraction Interface."""
from abc import ABC, abstractmethod
from typing import Dict, Any, Optional


class AIProvider(ABC):
    @abstractmethod
    async def generate_completion(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.2,
        response_schema: Optional[Dict[str, Any]] = None
    ) -> str:
        """Generate a response from the underlying LLM provider."""
        pass
