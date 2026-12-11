"""English vocabulary: practice questions, answer checking, learning stats and the starter list loader."""
import pytest
from sqlalchemy import func, select

from app.extensions import db
from app.models import EnglishUserProgress, EnglishVocabulary, User
from app.services import english_import_service as imp
from app.services import english_vocab_practice_service as practice

U1 = {"X-User-Id": "1"}
U2 = {"X-User-Id": "2"}
ADMIN = {"X-User-Id": "3"}
BASE = "/api/v1/english/vocabulary"


def row(word, pos="verb", ta=None, definition=None, example=None, rank=None):
    return {"word": word, "part_of_speech": pos, "tamil_meaning": ta or f"{word}-தமிழ்",
            "simple_definition": definition or f"Meaning of {word}.", "difficulty": "beginner",
            "frequency_rank": rank, "examples": [{"en": example or f"I {word} every day.", "ta": "தினமும்."}]}


SAMPLE = [row("go", ta="போ", rank=1), row("come", ta="வா", rank=2), row("eat", ta="சாப்பிடு", rank=3),
          row("drink", ta="குடி", rank=4), row("sleep", ta="தூங்கு", rank=5),
          row("work", ta="வேலை செய்", example="She works in a hospital.", rank=6),
          row("read", ta="படி", rank=7), row("good", pos="adjective", ta="நல்ல", example="A good day.", rank=8)]


@pytest.fixture
def words(ctx):
    db.session.add_all([User(id=1, name="One"), User(id=2, name="Two"), User(id=3, name="Admin", role="admin")])
    db.session.commit()
    assert imp.import_rows(SAMPLE).inserted == len(SAMPLE)
    return {w.word: w.id for w in db.session.scalars(select(EnglishVocabulary))}


def answer(client, word_id, qtype, given, headers=U1):
    return client.post(f"{BASE}/practice/answer", json={"word_id": word_id, "type": qtype, "answer": given},
                       headers=headers)


# ---------------------------------------------------------------- building questions

def test_today_practice_rotates_through_every_type(client, words):
    res = client.get(f"{BASE}/practice?source=today&limit=5", headers=U1)
    assert res.status_code == 200
    data = res.get_json()["data"]
    assert data["total"] == 5
    assert [q["type"] for q in data["questions"]] == ["meaning", "word", "definition", "fill_blank", "sentence"]
    for q in data["questions"]:
        assert "answer" not in q and "correct_answer" not in q  # the browser never gets the answer
        if q["type"] != "sentence":
            assert len(q["options"]) == 4 and len({o.lower() for o in q["options"]}) == 4


def test_word_question_hides_the_english_word_and_fill_blank_blanks_it(client, words):
    qs = client.get(f"{BASE}/practice?word_ids={words['go']}", headers=U1).get_json()["data"]["questions"]
    by_type = {q["type"]: q for q in qs}
    assert set(by_type) == {"meaning", "word", "definition", "fill_blank", "sentence"}
    assert by_type["word"]["word"] is None and by_type["word"]["prompt_ta"] == "போ"
    assert by_type["meaning"]["word"] == "go" and "போ" in by_type["meaning"]["options"]
    assert by_type["fill_blank"]["sentence"] == "I ___ every day."
    assert "go" in by_type["fill_blank"]["options"]


def test_fill_blank_falls_back_when_no_example_contains_the_word(client, words):
    qs = client.get(f"{BASE}/practice?word_ids={words['work']}&types=fill_blank", headers=U1).get_json()["data"]
    assert qs["questions"][0]["type"] == "word"  # "She works ..." does not contain "work" itself
    assert answer(client, words["work"], "fill_blank", "work").status_code == 422


def test_practice_validation(client, words):
    assert client.get(f"{BASE}/practice?source=nope", headers=U1).status_code == 422
    assert client.get(f"{BASE}/practice?source=words", headers=U1).status_code == 422
    assert client.get(f"{BASE}/practice?word_ids=999", headers=U1).status_code == 422
    assert client.get(f"{BASE}/practice?word_ids=a,b", headers=U1).status_code == 422
    assert client.get(f"{BASE}/practice?types=essay", headers=U1).status_code == 422
    assert client.get(f"{BASE}/practice?limit=0", headers=U1).status_code == 422
    assert client.get(f"{BASE}/practice?source=difficult", headers=U1).get_json()["data"]["total"] == 0


# ---------------------------------------------------------------- answers

