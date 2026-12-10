"""English Learning Assistant, stage 2: vocabulary import, browse/search, daily words, favourites,
learned/review, admin-only editing and per-user isolation."""
import csv
import json
import time
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app.extensions import db
from app.models import EnglishSavedWord, EnglishUserProgress, EnglishVocabulary, User
from app.services import english_import_service as imp
from app.services import english_vocabulary_service as vocab

U1 = {"X-User-Id": "1"}
U2 = {"X-User-Id": "2"}
ADMIN = {"X-User-Id": "3"}
BASE = "/api/v1/english/vocabulary"


def row(word, pos="verb", level="beginner", rank=None, **kw):
    r = {"word": word, "part_of_speech": pos, "tamil_meaning": kw.pop("ta", f"{word}-ta"),
         "simple_definition": kw.pop("definition", f"Meaning of {word}."), "difficulty": level,
         "frequency_rank": rank, "examples": [{"en": f"I {word} every day.", "ta": "தினமும்."}]}
    r.update(kw)
    return r


SAMPLE = [row("go", rank=1), row("come", rank=2), row("eat", rank=3), row("drink", rank=4),
          row("sleep", rank=5), row("work", rank=6), row("read", rank=7),
          row("achieve", level="intermediate", rank=50), row("improve", level="intermediate", rank=51),
          row("abandon", level="advanced", rank=90), row("good", pos="adjective", rank=8, ta="நல்ல"),
          row("give up", pos="phrasal_verb", level="intermediate", rank=60)]


@pytest.fixture
def users(ctx):
    db.session.add_all([User(id=1, name="One"), User(id=2, name="Two"), User(id=3, name="Admin", role="admin")])
    db.session.commit()


@pytest.fixture
def words(users):
    report = imp.import_rows(SAMPLE)
    assert report.inserted == len(SAMPLE)
    return {w.word: w.id for w in db.session.scalars(select(EnglishVocabulary))}


def count():
    return db.session.scalar(select(func.count(EnglishVocabulary.id)))


# ---------------------------------------------------------------- importer

def test_dry_run_writes_nothing(ctx):
    report = imp.import_rows(SAMPLE, dry_run=True)
    assert report.inserted == len(SAMPLE) and report.dry_run
    assert count() == 0


def test_import_is_idempotent_and_updates_changes(ctx):
    first = imp.import_rows(SAMPLE)
    assert (first.inserted, first.updated, first.unchanged) == (len(SAMPLE), 0, 0)
    again = imp.import_rows(SAMPLE)
    assert (again.inserted, again.updated, again.unchanged) == (0, 0, len(SAMPLE))
    assert count() == len(SAMPLE)

    changed = [dict(r) for r in SAMPLE]
    changed[0]["tamil_meaning"] = "போ / செல்"
    changed[0]["word"] = "  GO "  # same word after normalisation: an update, not a new row
    third = imp.import_rows(changed)
    assert (third.inserted, third.updated, third.unchanged) == (0, 1, len(SAMPLE) - 1)
    assert db.session.scalar(select(EnglishVocabulary.tamil_meaning).where(
        EnglishVocabulary.word_normalized == "go")) == "போ / செல்"
    skipped = imp.import_rows([row("go", ta="other")], update_existing=False)
    assert skipped.skipped_existing == 1 and count() == len(SAMPLE)


def test_same_word_with_another_part_of_speech_is_a_separate_entry(ctx):
    report = imp.import_rows([row("work", pos="verb"), row("work", pos="noun")])
    assert report.inserted == 2 and not report.rejected


def test_duplicates_in_file_and_invalid_rows_are_rejected_with_reasons(ctx):
    rows = [row("go"), row("Go"), row("bad1"), {"word": "run", "part_of_speech": "gerund", "tamil_meaning": "x"},
            {"word": "walk", "part_of_speech": "verb"}, row("sit", level="expert"), row("stand", rank="first"),
            row("open", cefr_level="Z9"), "not an object", row("close", examples=[{"ta": "only tamil"}])]
    report = imp.import_rows(rows)
    assert report.inserted == 1
    reasons = {r["row"]: r["errors"] for r in report.rejected}
    assert "duplicate of row 1" in reasons[2]
    assert "only English letters" in reasons[3]
    assert "part_of_speech" in reasons[4]
    assert "tamil_meaning" in reasons[5] and "required" in reasons[5]
    assert "difficulty" in reasons[6]
    assert "frequency_rank" in reasons[7]
    assert "cefr_level" in reasons[8]
    assert "not an object" in reasons[9]
    assert "English sentence" in reasons[10]
    assert count() == 1


