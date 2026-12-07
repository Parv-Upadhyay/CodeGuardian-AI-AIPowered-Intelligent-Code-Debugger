"""CodeGuardian AI - Google Gemini API Provider."""
import logging
import re
import httpx
from typing import Dict, Any, Optional
from backend.providers.base import AIProvider
from backend.core.config import settings

logger = logging.getLogger("codeguardian.gemini")


class GeminiAIProvider(AIProvider):
    DEFAULT_FALLBACK_MODELS = [
        "gemini-4-hydrogen",
        "gemini-4-neon",
        "gemini-3.5-flash-lite",
        "gemini-2.5-flash",
    ]

    def __init__(self, api_key: Optional[str] = None, model: Optional[str] = None):
        self.api_key = settings.GEMINI_API_KEY if api_key is None else api_key
        self.model = model or settings.GEMINI_MODEL or "gemini-3.5-flash-lite"
        self.timeout = 60.0
        self.model_used: Optional[str] = None

    async def generate_completion(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.2,
        response_schema: Optional[Dict[str, Any]] = None
    ) -> str:
        if not self.api_key:
            raise ValueError("GEMINI_API_KEY is not configured.")

        # Try configured model first, then current Gemini fallback models on 400/404
        models_to_try = [self.model]
        for fallback_model in self.DEFAULT_FALLBACK_MODELS:
            if fallback_model not in models_to_try:
                models_to_try.append(fallback_model)

        last_error = None
        for model_name in models_to_try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
            payload = {
                "system_instruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"parts": [{"text": user_prompt}]}],
                "generationConfig": {
                    "temperature": temperature,
                    "responseMimeType": "application/json"
                }
            }
            if response_schema:
                payload["generationConfig"]["responseJsonSchema"] = response_schema

            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    resp = await client.post(url, headers={"x-goog-api-key": self.api_key}, json=payload)
                    resp.raise_for_status()
                    data = resp.json()
                    raw_text = data["candidates"][0]["content"]["parts"][0]["text"]

                    # Strip markdown code fences if Gemini wraps JSON in ```json ... ```
                    cleaned = re.sub(r"^```(?:json)?\s*", "", raw_text.strip(), flags=re.MULTILINE)
                    cleaned = re.sub(r"\s*```$", "", cleaned.strip(), flags=re.MULTILINE)
                    self.model_used = model_name
                    return cleaned
            except httpx.HTTPStatusError as e:
                last_error = e
                status_code = e.response.status_code
                logger.warning("Gemini model '%s' failed with HTTP status %s", model_name, status_code)
                if status_code in (400, 404):
                    continue  # try next model
                elif status_code in (401, 403):
                    raise ValueError(
                        f"Gemini API Authentication Failed (HTTP {status_code}): Invalid or unauthorized GEMINI_API_KEY. "
                        f"Please verify your API key in .env or switch to CODEGUARDIAN_AI_PROVIDER=mock for offline evaluation."
                    ) from e
                elif status_code == 429:
                    raise RuntimeError(
                        f"Gemini API Rate Limit Exceeded (HTTP 429). Please wait before retrying or check your quota limits."
                    ) from e
                else:
                    raise RuntimeError(f"Gemini API request failed with HTTP status {status_code}.") from e
            except httpx.TimeoutException as e:
                raise RuntimeError("Gemini request timed out. Check the connection or retry later.") from e
            except Exception as e:
                last_error = e
                logger.warning("Gemini request failed for model '%s' (%s)", model_name, type(e).__name__)
                raise RuntimeError(f"Gemini connection failed for model '{model_name}'. Check connectivity and retry.") from e

        raise RuntimeError(f"Configured Gemini model and fallback models were unavailable (last HTTP status: {getattr(getattr(last_error, 'response', None), 'status_code', 'unknown')}).")
