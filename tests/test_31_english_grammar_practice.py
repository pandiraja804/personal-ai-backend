"""English Learning Assistant, stage 3 phase 2: grammar practice (lesson practice, revision, quiz), answer
submission and grading, scores, lesson completion, attempt history, progress, authentication, per-user
isolation, duplicate submissions and transaction rollback."""
import json

import pytest
from sqlalchemy import func, select

from app.extensions import db
from app.models import (EnglishLearnerProfile, EnglishQuestionAttempt, EnglishQuizAttempt, EnglishUserProgress,
                        User)
from app.services import english_grammar_practice_service as practice
from app.utils import auth
from app.utils.auth import issue_token

U1, U2, ADMIN = {"X-User-Id": "1"}, {"X-User-Id": "2"}, {"X-User-Id": "3"}
G = "/api/v1/english/grammar"


def ok(resp, status=200):
    assert resp.status_code == status, resp.get_json()
    return resp.get_json()["data"]


def err(resp, status, code=None):
    assert resp.status_code == status, resp.get_json()
    body = resp.get_json()
    assert body["success"] is False
    if code:
        assert body["error"]["code"] == code, body
    return body["error"]


def post(client, url, body, headers=ADMIN, status=201):
    return ok(client.post(url, json=body, headers=headers), status)


@pytest.fixture
def g(client, ctx):
    """Two categories, four lessons (one without questions), five questions of all four grammar types."""
    db.session.add_all([User(id=1, name="One"), User(id=2, name="Two"), User(id=3, name="Admin", role="admin")])
    db.session.commit()
    tenses = post(client, f"{G}/categories", {"name": "Tenses", "name_ta": "காலங்கள்", "order_index": 1})["id"]
    nouns = post(client, f"{G}/categories", {"name": "Nouns", "name_ta": "பெயர்ச்சொற்கள்", "order_index": 2})["id"]

    def lesson(cat, title, level="beginner", order=1):
        return post(client, f"{G}/lessons", {"category_id": cat, "title": title, "level": level, "order_index": order,
                                             "explanation_en": "e", "explanation_ta": "த"})["id"]

    a, b = lesson(tenses, "Simple Present"), lesson(tenses, "Present Perfect", "intermediate")
    c, empty = lesson(nouns, "Plural Nouns"), lesson(tenses, "Simple Past", order=2)
    q = {
        "mc": post(client, f"{G}/questions", {"lesson_id": a, "type": "multiple_choice", "prompt": "She ___ to work.",
                                              "options": ["go", "goes", "going"], "answer": "goes",
                                              "explanation_en": "-s for she", "explanation_ta": "அவள் -> goes"})["id"],
        "fill": post(client, f"{G}/questions", {"lesson_id": a, "type": "fill_blank",
                                                "prompt": "They ___ football on Sundays.", "answer": "play"})["id"],
        "err": post(client, f"{G}/questions", {"lesson_id": a, "type": "identify_error", "prompt": "Find the mistake.",
                                               "options": ["He", "go", "to school"], "answer": "go"})["id"],
        "tr": post(client, f"{G}/questions", {"lesson_id": b, "type": "translate", "prompt": "நான் சாப்பிட்டேன்.",
                                              "options": ["I have eaten.", "I eat."], "answer": "I have eaten."})["id"],
        "noun": post(client, f"{G}/questions", {"lesson_id": c, "type": "multiple_choice", "prompt": "Two ___.",
                                                "options": ["child", "children"], "answer": "children"})["id"],
    }
    return {"tenses": tenses, "nouns": nouns, "a": a, "b": b, "c": c, "empty": empty, "q": q}


def start(client, headers=U1, status=201, **body):
    return ok(client.post(f"{G}/practice", json=body, headers=headers), status)


def answer(client, attempt_id, question_id, given, headers=U1, status=201):
    return ok(client.post(f"{G}/attempts/{attempt_id}/answers", json={"question_id": question_id, "answer": given},
                          headers=headers), status)


def complete(client, attempt_id, headers=U1):
    return ok(client.post(f"{G}/attempts/{attempt_id}/complete", headers=headers))


