"""Batch D: schedule upload and date/time parsing.

Frozen now: Thursday 2026-12-03 09:30 Asia/Kolkata (so "the coming week" starts Monday 2026-12-07).
"""
import io
from datetime import datetime, time

import pytest

from app.services import document_service as ds
from tests.sample_files import csv_bytes, pdf_bytes, xlsx_bytes


@pytest.fixture(autouse=True)
def _now(freeze):
    freeze("2026-12-03 09:30")


def upload(client, content: bytes, name: str, **form):
    data = {"file": (io.BytesIO(content), name), **form}
    return client.post("/api/v1/schedules/upload", data=data, content_type="multipart/form-data")


def preview(client, content, name, **form):
    r = upload(client, content, name, **form)
    assert r.status_code in (200, 201), r.get_json()
    return r.get_json()["data"]["preview"]


def triples(p):
    return [(e["date"], e["start_time"], e["end_time"], e["activity"]) for e in p["entries"]]


# ---------------------------------------------------------------- times

@pytest.mark.parametrize("raw,expected", [
    ("12 - 1 PM", ("12:00", "13:00")),     # noon, not midnight
    ("11 - 12 PM", ("11:00", "12:00")),
    ("11 - 1 PM", ("11:00", "13:00")),
    ("1 - 2 PM", ("13:00", "14:00")),
    ("9 - 10 AM", ("09:00", "10:00")),
    ("11 AM - 12", ("11:00", "12:00")),
    ("10:30 - 1:30", ("10:30", "13:30")),  # no am/pm: a range cannot end before it starts
    ("12 PM - 1 PM", ("12:00", "13:00")),
])
def test_time_ranges(client, raw, expected):
    p = preview(client, csv_bytes([["Date", "Time", "Activity"], ["2026-12-04", raw, "Lunch"]]), "t.csv")
    assert [(e["start_time"], e["end_time"]) for e in p["entries"]] == [expected], p


def test_excel_native_time_cells(client):
    rows = [["Date", "Start", "End", "Activity"],
            [datetime(2026, 12, 4), datetime(2026, 12, 4, 9, 0), datetime(2026, 12, 4, 10, 30), "Datetime cells"],
            [datetime(2026, 12, 4), 14, 15, "Integer hours"],
            [datetime(2026, 12, 4), time(16, 0), 0.75, "Time + fraction"]]
    p = preview(client, xlsx_bytes(rows), "native.xlsx")
    assert triples(p) == [("2026-12-04", "09:00", "10:30", "Datetime cells"),
                          ("2026-12-04", "14:00", "15:00", "Integer hours"),
                          ("2026-12-04", "16:00", "18:00", "Time + fraction")]


def test_bare_numbers_in_free_text_are_not_times(client, fake_ai):
    fake_ai.json_responses.append({"entries": []})
    p = preview(client, pdf_bytes(["2026-12-04", "Room 2 - 3 cleanup"]), "free.pdf")
    assert p["entries"] == []


# ---------------------------------------------------------------- dates

def test_iso_datetimes_with_offset_are_converted_to_ist(client):
    rows = [["Date", "Start", "End", "Activity"],
            ["2026-12-06T18:30:00Z", "09:00", "10:00", "UTC midnight IST"],       # 00:00 IST on Dec 7
            ["2026-12-08T09:00:00+05:30", "2026-12-08T03:30:00Z", "2026-12-08T10:00:00+05:30", "Offsets"],
            ["2026-12-09T09:00", "10:00", "11:00", "No offset = local"]]
    p = preview(client, csv_bytes(rows), "iso.csv")
    assert triples(p) == [("2026-12-07", "09:00", "10:00", "UTC midnight IST"),
                          ("2026-12-08", "09:00", "10:00", "Offsets"),
                          ("2026-12-09", "10:00", "11:00", "No offset = local")]


def test_month_first_dates_detected_per_document(client):
    rows = [["Date", "Start", "End", "Activity"],
            ["12/25/2026", "09:00", "10:00", "Christmas"],
            ["12/05/2026", "09:00", "10:00", "Earlier"]]
    p = preview(client, csv_bytes(rows), "us.csv")
    assert [e["date"] for e in p["entries"]] == ["2026-12-05", "2026-12-25"]
    assert any("month/day/year" in w for w in p["warnings"])


def test_ambiguous_dates_are_day_first_with_a_warning(client):
    p = preview(client, csv_bytes([["Date", "Start", "End", "Activity"], ["05/12/2026", "09:00", "10:00", "Gym"]]),
                "in.csv")
    assert p["entries"][0]["date"] == "2026-12-05"
    assert any("day/month/year" in w for w in p["warnings"])


def test_unambiguous_day_first_dates_have_no_warning(client):
    p = preview(client, csv_bytes([["Date", "Start", "End", "Activity"], ["25/12/2026", "09:00", "10:00", "Gym"]]),
                "in2.csv")
    assert p["entries"][0]["date"] == "2026-12-25" and p["warnings"] == []


# ---------------------------------------------------------------- weekday timetables

WEEKLY = [["Day", "Start Time", "End Time", "Activity"],
          ["Monday", "09:00", "10:00", "Gym"],
          ["Tue", "18:00", "19:00", "Swimming"],
          ["Sunday", "10:00", "11:00", "Family time"]]


