"""Regression: weekly Excel import with Date + Day columns and a Notes sheet (Dec 7-13 2026 bug).

Root causes covered:
- 'Day' header was a synonym of 'date' and overwrote the Date column -> every row 'Invalid date Monday'.
- A sentence on the Notes sheet was parsed as a schedule row.
- Approving when every row already existed created an empty plan and locked the document as approved.
"""
import io
from datetime import datetime, timedelta

import pytest
from openpyxl import Workbook

from app.extensions import db
from app.models import ScheduleItem, SchedulePlan, UploadedDocument

ACTIVITIES = [("09:00 AM", "10:00 AM", "HMIS project work", "Work"),
              ("11:00 AM", "12:00 PM", "Learn AI", "Learning"),
              ("12:00 PM", "01:00 PM", "AI problem-solving practice", "Practice"),
              ("02:00 PM", "06:00 PM", "HMIS project work", "Work"),
              ("06:00 PM", "07:00 PM", "Dinner time", "Personal")]


def weekly_workbook(title="PERSONAL AI – WEEKLY SCHEDULE", day_names=True, date_col=True) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Weekly Schedule"
    ws.append([title])
    ws.append(["7 December 2026 – 13 December 2026"])
    ws.append([])
    header = (["Date"] if date_col else []) + (["Day"] if day_names else []) + ["Start Time", "End Time", "Activity", "Category"]
    ws.append(header)
    for i in range(7):
        d = datetime(2026, 12, 7) + timedelta(days=i)
        for st, et, act, cat in ACTIVITIES:
            row = ([d] if date_col else []) + ([d.strftime("%A")] if day_names and date_col else
                                               [d] if not date_col else []) + [st, et, act, cat]
            ws.append(row)
    notes = wb.create_sheet("Notes")
    notes.append(["Notes"])
    notes.append(["This schedule repeats the listed activities every day from Monday, 7 December to Sunday, 13 December 2026."])
    notes.append(["10:00–11:00 AM and 1:00–2:00 PM are left unscheduled."])
    notes.append(["No activities were specified after 7:00 PM."])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def upload(client, content, name="Personal_AI_Weekly_Schedule_07-13_Dec_2026.xlsx"):
    return client.post("/api/v1/schedules/upload", data={"file": (io.BytesIO(content), name)},
                       content_type="multipart/form-data")


@pytest.fixture(autouse=True)
def _now(freeze, fake_ai):
    fake_ai.available = False  # prove the deterministic parser handles it without AI
    freeze("2026-12-03 15:00")


def test_preview_reads_35_rows_with_correct_dates_and_times(client):
    r = upload(client, weekly_workbook())
    d = r.get_json()["data"]
    assert r.status_code == 201 and d["status"] == "extracted" and d["extraction_method"] == "parser"
    p = d["preview"]
    assert p["counts"] == {"valid": 35, "rejected": 0}
    assert p["date_range"] == {"start": "2026-12-07", "end": "2026-12-13"}
    assert {e["date"] for e in p["entries"]} == {f"2026-12-{x:02d}" for x in range(7, 14)}
    mon = [(e["start_time"], e["end_time"], e["activity"]) for e in p["entries"] if e["date"] == "2026-12-07"]
    assert mon == [("09:00", "10:00", "HMIS project work"), ("11:00", "12:00", "Learn AI"),
                   ("12:00", "13:00", "AI problem-solving practice"), ("14:00", "18:00", "HMIS project work"),
                   ("18:00", "19:00", "Dinner time")]
    assert not any("unscheduled" in e["activity"] for e in p["entries"])  # Notes sheet ignored
    assert p["warnings"] == []


def test_approve_saves_35_with_correct_mappings(client, app):
    content = weekly_workbook()  # build once: openpyxl stamps the current time, so rebuilding changes the hash
    doc_id = upload(client, content).get_json()["data"]["id"]
    r = client.post(f"/api/v1/schedules/documents/{doc_id}/approve", json={})
    d = r.get_json()["data"]
    assert r.status_code == 201 and d["saved"] == 35 and d["skipped_duplicates"] == []
    assert (d["plan"]["start_date"], d["plan"]["end_date"]) == ("2026-12-07", "2026-12-13")
    with app.app_context():
        items = db.session.query(ScheduleItem).filter_by(plan_id=d["plan"]["id"]).all()
        assert len(items) == 35 and {i.user_id for i in items} == {1}
        assert all(i.original_date == i.schedule_date and i.version == 1 for i in items)
        doc = db.session.get(UploadedDocument, doc_id)
        assert doc.status == "approved"
        assert doc.extracted_data["counts"] == {"valid": 35, "rejected": 0}
        assert doc.extracted_data["approval"]["saved"] == 35
    # re-uploading the identical file is detected as a duplicate import
    r = upload(client, content)
    assert r.status_code == 409 and r.get_json()["data"] is None