def lesson_practice(client, g, answers: dict, headers=U1):
    """Run one lesson practice of lesson a with the given {question key: answer}; returns the completed result."""
    att = start(client, headers, mode="lesson_practice", lesson_id=g["a"])
    for key, given in answers.items():
        answer(client, att["id"], g["q"][key], given, headers)
    return complete(client, att["id"], headers)


# ---------------------------------------------------------------- starting practice

def test_lesson_practice_serves_the_lesson_in_order_without_answers(client, g):
    att = start(client, mode="lesson_practice", lesson_id=g["a"])
    assert att["mode"] == "lesson_practice" and att["status"] == "started" and att["lesson_title"] == "Simple Present"
    assert att["total"] == 3 and att["answered"] == 0 and att["score_pct"] is None and att["level"] == "beginner"
    assert [q["id"] for q in att["questions"]] == [g["q"]["mc"], g["q"]["fill"], g["q"]["err"]]
    assert [q["number"] for q in att["questions"]] == [1, 2, 3]
    for q in att["questions"]:
        assert set(q) == {"number", "id", "type", "prompt", "options", "lesson_id", "is_reviewed"}
    stored = db.session.get(EnglishQuizAttempt, att["id"])
    assert stored.user_id == 1 and stored.quiz_type == "grammar" and stored.question_ids == [q["id"] for q in
                                                                                            att["questions"]]


def test_start_validation(client, g):
    err(client.post(f"{G}/practice", json={}, headers=U1), 422)
    err(client.post(f"{G}/practice", json={"mode": "exam"}, headers=U1), 422)
    err(client.post(f"{G}/practice", json={"mode": "lesson_practice"}, headers=U1), 422)
    err(client.post(f"{G}/practice", json={"mode": "lesson_practice", "lesson_id": g["a"], "limit": 5}, headers=U1), 422)
    err(client.post(f"{G}/practice", json={"mode": "lesson_practice", "lesson_id": "1"}, headers=U1), 422)
    err(client.post(f"{G}/practice", json={"mode": "lesson_practice", "lesson_id": 999}, headers=U1), 404)
    err(client.post(f"{G}/practice", json={"mode": "lesson_practice", "lesson_id": g["empty"]}, headers=U1), 409)
    for limit in (4, 21, "10", True):
        err(client.post(f"{G}/practice", json={"mode": "quiz", "limit": limit}, headers=U1), 422)
    err(client.post(f"{G}/practice", json={"mode": "quiz", "level": "expert"}, headers=U1), 422)
    err(client.post(f"{G}/practice", json={"mode": "revision", "level": "beginner"}, headers=U1), 422)
    assert db.session.scalar(select(func.count(EnglishQuizAttempt.id))) == 0


def test_inactive_content_is_not_served(client, g):
    ok(client.patch(f"{G}/lessons/{g['a']}", json={"is_active": False}, headers=ADMIN))
    err(client.post(f"{G}/practice", json={"mode": "lesson_practice", "lesson_id": g["a"]}, headers=U1), 404)
    ok(client.patch(f"{G}/questions/{g['q']['noun']}", json={"is_active": False}, headers=ADMIN))
    served = {q["id"] for q in start(client, mode="quiz", limit=20)["questions"]}
    assert served == {g["q"]["tr"]}


def test_quiz_mode_selection_and_filters(client, g):
    att = start(client, mode="quiz")
    assert att["mode"] == "quiz" and att["total"] == 5 and att["lesson_id"] is None
    assert {q["id"] for q in att["questions"]} == set(g["q"].values())
    assert len(start(client, mode="quiz", limit=5)["questions"]) == 5
    assert {q["id"] for q in start(client, mode="quiz", category_id=g["nouns"])["questions"]} == {g["q"]["noun"]}
    by_level = start(client, mode="quiz", level="intermediate")
    assert [q["id"] for q in by_level["questions"]] == [g["q"]["tr"]] and by_level["level"] == "intermediate"
    scoped = start(client, mode="quiz", lesson_id=g["a"])
    assert scoped["lesson_id"] == g["a"] and len(scoped["questions"]) == 3
    err(client.post(f"{G}/practice", json={"mode": "quiz", "lesson_id": g["empty"]}, headers=U1), 409)
    err(client.post(f"{G}/practice", json={"mode": "quiz", "category_id": 999}, headers=U1), 404)


# ---------------------------------------------------------------- answering

