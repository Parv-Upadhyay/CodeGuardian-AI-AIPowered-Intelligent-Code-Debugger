"""CodeGuardian AI - OpenAI / Ollama / Groq Compatible Provider."""
import httpx
from typing import Dict, Any, Optional
from backend.providers.base import AIProvider
from backend.core.config import settings


class OpenAICompatibleProvider(AIProvider):
    def __init__(self, api_key: Optional[str] = None, base_url: str = "https://api.openai.com/v1", model: str = "gpt-4o-mini", provider_name: Optional[str] = None):
        self.api_key = api_key or settings.OPENAI_API_KEY
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.provider_name = provider_name or ("ollama" if "11434" in self.base_url else "openai")
        self.model_used: Optional[str] = None

    async def generate_completion(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.2,
        response_schema: Optional[Dict[str, Any]] = None
    ) -> str:
        if not self.api_key and "localhost" not in self.base_url:
            raise ValueError("OPENAI_API_KEY is not configured.")

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json"
        }
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt}
            ],
            "temperature": temperature,
            "response_format": (
                {"type": "json_schema", "json_schema": {"name": "agent_response", "schema": response_schema}}
                if response_schema and self.provider_name == "ollama"
                else {"type": "json_object"}
            )
        }

        try:
            async with httpx.AsyncClient(timeout=90.0) as client:
                resp = await client.post(f"{self.base_url}/chat/completions", headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()
                self.model_used = data.get("model") or self.model
                return data["choices"][0]["message"]["content"]
        except httpx.TimeoutException as exc:
            raise RuntimeError(f"{self._provider_name} request timed out. Check the connection or retry later.") from exc
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if self._provider_name == "ollama" and status == 404:
                raise RuntimeError(f"Ollama model '{self.model}' is unavailable. Pull or select an installed model.") from exc
            if status == 404:
                raise RuntimeError(f"{self._provider_name} model '{self.model}' is unavailable. Check the selected model name.") from exc
            if status == 429:
                raise RuntimeError(f"{self._provider_name} rate limit reached. Wait and retry.") from exc
            if status in (401, 403):
                raise ValueError(f"{self._provider_name} authentication failed (HTTP {status}); check the configured API key.") from exc
            raise RuntimeError(f"{self._provider_name} request failed with HTTP status {status}.") from exc

    @property
    def _provider_name(self) -> str:
        return self.provider_name
