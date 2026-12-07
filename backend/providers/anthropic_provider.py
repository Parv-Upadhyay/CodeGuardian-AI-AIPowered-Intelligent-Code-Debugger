"""CodeGuardian AI - Anthropic Claude API Provider."""
import httpx
from typing import Dict, Any, Optional
from backend.providers.base import AIProvider
from backend.core.config import settings


class AnthropicProvider(AIProvider):
    def __init__(self, api_key: Optional[str] = None, model: Optional[str] = None):
        self.api_key = api_key or settings.ANTHROPIC_API_KEY
        self.model = model or settings.ANTHROPIC_MODEL or "claude-3-5-sonnet-20241022"
        self.url = "https://api.anthropic.com/v1/messages"

    async def generate_completion(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.2,
        response_schema: Optional[Dict[str, Any]] = None
    ) -> str:
        if not self.api_key:
            raise ValueError("ANTHROPIC_API_KEY is not configured.")

        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json"
        }
        payload = {
            "model": self.model,
            "max_tokens": 4096,
            "temperature": temperature,
            "system": system_prompt,
            "messages": [
                {"role": "user", "content": user_prompt}
            ]
        }

        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                resp = await client.post(self.url, headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()
                return data["content"][0]["text"]
        except httpx.TimeoutException as exc:
            raise RuntimeError("Anthropic request timed out. Check the connection or retry later.") from exc
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if status == 404:
                raise RuntimeError(f"Anthropic model '{self.model}' is unavailable. Check the selected model name.") from exc
            if status == 429:
                raise RuntimeError("Anthropic rate limit reached. Wait and retry.") from exc
            if status in (401, 403):
                raise ValueError(f"Anthropic authentication failed (HTTP {status}); check the configured API key.") from exc
            raise RuntimeError(f"Anthropic request failed with HTTP status {status}.") from exc