def test_aliases_and_flexible_list_formats(ctx):
    r = imp.validate_row({"word": "Look after", "part_of_speech": "Phrasal Verb", "tamil_meaning": "கவனி",
                          "difficulty": "medium", "cefr_level": "b1", "frequency_rank": " 12 ",
                          "synonyms": "take care of; care for, care for", "examples": "Look after him | அவனைக் கவனி"})
    assert r["part_of_speech"] == "phrasal_verb" and r["difficulty"] == "intermediate"
    assert r["cefr_level"] == "B1" and r["frequency_rank"] == 12 and r["word_normalized"] == "look after"
    assert r["synonyms"] == ["take care of", "care for"]
    assert r["examples"] == [{"en": "Look after him", "ta": "அவனைக் கவனி"}]


def test_csv_and_json_files(ctx, tmp_path):
    csv_path = tmp_path / "words.csv"
    with open(csv_path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["word", "part_of_speech", "tamil_meaning", "difficulty", "synonyms", "example_en", "example_ta"])
        w.writerow(["happy", "adj", "மகிழ்ச்சி", "easy", "glad;joyful", "I am happy.", "நான் மகிழ்ச்சியாக இருக்கிறேன்."])
        w.writerow(["", "noun", "x", "", "", "", ""])
    rows = imp.read_file(str(csv_path))
    report = imp.import_rows(rows)
    assert report.inserted == 1 and len(report.rejected) == 1
    happy = db.session.scalar(select(EnglishVocabulary).where(EnglishVocabulary.word_normalized == "happy"))
    assert happy.part_of_speech == "adjective" and happy.synonyms == ["glad", "joyful"]
    assert happy.examples == [{"en": "I am happy.", "ta": "நான் மகிழ்ச்சியாக இருக்கிறேன்."}]

    json_path = tmp_path / "words.json"
    json_path.write_text(json.dumps({"words": [row("smile")]}), encoding="utf-8")
    assert imp.import_rows(imp.read_file(str(json_path))).inserted == 1

    report_path = tmp_path / "rejected.csv"
    imp.write_rejected_csv(report, str(report_path))
    lines = report_path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "row,word,errors" and "required" in lines[1]

    with pytest.raises(imp.RowError):
        imp.parse_csv("name,meaning\nx,y\n")
    with pytest.raises(imp.RowError):
        imp.parse_json('{"items": []}')


def test_ten_thousand_rows_import_quickly_and_rerun_cleanly(ctx):
    letters = "abcdefghijklmnopqrstuvwxyz"

    def name(i):
        s = ""
        for _ in range(4):
            s, i = s + letters[i % 26], i // 26
        return "w" + s

    rows = [row(name(i), rank=i + 1) for i in range(10_000)]
    started = time.monotonic()
    report = imp.import_rows(rows)
    first = time.monotonic() - started
    assert report.inserted == 10_000 and not report.rejected
    assert count() == 10_000
    again = imp.import_rows(rows)
    assert again.unchanged == 10_000 and again.inserted == 0 and count() == 10_000
    assert first < 60, f"10k import took {first:.1f}s"


def test_starter_dataset_is_valid(ctx):
    rows = imp.starter_rows()
    assert 300 <= len(rows) <= 500
    report = imp.import_rows(rows, dry_run=True, source="curated", reviewed=False)
    assert report.rejected == [] and report.inserted == len(rows)
    for r in rows:  # every starter word is complete enough for the flashcards
        for key in ("tamil_meaning", "simple_definition", "pronunciation_ipa", "pronunciation_hint", "cefr_level"):
            assert r.get(key), (r["word"], key)
        assert r["examples"] and r["examples"][0]["en"] and r["examples"][0]["ta"], r["word"]
    levels = {r["difficulty"] for r in rows}
    assert levels == {"beginner", "intermediate", "advanced"}
    assert count() == 0


