"""Stage 1: the chat dialogue that used to run in the browser now runs in the Flask backend.

Covers clarification answers ("which one?"), relative moves ("push gym by 30 minutes"), cancel-many,
adjusting a pending change ("make it 7 PM instead"), invalid times, duplicate adds, confirming a
proposal card by action_id, idempotent retries (client_message_id), input validation, user isolation
and the user's timezone in the AI prompt. The AI is unavailable here (offline replies), so every
answer is the deterministic one built from the database.
"""
import pytest

from app.extensions import db
from app.models import ChatMessage, ScheduleItem, User
from app.services import ai_service
from tests.conftest import FakeAI
from tests.test_13_chat_dates import NoCreditsAI

TOMORROW = "2026-12-08"
ENTRIES = [("10:00", "11:00", "Team meeting"), ("15:00", "16:00", "Client meeting"), ("18:00", "19:00", "Gym")]


@pytest.fixture
def w(client, app, monkeypatch, freeze):
    monkeypatch.setattr(ai_service, "_instance", NoCreditsAI())
    freeze("2026-12-07 10:30")
    for st, et, act in ENTRIES:
        r = client.post("/api/v1/schedules/items",
                        json={"date": TOMORROW, "start_time": st, "end_time": et, "activity": act})
        assert r.status_code == 201, r.get_json()
    return client


def send(client, message, sid=None, user="1", status=201, **extra):
    body = {"message": message, **extra}
    if sid:
        body["session_id"] = sid
    r = client.post("/api/v1/chat/messages", json=body, headers={"X-User-Id": user})
    assert r.status_code == status, (message, r.get_json())
    return r.get_json()["data"] if status < 300 else r.get_json()


def reply(d):
    return d["assistant_message"]["content"]


def items(app, include_cancelled=False):
    with app.app_context():
        rows = db.session.query(ScheduleItem).filter(ScheduleItem.user_id == 1).order_by(ScheduleItem.start_time).all()
        return {i.activity: (i.start_time.strftime("%H:%M"), i.end_time.strftime("%H:%M"), i.status) for i in rows
                if include_cancelled or i.status != "cancelled"}


# ---------------------------------------------------------------- clarification ("which one?")

def test_ambiguous_change_offers_options_and_accepts_a_number(w, app):
    d = send(w, "move my meeting tomorrow to 5 PM")
    assert "Which one do you mean?" in reply(d)
    assert d["data"]["options"] == ["10:00 AM Team meeting", "3:00 PM Client meeting"]
    d = send(w, "2", d["session_id"])
    assert d["data"]["status"] == "pending_confirmation"
    assert "Client meeting" in reply(d) and "to 5:00 PM-6:00 PM" in reply(d)
    assert items(app)["Client meeting"][0] == "15:00"  # nothing changed before "yes"
    d = send(w, "yes", d["session_id"])
    assert d["data"]["confirmed"]["item"]["activity"] == "Client meeting"
    assert items(app)["Client meeting"][:2] == ("17:00", "18:00")
    day = d["data"]["confirmed"]["updated_day"]
    assert day["date"] == TOMORROW and [i["activity"] for i in day["items"]] == ["Team meeting", "Client meeting", "Gym"]


def test_clarification_by_name_then_no_changes_nothing(w, app):
    d = send(w, "cancel my meeting tomorrow")
    assert d["data"]["options"][-1] == "All of them"
    d = send(w, "the client one", d["session_id"])
    assert d["data"]["action"]["payload"] == {"operation": "cancel", "item_id": d["data"]["action"]["payload"]["item_id"],
                                              "reason": None}
    d = send(w, "no", d["session_id"])
    assert "unchanged" in reply(d)
    assert len(items(app)) == 3


def test_clarification_no_answer(w, app):
    d = send(w, "move my meeting tomorrow to 5 PM")
    d = send(w, "never mind", d["session_id"])
    assert reply(d) == "Okay, I won't change anything."
    assert items(app)["Client meeting"][0] == "15:00"


def test_unclear_answer_asks_again_once_then_gives_up(w):
    d = send(w, "move my meeting tomorrow to 5 PM")
    d = send(w, "hmm", d["session_id"])
    assert "didn't catch which one" in reply(d) and d["data"]["options"]
    d = send(w, "hmm", d["session_id"])
    assert "left your schedule unchanged" in reply(d)