def test_answers_are_graded_and_feedback_given(client, g):
    att = start(client, mode="lesson_practice", lesson_id=g["a"])
    r = answer(client, att["id"], g["q"]["mc"], "goes")
    assert r["is_correct"] is True and r["correct_answer"] == "goes" and r["explanation_ta"] == "அவள் -> goes"
    assert (r["answered"], r["correct"], r["total"]) == (1, 1, 3)
    assert answer(client, att["id"], g["q"]["fill"], "  PLAY. ")["is_correct"] is True  # typed: lenient
    r = answer(client, att["id"], g["q"]["err"], "He")
    assert r["is_correct"] is False and r["correct_answer"] == "go" and (r["answered"], r["correct"]) == (3, 2)
    rows = db.session.scalars(select(EnglishQuestionAttempt).order_by(EnglishQuestionAttempt.id)).all()
    assert [(x.user_id, x.answer_given, x.is_correct) for x in rows] == [(1, "goes", True), (1, "PLAY.", True),
                                                                         (1, "He", False)]


def test_invalid_answers_are_rejected_without_saving(client, g):
    att = start(client, mode="lesson_practice", lesson_id=g["a"])
    url = f"{G}/attempts/{att['id']}/answers"
    for body in ({"question_id": g["q"]["mc"], "answer": "gone"},       # not an option
                 {"question_id": g["q"]["mc"], "answer": ""},
                 {"question_id": g["q"]["mc"], "answer": ["goes"]},
                 {"question_id": g["q"]["fill"], "answer": "x" * 301},
                 {"question_id": g["q"]["noun"], "answer": "children"},  # not served in this attempt
                 {"question_id": "1", "answer": "goes"},
                 {"answer": "goes"},
                 {"question_id": g["q"]["mc"], "answer": "goes", "time": 3}):
        err(client.post(url, json=body, headers=U1), 422, "VALIDATION_ERROR")
    assert db.session.scalar(select(func.count(EnglishQuestionAttempt.id))) == 0


def test_duplicate_submission_is_rejected_and_stores_one_answer(client, g):
    att = start(client, mode="lesson_practice", lesson_id=g["a"])
    answer(client, att["id"], g["q"]["mc"], "go")
    for given in ("go", "goes"):  # resubmitting (even a different answer) never changes the saved one
        err(client.post(f"{G}/attempts/{att['id']}/answers", json={"question_id": g["q"]["mc"], "answer": given},
                        headers=U1), 409, "ALREADY_ANSWERED")
    rows = db.session.scalars(select(EnglishQuestionAttempt)).all()
    assert len(rows) == 1 and rows[0].answer_given == "go" and rows[0].is_correct is False


def test_attempts_belong_to_their_user(client, g):
    att = start(client, mode="lesson_practice", lesson_id=g["a"])
    err(client.post(f"{G}/attempts/{att['id']}/answers", json={"question_id": g["q"]["mc"], "answer": "goes"},
                    headers=U2), 404, "NOT_FOUND")
    err(client.post(f"{G}/attempts/{att['id']}/complete", headers=U2), 404)
    err(client.get(f"{G}/attempts/{att['id']}", headers=U2), 404)
    assert ok(client.get(f"{G}/attempts", headers=U2)) == []
    err(client.get(f"{G}/attempts/999", headers=U1), 404)
    assert db.session.scalar(select(func.count(EnglishQuestionAttempt.id))) == 0


def test_attempt_details_reveal_answers_only_after_answering(client, g):
    att = start(client, mode="lesson_practice", lesson_id=g["a"])
    answer(client, att["id"], g["q"]["mc"], "go")
    detail = ok(client.get(f"{G}/attempts/{att['id']}", headers=U1))
    first, second = detail["questions"][0], detail["questions"][1]
    assert first["your_answer"] == "go" and first["is_correct"] is False and first["correct_answer"] == "goes"
    assert "correct_answer" not in second and "explanation_en" not in second and second["your_answer"] is None
    assert '"play"' not in json.dumps(detail)  # the unanswered fill-in's answer is nowhere in the response
    complete(client, att["id"])
    detail = ok(client.get(f"{G}/attempts/{att['id']}", headers=U1))
    assert [q["correct_answer"] for q in detail["questions"]] == ["goes", "play", "go"]


