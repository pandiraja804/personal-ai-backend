"""English Learning Assistant, stage 3 phase 2: grammar content API (categories, lessons, questions, reordering),
question definitions per type, administrator-only editing and answers never shown to learners."""
import pytest
from sqlalchemy import func, select

from app.extensions import db
from app.models import (EnglishGrammarCategory, EnglishQuestionAttempt, EnglishQuizAttempt, EnglishQuizQuestion,
                        EnglishUserProgress, User)
from app.services.english_grammar_grading import clean_definition, clean_submission, is_correct, normalize_text
from app.utils.errors import ValidationError

U1, U2, ADMIN = {"X-User-Id": "1"}, {"X-User-Id": "2"}, {"X-User-Id": "3"}
G = "/api/v1/english/grammar"


@pytest.fixture
def users(ctx):
    db.session.add_all([User(id=1, name="One"), User(id=2, name="Two"), User(id=3, name="Admin", role="admin")])
    db.session.commit()


def ok(resp, status=200):
    assert resp.status_code == status, resp.get_json()
    body = resp.get_json()
    assert body["success"] is True and body["error"] is None
    return body["data"]


def err(resp, status, code=None):
    assert resp.status_code == status, resp.get_json()
    body = resp.get_json()
    assert body["success"] is False and body["data"] is None
    if code:
        assert body["error"]["code"] == code, body
    return body["error"]


def category(client, **kw):
    return ok(client.post(f"{G}/categories", json={"name": "Tenses", "name_ta": "காலங்கள்", **kw}, headers=ADMIN), 201)


def lesson(client, category_id, **kw):
    body = {"category_id": category_id, "title": "Simple Present", "level": "beginner",
            "explanation_en": "Use it for habits and facts.", "explanation_ta": "பழக்கங்கள், உண்மைகளுக்கு."}
    return ok(client.post(f"{G}/lessons", json={**body, **kw}, headers=ADMIN), 201)


def mc(lesson_id, prompt="She ___ to work every day.", **kw):
    return {"lesson_id": lesson_id, "type": "multiple_choice", "prompt": prompt, "options": ["go", "goes", "going"],
            "answer": "goes", "explanation_en": "He/she/it takes -s.", "explanation_ta": "அவள் -> goes.", **kw}


def question(client, body, status=201):
    return ok(client.post(f"{G}/questions", json=body, headers=ADMIN), status)


# ---------------------------------------------------------------- categories

def test_category_crud(client, users):
    c = category(client, description_en="Time in verbs", order_index=2)
    assert c["slug"] == "tenses" and c["lesson_count"] == 0 and c["is_active"] is True
    nouns = category(client, name="Nouns", name_ta="பெயர்ச்சொற்கள்", order_index=1)
    assert [x["name"] for x in ok(client.get(f"{G}/categories", headers=U1))] == ["Nouns", "Tenses"]
    assert ok(client.get(f"{G}/categories/{c['id']}", headers=U1))["description_en"] == "Time in verbs"

    updated = ok(client.patch(f"{G}/categories/{c['id']}", json={"name": "Verb Tenses"}, headers=ADMIN))
    assert updated["name"] == "Verb Tenses" and updated["slug"] == "tenses"  # slug kept unless given
    assert ok(client.delete(f"{G}/categories/{nouns['id']}", headers=ADMIN)) == {"deleted": nouns["id"]}
    err(client.get(f"{G}/categories/{nouns['id']}", headers=U1), 404, "NOT_FOUND")


def test_category_validation_and_duplicates(client, users):
    c = category(client)
    err(client.post(f"{G}/categories", json={"name": "TENSES", "name_ta": "x"}, headers=ADMIN), 409, "CONFLICT")
    err(client.post(f"{G}/categories", json={"name": "Other", "name_ta": "x", "slug": "tenses"}, headers=ADMIN), 409)
    err(client.post(f"{G}/categories", json={"name": "Other"}, headers=ADMIN), 422, "VALIDATION_ERROR")
    err(client.post(f"{G}/categories", json={"name": "  ", "name_ta": "x"}, headers=ADMIN), 422)
    err(client.post(f"{G}/categories", json={"name": "A", "name_ta": "x", "colour": "red"}, headers=ADMIN), 422)
    err(client.post(f"{G}/categories", json={"name": "A", "name_ta": "x", "slug": "Bad Slug"}, headers=ADMIN), 422)
    err(client.post(f"{G}/categories", json={"name": "காலம்", "name_ta": "x"}, headers=ADMIN), 422)  # no slug source
    err(client.post(f"{G}/categories", json={"name": "A", "name_ta": "x", "order_index": -1}, headers=ADMIN), 422)
    err(client.post(f"{G}/categories", data="nope", headers=ADMIN, content_type="application/json"), 422)
    err(client.patch(f"{G}/categories/{c['id']}", json={}, headers=ADMIN), 422)
    err(client.patch(f"{G}/categories/999", json={"name": "X"}, headers=ADMIN), 404)
    assert db.session.scalar(select(func.count(EnglishGrammarCategory.id))) == 1


