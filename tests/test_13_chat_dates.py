"""Chatbot explicit-date recognition + MySQL schedule retrieval, with and without OpenAI.

Bug: "dec 07 2026, what plan" answered with today's (Dec 3) schedule because the keyword fallback never
extracted dates and the TODAY_PLAN handler did `_entity_date(cls) or today_local()`.
"""
from datetime import date
from types import SimpleNamespace

import pytest

from app.services import ai_service
from app.utils.date_extraction import extract_date_reference
from app.utils.errors import AIServiceError
from tests.test_12_weekly_import import upload, weekly_workbook

TODAY = "2026-12-03"  # Thursday


class NoCreditsAI:
    """Behaves like an OpenAI account without credits: every call fails with AI_QUOTA_EXCEEDED."""
    calls = 0

    def is_available(self):
        return False

    def chat_json(self, *a, **k):
        NoCreditsAI.calls += 1
        raise AIServiceError("AI service quota exhausted.", status=503, code="AI_QUOTA_EXCEEDED")

    chat_text = chat_json


@pytest.fixture
def week(client, freeze, monkeypatch):
    """Import the Dec 7-13 workbook (35 activities) into the test DB, then switch OpenAI off."""
    from tests.conftest import FakeAI
    fake = FakeAI()
    fake.available = False
    monkeypatch.setattr(ai_service, "_instance", fake)
    freeze(f"{TODAY} 10:00")
    doc = upload(client, weekly_workbook()).get_json()["data"]["id"]
    assert client.post(f"/api/v1/schedules/documents/{doc}/approve", json={}).status_code == 201
    NoCreditsAI.calls = 0
    monkeypatch.setattr(ai_service, "_instance", NoCreditsAI())


def ask(client, message):
    r = client.post("/api/v1/chat/messages", json={"message": message})
    assert r.status_code == 201, r.get_json()
    return r.get_json()["data"]


EXPECTED_DEC7 = (
    "Your plan for Monday, December 7, 2026:\n\n"
    "09:00 AM – 10:00 AM\nHMIS project work\n\n"
    "11:00 AM – 12:00 PM\nLearn AI\n\n"
    "12:00 PM – 01:00 PM\nAI problem-solving practice\n\n"
    "02:00 PM – 06:00 PM\nHMIS project work\n\n"
    "06:00 PM – 07:00 PM\nDinner time\n\n"
    "Total: 5 activities."
)


# ---------- the seven required cases, OpenAI unavailable

def test_explicit_date_spec_example(client, week):
    d = ask(client, "dec 07 2026, what plan")
    assert d["intent"] == "TODAY_PLAN" and d["ai_fallback_used"] is True
    assert d["data"]["requested_date"] == "2026-12-07"
    assert d["assistant_message"]["content"] == EXPECTED_DEC7


@pytest.mark.parametrize("question,expected_date,count", [
    ("What is my plan today?", "2026-12-03", 0),
    ("What is my plan tomorrow?", "2026-12-04", 0),
    ("Dec 07 2026, what plan?", "2026-12-07", 5),
    ("What is my plan on Dec 8?", "2026-12-08", 5),
    ("Show December 13 schedule", "2026-12-13", 5),
    ("What is my plan on Dec 6?", "2026-12-06", 0),
])
def test_required_day_cases(client, week, question, expected_date, count):
    d = ask(client, question)
    assert d["data"]["requested_date"] == expected_date
    assert len(d["data"]["schedule"]["items"]) == count
    reply = d["assistant_message"]["content"]
    if count:
        assert reply.endswith(f"Total: {count} activities.")
    else:
        assert reply.startswith("You have no activities scheduled for")


def test_required_week_case(client, week):
    d = ask(client, "Show my weekly plan Dec 7–13")
    assert d["intent"] == "WEEK_PLAN"
    w = d["data"]["week"]
    assert (w["start"], w["end"], len(w["items"])) == ("2026-12-07", "2026-12-13", 35)
    assert d["assistant_message"]["content"].endswith("Total: 35 activities on 7 days.")


# ---------- all requested formats + Tamil/Tanglish