def test_cli_seed_and_import_commands(app, ctx, tmp_path):
    runner = app.test_cli_runner()
    dry = runner.invoke(args=["english", "seed-vocab", "--dry-run"])
    assert dry.exit_code == 0, dry.output
    assert "DRY RUN" in dry.output.upper() and count() == 0
    res = runner.invoke(args=["english", "seed-vocab"])
    assert res.exit_code == 0, res.output
    seeded = count()
    assert seeded >= 300
    assert db.session.scalar(select(func.count(EnglishVocabulary.id)).where(
        EnglishVocabulary.source == "curated", EnglishVocabulary.is_reviewed.is_(False))) == seeded
    res = runner.invoke(args=["english", "seed-vocab"])
    assert res.exit_code == 0 and count() == seeded

    path = tmp_path / "extra.json"
    path.write_text(json.dumps([row("zebra-crossing", pos="noun"), row("go"), {"word": "x1"}]), encoding="utf-8")
    report_path = tmp_path / "rej.csv"
    res = runner.invoke(args=["english", "import-vocab", str(path), "--report", str(report_path)])
    assert res.exit_code == 0, res.output
    assert count() == seeded + 1 and report_path.exists()
    missing = runner.invoke(args=["english", "import-vocab", str(tmp_path / "nope.csv")])
    assert missing.exit_code != 0


# ---------------------------------------------------------------- browse / search

def test_list_filters_and_pagination(client, words):
    r = client.get(f"{BASE}?limit=5", headers=U1)
    body = r.get_json()
    assert r.status_code == 200 and body["meta"]["total"] == len(SAMPLE) and len(body["data"]) == 5
    assert [w["word"] for w in body["data"]][:3] == ["go", "come", "eat"]  # most common first
    first = body["data"][0]
    assert {"tamil_meaning", "examples", "saved", "learned", "is_reviewed"} <= set(first)

    adv = client.get(f"{BASE}?difficulty=advanced", headers=U1).get_json()
    assert [w["word"] for w in adv["data"]] == ["abandon"]
    pv = client.get(f"{BASE}?part_of_speech=phrasal_verb", headers=U1).get_json()
    assert [w["word"] for w in pv["data"]] == ["give up"]
    page2 = client.get(f"{BASE}?limit=5&offset=10", headers=U1).get_json()
    assert len(page2["data"]) == 2

    for bad in ("difficulty=expert", "part_of_speech=gerund", "status=maybe"):
        assert client.get(f"{BASE}?{bad}", headers=U1).status_code == 422


def test_search_matches_word_tamil_and_definition_with_exact_first(client, words):
    imp.import_rows([row("goal", pos="noun", rank=200), row("forgo", rank=300)])
    hits = [w["word"] for w in client.get(f"{BASE}/search?q=go", headers=U1).get_json()["data"]]
    assert hits[0] == "go" and hits.index("goal") < hits.index("forgo")
    tamil = client.get(f"{BASE}/search?q=நல்ல", headers=U1).get_json()["data"]
    assert [w["word"] for w in tamil] == ["good"]
    by_def = client.get(f"{BASE}?q=meaning of achieve", headers=U1).get_json()["data"]
    assert [w["word"] for w in by_def] == ["achieve"]
    assert client.get(f"{BASE}/search?q=%25", headers=U1).get_json()["data"] == []  # % is literal
    assert client.get(f"{BASE}/search?q=", headers=U1).status_code == 422
    assert client.get(f"{BASE}/search?q={'a' * 101}", headers=U1).status_code == 422


def test_get_word_and_missing_word(client, words):
    r = client.get(f"{BASE}/{words['go']}", headers=U1)
    assert r.status_code == 200 and r.get_json()["data"]["word"] == "go"
    assert client.get(f"{BASE}/999999", headers=U1).status_code == 404