def test_frontend_style_approve_with_reviewed_entries(client):
    """The Angular app sends its own reviewed rows in `entries`."""
    p = upload(client, weekly_workbook()).get_json()["data"]
    rows = [{k: e[k] for k in ("date", "start_time", "end_time", "activity", "notes")} for e in p["preview"]["entries"]]
    d = client.post(f"/api/v1/schedules/documents/{p['id']}/approve", json={"entries": rows}).get_json()["data"]
    assert d["saved"] == 35


def test_all_duplicates_creates_no_empty_plan_and_explains(client, app):
    first = upload(client, weekly_workbook()).get_json()["data"]["id"]
    plan1 = client.post(f"/api/v1/schedules/documents/{first}/approve", json={}).get_json()["data"]["plan"]
    # same activities, different file bytes (e.g. edited title) -> passes the hash check
    second = upload(client, weekly_workbook(title="Weekly schedule v2")).get_json()["data"]["id"]
    r = client.post(f"/api/v1/schedules/documents/{second}/approve", json={})
    body = r.get_json()
    assert r.status_code == 409 and body["error"]["code"] == "ALL_DUPLICATES"
    det = body["error"]["details"]
    assert len(det["skipped_duplicates"]) == 35
    assert det["existing_plans"] == [{"plan_id": plan1["id"], "title": plan1["title"], "entries": 35}]
    assert det["skipped_duplicates"][0]["existing_item_id"]
    with app.app_context():
        assert db.session.query(SchedulePlan).count() == 1          # no empty plan left behind
        doc = db.session.get(UploadedDocument, second)
        assert doc.status == "extracted"                           # still reviewable / rejectable
        assert doc.extracted_data["last_approval_attempt"]["skipped_duplicates"] == 35
    assert client.post(f"/api/v1/schedules/documents/{second}/reject").status_code == 200


def test_partial_overlap_saves_only_new_rows_and_names_the_existing_plan(client):
    client.post("/api/v1/schedules/items", json={"date": "2026-12-07", "start_time": "09:00", "end_time": "10:00",
                                                 "activity": "HMIS project work"})
    doc_id = upload(client, weekly_workbook()).get_json()["data"]["id"]
    d = client.post(f"/api/v1/schedules/documents/{doc_id}/approve", json={}).get_json()["data"]
    assert d["saved"] == 34 and len(d["skipped_duplicates"]) == 1
    s = d["skipped_duplicates"][0]
    assert (s["date"], s["start_time"], s["existing_plan_title"]) == ("2026-12-07", "09:00", "Manual entries 2026-12")


def test_day_column_alone_holding_dates_still_works(client):
    content = weekly_workbook(date_col=False)  # header: Day | Start | End | Activity, Day holds real dates
    p = upload(client, content).get_json()["data"]["preview"]
    assert p["counts"] == {"valid": 35, "rejected": 0}


def _item_count(app):
    with app.app_context():
        return db.session.query(ScheduleItem).count()


def test_clean_import_stats(client, app):
    doc_id = upload(client, weekly_workbook()).get_json()["data"]["id"]
    d = client.post(f"/api/v1/schedules/documents/{doc_id}/approve", json={}).get_json()["data"]
    assert d["stats"] == {"total_rows": 35, "valid_rows": 35, "rejected_rows": 0, "imported_rows": 35,
                          "skipped_duplicates": 0}
    assert d["plan"]["item_count"] == 35 == _item_count(app)
    # My Schedule calendar shows the right activities on each date
    for day in range(7, 14):
        items = client.get(f"/api/v1/schedules?date=2026-12-{day:02d}").get_json()["data"]["items"]
        assert [i["activity"] for i in items] == [a[2] for a in ACTIVITIES]


def test_reimport_same_file_after_document_row_was_deleted(client, app):
    """Production situation: the original uploaded_documents row was removed manually, so the file-hash
    check cannot catch the re-upload. Item-level duplicate detection must still prevent duplicates."""
    content = weekly_workbook()
    first = upload(client, content).get_json()["data"]["id"]
    client.post(f"/api/v1/schedules/documents/{first}/approve", json={})
    with app.app_context():
        db.session.delete(db.session.get(UploadedDocument, first))  # plan.document_id -> NULL (SET NULL)
        db.session.commit()
    r = upload(client, content)
    assert r.status_code == 201  # hash no longer known
    r = client.post(f"/api/v1/schedules/documents/{r.get_json()['data']['id']}/approve", json={})
    assert r.status_code == 409
    stats = r.get_json()["error"]["details"]["stats"]
    assert stats == {"total_rows": 35, "valid_rows": 35, "rejected_rows": 0, "imported_rows": 0,
                     "skipped_duplicates": 35}
    assert _item_count(app) == 35  # unchanged