# ---------------------------------------------------------------- completing, scores and lesson progress

def test_completion_scores_and_lesson_progress(client, g):
    att = start(client, mode="lesson_practice", lesson_id=g["a"])
    err(client.post(f"{G}/attempts/{att['id']}/complete", headers=U1), 409, "NO_ANSWERS")
    answer(client, att["id"], g["q"]["mc"], "goes")
    answer(client, att["id"], g["q"]["fill"], "plays")
    res = complete(client, att["id"])
    # 1 correct of 2 answered, 3 served: score counts the unanswered question, accuracy does not
    assert (res["total"], res["answered"], res["correct"], res["incorrect"]) == (3, 2, 1, 1)
    assert res["score_pct"] == 33.3 and res["accuracy_pct"] == 50.0 and res["status"] == "completed"
    assert res["lesson_progress"]["status"] == "completed" and res["lesson_progress"]["best_score"] == 0.333
    assert res["lesson_progress"]["attempts"] == 1

    assert complete(client, att["id"]) == res  # repeated completion: same result, nothing counted twice
    assert db.session.scalar(select(EnglishUserProgress.attempts).where(EnglishUserProgress.lesson_id == g["a"])) == 1
    err(client.post(f"{G}/attempts/{att['id']}/answers", json={"question_id": g["q"]["err"], "answer": "go"},
                    headers=U1), 409, "ATTEMPT_COMPLETED")

    worse = lesson_practice(client, g, {"mc": "go"})
    assert worse["score_pct"] == 0.0 and worse["lesson_progress"]["best_score"] == 0.333  # best score kept
    better = lesson_practice(client, g, {"mc": "goes", "fill": "play", "err": "go"})
    assert better["score_pct"] == 100.0 and better["lesson_progress"]["best_score"] == 1.0
    assert better["lesson_progress"]["attempts"] == 3
    profile = db.session.scalar(select(EnglishLearnerProfile).where(EnglishLearnerProfile.user_id == 1))
    assert profile.current_streak == 1 and profile.last_active_date is not None


def test_quiz_and_revision_do_not_complete_lessons(client, g):
    att = start(client, mode="quiz", lesson_id=g["a"])
    answer(client, att["id"], att["questions"][0]["id"], att["questions"][0]["options"][0] if
           att["questions"][0]["options"] else "x")
    res = complete(client, att["id"])
    assert "lesson_progress" not in res
    assert db.session.scalar(select(func.count(EnglishUserProgress.id))) == 0


def test_failed_completion_rolls_back(client, g, monkeypatch):
    att = start(client, mode="lesson_practice", lesson_id=g["a"])
    answer(client, att["id"], g["q"]["mc"], "goes")

    def boom(*args, **kwargs):
        raise RuntimeError("simulated failure while saving lesson progress")

    monkeypatch.setattr(practice, "_record_lesson_completion", boom)
    err(client.post(f"{G}/attempts/{att['id']}/complete", headers=U1), 500, "INTERNAL_ERROR")
    db.session.expire_all()
    stored = db.session.get(EnglishQuizAttempt, att["id"])
    assert stored.status == "started" and stored.completed_at is None and stored.score_pct is None
    assert db.session.scalar(select(func.count(EnglishUserProgress.id))) == 0
    monkeypatch.undo()
    assert complete(client, att["id"])["lesson_progress"]["status"] == "completed"


def test_failed_answer_save_rolls_back(client, g, monkeypatch):
    att = start(client, mode="lesson_practice", lesson_id=g["a"])
    monkeypatch.setattr(practice.progress, "record_activity", lambda *_: (_ for _ in ()).throw(RuntimeError("x")))
    err(client.post(f"{G}/attempts/{att['id']}/answers", json={"question_id": g["q"]["mc"], "answer": "goes"},
                    headers=U1), 500)
    # the answer was committed before the streak update failed: it is saved once and can't be submitted again
    monkeypatch.undo()
    assert db.session.scalar(select(func.count(EnglishQuestionAttempt.id))) == 1
    err(client.post(f"{G}/attempts/{att['id']}/answers", json={"question_id": g["q"]["mc"], "answer": "goes"},
                    headers=U1), 409, "ALREADY_ANSWERED")


