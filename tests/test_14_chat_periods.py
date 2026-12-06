"""Chatbot period-of-day + time-range filtering, combined with explicit dates (OpenAI unavailable).

Bug: "dec 07 afternoon what plan" listed all five Dec 7 activities because no part of the code extracted
a period and the day-plan handler always called items_for_date() for the whole day.
"""
from datetime import time

import pytest

from app.services import schedule_service
from app.utils.date_extraction import extract_time_window
from tests.test_13_chat_dates import NoCreditsAI, ask, week  # noqa: F401  (fixture re-used)


def acts(d):
    return [(i["start_time"], i["end_time"], i["activity"]) for i in d["data"]["schedule"]["items"]]


HMIS_AM = ("09:00", "10:00", "HMIS project work")
LEARN = ("11:00", "12:00", "Learn AI")
PRACTICE = ("12:00", "13:00", "AI problem-solving practice")
HMIS_PM = ("14:00", "18:00", "HMIS project work")
DINNER = ("18:00", "19:00", "Dinner time")


@pytest.mark.parametrize("question,expected,window", [
    ("dec 07 morning what plan", [HMIS_AM, LEARN], ("05:00", "12:00")),
    ("dec 07 afternoon what plan", [PRACTICE, HMIS_PM], ("12:00", "17:00")),
    ("dec 07 evening what plan", [HMIS_PM, DINNER], ("17:00", "21:00")),
    ("dec 07 night what plan", [], ("21:00", "05:00")),
    ("dec 07 what plan", [HMIS_AM, LEARN, PRACTICE, HMIS_PM, DINNER], None),
    ("dec 07 between 2 PM and 6 PM what plan", [HMIS_PM], ("14:00", "18:00")),
])
def test_required_period_cases(client, week, question, expected, window):
    d = ask(client, question)
    assert d["intent"] == "TODAY_PLAN" and d["ai_fallback_used"] is True
    assert d["data"]["requested_date"] == "2026-12-07"
    assert acts(d) == expected  # also what the frontend schedule card renders
    if window:
        tw = d["data"]["time_window"]
        assert (tw["start"], tw["end"]) == window
    else:
        assert "time_window" not in d["data"]
    reply = d["assistant_message"]["content"]
    if expected:
        assert reply.endswith(f"Total: {len(expected)} {'activity' if len(expected) == 1 else 'activities'}.")
        for _s, _e, name in expected:
            assert name in reply
    else:
        assert reply == ("You have no activities scheduled for Monday, December 7, 2026 – "
                         "night (09:00 PM – 05:00 AM).")


def test_afternoon_reply_text(client, week):
    d = ask(client, "dec 07 afternoon what plan")
    assert d["assistant_message"]["content"] == (
        "Your plan for Monday, December 7, 2026 – afternoon (12:00 PM – 05:00 PM):\n\n"
        "12:00 PM – 01:00 PM\nAI problem-solving practice\n\n"
        "02:00 PM – 06:00 PM\nHMIS project work\n\n"
        "Total: 2 activities.")


def test_single_time_question(client, week):
    d = ask(client, "dec 07 2 PM what activity")
    assert d["intent"] == "SCHEDULE_QUERY_TIME"
    assert [i["activity"] for i in d["data"]["items"]] == ["HMIS project work"]
    assert d["data"]["date"] == "2026-12-07" and d["data"]["time"] == "14:00"


def test_dec_8_afternoon(client, week):
    d = ask(client, "dec 08 afternoon schedule")
    assert d["data"]["requested_date"] == "2026-12-08"
    assert acts(d) == [PRACTICE, HMIS_PM]


@pytest.mark.parametrize("question,date,expected", [
    ("Dec 7 in the morning", "2026-12-07", [HMIS_AM, LEARN]),
    ("What is my plan during afternoon on Dec 9?", "2026-12-09", [PRACTICE, HMIS_PM]),
    ("Dec 10 evening plan", "2026-12-10", [HMIS_PM, DINNER]),
    ("dec 11 2-6 pm plan", "2026-12-11", [HMIS_PM]),
    ("dec 12 from 11 am to 1 pm schedule", "2026-12-12", [LEARN, PRACTICE]),
    ("dec 13 kaalai enna plan", "2026-12-13", [HMIS_AM, LEARN]),
    ("டிசம்பர் 7 மதியம் என்ன திட்டம்?", "2026-12-07", [PRACTICE, HMIS_PM]),
])
def test_variations_and_tamil(client, week, question, date, expected):
    d = ask(client, question)
    assert d["data"]["requested_date"] == date and acts(d) == expected, question


def test_period_without_date_uses_today(client, week):
    d = ask(client, "afternoon schedule")
    assert d["data"]["requested_date"] == "2026-12-03"
    assert d["data"]["time_window"]["name"] == "afternoon"


def test_greeting_is_not_a_period(client, week):
    d = ask(client, "Good morning! dec 07 what plan")
    assert "time_window" not in d["data"] and len(acts(d)) == 5


def test_date_ranges_still_work(client, week):
    d = ask(client, "Show my weekly plan Dec 7–13")
    assert d["intent"] == "WEEK_PLAN" and len(d["data"]["week"]["items"]) == 35


# ---------- overlap rule at the query level

def test_overlap_rule_and_night_wrap(client, week, app):
    for body in ({"date": "2026-12-14", "start_time": "22:00", "end_time": "23:00", "activity": "Late study"},
                 {"date": "2026-12-14", "start_time": "04:00", "end_time": "06:00", "activity": "Early run"},
                 {"date": "2026-12-14", "start_time": "11:30", "end_time": "12:30", "activity": "Spans noon"}):
        assert client.post("/api/v1/schedules/items", json=body).status_code == 201
    from datetime import date
    with app.app_context():
        q = lambda s, e: [i.activity for i in schedule_service.items_overlapping(1, date(2026, 12, 14), s, e)]  # noqa: E731
        assert q(time(21), time(5)) == ["Early run", "Late study"]          # night wraps midnight
        assert q(time(5), time(12)) == ["Early run", "Spans noon"]          # partial overlaps included
        assert q(time(12), time(17)) == ["Spans noon"]
        assert q(time(23), time(23, 59)) == []                              # touching end is not overlap


def test_extractor_units():
    assert extract_time_window("dec 07 what plan") is None
    assert extract_time_window("Dec 7-13 plan") is None                     # date range, not a time range
    w = extract_time_window("11-1 pm")
    assert (w["start"], w["end"]) == (time(11), time(13))
