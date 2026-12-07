import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from pydantic import BaseModel

from backend.agents.base import BaseAgent
from backend.providers.gemini_provider import GeminiAIProvider
from backend.providers.openai_provider import OpenAICompatibleProvider
from backend.providers.anthropic_provider import AnthropicProvider
from backend.providers.factory import get_ai_provider
from backend.core.config import settings


class Reply(BaseModel):
    answer: str


class FakeProvider:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.schemas = []

    async def generate_completion(self, system_prompt, user_prompt, temperature=0.2, response_schema=None):
        self.schemas.append(response_schema)
        return next(self.replies)


def test_agent_validates_reply_and_retries_invalid_once():
    provider = FakeProvider(['{"answer": 3}', '{"answer":"ok"}'])
    result = asyncio.run(BaseAgent(provider, "test").execute("prompt", Reply))
    assert result == {"answer": "ok"}
    assert len(provider.schemas) == 2
    assert provider.schemas[0]["properties"]["answer"]["type"] == "string"


def test_agent_reports_second_invalid_reply():
    provider = FakeProvider(['{}', '{"answer":3}'])
    with pytest.raises(ValueError, match="invalid"):
        asyncio.run(BaseAgent(provider, "test").execute("prompt", Reply))
    assert len(provider.schemas) == 2