def test_only_admins_change_content_and_see_inactive(client, users):
    err(client.post(f"{G}/categories", json={"name": "Tenses", "name_ta": "x"}, headers=U1), 403, "FORBIDDEN")
    c = category(client)
    for call in (client.patch(f"{G}/categories/{c['id']}", json={"name": "X"}, headers=U1),
                 client.delete(f"{G}/categories/{c['id']}", headers=U1),
                 client.post(f"{G}/lessons", json={"category_id": c["id"]}, headers=U1),
                 client.post(f"{G}/questions", json={}, headers=U1)):
        err(call, 403, "FORBIDDEN")
    ok(client.patch(f"{G}/categories/{c['id']}", json={"is_active": False}, headers=ADMIN))
    assert ok(client.get(f"{G}/categories", headers=U1)) == []
    err(client.get(f"{G}/categories/{c['id']}", headers=U1), 404)
    err(client.get(f"{G}/categories?include_inactive=true", headers=U1), 403)
    assert len(ok(client.get(f"{G}/categories?include_inactive=true", headers=ADMIN))) == 1
    assert ok(client.get(f"{G}/categories/{c['id']}", headers=ADMIN))["is_active"] is False


def test_category_with_lessons_cannot_be_deleted(client, users):
    c = category(client)
    lesson(client, c["id"])
    e = err(client.delete(f"{G}/categories/{c['id']}", headers=ADMIN), 409, "CONFLICT")
    assert "1 lesson" in e["message"]
    assert ok(client.get(f"{G}/categories/{c['id']}", headers=U1))["lesson_count"] == 1


# ---------------------------------------------------------------- lessons

def test_lesson_crud_with_structured_content(client, users):
    c = category(client)
    created = lesson(client, c["id"], summary="Daily habits", order_index=1,
                     rules=[{"rule_en": "Add -s for he/she/it", "rule_ta": "அவன்/அவள் -> -s",
                             "structure": "S + V1(s)"}],
                     forms={"positive": [{"structure": "S + V1(s)", "en": "She works.", "ta": "அவள் வேலை செய்கிறாள்."}],
                            "negative": [{"structure": "S + does not + V1", "en": "She does not work."}]},
                     examples=[{"en": "I drink tea.", "ta": "நான் டீ குடிக்கிறேன்."}],
                     common_mistakes=[{"wrong": "She go.", "right": "She goes.", "why": "-s for she"}],
                     real_life_usage=["Talking about routines"])
    assert created["slug"] == "simple-present" and created["is_reviewed"] is False
    assert created["category"]["slug"] == "tenses" and created["question_count"] == 0
    assert created["forms"]["negative"][0]["en"] == "She does not work."
    assert created["progress"] == {"status": "pending", "best_score": None, "attempts": 0, "completed_at": None,
                                   "last_practised_at": None}
    got = ok(client.get(f"{G}/lessons/{created['id']}", headers=U1))
    assert got["rules"][0]["structure"] == "S + V1(s)" and got["explanation_ta"].startswith("பழக்கங்கள்")

    upd = ok(client.patch(f"{G}/lessons/{created['id']}", json={"is_reviewed": True, "level": "intermediate"},
                          headers=ADMIN))
    assert upd["is_reviewed"] is True and upd["level"] == "intermediate" and upd["rules"] == got["rules"]
    assert ok(client.delete(f"{G}/lessons/{created['id']}", headers=ADMIN)) == {"deleted": created["id"]}
    err(client.get(f"{G}/lessons/{created['id']}", headers=U1), 404)