def test_correct_and_wrong_answers_are_checked_on_the_server_and_stored(client, words):
    ok = answer(client, words["go"], "meaning", "  போ ").get_json()["data"]
    assert ok["is_correct"] is True and ok["scored"] is True and ok["correct_answer"] == "போ"
    assert ok["explanation"]["definition"] == "Meaning of go." and ok["explanation"]["example_en"]
    bad = answer(client, words["go"], "word", "come").get_json()["data"]
    assert bad["is_correct"] is False and bad["correct_answer"] == "go"
    assert bad["chosen_note"] == "“come” means வா."
    assert bad["word_stats"] == {"attempts": 2, "correct": 1, "accuracy_pct": 50.0}
    p = db.session.scalar(select(EnglishUserProgress).where(EnglishUserProgress.user_id == 1))
    assert p.status == "learning" and p.attempts == 2  # practising does not mark the word learned
    assert bad["stats"]["answered"] == 2 and bad["stats"]["correct"] == 1 and bad["stats"]["accuracy_pct"] == 50.0
    assert bad["stats"]["streak"] == 1


def test_wrong_tamil_choice_explains_whose_meaning_it_is(client, words):
    bad = answer(client, words["go"], "meaning", "வா").get_json()["data"]
    assert bad["is_correct"] is False and bad["chosen_note"] == "“வா” is the meaning of “come”."


def test_difficult_words_are_the_mostly_wrong_ones(client, words):
    answer(client, words["eat"], "word", "drink")
    answer(client, words["eat"], "word", "eat")
    answer(client, words["eat"], "word", "sleep")
    answer(client, words["go"], "word", "go")
    stats = client.get(f"{BASE}/stats", headers=U1).get_json()["data"]
    assert stats["difficult_words"] == 1
    qs = client.get(f"{BASE}/practice?source=difficult", headers=U1).get_json()["data"]["questions"]
    assert {q["word_id"] for q in qs} == {words["eat"]} and len(qs) == 5  # one word: every question type


def test_sentence_is_checked_but_never_scored(client, words):
    good = answer(client, words["work"], "sentence", "My father worked in Chennai.").get_json()["data"]
    assert good["scored"] is False and good["accepted"] is True and good["is_correct"] is None
    assert good["feedback"] == []
    missing = answer(client, words["go"], "sentence", "This is a good day").get_json()["data"]
    assert missing["accepted"] is False  # "good" is not a form of "go"
    assert any("Use the word" in f for f in missing["feedback"])
    tips = answer(client, words["go"], "sentence", "we go home now").get_json()["data"]
    assert tips["accepted"] is True and len(tips["feedback"]) == 2  # capital letter + full stop tips
    assert client.get(f"{BASE}/stats", headers=U1).get_json()["data"]["answered"] == 0


def test_answer_validation(client, words):
    assert answer(client, words["go"], "meaning", "").status_code == 422
    assert answer(client, words["go"], "essay", "x").status_code == 422
    assert answer(client, 999, "meaning", "x").status_code == 404
    assert answer(client, words["go"], "sentence", "x" * 301).status_code == 422


def test_results_are_per_user(client, words):
    answer(client, words["go"], "meaning", "போ", headers=U1)
    s2 = client.get(f"{BASE}/stats", headers=U2).get_json()["data"]
    assert s2["answered"] == 0 and s2["accuracy_pct"] is None and s2["streak"] == 0


# ---------------------------------------------------------------- stats

def test_stats_follow_learning(client, words):
    s = client.get(f"{BASE}/stats", headers=U1).get_json()["data"]
    assert s == {"total_words": 8, "goal": 5, "learned_today": 0, "remaining_today": 5, "goal_completed": False,
                 "learned_total": 0, "answered": 0, "correct": 0, "accuracy_pct": None, "difficult_words": 0,
                 "review_due": 0, "streak": 0, "longest_streak": 0}
    for w in ("go", "come"):
        client.post(f"{BASE}/learned", json={"word_id": words[w]}, headers=U1)
    s = client.get(f"{BASE}/stats", headers=U1).get_json()["data"]
    assert s["learned_today"] == 2 and s["remaining_today"] == 3 and s["learned_total"] == 2 and s["streak"] == 1
    qs = client.get(f"{BASE}/practice?source=learned", headers=U1).get_json()["data"]["questions"]
    assert sorted(q["word_id"] for q in qs) == sorted([words["go"], words["come"]])