# ---------------------------------------------------------------- daily words / word of the day

def test_daily_words_follow_goal_and_level_and_stay_stable(client, words, freeze):
    freeze("2026-12-10 09:00")
    d = client.get(f"{BASE}/daily", headers=U1).get_json()["data"]
    assert d["goal"] == 5 and d["level"] == "beginner" and d["date"] == "2026-12-10"
    assert [w["word"] for w in d["words"]] == ["go", "come", "eat", "drink", "sleep"]
    assert (d["learned_today"], d["remaining"], d["completed"]) == (0, 5, False)

    r = client.post(f"{BASE}/learned", json={"word_id": words["come"]}, headers=U1)
    assert r.status_code == 200 and r.get_json()["data"]["today"] == {"learned_today": 1, "goal": 5,
                                                                         "completed": False}
    d = client.get(f"{BASE}/daily", headers=U1).get_json()["data"]
    assert [w["word"] for w in d["words"]] == ["come", "go", "eat", "drink", "sleep"]  # same five words
    assert d["learned_today"] == 1 and d["words"][0]["learned"] and d["streak"] == 1

    client.put("/api/v1/english/progress/profile", json={"daily_word_goal": 10, "level": "intermediate"},
               headers=U1)
    d = client.get(f"{BASE}/daily", headers=U1).get_json()["data"]
    assert d["goal"] == 10 and len(d["words"]) == 10
    assert [w["word"] for w in d["words"]][1:4] == ["achieve", "improve", "give up"]  # learner's level first

    freeze("2026-12-11 09:00")  # next day: yesterday's word is no longer in today's list
    d = client.get(f"{BASE}/daily", headers=U1).get_json()["data"]
    assert d["learned_today"] == 0 and "come" not in [w["word"] for w in d["words"]]


def test_daily_words_use_the_users_timezone(client, words, freeze):
    db.session.get(User, 1).timezone = "America/New_York"
    db.session.commit()
    freeze("2026-12-10 09:00")  # 09:00 IST = 22:30 Dec 9 in New York
    d = client.get(f"{BASE}/daily", headers=U1).get_json()["data"]
    assert d["date"] == "2026-12-09"
    client.post(f"{BASE}/learned", json={"word_id": words["go"]}, headers=U1)
    freeze("2026-12-10 11:00")  # 00:30 Dec 10 in New York: a new day there
    d = client.get(f"{BASE}/daily", headers=U1).get_json()["data"]
    assert d["date"] == "2026-12-10" and d["learned_today"] == 0


def test_word_of_the_day_is_stable_per_day(client, words, freeze):
    freeze("2026-12-10 09:00")
    a = client.get(f"{BASE}/word-of-the-day", headers=U1).get_json()["data"]
    b = client.get(f"{BASE}/word-of-the-day", headers=U2).get_json()["data"]
    assert a["word"]["id"] == b["word"]["id"] and a["date"] == "2026-12-10"
    seen = set()
    for day in range(10, 20):
        freeze(f"2026-12-{day} 09:00")
        seen.add(client.get(f"{BASE}/word-of-the-day", headers=U1).get_json()["data"]["word"]["id"])
    assert len(seen) > 1


def test_word_of_the_day_with_no_words(client, users):
    r = client.get(f"{BASE}/word-of-the-day", headers=U1)
    assert r.status_code == 200 and r.get_json()["data"] is None
    d = client.get(f"{BASE}/daily", headers=U1).get_json()["data"]
    assert d["words"] == []


# ---------------------------------------------------------------- favourites / learned / review

