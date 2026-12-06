"""OPTIONAL live OpenAI tests (real API calls, small cost). Skipped unless RUN_LIVE_OPENAI=1.

Run:  set RUN_LIVE_OPENAI=1 && venv\\Scripts\\python -m pytest tests/test_10_live_openai.py -v
Writes only to the test database.
"""
import os

import pytest
from dotenv import dotenv_values

from app.services import ai_service, intent_service
from app.services.activity_service import classify_activity
from app.services.ai_service import AIService

pytestmark = pytest.mark.skipif(os.getenv("RUN_LIVE_OPENAI") != "1", reason="set RUN_LIVE_OPENAI=1 to run")


@pytest.fixture
def live_ai(app, monkeypatch):
    env = dotenv_values(os.path.join(os.path.dirname(os.path.dirname(__file__)), ".env"))
    key = env.get("OPENAI_API_KEY")
    if not key or key.startswith("sk-your"):
        pytest.skip("OPENAI_API_KEY not configured")
    svc = AIService(key, env.get("OPENAI_MODEL") or "gpt-4o-mini")
    monkeypatch.setattr(ai_service, "_instance", svc)
    return svc


def test_live_text_and_json(live_ai):
    assert len(live_ai.chat_text("Reply with one short friendly sentence.", [{"role": "user", "content": "Hi"}])) > 3
    data = live_ai.chat_json("Return {\"ok\": true}.", [{"role": "user", "content": "go"}])
    assert data.get("ok") is True


@pytest.mark.parametrize("message,expected", [
    ("Ippo 1 PM. Enna pannanum?", {"SCHEDULE_QUERY_TIME", "CURRENT_ACTIVITY"}),
    ("Today lunch time 1:30 PM ku change pannu.", {"SCHEDULE_UPDATE"}),
    ("What is my plan tomorrow?", {"TOMORROW_PLAN"}),
    ("I feel so lazy today, motivate me", {"MOTIVATION"}),
    ("How productive was I this week?", {"PRODUCTIVITY_REPORT"}),
])
def test_live_intents(live_ai, ctx, freeze, message, expected):
    freeze("2026-12-03 13:02")
    r = intent_service.classify(message)
    assert r["source"] == "ai" and r["intent"] in expected, r
    if r["intent"] == "SCHEDULE_UPDATE":
        assert r["entities"].get("new_start_time") == "13:30"
        assert "lunch" in r["entities"].get("activity", "").lower()


@pytest.mark.parametrize("text,cat", [
    ("Had lunch with my team", "break"),
    ("Scrolled Instagram reels for most of the hour", "distraction"),
    ("Finished a Python decorators tutorial", "learning"),
])
def test_live_activity_classification(live_ai, ctx, text, cat):
    r = classify_activity(text, None)
    assert r["source"] == "ai" and r["category"] == cat, r


def test_live_end_to_end_chat_tanglish(live_ai, client, freeze):
    from tests.test_03_schedule import upload_and_approve
    freeze("2026-12-03 08:00")
    upload_and_approve(client)
    freeze("2026-12-03 13:02")
    r = client.post("/api/v1/chat/messages", json={"message": "Ippo 1 PM. Enna pannanum?"})
    d = r.get_json()["data"]
    print("\nLIVE REPLY:", d["assistant_message"]["content"])
    assert r.status_code == 201 and d["ai_fallback_used"] is False
    assert "lunch" in d["assistant_message"]["content"].lower() or "saapad" in d["assistant_message"]["content"].lower()