def test_stats_on_an_empty_word_list(client, ctx):
    db.session.add(User(id=1, name="One"))
    db.session.commit()
    s = client.get(f"{BASE}/stats", headers=U1).get_json()["data"]
    assert s["total_words"] == 0 and s["learned_total"] == 0
    assert client.get(f"{BASE}/practice", headers=U1).get_json()["data"]["total"] == 0


# ---------------------------------------------------------------- starter list

def test_starter_list_is_admin_only_and_adds_missing_words_only(client, words):
    assert client.post(f"{BASE}/starter", headers=U1).status_code == 403
    go = db.session.get(EnglishVocabulary, words["go"])
    go.tamil_meaning = "edited by admin"
    db.session.commit()
    res = client.post(f"{BASE}/starter", headers=ADMIN)
    assert res.status_code == 200
    first = res.get_json()["data"]
    assert first["inserted"] > 250 and first["rejected"] == 0 and first["updated"] == 0
    db.session.expire_all()
    assert db.session.get(EnglishVocabulary, words["go"]).tamil_meaning == "edited by admin"
    again = client.post(f"{BASE}/starter", headers=ADMIN).get_json()["data"]
    assert again["inserted"] == 0 and again["total_words"] == first["total_words"]
    assert db.session.scalar(select(func.count(EnglishVocabulary.id))) == first["total_words"]


# ---------------------------------------------------------------- larger daily goals (5, 10, 20, 30, 50)

@pytest.mark.parametrize("goal", [5, 10, 20, 30, 50])
def test_daily_goal_sets_todays_words_progress_and_practice(client, ctx, goal):
    db.session.add(User(id=1, name="One"))
    db.session.commit()
    imp.import_rows(imp.starter_rows(), source="curated", reviewed=False)
    assert client.patch("/api/v1/english/progress/profile", json={"daily_word_goal": goal}, headers=U1).status_code == 200

    daily = client.get(f"{BASE}/daily", headers=U1).get_json()["data"]
    ids = [w["id"] for w in daily["words"]]
    assert daily["goal"] == goal and len(ids) == goal and len(set(ids)) == goal  # no duplicates
    assert client.get(f"{BASE}/daily", headers=U1).get_json()["data"]["words"] == daily["words"]  # stable

    learn = ids[: goal // 2 + 1]
    for wid in learn:
        client.post(f"{BASE}/learned", json={"word_id": wid}, headers=U1)
    s = client.get(f"{BASE}/stats", headers=U1).get_json()["data"]
    assert (s["goal"], s["learned_today"], s["remaining_today"], s["learned_total"], s["streak"]) == \
        (goal, len(learn), goal - len(learn), len(learn), 1)
    after = client.get(f"{BASE}/daily", headers=U1).get_json()["data"]
    assert [w["id"] for w in after["words"]] == ids  # learned words stay in today's list, same order
    assert after["remaining"] == goal - len(learn) and not after["completed"]

    qs = client.get(f"{BASE}/practice?source=today&limit={goal}", headers=U1).get_json()["data"]
    assert qs["total"] == goal and {q["word_id"] for q in qs["questions"]} == set(ids)

    for wid in ids[len(learn):]:
        client.post(f"{BASE}/learned", json={"word_id": wid}, headers=U1)
    done = client.get(f"{BASE}/stats", headers=U1).get_json()["data"]
    assert done["goal_completed"] and done["learned_today"] == goal and done["remaining_today"] == 0


def test_lowering_the_goal_keeps_progress(client, ctx):
    db.session.add(User(id=1, name="One"))
    db.session.commit()
    imp.import_rows(imp.starter_rows(), source="curated", reviewed=False)
    client.patch("/api/v1/english/progress/profile", json={"daily_word_goal": 20}, headers=U1)
    ids = [w["id"] for w in client.get(f"{BASE}/daily", headers=U1).get_json()["data"]["words"]]
    for wid in ids[:12]:
        client.post(f"{BASE}/learned", json={"word_id": wid}, headers=U1)
    client.patch("/api/v1/english/progress/profile", json={"daily_word_goal": 10}, headers=U1)
    d = client.get(f"{BASE}/daily", headers=U1).get_json()["data"]
    assert d["learned_today"] == 12 and d["remaining"] == 0 and d["completed"]
    assert client.get(f"{BASE}/stats", headers=U1).get_json()["data"]["learned_total"] == 12


def test_practice_limit_follows_the_largest_goal(client, words):
    assert client.get(f"{BASE}/practice?limit=50", headers=U1).status_code == 200
    assert client.get(f"{BASE}/practice?limit=51", headers=U1).status_code == 422