def test_different_week_imports_and_existing_plan_unchanged(client, app):
    first = upload(client, weekly_workbook()).get_json()["data"]["id"]
    plan1 = client.post(f"/api/v1/schedules/documents/{first}/approve", json={}).get_json()["data"]["plan"]
    wb = Workbook()
    ws = wb.active
    ws.append(["Date", "Day", "Start Time", "End Time", "Activity", "Category"])
    for i in range(7):
        d = datetime(2026, 12, 14) + timedelta(days=i)
        for st, et, act, cat in ACTIVITIES:
            ws.append([d, d.strftime("%A"), st, et, act, cat])
    buf = io.BytesIO()
    wb.save(buf)
    doc2 = upload(client, buf.getvalue(), "week_14-20.xlsx").get_json()["data"]["id"]
    d = client.post(f"/api/v1/schedules/documents/{doc2}/approve", json={}).get_json()["data"]
    assert d["stats"]["imported_rows"] == 35 and d["stats"]["skipped_duplicates"] == 0
    assert (d["plan"]["start_date"], d["plan"]["end_date"]) == ("2026-12-14", "2026-12-20")
    assert _item_count(app) == 70
    plans = {p["id"]: p for p in client.get("/api/v1/schedules/plans").get_json()["data"]}
    assert plans[plan1["id"]]["item_count"] == 35


def test_notes_sheet_ignored_even_with_schedule_like_rows(client):
    wb = Workbook()
    ws = wb.active
    ws.title = "Weekly Schedule"
    ws.append(["PERSONAL AI – WEEKLY SCHEDULE"])
    ws.append([])
    ws.append(["Date", "Day", "Start Time", "End Time", "Activity", "Category"])
    ws.append([datetime(2026, 12, 7), "Monday", "09:00 AM", "10:00 AM", "HMIS project work", "Work"])
    notes = wb.create_sheet("Notes")
    notes.append(["2026-12-07", "10:00 AM - 11:00 AM", "left unscheduled"])  # multi-cell, looks like a row
    buf = io.BytesIO()
    wb.save(buf)
    p = upload(client, buf.getvalue(), "with_notes.xlsx").get_json()["data"]["preview"]
    assert p["counts"] == {"valid": 1, "rejected": 0}
    assert p["sheets"] == {"used": ["Weekly Schedule"], "ignored": ["Notes"]}
    assert p["parser_version"]


def test_real_workbook_structure_metadata(client):
    p = upload(client, weekly_workbook()).get_json()["data"]["preview"]
    assert p["sheets"] == {"used": ["Weekly Schedule"], "ignored": ["Notes"]}


def test_calendar_day_and_week_views(client):
    doc_id = upload(client, weekly_workbook()).get_json()["data"]["id"]
    client.post(f"/api/v1/schedules/documents/{doc_id}/approve", json={})
    week = client.get("/api/v1/schedules/week?date=2026-12-09").get_json()
    assert (week["meta"]["start_date"], week["meta"]["end_date"]) == ("2026-12-07", "2026-12-13")
    assert [(d["date"], d["weekday"], len(d["items"])) for d in week["data"]] == [
        (f"2026-12-{7 + i:02d}", w, 5) for i, w in enumerate(
            ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"])]
    day = client.get("/api/v1/schedules?date=2026-12-07").get_json()["data"]["items"]
    assert [(i["start_time"], i["end_time"], i["activity"]) for i in day] == [
        ("09:00", "10:00", "HMIS project work"), ("11:00", "12:00", "Learn AI"),
        ("12:00", "13:00", "AI problem-solving practice"), ("14:00", "18:00", "HMIS project work"),
        ("18:00", "19:00", "Dinner time")]
    rng = client.get("/api/v1/schedules?start_date=2026-12-07&end_date=2026-12-13").get_json()
    assert rng["meta"]["count"] == 35
    assert client.get("/api/v1/schedules?date=2026-12-06").get_json()["data"]["items"] == []
    assert client.get("/api/v1/schedules?date=2026-12-14").get_json()["data"]["items"] == []


def test_health_reports_stale_code(client, app):
    assert client.get("/api/v1/health").get_json()["data"]["restart_required"] is False
    saved = app.config["CODE_FINGERPRINT_AT_START"]
    app.config["CODE_FINGERPRINT_AT_START"] = saved - 3600  # as if the files changed after start-up
    try:
        assert client.get("/api/v1/health").get_json()["data"]["restart_required"] is True
    finally:
        app.config["CODE_FINGERPRINT_AT_START"] = saved


def test_weekday_mismatch_is_warned(client):
    wb = Workbook()
    ws = wb.active
    ws.append(["Date", "Day", "Start Time", "End Time", "Activity"])
    ws.append([datetime(2026, 12, 7), "Tuesday", "09:00 AM", "10:00 AM", "Work"])  # 7 Dec is a Monday
    buf = io.BytesIO()
    wb.save(buf)
    p = upload(client, buf.getvalue(), "mismatch.xlsx").get_json()["data"]["preview"]
    assert p["counts"]["valid"] == 1
    assert "is a Monday, but the Day column says 'Tuesday'" in p["warnings"][0]