# ---------------------------------------------------------------- revision

def test_revision_serves_latest_mistakes_until_corrected(client, g):
    err(client.post(f"{G}/practice", json={"mode": "revision"}, headers=U1), 409, "NOTHING_TO_REVISE")
    lesson_practice(client, g, {"mc": "go", "fill": "play", "err": "He"})  # two mistakes
    rev = start(client, mode="revision")
    assert rev["mode"] == "revision" and [q["id"] for q in rev["questions"]] == [g["q"]["mc"], g["q"]["err"]]
    assert [q["id"] for q in start(client, mode="revision", limit=1)["questions"]] == [g["q"]["mc"]]
    err(client.post(f"{G}/practice", json={"mode": "revision", "category_id": g["nouns"]}, headers=U1), 409)
    err(client.post(f"{G}/practice", json={"mode": "revision"}, headers=U2), 409)  # mistakes are per user

    answer(client, rev["id"], g["q"]["mc"], "goes")  # corrected: drops out of revision
    complete(client, rev["id"])
    assert [q["id"] for q in start(client, mode="revision")["questions"]] == [g["q"]["err"]]


# ---------------------------------------------------------------- history

def test_attempt_history_filters_and_pagination(client, g):
    lesson_practice(client, g, {"mc": "goes"})
    quiz = start(client, mode="quiz", category_id=g["nouns"])
    start(client, U2, mode="quiz")
    resp = client.get(f"{G}/attempts", headers=U1)
    items = ok(resp)
    assert [a["mode"] for a in items] == ["quiz", "lesson_practice"] and resp.get_json()["meta"]["total"] == 2
    assert [a["id"] for a in ok(client.get(f"{G}/attempts?status=started", headers=U1))] == [quiz["id"]]
    assert [a["mode"] for a in ok(client.get(f"{G}/attempts?mode=lesson_practice", headers=U1))] == ["lesson_practice"]
    assert len(ok(client.get(f"{G}/attempts?lesson_id={g['a']}", headers=U1))) == 1
    assert len(ok(client.get(f"{G}/attempts?limit=1&offset=1", headers=U1))) == 1
    done = ok(client.get(f"{G}/attempts?status=completed", headers=U1))[0]
    assert done["lesson_title"] == "Simple Present" and done["score_pct"] == 33.3 and done["accuracy_pct"] == 100.0
    for bad in ("mode=exam", "status=done", "lesson_id=x", "limit=0"):
        err(client.get(f"{G}/attempts?{bad}", headers=U1), 422)


# ---------------------------------------------------------------- progress

def test_progress_summary_lessons_and_categories(client, g):
    empty = ok(client.get(f"{G}/progress", headers=U1))
    assert empty == {"categories": 2, "lessons": {"total": 4, "completed": 0, "pending": 4},
                     "questions": {"total": 5, "attempted": 0},
                     "answers": {"total": 0, "correct": 0, "incorrect": 0, "accuracy_pct": None},
                     "attempts_completed": 0}

    lesson_practice(client, g, {"mc": "goes", "fill": "plays", "err": "go"})   # 2 of 3
    lesson_practice(client, g, {"mc": "goes"})                                   # 1 of 1 more
    quiz = start(client, mode="quiz", category_id=g["nouns"])
    answer(client, quiz["id"], g["q"]["noun"], "child")                          # wrong, not completed

    s = ok(client.get(f"{G}/progress", headers=U1))
    assert s["lessons"] == {"total": 4, "completed": 1, "pending": 3}
    assert s["questions"] == {"total": 5, "attempted": 4}
    assert s["answers"] == {"total": 5, "correct": 3, "incorrect": 2, "accuracy_pct": 60.0}
    assert s["attempts_completed"] == 2

    by_lesson = {x["lesson_id"]: x for x in ok(client.get(f"{G}/progress/lessons", headers=U1))}
    a, c, b = by_lesson[g["a"]], by_lesson[g["c"]], by_lesson[g["b"]]
    assert (a["status"], a["best_score"], a["attempts"], a["questions_total"], a["questions_attempted"]) == \
        ("completed", 0.667, 2, 3, 3)
    assert (a["answers"], a["correct"], a["accuracy_pct"]) == (4, 3, 75.0) and a["last_practised_at"]
    assert (c["status"], c["answers"], c["correct"], c["accuracy_pct"]) == ("in_progress", 1, 0, 0.0)
    assert (b["status"], b["answers"], b["accuracy_pct"], b["last_practised_at"]) == ("not_started", 0, None, None)
    assert [x["lesson_id"] for x in ok(client.get(f"{G}/progress/lessons?category_id={g['nouns']}",
                                                  headers=U1))] == [g["c"]]
    assert [x["lesson_id"] for x in ok(client.get(f"{G}/progress/lessons?level=intermediate",
                                                  headers=U1))] == [g["b"]]
    err(client.get(f"{G}/progress/lessons?category_id=999", headers=U1), 404)

    cats = {x["slug"]: x for x in ok(client.get(f"{G}/progress/categories", headers=U1))}
    assert (cats["tenses"]["lessons_total"], cats["tenses"]["lessons_completed"], cats["tenses"]["lessons_pending"]) \
        == (3, 1, 2)
    assert (cats["tenses"]["answers"], cats["tenses"]["correct"], cats["tenses"]["accuracy_pct"]) == (4, 3, 75.0)
    assert (cats["nouns"]["answers"], cats["nouns"]["incorrect"]) == (1, 1)

    other = ok(client.get(f"{G}/progress", headers=U2))  # another learner's progress is untouched
    assert other["answers"]["total"] == 0 and other["lessons"]["completed"] == 0