def test_gemini_uses_header_schema_and_reports_fallback_model(monkeypatch):
    calls = []

    class Response:
        def __init__(self, status, body):
            self.status_code = status
            self._body = body
            self.text = "provider error"
        def raise_for_status(self):
            if self.status_code >= 400:
                request = httpx.Request("POST", "https://example.invalid")
                response = httpx.Response(self.status_code, request=request, text=self.text)
                raise httpx.HTTPStatusError("bad", request=request, response=response)
        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": '{"ok":true}'}]}}]}

    class Client:
        def __init__(self, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def post(self, url, **kwargs):
            calls.append((url, kwargs))
            return Response(404 if len(calls) == 1 else 200, {})

    monkeypatch.setattr("backend.providers.gemini_provider.httpx.AsyncClient", Client)
    provider = GeminiAIProvider(api_key="secret-key", model="configured")
    asyncio.run(provider.generate_completion("s", "u", response_schema={"type": "object"}))
    assert "secret-key" not in calls[0][0]
    assert calls[0][1]["headers"]["x-goog-api-key"] == "secret-key"
    assert calls[0][1]["json"]["generationConfig"]["responseJsonSchema"] == {"type": "object"}
    assert provider.model_used == provider.DEFAULT_FALLBACK_MODELS[0]


def test_ollama_receives_json_schema(monkeypatch):
    captured = {}
    class Response:
        def raise_for_status(self): pass
        def json(self): return {"choices": [{"message": {"content": '{"ok":true}'}}]}
    class Client:
        def __init__(self, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def post(self, url, **kwargs):
            captured.update(kwargs)
            return Response()
    monkeypatch.setattr("backend.providers.openai_provider.httpx.AsyncClient", Client)
    provider = OpenAICompatibleProvider(api_key="ollama", base_url="http://localhost:11434/v1", model="local-test")
    asyncio.run(provider.generate_completion("s", "u", response_schema={"type": "object"}))
    assert captured["json"]["response_format"]["type"] == "json_schema"
    assert captured["json"]["response_format"]["json_schema"]["schema"] == {"type": "object"}


def test_provider_factory_does_not_select_mock_unless_explicit(monkeypatch):
    monkeypatch.setattr(settings, "AI_PROVIDER", "auto")
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "configured")
    provider = get_ai_provider()
    assert provider.__class__.__name__ != "MockAIProvider"
    monkeypatch.setattr(settings, "AI_PROVIDER", "mock")
    assert get_ai_provider().__class__.__name__ == "MockAIProvider"


def test_gemini_missing_key_and_rate_limit_are_clear_and_secret_free(monkeypatch):
    with pytest.raises(ValueError, match="GEMINI_API_KEY is not configured"):
        asyncio.run(GeminiAIProvider(api_key="").generate_completion("s", "u"))

    class LimitedResponse:
        status_code = 429
        text = "rate limited"
        def raise_for_status(self):
            request = httpx.Request("POST", "https://example.invalid")
            raise httpx.HTTPStatusError("limited", request=request, response=httpx.Response(429, request=request))
    class Client:
        def __init__(self, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def post(self, *args, **kwargs): return LimitedResponse()
    monkeypatch.setattr("backend.providers.gemini_provider.httpx.AsyncClient", Client)
    with pytest.raises(RuntimeError, match="Rate Limit Exceeded") as raised:
        asyncio.run(GeminiAIProvider(api_key="secret-key").generate_completion("s", "u"))
    assert "secret-key" not in str(raised.value)


def test_gemini_timeout_and_missing_models_have_clear_errors(monkeypatch):
    class TimeoutClient:
        def __init__(self, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def post(self, *args, **kwargs): raise httpx.ReadTimeout("timeout")
    monkeypatch.setattr("backend.providers.gemini_provider.httpx.AsyncClient", TimeoutClient)
    with pytest.raises(RuntimeError, match="timed out"):
        asyncio.run(GeminiAIProvider(api_key="secret-key").generate_completion("s", "u"))

    class MissingModelResponse:
        def raise_for_status(self):
            request = httpx.Request("POST", "https://example.invalid")
            raise httpx.HTTPStatusError("missing", request=request, response=httpx.Response(404, request=request))
    class MissingModelClient:
        def __init__(self, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def post(self, *args, **kwargs): return MissingModelResponse()
    monkeypatch.setattr("backend.providers.openai_provider.httpx.AsyncClient", MissingModelClient)
    provider = OpenAICompatibleProvider(api_key="ollama", base_url="http://localhost:11434/v1", model="missing-model")
    with pytest.raises(RuntimeError, match="Ollama model 'missing-model' is unavailable"):
        asyncio.run(provider.generate_completion("s", "u"))


@pytest.mark.parametrize(
    "status,expected",
    [(404, "Anthropic model 'selected-model' is unavailable"), (429, "Anthropic rate limit reached")],
)
def test_anthropic_reports_missing_model_and_rate_limit(monkeypatch, status, expected):
    class Response:
        def raise_for_status(self):
            request = httpx.Request("POST", "https://example.invalid")
            raise httpx.HTTPStatusError("failed", request=request, response=httpx.Response(status, request=request))
    class Client:
        def __init__(self, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def post(self, *args, **kwargs): return Response()
    monkeypatch.setattr("backend.providers.anthropic_provider.httpx.AsyncClient", Client)
    provider = AnthropicProvider(api_key="fake-key", model="selected-model")
    with pytest.raises(RuntimeError, match=expected):
        asyncio.run(provider.generate_completion("s", "u"))


def test_deep_scan_failure_keeps_static_findings(monkeypatch):
    from backend.api.v1 import analyze as analyze_api
    from shared.schemas.models import AnalysisRequest, DetectedIssue, IssueLocation
    from shared.taxonomy.categories import BugCategory, ConfidenceLevel, SeverityLevel

    issue = DetectedIssue(
        issue_id="static-issue", project_id="project",
        location=IssueLocation(file_path="sample.py", line_start=1, line_end=1),
        category=BugCategory.RUNTIME_ERROR, severity=SeverityLevel.ERROR,
        confidence=ConfidenceLevel.HIGH, title="Static finding", description="Found statically",
    )
    monkeypatch.setattr(analyze_api.StaticAnalysisEngine, "analyze", lambda *args, **kwargs: [issue])
    async def no_op(*args, **kwargs): return None
    async def adaptation(*args, **kwargs): return {"suppressed_titles": []}
    async def no_save(*args, **kwargs): return None
    monkeypatch.setattr(analyze_api, "get_or_create_project", no_op)
    monkeypatch.setattr(analyze_api, "resolve_missing_issues", no_op)
    monkeypatch.setattr(analyze_api, "get_feedback_adaptation_rules", adaptation)
    monkeypatch.setattr(analyze_api, "save_issue", no_save)
    monkeypatch.setattr("backend.providers.factory.get_ai_provider", lambda: (_ for _ in ()).throw(ValueError("missing key")))

    response = asyncio.run(analyze_api.analyze_code(
        AnalysisRequest(project_id="project", file_path="sample.py", code="x = 1", deep_scan=True),
        object(),
    ))
    assert len(response.issues) == 1
    assert response.issues[0].title == "Static finding"
    assert response.deep_scan_status == "failed"
    assert "missing key" in response.deep_scan_reason


def test_deep_scan_provider_failure_returns_static_response_with_backend_version(monkeypatch):
    from backend.api.v1 import analyze as analyze_api
    from backend.agents.semantic_analyzer import SemanticAnalyzerAgent
    from shared.schemas.models import AnalysisRequest

    from shared.schemas.models import DetectedIssue, IssueLocation
    from shared.taxonomy.categories import BugCategory, ConfidenceLevel, SeverityLevel

    static_issue = DetectedIssue(
        issue_id="static-issue", project_id="project",
        location=IssueLocation(file_path="average.py", line_start=1, line_end=1),
        category=BugCategory.LOGIC_ERROR, severity=SeverityLevel.WARNING,
        confidence=ConfidenceLevel.HIGH, title="Static finding", description="Retain this result",
    )
    monkeypatch.setattr(analyze_api.StaticAnalysisEngine, "analyze", lambda *args, **kwargs: [static_issue])
    async def no_op(*args, **kwargs): return None
    async def adaptation(*args, **kwargs): return {"suppressed_titles": []}
    monkeypatch.setattr(analyze_api, "get_or_create_project", no_op)
    monkeypatch.setattr(analyze_api, "resolve_missing_issues", no_op)
    monkeypatch.setattr(analyze_api, "get_feedback_adaptation_rules", adaptation)
    monkeypatch.setattr(analyze_api, "save_issue", no_op)
    monkeypatch.setattr("backend.providers.factory.get_ai_provider", lambda: FakeProvider([]))

    async def provider_failure(*args, **kwargs):
        raise RuntimeError("Gemini request timed out")
    monkeypatch.setattr(SemanticAnalyzerAgent, "analyze", provider_failure)

    response = asyncio.run(analyze_api.analyze_code(
        AnalysisRequest(project_id="project", file_path="average.py", language_id="python", code="def average(numbers): return sum(numbers)/(len(numbers)-1)", deep_scan=True),
        object(),
    ))
    assert response.deep_scan_status == "failed"
    assert response.deep_scan_reason == "Gemini request timed out"
    assert response.backend_version == settings.VERSION
    assert [issue.title for issue in response.issues] == ["Static finding"]


def test_fix_agent_examples_and_diff_paths_follow_source_language():
    from backend.agents.fix_agent import FixAgent

    class CapturingProvider(FakeProvider):
        async def generate_completion(self, system_prompt, user_prompt, temperature=0.2, response_schema=None):
            self.schemas.append(response_schema)
            self.prompt = user_prompt
            return '{"explanation":"safe change"}'

    provider = CapturingProvider([])
    asyncio.run(FixAgent(provider).generate_fix(
        "Issue", "Cause", {"file_path": "src/Widget.java", "language_id": "java"}
    ))
    assert '--- Widget.java' in provider.prompt
    assert '+++ Widget.java' in provider.prompt
    assert 'class RegressionTest' in provider.prompt
    assert 'def test_normal' not in provider.prompt