@pytest.mark.parametrize("bad", [
    {"rules": [{"rule_ta": "only Tamil"}]},
    {"rules": "not a list"},
    {"forms": {"future": []}},
    {"forms": {"positive": [{"structure": "S + V"}]}},
    {"examples": [{"en": "Hi", "audio": "x"}]},
    {"common_mistakes": [{"wrong": "She go."}]},
    {"real_life_usage": ["ok", 3]},
    {"level": "expert"},
    {"explanation_ta": ""},
    {"title": "x" * 201},
    {"category_id": "1"},
    {"is_reviewed": "yes"},
])
def test_lesson_validation(client, users, bad):
    c = category(client)
    body = {"category_id": c["id"], "title": "Simple Present", "level": "beginner", "explanation_en": "e",
            "explanation_ta": "t", **bad}
    err(client.post(f"{G}/lessons", json=body, headers=ADMIN), 422, "VALIDATION_ERROR")


def test_lesson_slug_unique_and_category_must_exist(client, users):
    c = category(client)
    lesson(client, c["id"])
    err(client.post(f"{G}/lessons", json={"category_id": c["id"], "title": "Simple present!", "level": "beginner",
                                          "explanation_en": "e", "explanation_ta": "t"}, headers=ADMIN), 409)
    err(client.post(f"{G}/lessons", json={"category_id": 999, "title": "X", "level": "beginner",
                                          "explanation_en": "e", "explanation_ta": "t"}, headers=ADMIN), 404)


def test_lesson_listing_filters_and_visibility(client, users):
    tenses, nouns = category(client, order_index=2), category(client, name="Nouns", name_ta="பெ", order_index=1)
    a = lesson(client, tenses["id"], title="Simple Present", order_index=1)
    b = lesson(client, tenses["id"], title="Present Perfect", level="intermediate", order_index=1)
    n = lesson(client, nouns["id"], title="Countable Nouns", order_index=1)
    hidden = lesson(client, tenses["id"], title="Draft", is_active=False)

    resp = client.get(f"{G}/lessons", headers=U1)
    assert [x["id"] for x in ok(resp)] == [n["id"], a["id"], b["id"]]  # category order, then level, then position
    assert resp.get_json()["meta"] == {"total": 3, "limit": 50, "offset": 0}
    assert [x["id"] for x in ok(client.get(f"{G}/lessons?level=intermediate", headers=U1))] == [b["id"]]
    assert [x["id"] for x in ok(client.get(f"{G}/categories/{tenses['id']}/lessons", headers=U1))] == [a["id"], b["id"]]
    assert [x["id"] for x in ok(client.get(f"{G}/lessons?category_id={nouns['id']}&limit=1", headers=U1))] == [n["id"]]
    err(client.get(f"{G}/lessons/{hidden['id']}", headers=U1), 404)
    assert ok(client.get(f"{G}/lessons/{hidden['id']}", headers=ADMIN))["is_active"] is False
    assert len(ok(client.get(f"{G}/lessons?include_inactive=1", headers=ADMIN))) == 4
    err(client.get(f"{G}/lessons?include_inactive=1", headers=U1), 403)
    err(client.get(f"{G}/lessons?level=expert", headers=U1), 422)
    err(client.get(f"{G}/lessons?status=done", headers=U1), 422)
    err(client.get(f"{G}/categories/999/lessons", headers=U1), 404)

    db.session.add(EnglishUserProgress(user_id=1, item_type="lesson", lesson_id=a["id"], status="completed", score=0.5))
    db.session.commit()
    assert [x["id"] for x in ok(client.get(f"{G}/lessons?status=completed", headers=U1))] == [a["id"]]
    assert [x["id"] for x in ok(client.get(f"{G}/lessons?status=pending", headers=U1))] == [n["id"], b["id"]]
    assert ok(client.get(f"{G}/lessons?status=completed", headers=U2)) == []  # progress is per user
    assert ok(client.get(f"{G}/categories/{tenses['id']}", headers=U1))["completed_lessons"] == 1


def test_lesson_delete_refused_while_it_has_questions_or_learner_history(client, users):
    c = category(client)
    a, b = lesson(client, c["id"]), lesson(client, c["id"], title="Simple Past")
    question(client, mc(a["id"]))
    assert "practice question" in err(client.delete(f"{G}/lessons/{a['id']}", headers=ADMIN), 409)["message"]
    db.session.add(EnglishUserProgress(user_id=1, item_type="lesson", lesson_id=b["id"], status="completed"))
    db.session.commit()
    assert "progress" in err(client.delete(f"{G}/lessons/{b['id']}", headers=ADMIN), 409)["message"]
    assert db.session.scalar(select(func.count(EnglishUserProgress.id))) == 1


