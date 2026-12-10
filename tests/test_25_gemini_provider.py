"""Stage 1: Google Gemini provider (google-genai SDK) behind the provider-independent ai_service gateway.

All tests use a mocked Gemini client: no network call is made and no real key is needed. They cover
request building, text and JSON replies, every error class (quota, rate limit, unknown model, auth,
timeout, connection, server error, empty / blocked reply), provider selection, model listing and that
no key ever reaches /health or an error payload. Live Gemini behaviour is checked separately with
`flask --app app ai check` and the live smoke test, never by these mocks.
"""
from types import SimpleNamespace

import httpx2
import pytest
from google.genai import errors

from app.services import ai_service
from app.services.ai_service import AIService, GeminiService, build_ai, provider_name
from app.utils.errors import AIServiceError

KEY = "test-gemini-key-not-real-123"
MODEL = "gemini-test-model"


class FakeModels:
    def __init__(self, outcome=None, models=None):
        self.outcome = outcome
        self.models = models or []
        self.calls = []

    def generate_content(self, model, contents, config):
        self.calls.append({"model": model, "contents": contents, "config": config})
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome

    def list(self):
        return iter(self.models)


def gemini(outcome=None, models=None) -> tuple[GeminiService, FakeModels]:
    svc = GeminiService(KEY, MODEL, timeout=5)
    fake = FakeModels(outcome, models)
    svc._client = SimpleNamespace(models=fake)
    return svc, fake


def reply(text):
    return SimpleNamespace(text=text, candidates=[SimpleNamespace(finish_reason="STOP")])


def api_error(code, status, message):
    return errors.APIError(code, {"error": {"code": code, "status": status, "message": message}})


def reason(exc: AIServiceError) -> str:
    return (exc.details or {}).get("reason")


# ---------------------------------------------------------------- requests and replies

def test_text_reply_and_request_shape():
    svc, fake = gemini(reply("  Hello there!  "))
    history = [{"role": "assistant", "content": "earlier greeting"},  # leading model turn is dropped
               {"role": "user", "content": "first"}, {"role": "user", "content": "second"},
               {"role": "assistant", "content": "answer"}, {"role": "user", "content": ""},
               {"role": "user", "content": "latest"}]
    assert svc.chat_text("SYSTEM", history, temperature=0.3, max_tokens=50) == "Hello there!"
    call = fake.calls[0]
    assert call["model"] == MODEL
    roles = [c.role for c in call["contents"]]
    assert roles == ["user", "model", "user"]  # same-role turns merged, empty turn skipped
    assert call["contents"][0].parts[0].text == "first\n\nsecond"
    cfg = call["config"]
    assert cfg.system_instruction == "SYSTEM" and cfg.temperature == 0.3 and cfg.max_output_tokens == 50
    assert cfg.response_mime_type is None


def test_json_reply():
    svc, fake = gemini(reply('```json\n{"intent": "GREETING", "confidence": 0.9}\n```'))
    assert svc.chat_json("classify", [{"role": "user", "content": "hi"}]) == {"intent": "GREETING", "confidence": 0.9}
    assert fake.calls[0]["config"].response_mime_type == "application/json"


@pytest.mark.parametrize("raw", ["not json", "[1, 2]"])
def test_bad_json_is_an_error(raw):
    svc, _ = gemini(reply(raw))
    with pytest.raises(AIServiceError) as e:
        svc.chat_json("classify", [{"role": "user", "content": "hi"}])
    assert reason(e.value) == "bad_response"


def test_empty_or_blocked_reply_is_an_error_not_a_fake_answer():
    class Blocked:
        candidates = []

        @property
        def text(self):
            raise ValueError("no candidates")

    for outcome in (reply(""), reply(None), Blocked()):
        svc, _ = gemini(outcome)
        with pytest.raises(AIServiceError) as e:
            svc.chat_text("s", [{"role": "user", "content": "hi"}])
        assert reason(e.value) == "bad_response"


def test_nothing_to_send():
    svc, fake = gemini(reply("x"))
    with pytest.raises(AIServiceError):
        svc.chat_text("s", [{"role": "assistant", "content": "only a model turn"}])
    assert fake.calls == []


# ---------------------------------------------------------------- errors

def test_quota_exhausted_trips_the_breaker():
    svc, fake = gemini(api_error(429, "RESOURCE_EXHAUSTED", "You exceeded your current quota"))
    with pytest.raises(AIServiceError) as e:
        svc.chat_text("s", [{"role": "user", "content": "hi"}])
    assert e.value.code == "AI_QUOTA_EXCEEDED" and reason(e.value) == "quota_exceeded"
    assert not svc.is_available() and svc.describe()["state"] == "quota_exhausted"
    with pytest.raises(AIServiceError):  # the next call is skipped without contacting Gemini
        svc.chat_text("s", [{"role": "user", "content": "hi"}])
    assert len(fake.calls) == 1


def test_rate_limit_does_not_block_later_calls():
    svc, _ = gemini(api_error(429, "RESOURCE_EXHAUSTED", "Too many requests, slow down"))
    with pytest.raises(AIServiceError) as e:
        svc.chat_text("s", [{"role": "user", "content": "hi"}])
    assert e.value.code == "AI_SERVICE_ERROR" and reason(e.value) == "rate_limited"
    assert svc.is_available()


def test_unknown_model_is_a_configuration_error():
    svc, fake = gemini(api_error(404, "NOT_FOUND", "models/gemini-test-model is not found"))
    with pytest.raises(AIServiceError) as e:
        svc.chat_text("s", [{"role": "user", "content": "hi"}])
    assert reason(e.value) == "model_invalid"
    assert svc.describe()["state"] == "config_error" and not svc.is_available()
    with pytest.raises(AIServiceError):
        svc.chat_text("s", [{"role": "user", "content": "again"}])
    assert len(fake.calls) == 1


