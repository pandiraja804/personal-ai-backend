"""Module 1 – AI Personal Chatbot."""
from types import SimpleNamespace

import openai
import pytest

from app.services.ai_service import AIService
from app.services.intent_service import keyword_classify
from app.utils.errors import AIServiceError
from app.utils.language import detect_language


def _fake_completion(content):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


# ---------- AIService with a mocked OpenAI client

def test_ai_service_text_and_json(monkeypatch):
    svc = AIService("sk-test", "gpt-4o-mini")
    calls = []

    def create(**kw):
        calls.append(kw)
        return _fake_completion('{"intent": "GENERAL_CHAT"}' if kw.get("response_format") else "Hello!")

    monkeypatch.setattr(svc._client.chat.completions, "create", create)
    assert svc.chat_text("sys", [{"role": "user", "content": "hi"}]) == "Hello!"
    assert svc.chat_json("sys", [{"role": "user", "content": "hi"}]) == {"intent": "GENERAL_CHAT"}
    assert calls[1]["response_format"] == {"type": "json_object"}
    assert calls[0]["messages"][0]["role"] == "system"


def test_ai_service_maps_connection_error(monkeypatch):
    svc = AIService("sk-test", "gpt-4o-mini")

    def boom(**kw):
        import httpx2
        raise openai.APIConnectionError(request=httpx2.Request("POST", "https://api.openai.com/v1/chat/completions"))

    monkeypatch.setattr(svc._client.chat.completions, "create", boom)
    with pytest.raises(AIServiceError) as e:
        svc.chat_text("sys", [])
    assert e.value.status == 503
    assert "sk-test" not in e.value.message


def test_ai_service_quota_vs_rate_limit(monkeypatch):
    import httpx2
    svc = AIService("sk-test", "gpt-4o-mini")
    req = httpx2.Request("POST", "https://api.openai.com/v1/chat/completions")

    def raiser(code):
        def boom(**kw):
            resp = httpx2.Response(429, request=req, json={"error": {"code": code, "message": "x"}})
            raise openai.RateLimitError("x", response=resp, body={"code": code, "message": "x"})
        return boom

    monkeypatch.setattr(svc._client.chat.completions, "create", raiser("insufficient_quota"))
    with pytest.raises(AIServiceError) as e:
        svc.chat_text("s", [])
    assert e.value.code == "AI_QUOTA_EXCEEDED"
    svc._quota_blocked_until = 0  # end the quota cooldown (circuit breaker) before testing a plain rate limit
    monkeypatch.setattr(svc._client.chat.completions, "create", raiser("rate_limit_exceeded"))
    with pytest.raises(AIServiceError) as e:
        svc.chat_text("s", [])
    assert e.value.code == "AI_SERVICE_ERROR" and "busy" in e.value.message


def test_ai_service_malformed_json(monkeypatch):
    svc = AIService("sk-test", "gpt-4o-mini")
    monkeypatch.setattr(svc._client.chat.completions, "create", lambda **kw: _fake_completion("not json"))
    with pytest.raises(AIServiceError):
        svc.chat_json("sys", [])


def test_ai_service_without_key():
    svc = AIService(None, "gpt-4o-mini")
    assert not svc.is_available()
    with pytest.raises(AIServiceError):
        svc.chat_text("s", [])


# ---------- language + keyword intent fallback

@pytest.mark.parametrize("text,lang", [
    ("What is my plan today?", "en"),
    ("Ippo 1 PM. Enna pannanum?", "tanglish"),
    ("இப்போ என்ன பண்ணணும்?", "ta"),
])
def test_detect_language(text, lang):
    assert detect_language(text) == lang


@pytest.mark.parametrize("text,intent", [
    ("What is my plan today?", "TODAY_PLAN"),
    ("Ippo 1 PM. Enna pannanum?", "SCHEDULE_QUERY_TIME"),
    ("What should I do now?", "CURRENT_ACTIVITY"),
    ("What is my next task?", "NEXT_ACTIVITY"),
    ("What is my plan tomorrow?", "TOMORROW_PLAN"),
    ("What is my schedule for this week?", "WEEK_PLAN"),
    ("Today lunch time 1:30 PM ku change pannu", "SCHEDULE_UPDATE"),
    ("I feel lazy, motivate me", "MOTIVATION"),
    ("Hello there", "GENERAL_CHAT"),
])
def test_keyword_classifier(text, intent):
    assert keyword_classify(text)["intent"] == intent


def test_keyword_time_extraction():
    assert keyword_classify("What am I supposed to do at 1 PM?")["entities"]["time"] == "13:00"


# ---------- chat API

def test_send_message_creates_session_and_stores_both_messages(client, fake_ai):
    fake_ai.json_responses.append({"intent": "GENERAL_CHAT", "confidence": 0.9, "entities": {}})
    fake_ai.text_responses.append("Hi! How can I help you today?")
    r = client.post("/api/v1/chat/messages", json={"message": "Hello"})
    body = r.get_json()
    assert r.status_code == 201, body
    d = body["data"]
    assert d["intent"] == "GENERAL_CHAT"
    assert d["assistant_message"]["content"] == "Hi! How can I help you today?"
    sid = d["session_id"]

    r = client.get(f"/api/v1/chat/sessions/{sid}/messages")
    msgs = r.get_json()["data"]
    assert [m["role"] for m in msgs] == ["user", "assistant"]