# ---------------------------------------------------------------- authentication (real tokens)

@pytest.fixture
def auth_on(app):
    old = app.config["AUTH_REQUIRED"]
    app.config["AUTH_REQUIRED"] = True
    auth._failures.clear()
    yield
    app.config["AUTH_REQUIRED"] = old


def test_grammar_endpoints_require_a_token_and_use_its_user(client, g, auth_on):
    for method, url in (("get", f"{G}/categories"), ("get", f"{G}/lessons"), ("post", f"{G}/practice"),
                        ("get", f"{G}/attempts"), ("get", f"{G}/progress"), ("post", f"{G}/categories")):
        err(getattr(client, method)(url, json={}), 401)
    one = {"Authorization": f"Bearer {issue_token(db.session.get(User, 1))}"}
    admin = {"Authorization": f"Bearer {issue_token(db.session.get(User, 3))}"}
    att = start(client, {**one, "X-User-Id": "2"}, mode="lesson_practice", lesson_id=g["a"])  # header ignored
    assert db.session.get(EnglishQuizAttempt, att["id"]).user_id == 1
    err(client.post(f"{G}/categories", json={"name": "X", "name_ta": "x"}, headers=one), 403, "FORBIDDEN")
    ok(client.post(f"{G}/categories", json={"name": "X", "name_ta": "x"}, headers=admin), 201)
    err(client.get(f"{G}/progress", headers={"Authorization": "Bearer not-a-token"}), 401)


# ---------------------------------------------------------------- concurrency (parallel requests, separate connections)

def _parallel(app, n, request):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    barrier = Barrier(n)

    def run(_):
        with app.test_client() as c:
            barrier.wait()
            return request(c).status_code

    with ThreadPoolExecutor(n) as pool:
        return sorted(pool.map(run, range(n)))


def test_parallel_duplicate_submissions_store_one_answer(app, client, g):
    att = start(client, mode="lesson_practice", lesson_id=g["a"])
    codes = _parallel(app, 6, lambda c: c.post(f"{G}/attempts/{att['id']}/answers",
                                               json={"question_id": g["q"]["mc"], "answer": "goes"}, headers=U1))
    assert codes == [201] + [409] * 5
    assert db.session.scalar(select(func.count(EnglishQuestionAttempt.id))) == 1


def test_parallel_completions_count_once(app, client, g):
    att = start(client, mode="lesson_practice", lesson_id=g["a"])
    answer(client, att["id"], g["q"]["mc"], "goes")
    codes = _parallel(app, 5, lambda c: c.post(f"{G}/attempts/{att['id']}/complete", headers=U1))
    assert codes == [200] * 5
    db.session.expire_all()
    p = db.session.scalar(select(EnglishUserProgress).where(EnglishUserProgress.lesson_id == g["a"]))
    assert p.attempts == 1 and p.status == "completed"