def test_weekday_table_maps_to_the_coming_week(client):
    p = preview(client, csv_bytes(WEEKLY), "week.csv")
    assert [e["date"] for e in p["entries"]] == ["2026-12-07", "2026-12-08", "2026-12-13"]
    assert p["week_start"] == "2026-12-07"
    assert "Weekday names were placed on the coming week" in p["warnings"][0]


def test_weekday_table_with_requested_week(client):
    p = preview(client, csv_bytes(WEEKLY), "week2.csv", week_start="2026-12-16")  # any day of that week
    assert [e["date"] for e in p["entries"]] == ["2026-12-14", "2026-12-15", "2026-12-20"]
    assert "the week you chose" in p["warnings"][0]


def test_invalid_week_start_is_422(client):
    assert upload(client, csv_bytes(WEEKLY), "week3.csv", week_start="next monday").status_code == 422


def test_weekday_table_uses_the_week_written_in_the_title(client):
    rows = [["Timetable for the week of 14 December 2026"], []] + WEEKLY
    p = preview(client, xlsx_bytes(rows), "titled.xlsx")
    assert [e["date"] for e in p["entries"]] == ["2026-12-14", "2026-12-15", "2026-12-20"]
    assert "week of the date written in the document" in p["warnings"][0]


def test_weekday_wide_grid(client):
    rows = [["Time", "Monday", "Wednesday"], ["9 AM - 10 AM", "Angular", "Python"]]
    p = preview(client, xlsx_bytes(rows), "grid.xlsx")
    assert triples(p) == [("2026-12-07", "09:00", "10:00", "Angular"), ("2026-12-09", "09:00", "10:00", "Python")]


def test_weekday_headings_in_pdf_text(client):
    p = preview(client, pdf_bytes(["Monday", "9 AM - 10 AM Gym", "Tuesday: 6 - 7 PM Swimming"]), "week.pdf")
    assert triples(p) == [("2026-12-07", "09:00", "10:00", "Gym"), ("2026-12-08", "18:00", "19:00", "Swimming")]


def test_weekday_table_can_be_approved(client):
    doc = upload(client, csv_bytes(WEEKLY), "week4.csv").get_json()["data"]["id"]
    assert client.post(f"/api/v1/schedules/documents/{doc}/approve", json={}).status_code == 201
    items = client.get("/api/v1/schedules?date=2026-12-08").get_json()["data"]["items"]
    assert [i["activity"] for i in items] == ["Swimming"]


def test_day_column_with_date_column_still_cross_checks(client):
    rows = [["Date", "Day", "Start", "End", "Activity"], ["2026-12-07", "Tuesday", "09:00", "10:00", "Work"]]
    p = preview(client, csv_bytes(rows), "x.csv")
    assert p["entries"][0]["date"] == "2026-12-07" and "week_start" not in p
    assert any("Day column says 'Tuesday'" in w for w in p["warnings"])


# ---------------------------------------------------------------- table structure, duplicates, overlaps

def test_row_with_empty_first_cell_inside_a_table_is_not_a_wide_header(client):
    rows = [["Notes", "Date", "Start", "End", "Activity"],
            ["", "2026-12-04", "09:00", "10:00", "Gym"],
            ["", "2026-12-04", "10:00", "11:00", "Work"]]
    assert len(preview(client, csv_bytes(rows), "notes.csv")["entries"]) == 2


def test_duplicate_key_matches_the_database_constraint(client):
    rows = [["Date", "Start", "End", "Activity"],
            ["2026-12-04", "09:00", "10:00", "Gym"],
            ["2026-12-04", "09:00", "10:30", "gym"]]  # same date/start/activity, different end
    p = preview(client, csv_bytes(rows), "dup.csv")
    assert p["counts"] == {"valid": 1, "rejected": 1}
    assert p["rejected"][0]["reason"] == "Duplicate row within the document"


def test_every_overlap_is_reported(client):
    rows = [["Date", "Start", "End", "Activity"],
            ["2026-12-04", "09:00", "12:00", "Long block"],
            ["2026-12-04", "10:00", "11:00", "Meeting"],
            ["2026-12-04", "11:00", "12:00", "Call"]]
    warnings = preview(client, csv_bytes(rows), "ov.csv")["warnings"]
    assert sum("overlaps" in w for w in warnings) == 2
    assert any("'Long block'" in w and "'Call'" in w for w in warnings)


def test_manual_item_after_plan_deactivated_is_visible(client):
    body = {"date": "2026-12-04", "start_time": "18:00", "end_time": "19:00", "activity": "Gym"}
    first = client.post("/api/v1/schedules/items", json=body).get_json()["data"]["item"]
    client.patch(f"/api/v1/schedules/plans/{first['plan_id']}", json={"is_active": False})
    r = client.post("/api/v1/schedules/items", json={**body, "activity": "Yoga"})
    assert r.status_code == 201 and r.get_json()["data"]["item"]["plan_id"] != first["plan_id"]
    items = client.get("/api/v1/schedules?date=2026-12-04").get_json()["data"]["items"]
    assert [i["activity"] for i in items] == ["Yoga"]


def test_parsing_context_does_not_leak_outside_an_extraction(app):
    assert ds._try_date("Monday") is None  # weekday names are dates only while a document is parsed
    assert ds._try_date("12/05/2026").isoformat() == "2026-05-12"