def test_save_and_unsave_are_idempotent(client, words):
    wid = words["eat"]
    r = client.post(f"{BASE}/save", json={"word_id": wid, "note": " useful "}, headers=U1)
    assert r.status_code == 201 and r.get_json()["data"]["saved"] is True
    assert client.post(f"{BASE}/save", json={"word_id": wid}, headers=U1).status_code == 200
    assert db.session.scalar(select(func.count(EnglishSavedWord.id))) == 1
    assert db.session.scalar(select(EnglishSavedWord.note)) == "useful"
    saved = client.get(f"{BASE}?saved=true", headers=U1).get_json()
    assert [w["word"] for w in saved["data"]] == ["eat"]

    r = client.delete(f"{BASE}/save/{wid}", headers=U1).get_json()["data"]
    assert r["removed"] is True and r["word"]["saved"] is False
    assert client.delete(f"{BASE}/save/{wid}", headers=U1).get_json()["data"]["removed"] is False

    for bad in ({"word_id": "x"}, {"word_id": True}, {}, {"word_id": wid, "note": 5}):
        assert client.post(f"{BASE}/save", json=bad, headers=U1).status_code == 422
    assert client.post(f"{BASE}/save", json={"word_id": 999999}, headers=U1).status_code == 404


def test_mark_learned_and_unlearn(client, words):
    wid = words["read"]
    for _ in range(2):  # marking twice keeps a single progress row
        assert client.post(f"{BASE}/learned", json={"word_id": wid}, headers=U1).status_code == 200
    assert db.session.scalar(select(func.count(EnglishUserProgress.id))) == 1
    learned = client.get(f"{BASE}?status=learned", headers=U1).get_json()
    assert [w["word"] for w in learned["data"]] == ["read"] and learned["data"][0]["next_review_at"]
    assert client.get(f"{BASE}?status=not_learned", headers=U1).get_json()["meta"]["total"] == len(SAMPLE) - 1

    r = client.post(f"{BASE}/learned", json={"word_id": wid, "learned": False}, headers=U1).get_json()["data"]
    assert r["word"]["learned"] is False and r["today"]["learned_today"] == 0
    assert client.post(f"{BASE}/learned", json={"word_id": wid, "learned": "yes"}, headers=U1).status_code == 422


def test_review_schedule(client, words, freeze):
    freeze("2026-12-10 09:00")
    wid = words["go"]
    assert client.post(f"{BASE}/review", json={"word_id": wid, "remembered": True}, headers=U1).status_code == 409
    client.post(f"{BASE}/learned", json={"word_id": wid}, headers=U1)
    r = client.get(f"{BASE}/review", headers=U1).get_json()["data"]
    assert r["due"] == 0 and r["learned_total"] == 1 and r["next_review_at"].startswith("2026-12-11")

    freeze("2026-12-11 10:00")
    r = client.get(f"{BASE}/review", headers=U1).get_json()["data"]
    assert r["due"] == 1 and r["words"][0]["word"] == "go"
    res = client.post(f"{BASE}/review", json={"word_id": wid, "remembered": True}, headers=U1).get_json()["data"]
    assert res["review_count"] == 1 and res["score"] == 1.0
    assert res["word"]["next_review_at"].startswith("2026-12-14")  # 3 days later
    assert client.get(f"{BASE}/review", headers=U1).get_json()["data"]["due"] == 0

    freeze("2026-12-14 10:00")
    res = client.post(f"{BASE}/review", json={"word_id": wid, "remembered": False}, headers=U1).get_json()["data"]
    assert res["review_count"] == 0 and res["score"] == 0.5
    assert res["word"]["next_review_at"].startswith("2026-12-15")  # forgotten: back to tomorrow
    assert client.post(f"{BASE}/review", json={"word_id": wid, "remembered": "y"}, headers=U1).status_code == 422


# ---------------------------------------------------------------- isolation

def test_users_see_only_their_own_saved_learned_and_review_state(client, words, freeze):
    freeze("2026-12-10 09:00")
    client.post(f"{BASE}/save", json={"word_id": words["go"]}, headers=U1)
    client.post(f"{BASE}/learned", json={"word_id": words["come"]}, headers=U1)

    u2 = client.get(f"{BASE}?limit=100", headers=U2).get_json()["data"]
    assert not any(w["saved"] or w["learned"] for w in u2)
    assert client.get(f"{BASE}?saved=true", headers=U2).get_json()["data"] == []
    assert client.get(f"{BASE}?status=learned", headers=U2).get_json()["data"] == []
    d2 = client.get(f"{BASE}/daily", headers=U2).get_json()["data"]
    assert d2["learned_today"] == 0 and "come" in [w["word"] for w in d2["words"]]
    assert d2["streak"] == 0
    freeze("2026-12-11 10:00")
    assert client.get(f"{BASE}/review", headers=U2).get_json()["data"]["learned_total"] == 0
    assert client.get(f"{BASE}/review", headers=U1).get_json()["data"]["due"] == 1

    # user 2 cannot remove user 1's favourite
    assert client.delete(f"{BASE}/save/{words['go']}", headers=U2).get_json()["data"]["removed"] is False
    assert client.get(f"{BASE}?saved=true", headers=U1).get_json()["meta"]["total"] == 1