def test_new_question_during_clarification_is_answered_normally(w):
    d = send(w, "move my meeting tomorrow to 5 PM")
    d = send(w, "what is my plan tomorrow?", d["session_id"])
    assert d["intent"] in ("TODAY_PLAN", "TOMORROW_PLAN") and "Gym" in reply(d)


def test_cancel_all_matching_entries(w, app):
    d = send(w, "cancel all my meetings tomorrow")
    payload = d["data"]["action"]["payload"]
    assert payload["operation"] == "cancel_many" and len(payload["item_ids"]) == 2
    assert "Shall I cancel all of them?" in reply(d)
    d = send(w, "yes", d["session_id"])
    assert "Team meeting" in reply(d) and "Client meeting" in reply(d)
    assert list(items(app)) == ["Gym"]
    assert [i["activity"] for i in d["data"]["confirmed"]["updated_day"]["items"]] == ["Gym"]


def test_all_of_them_chip_answers_a_cancel_question(w, app):
    d = send(w, "cancel my meeting tomorrow")
    d = send(w, "All of them", d["session_id"])
    assert d["data"]["action"]["payload"]["operation"] == "cancel_many"


# ---------------------------------------------------------------- relative moves, adjustments, invalid times

def test_relative_shift_keeps_duration(w, app):
    d = send(w, "push gym tomorrow by 30 minutes")
    assert d["data"]["action"]["payload"]["changes"]["start_time"] == "18:30"
    assert d["data"]["action"]["payload"]["changes"]["end_time"] == "19:30"
    send(w, "yes", d["session_id"])
    assert items(app)["Gym"][:2] == ("18:30", "19:30")


def test_shift_outside_the_day_is_refused(w, app):
    d = send(w, "push gym tomorrow by 6 hours")
    assert "outside the day" in reply(d)
    assert items(app)["Gym"][:2] == ("18:00", "19:00")


def test_adjust_pending_change(w, app):
    d = send(w, "push gym tomorrow by 30 minutes")
    first = d["data"]["action"]["id"]
    d = send(w, "make it 7 PM instead", d["session_id"])
    assert d["data"]["action"]["payload"]["changes"]["start_time"] == "19:00"
    assert d["data"]["action"]["id"] != first
    d = send(w, "yes", d["session_id"])
    assert items(app)["Gym"][:2] == ("19:00", "20:00")


def test_adjust_pending_add(w, app):
    d = send(w, "Add Yoga tomorrow at 6 AM")
    d = send(w, "make it 7 AM instead", d["session_id"])
    assert d["data"]["action"]["payload"]["entry"]["start_time"] == "07:00"
    send(w, "yes", d["session_id"])
    assert items(app)["Yoga"][:2] == ("07:00", "08:00")


def test_invalid_time_is_reported(w, app):
    d = send(w, "move gym tomorrow to 25 PM")
    assert d["data"]["status"] == "invalid_time" and "25 PM" in reply(d) and "Nothing was changed" in reply(d)
    assert items(app)["Gym"][:2] == ("18:00", "19:00")


def test_duplicate_add_is_refused(w, app):
    d = send(w, "Add Gym tomorrow from 6 PM to 7 PM")
    assert d["data"]["status"] == "duplicate" and "already on your schedule" in reply(d)


def test_stray_yes_after_answered_question(w):
    d = send(w, "push gym tomorrow by 30 minutes")
    d = send(w, "yes", d["session_id"])
    d = send(w, "yes", d["session_id"])
    assert reply(d) == "There's nothing waiting for your confirmation right now."


# ---------------------------------------------------------------- proposal cards (action_id)

def test_card_confirm_by_action_id(w, app):
    d = send(w, "push gym tomorrow by 30 minutes")
    aid, sid = d["data"]["action"]["id"], d["session_id"]
    d = send(w, "Yes", sid, action_id=aid)
    assert d["data"]["confirmed"]["action"]["id"] == aid
    d = send(w, "Yes", sid, action_id=aid)  # pressing the old card again
    assert "already confirmed" in reply(d)
    assert items(app)["Gym"][:2] == ("18:30", "19:30")


def test_card_cancel_answers_that_action_only(w, app):
    d = send(w, "push gym tomorrow by 30 minutes")
    aid, sid = d["data"]["action"]["id"], d["session_id"]
    d = send(w, "No", sid, action_id=aid)
    assert d["data"]["cancelled"]["id"] == aid
    assert items(app)["Gym"][:2] == ("18:00", "19:00")


