"""Base agent with strict structured reply validation."""
import json
import logging
import re
from typing import Any, Dict, Type

from pydantic import BaseModel, ValidationError

from backend.providers.base import AIProvider

logger = logging.getLogger("codeguardian.agents")


class AgentReplyValidationError(ValueError):
    """Raised when an agent returns an invalid structured reply twice."""


class BaseAgent:
    def __init__(self, provider: AIProvider, role_description: str):
        self.provider = provider
        self.role_description = role_description

    async def execute(self, prompt: str, response_model: Type[BaseModel]) -> Dict[str, Any]:
        schema = response_model.model_json_schema()
        system_prompt = (
            f"You are CodeGuardian's {self.role_description}.\n"
            "Respond only with one JSON object that conforms exactly to the supplied schema."
        )
        retry_prompt = prompt
        last_error = "invalid JSON"
        for attempt in range(2):
            response_text = await self.provider.generate_completion(
                system_prompt, retry_prompt, response_schema=schema
            )
            cleaned = response_text.strip()
            cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.MULTILINE)
            cleaned = re.sub(r"\s*```$", "", cleaned, flags=re.MULTILINE).strip()
            start, end = cleaned.find("{"), cleaned.rfind("}")
            if start >= 0 and end >= start:
                cleaned = cleaned[start:end + 1]
            try:
                parsed = json.loads(cleaned)
                validated = response_model.model_validate(parsed)
                return validated.model_dump(mode="json", exclude_unset=True)
            except (json.JSONDecodeError, ValidationError, TypeError, ValueError) as exc:
                last_error = str(exc).splitlines()[0][:240] or "invalid JSON"
                if attempt == 0:
                    retry_prompt = (
                        f"{prompt}\n\nYour previous response failed schema validation ({last_error}). "
                        "Return a corrected JSON object that strictly matches the provided schema."
                    )
        raise AgentReplyValidationError(
            f"{self.role_description} returned an invalid response after one retry: {last_error}"
        )