# ---------------------------------------------------------------- questions

def test_question_types_and_positions(client, users):
    les = lesson(client, category(client)["id"])
    q1 = question(client, mc(les["id"]))
    q2 = question(client, {"lesson_id": les["id"], "type": "fill_blank", "prompt": "They ___ football on Sundays.",
                           "answer": ["play", "often play"]})
    q3 = question(client, {"lesson_id": les["id"], "type": "identify_error", "prompt": "Find the mistake.",
                           "options": ["He", "go", "to school", "every day"], "answer": "go",
                           "explanation_en": "Correct: He goes to school every day."})
    q4 = question(client, {"lesson_id": les["id"], "type": "translate", "prompt": "நான் தினமும் படிக்கிறேன்.",
                           "options": ["I study every day.", "I studied yesterday."], "answer": "I study every day."})
    assert [q["order_index"] for q in (q1, q2, q3, q4)] == [1, 2, 3, 4]
    assert q1["level"] == "beginner" and q1["topic"] == "tenses" and q1["is_reviewed"] is False
    assert q2["answer"] == ["play", "often play"] and q2["options"] is None
    listed = ok(client.get(f"{G}/lessons/{les['id']}/questions", headers=ADMIN))
    assert [q["id"] for q in listed] == [q1["id"], q2["id"], q3["id"], q4["id"]] and listed[0]["answer"] == "goes"
    assert ok(client.get(f"{G}/lessons/{les['id']}", headers=U1))["question_count"] == 4


@pytest.mark.parametrize("bad", [
    {"answer": "gone"},                                       # not one of the options
    {"options": ["goes"]},                                    # too few options
    {"options": ["go", "Go", "goes"]},                        # duplicate options
    {"options": None},                                        # choice type needs options
    {"type": "rearrange"},                                    # not a grammar practice type
    {"type": "fill_blank", "prompt": "She goes to work."},    # no blank
    {"type": "fill_blank", "options": ["go", "went"]},        # word bank without the answer
    {"type": "fill_blank", "answer": []},
    {"prompt": ""},
    {"lesson_id": None},
    {"level": "expert"},
    {"is_active": 1},
    {"extra": True},
])
def test_question_validation(client, users, bad):
    les = lesson(client, category(client)["id"])
    err(client.post(f"{G}/questions", json={**mc(les["id"]), **bad}, headers=ADMIN), 422, "VALIDATION_ERROR")
    assert db.session.scalar(select(func.count(EnglishQuizQuestion.id))) == 0


def test_duplicate_question_and_missing_lesson(client, users):
    les = lesson(client, category(client)["id"])
    question(client, mc(les["id"]))
    err(client.post(f"{G}/questions", json=mc(les["id"], prompt="  she ___ TO work every day. "), headers=ADMIN), 409)
    err(client.post(f"{G}/questions", json=mc(999), headers=ADMIN), 404)


def test_learners_never_see_answers_through_content_endpoints(client, users):
    c = category(client)
    les = lesson(client, c["id"])
    q = question(client, mc(les["id"]))
    for url in (f"{G}/lessons/{les['id']}/questions", f"{G}/categories/{c['id']}/questions", f"{G}/questions/{q['id']}"):
        err(client.get(url, headers=U1), 403, "FORBIDDEN")
    for url in (f"{G}/lessons", f"{G}/lessons/{les['id']}", f"{G}/categories"):
        assert '"answer"' not in client.get(url, headers=U1).get_data(as_text=True)