# ---------------------------------------------------------------- admin-only editing of the shared list

def test_only_admins_change_the_shared_word_list(client, words):
    new = row("negotiate", level="advanced", ta="பேச்சுவார்த்தை")
    for method, url in (("post", BASE), ("put", f"{BASE}/{words['go']}"), ("patch", f"{BASE}/{words['go']}"),
                        ("delete", f"{BASE}/{words['go']}")):
        r = getattr(client, method)(url, json=new, headers=U1)
        assert r.status_code == 403 and r.get_json()["error"]["code"] == "FORBIDDEN"
    assert count() == len(SAMPLE)

    r = client.post(BASE, json=new, headers=ADMIN)
    assert r.status_code == 201
    created = r.get_json()["data"]
    assert created["source"] == "curated" and created["is_reviewed"] is True
    assert client.post(BASE, json={**new, "word": " Negotiate "}, headers=ADMIN).status_code == 409
    assert client.post(BASE, json={"word": "x"}, headers=ADMIN).status_code == 422

    r = client.patch(f"{BASE}/{created['id']}", json={"tamil_meaning": "பேரம் பேசு"}, headers=ADMIN)
    assert r.status_code == 200 and r.get_json()["data"]["tamil_meaning"] == "பேரம் பேசு"
    assert r.get_json()["data"]["simple_definition"] == new["simple_definition"]  # other fields kept
    clash = client.patch(f"{BASE}/{created['id']}", json={"word": "go", "part_of_speech": "verb"}, headers=ADMIN)
    assert clash.status_code == 409
    assert client.patch(f"{BASE}/{created['id']}", json={"is_reviewed": "no"}, headers=ADMIN).status_code == 422
    assert db.session.get(EnglishVocabulary, created["id"]).tamil_meaning == "பேரம் பேசு"

    assert client.delete(f"{BASE}/{created['id']}", headers=ADMIN).status_code == 200
    assert client.get(f"{BASE}/{created['id']}", headers=U1).status_code == 404


def test_words_in_use_cannot_be_deleted(client, words):
    client.post(f"{BASE}/save", json={"word_id": words["go"]}, headers=U1)
    r = client.delete(f"{BASE}/{words['go']}", headers=ADMIN)
    assert r.status_code == 409 and db.session.get(EnglishVocabulary, words["go"]) is not None



def test_profile_creation_race_uses_the_row_another_request_created(users, monkeypatch):
    """First visit: the page calls several endpoints at once and each may try to create the learner profile.
    The request that loses the race must use the existing row instead of failing with 409."""
    from app.models import EnglishLearnerProfile
    from app.services import english_progress_service as progress
    db.session.add(EnglishLearnerProfile(user_id=2, level="advanced", daily_word_goal=10, explanation_language="tamil",
                                         current_streak=0, longest_streak=0))
    db.session.commit()  # created by the "other" request
    real_scalar, calls = db.session.scalar, []

    def stale_first_read(*a, **kw):  # this request looked before the other one committed
        calls.append(1)
        return None if len(calls) == 1 else real_scalar(*a, **kw)

    monkeypatch.setattr(db.session, "scalar", stale_first_read)
    profile = progress.get_profile(2)
    monkeypatch.undo()
    assert profile.level == "advanced" and profile.daily_word_goal == 10
    assert db.session.scalar(select(func.count(EnglishLearnerProfile.id)).where(EnglishLearnerProfile.user_id == 2)) == 1