@pytest.mark.parametrize("question", [
    "Dec 07 2026", "December 7, 2026 plan", "07 Dec 2026 schedule", "2026-12-07 plan", "07-12-2026 plan",
    "What is my plan on Dec 7 2026?", "Show my schedule for 7 December 2026.",
    "What activities do I have on 2026-12-07?", "07.12.2026 enna plan", "டிசம்பர் 7 என்ன திட்டம்?",
])
def test_formats_resolve_to_dec_7(client, week, question):
    d = ask(client, question)
    assert d["intent"] == "TODAY_PLAN", (question, d["intent"])
    assert d["data"]["requested_date"] == "2026-12-07"
    assert len(d["data"]["schedule"]["items"]) == 5


@pytest.mark.parametrize("question,expected", [
    ("December 8 plan?", "2026-12-08"), ("naalaiku enna plan?", "2026-12-04"),
    ("inniki enna plan", "2026-12-03"), ("நாளை என்ன திட்டம்?", "2026-12-04"),
])
def test_relative_and_tanglish(client, week, question, expected):
    assert ask(client, question)["data"]["requested_date"] == expected


def test_weekday_is_resolved_and_disclosed(client, week):
    d = ask(client, "What is my plan on Monday?")
    assert d["data"]["requested_date"] == "2026-12-07"
    assert "'on monday' was read as Monday, 07 December 2026" in d["assistant_message"]["content"]


def test_invalid_date_is_reported_not_replaced_with_today(client, week):
    d = ask(client, "Feb 30 2026 plan?")
    assert d["data"]["date_error"]
    content = d["assistant_message"]["content"]
    assert "couldn't understand the date" in content and "today" not in content.lower()


def test_dates_inside_numbers_are_not_times(client, week):
    from app.services.intent_service import keyword_classify
    assert "time" not in keyword_classify("07.12.2026 plan")["entities"]


def test_user_isolation(client, week, app):
    from app.extensions import db
    from app.models import User
    with app.app_context():
        db.session.add(User(id=2, name="Other"))
        db.session.commit()
    r = client.post("/api/v1/chat/messages", json={"message": "dec 07 2026, what plan"}, headers={"X-User-Id": "2"})
    assert r.get_json()["data"]["data"]["schedule"]["items"] == []


# ---------- when OpenAI IS available, the explicit date still wins

def test_ai_path_missing_date_is_filled_deterministically(client, week, monkeypatch):
    from tests.conftest import FakeAI
    fake = FakeAI()
    fake.json_responses.append({"intent": "TODAY_PLAN", "entities": {}})  # AI forgot the date
    fake.text_responses.append("Here is your Monday plan.")
    monkeypatch.setattr(ai_service, "_instance", fake)
    d = ask(client, "dec 07 2026, what plan")
    assert d["data"]["requested_date"] == "2026-12-07" and d["ai_fallback_used"] is False
    assert "HMIS project work" in fake.calls[-1][1]  # facts sent to the model are Dec 7's records


def test_ai_path_wrong_date_is_overridden(client, week, monkeypatch):
    from tests.conftest import FakeAI
    fake = FakeAI()
    fake.json_responses.append({"intent": "TOMORROW_PLAN", "entities": {"date": "2026-12-04"}})
    monkeypatch.setattr(ai_service, "_instance", fake)
    assert ask(client, "Show December 13 schedule")["data"]["requested_date"] == "2026-12-13"


# ---------- extractor + circuit breaker units

def test_extractor_never_guesses_today_for_unknown_text():
    assert extract_date_reference("hello there", date(2026, 12, 3)) is None
    assert extract_date_reference("I sat in a meeting", date(2026, 12, 3)) is None


def test_quota_circuit_breaker_skips_openai(monkeypatch):
    import httpx2
    import openai
    from app.services.ai_service import AIService

    svc = AIService("sk-test", "gpt-4o-mini")
    calls = []

    def boom(**kw):
        calls.append(1)
        req = httpx2.Request("POST", "https://api.openai.com/v1/chat/completions")
        resp = httpx2.Response(429, request=req, json={"error": {"code": "insufficient_quota"}})
        raise openai.RateLimitError("no credits", response=resp, body={"code": "insufficient_quota"})

    monkeypatch.setattr(svc._client.chat.completions, "create", boom)
    for _ in range(3):
        with pytest.raises(AIServiceError) as e:
            svc.chat_text("s", [])
        assert e.value.code == "AI_QUOTA_EXCEEDED"
    assert len(calls) == 1 and svc.is_available() is False  # 2nd/3rd calls never hit OpenAI
    svc._quota_blocked_until = 0  # cooldown over -> tries again (credits may have been added)
    assert svc.is_available() is True