def test_question_update_move_and_delete(client, users):
    c = category(client)
    a, b = lesson(client, c["id"]), lesson(client, c["id"], title="Simple Past")
    q = question(client, mc(a["id"]))
    question(client, mc(b["id"], prompt="They ___ home."))
    upd = ok(client.patch(f"{G}/questions/{q['id']}", json={"options": ["go", "goes", "gone"], "is_reviewed": True},
                          headers=ADMIN))
    assert upd["options"] == ["go", "goes", "gone"] and upd["answer"] == "goes" and upd["is_reviewed"] is True
    err(client.patch(f"{G}/questions/{q['id']}", json={"answer": "went"}, headers=ADMIN), 422)
    moved = ok(client.patch(f"{G}/questions/{q['id']}", json={"lesson_id": b["id"]}, headers=ADMIN))
    assert moved["lesson_id"] == b["id"] and moved["order_index"] == 2  # appended to the new lesson
    by_cat = client.get(f"{G}/categories/{c['id']}/questions?type=multiple_choice&limit=1", headers=ADMIN)
    assert len(ok(by_cat)) == 1 and by_cat.get_json()["meta"]["total"] == 2
    err(client.get(f"{G}/categories/{c['id']}/questions?type=essay", headers=ADMIN), 422)

    assert ok(client.delete(f"{G}/questions/{q['id']}", headers=ADMIN)) == {"deleted": q["id"]}
    err(client.get(f"{G}/questions/{q['id']}", headers=ADMIN), 404)
    err(client.delete(f"{G}/questions/{q['id']}", headers=ADMIN), 404)


def test_answered_question_cannot_be_deleted(client, users):
    les = lesson(client, category(client)["id"])
    q = question(client, mc(les["id"]))
    attempt = EnglishQuizAttempt(user_id=1, quiz_type="grammar", level="beginner", question_ids=[q["id"]], total=1)
    db.session.add(attempt)
    db.session.flush()
    db.session.add(EnglishQuestionAttempt(user_id=1, attempt_id=attempt.id, question_id=q["id"], answer_given="go",
                                          is_correct=False))
    db.session.commit()
    err(client.delete(f"{G}/questions/{q['id']}", headers=ADMIN), 409)
    assert db.session.scalar(select(func.count(EnglishQuestionAttempt.id))) == 1


def test_reorder_questions(client, users):
    c = category(client)
    les, other = lesson(client, c["id"]), lesson(client, c["id"], title="Simple Past")
    ids = [question(client, mc(les["id"], prompt=f"Q{i} ___."))["id"] for i in range(3)]
    foreign = question(client, mc(other["id"], prompt="Other ___."))["id"]
    new = [ids[2], ids[0], ids[1]]
    out = ok(client.put(f"{G}/lessons/{les['id']}/questions/order", json={"question_ids": new}, headers=ADMIN))
    assert [q["id"] for q in out] == new and [q["order_index"] for q in out] == [1, 2, 3]

    e = err(client.put(f"{G}/lessons/{les['id']}/questions/order", json={"question_ids": [ids[0], ids[1], foreign]},
                       headers=ADMIN), 422)
    assert e["details"] == {"missing": [ids[2]], "not_in_lesson": [foreign]}
    for bad in ([ids[0], ids[0], ids[1]], [], "1,2,3", [ids[0], True, ids[1]]):
        err(client.put(f"{G}/lessons/{les['id']}/questions/order", json={"question_ids": bad}, headers=ADMIN), 422)
    err(client.put(f"{G}/lessons/{les['id']}/questions/order", json={"question_ids": new}, headers=U1), 403)
    err(client.put(f"{G}/lessons/999/questions/order", json={"question_ids": new}, headers=ADMIN), 404)
    assert [q["id"] for q in ok(client.get(f"{G}/lessons/{les['id']}/questions", headers=ADMIN))] == new


# ---------------------------------------------------------------- grading rules (no database)

def test_typed_answers_are_compared_leniently_and_choices_exactly():
    assert normalize_text("  She’s   GOING. ") == "she's going"
    assert is_correct("fill_blank", ["play", "often play"], "  Often   PLAY! ")
    assert not is_correct("fill_blank", "play", "plays")
    assert is_correct("multiple_choice", "goes", "goes") and not is_correct("multiple_choice", "goes", "Goes")
    assert clean_submission("multiple_choice", ["go", "goes"], "  goes ") == "goes"
    with pytest.raises(ValidationError):
        clean_submission("multiple_choice", ["go", "goes"], "went")
    with pytest.raises(ValidationError):
        clean_submission("fill_blank", None, "   ")
    with pytest.raises(ValidationError):
        clean_submission("fill_blank", ["go", "goes"], "went")  # word bank: must pick one
    assert clean_definition("fill_blank", "I ___ tea.", None, ["drink", "like"]) == (None, ["drink", "like"])
    with pytest.raises(ValidationError):
        clean_definition("fill_blank", "I ___ tea.", None, ["drink", "Drink"])