def test_contextual_conversation_sends_history(client, fake_ai):
    for _ in range(2):
        fake_ai.json_responses.append({"intent": "GENERAL_CHAT", "entities": {}})
    fake_ai.text_responses += ["Nice to meet you, Raja.", "Your name is Raja."]
    sid = client.post("/api/v1/chat/messages", json={"message": "My name is Raja"}).get_json()["data"]["session_id"]
    client.post("/api/v1/chat/messages", json={"message": "What is my name?", "session_id": sid})
    last_text_call = [c for c in fake_ai.calls if c[0] == "text"][-1]
    sent = [m["content"] for m in last_text_call[2]]
    assert "My name is Raja" in sent and "Nice to meet you, Raja." in sent


def test_relevant_history_from_other_sessions(client, fake_ai):
    fake_ai.json_responses += [{"intent": "GENERAL_CHAT", "entities": {}}] * 2
    client.post("/api/v1/chat/messages", json={"message": "I am preparing for the Kubernetes certification"})
    client.post("/api/v1/chat/messages", json={"message": "Any tips for Kubernetes exam?"})
    system_prompt = [c for c in fake_ai.calls if c[0] == "text"][-1][1]
    assert "Kubernetes certification" in system_prompt


def test_tamil_reply_instruction(client, fake_ai):
    fake_ai.json_responses.append({"intent": "MOTIVATION", "entities": {}})
    r = client.post("/api/v1/chat/messages", json={"message": "இன்று எனக்கு உற்சாகம் இல்லை"})
    assert r.get_json()["data"]["language"] == "ta"
    system_prompt = [c for c in fake_ai.calls if c[0] == "text"][-1][1]
    assert "Tamil script" in system_prompt and "encouragement" in system_prompt.lower()
    assert "Do NOT mention their schedule" in system_prompt  # strict context policy


def test_intent_falls_back_to_keywords_when_ai_json_fails(client, fake_ai):
    fake_ai.json_responses.append(AIServiceError("down"))
    r = client.post("/api/v1/chat/messages", json={"message": "motivate me please"})
    assert r.get_json()["data"]["intent"] == "MOTIVATION"


def test_ai_failure_on_general_question_gives_honest_offline_reply(client, fake_ai):
    """Previously 503. Now: a helpful offline answer that says AI is unavailable (and lists what still works)."""
    fake_ai.json_responses.append({"intent": "GENERAL_CHAT", "entities": {}})
    fake_ai.text_responses.append(AIServiceError("AI down", status=503))
    r = client.post("/api/v1/chat/messages", json={"message": "Tell me a joke"})
    d = r.get_json()["data"]
    assert r.status_code == 201 and d["ai_fallback_used"] is True
    assert "AI-generated answers are temporarily unavailable" in d["assistant_message"]["content"]
    sessions = client.get("/api/v1/chat/sessions").get_json()["data"]
    assert sessions[0]["message_count"] == 2  # user message kept + honest assistant reply


@pytest.mark.parametrize("payload", [{}, {"message": ""}, {"message": "   "}, {"message": 123},
                                     {"message": "x" * 4001}])
def test_invalid_messages_rejected(client, fake_ai, payload):
    r = client.post("/api/v1/chat/messages", json=payload)
    assert r.status_code == 422


def test_non_json_body_rejected(client):
    r = client.post("/api/v1/chat/messages", data="hello", content_type="text/plain")
    assert r.status_code == 422


def test_session_crud_and_isolation(client, fake_ai):
    r = client.post("/api/v1/chat/sessions", json={"title": "Planning"})
    assert r.status_code == 201
    sid = r.get_json()["data"]["id"]
    assert client.get("/api/v1/chat/sessions").get_json()["meta"]["total"] == 1
    # another user cannot see it
    from app.extensions import db
    from app.models import User
    with client.application.app_context():
        db.session.add(User(id=2, name="Other"))
        db.session.commit()
    assert client.get(f"/api/v1/chat/sessions/{sid}/messages", headers={"X-User-Id": "2"}).status_code == 404
    assert client.delete(f"/api/v1/chat/sessions/{sid}").status_code == 200
    assert client.get(f"/api/v1/chat/sessions/{sid}/messages").status_code == 404


def test_unknown_session_id_404(client, fake_ai):
    r = client.post("/api/v1/chat/messages", json={"message": "hi", "session_id": 9999})
    assert r.status_code == 404


def test_history_search(client, fake_ai):
    fake_ai.json_responses.append({"intent": "GENERAL_CHAT", "entities": {}})
    client.post("/api/v1/chat/messages", json={"message": "I love Angular signals"})
    r = client.get("/api/v1/chat/history/search?q=Angular")
    assert len(r.get_json()["data"]) == 1