def test_action_id_of_another_user_is_not_found(w, app):
    with app.app_context():
        db.session.add(User(id=2, name="Other"))
        db.session.commit()
    d = send(w, "push gym tomorrow by 30 minutes")
    aid = d["data"]["action"]["id"]
    other = send(w, "Yes", user="2", action_id=aid)
    assert "couldn't find that request" in reply(other)
    assert items(app)["Gym"][:2] == ("18:00", "19:00")


def test_action_id_must_be_a_positive_integer(w):
    send(w, "Yes", action_id="abc", status=422)


# ---------------------------------------------------------------- history integrity

def _count(app, sid):
    with app.app_context():
        return db.session.query(ChatMessage).filter(ChatMessage.session_id == sid).count()


def test_retry_with_same_client_message_id_is_not_stored_twice(w, app):
    d1 = send(w, "what is my plan tomorrow?", client_message_id="m-1")
    before = _count(app, d1["session_id"])
    d2 = send(w, "what is my plan tomorrow?", d1["session_id"], client_message_id="m-1", status=200)
    assert d2["duplicate"] is True
    assert d2["assistant_message"]["id"] == d1["assistant_message"]["id"]
    assert _count(app, d1["session_id"]) == before == 2


def test_retry_after_failed_reply_reuses_the_user_message(w, app):
    sid = send(w, "hi")["session_id"]
    with app.app_context():  # a message whose reply failed earlier (e.g. AI error with no offline answer)
        db.session.add(ChatMessage(session_id=sid, user_id=1, role="user", content="what is my plan tomorrow?",
                                   meta={"client_message_id": "m-2"}))
        db.session.commit()
    before = _count(app, sid)
    d = send(w, "what is my plan tomorrow?", sid, client_message_id="m-2")
    assert "Gym" in reply(d)
    assert _count(app, sid) == before + 1  # only the reply was added


def test_empty_too_long_and_bad_client_id_are_rejected(w, app):
    send(w, "   ", status=422)
    send(w, "x" * 4001, status=422)
    send(w, "hello", client_message_id="x" * 65, status=422)
    with app.app_context():
        assert db.session.query(ChatMessage).count() == 0


def test_ai_failure_keeps_history_consistent(client, app, monkeypatch):
    fake = FakeAI()
    from app.utils.errors import AIServiceError
    fake.json_responses = [AIServiceError("down", status=503)] * 5
    fake.text_responses = [AIServiceError("down", status=503)]
    monkeypatch.setattr(ai_service, "_instance", fake)
    d = send(client, "Explain how photosynthesis works")
    assert d["response_source"] == "offline_limited"
    with app.app_context():
        roles = [m.role for m in db.session.query(ChatMessage).order_by(ChatMessage.id)]
    assert roles == ["user", "assistant"]  # one question, one honest offline answer, no duplicate


# ---------------------------------------------------------------- timezone in the AI prompt

def test_prompt_uses_the_users_timezone(client, app, monkeypatch, freeze):
    fake = FakeAI()
    monkeypatch.setattr(ai_service, "_instance", fake)
    freeze("2026-12-07 10:30")
    send(client, "Explain how photosynthesis works")
    assert "(Asia/Kolkata)" in [c for c in fake.calls if c[0] == "text"][-1][1]
    assert client.put("/api/v1/memory/profile", json={"timezone": "America/New_York"}).status_code == 200
    send(client, "Explain how rainbows form")
    prompt = [c for c in fake.calls if c[0] == "text"][-1][1]
    assert "(America/New_York)" in prompt and "12:00 AM" in prompt  # 10:30 IST = 00:00 in New York


def test_shift_with_digits_in_the_activity_name(client, monkeypatch, freeze):
    monkeypatch.setattr(ai_service, "_instance", NoCreditsAI())
    freeze("2026-12-07 10:30")
    client.post("/api/v1/schedules/items", json={"date": TOMORROW, "start_time": "18:00", "end_time": "19:00",
                                                 "activity": "Stage1 Gym"})
    d = send(client, "push stage1 gym tomorrow by 30 minutes")
    assert d["data"]["action"]["payload"]["changes"]["start_time"] == "18:30"