@pytest.mark.parametrize("err", [api_error(400, "INVALID_ARGUMENT", "API key not valid. Please pass a valid API key."),
                                 api_error(403, "PERMISSION_DENIED", "Permission denied"),
                                 api_error(401, "UNAUTHENTICATED", "Unauthenticated")])
def test_auth_failure(err):
    svc, _ = gemini(err)
    with pytest.raises(AIServiceError) as e:
        svc.chat_text("s", [{"role": "user", "content": "hi"}])
    assert reason(e.value) == "auth_failed"
    assert KEY not in e.value.message and KEY not in str(e.value.details)


@pytest.mark.parametrize("err,expected", [
    (httpx2.ReadTimeout("timed out"), "timeout"),
    (api_error(504, "DEADLINE_EXCEEDED", "Deadline exceeded"), "timeout"),
    (httpx2.ConnectError("connection refused"), "unavailable"),
    (api_error(503, "UNAVAILABLE", "The model is overloaded"), "unavailable"),
    (api_error(500, "INTERNAL", "Internal error"), "unavailable"),
])
def test_timeouts_and_outages_use_the_short_breaker(err, expected):
    svc, _ = gemini(err)
    with pytest.raises(AIServiceError) as e:
        svc.chat_text("s", [{"role": "user", "content": "hi"}])
    assert reason(e.value) == expected and e.value.code == "AI_SERVICE_ERROR"
    assert svc.describe()["state"] == "unreachable"


def test_other_client_error_is_reported_without_internal_text():
    svc, _ = gemini(api_error(400, "INVALID_ARGUMENT", "secret internal detail"))
    with pytest.raises(AIServiceError) as e:
        svc.chat_text("s", [{"role": "user", "content": "hi"}])
    assert reason(e.value) == "bad_response" and "secret internal detail" not in e.value.message


# ---------------------------------------------------------------- configuration and selection

def test_not_configured_without_key_or_model():
    for svc in (GeminiService(None, MODEL), GeminiService(KEY, None)):
        assert not svc.is_available() and svc.describe()["configured"] is False
        with pytest.raises(AIServiceError) as e:
            svc.chat_text("s", [{"role": "user", "content": "hi"}])
        assert reason(e.value) == "not_configured"


def test_provider_selection():
    assert provider_name({"AI_PROVIDER": "gemini"}) == "gemini"
    assert provider_name({"AI_PROVIDER": "OpenAI"}) == "openai"
    assert provider_name({"GEMINI_API_KEY": KEY}) == "gemini"
    assert provider_name({}) == "openai"
    assert provider_name({"AI_PROVIDER": "bogus", "GEMINI_API_KEY": KEY}) == "gemini"
    g = build_ai({"AI_PROVIDER": "gemini", "GEMINI_API_KEY": KEY, "GEMINI_MODEL": MODEL, "GEMINI_TIMEOUT_SECONDS": 7})
    assert isinstance(g, GeminiService) and g.model == MODEL and g.timeout == 7
    assert isinstance(build_ai({"AI_PROVIDER": "openai"}), AIService)


def test_describe_never_contains_the_key():
    svc, _ = gemini(reply("x"))
    d = svc.describe()
    assert d == {"provider": "gemini", "model": MODEL, "configured": True, "available": True, "state": "ok"}
    assert KEY not in str(d)


def test_available_models_lists_text_models_only():
    models = [SimpleNamespace(name="models/gemini-a", display_name="A", input_token_limit=1000,
                              output_token_limit=100, supported_actions=["generateContent", "countTokens"]),
              SimpleNamespace(name="models/embed-b", display_name="B", input_token_limit=1, output_token_limit=1,
                              supported_actions=["embedContent"])]
    svc, _ = gemini(models=models)
    assert [m["name"] for m in svc.available_models()] == ["gemini-a"]


def test_health_reports_provider_without_secrets(client, monkeypatch):
    svc, _ = gemini(reply("x"))
    monkeypatch.setattr(ai_service, "_instance", svc)
    body = client.get("/api/v1/health").get_json()
    assert body["data"]["ai"]["provider"] == "gemini" and body["data"]["ai"]["model"] == MODEL
    assert KEY not in str(body)


def test_chat_falls_back_honestly_when_gemini_fails(client, monkeypatch, freeze):
    svc, _ = gemini(api_error(429, "RESOURCE_EXHAUSTED", "quota exceeded"))
    monkeypatch.setattr(ai_service, "_instance", svc)
    freeze("2026-12-07 10:30")
    r = client.post("/api/v1/chat/messages", json={"message": "Explain how photosynthesis works"})
    data = r.get_json()["data"]
    assert r.status_code == 201
    assert data["response_source"] == "offline_limited"  # never claims an AI answer that did not happen
    assert KEY not in str(r.get_json())


def test_chat_uses_gemini_reply(client, monkeypatch, freeze):
    svc, fake = gemini(reply("Plants turn light into sugar."))
    monkeypatch.setattr(ai_service, "_instance", svc)
    freeze("2026-12-07 10:30")
    data = client.post("/api/v1/chat/messages", json={"message": "Explain how photosynthesis works"}).get_json()["data"]
    assert data["response_source"] == "ai"
    assert data["assistant_message"]["content"] == "Plants turn light into sugar."
    assert any(c["config"].system_instruction for c in fake.calls)
