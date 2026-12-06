"""Module 2 – Schedule Upload & Management."""
import io

import pytest

from tests.sample_files import csv_bytes, docx_bytes, pdf_bytes, xlsx_bytes

DAY = "2026-12-03"
SAMPLE_ROWS = [
    ["Date", "Start Time", "End Time", "Activity"],
    [DAY, "09:00", "10:00", "Angular Development"],
    [DAY, "10:00", "11:00", "API Integration"],
    [DAY, "11:00", "12:00", "Testing"],
    [DAY, "13:00", "14:00", "Lunch"],
    [DAY, "14:00", "15:00", "Python Learning"],
]


def upload(client, content: bytes, name: str):
    return client.post("/api/v1/schedules/upload", data={"file": (io.BytesIO(content), name)},
                       content_type="multipart/form-data")


def upload_and_approve(client, rows=SAMPLE_ROWS):
    r = upload(client, csv_bytes(rows), "plan.csv")
    doc_id = r.get_json()["data"]["id"]
    r = client.post(f"/api/v1/schedules/documents/{doc_id}/approve", json={"title": "December plan"})
    assert r.status_code == 201, r.get_json()
    return r.get_json()["data"]


@pytest.fixture(autouse=True)
def _now(freeze):
    freeze("2026-12-03 09:30")


# ---------- extraction per format

def test_csv_upload_preview(client, fake_ai):
    r = upload(client, csv_bytes(SAMPLE_ROWS), "plan.csv")
    d = r.get_json()["data"]
    assert r.status_code == 201
    assert d["status"] == "extracted" and d["extraction_method"] == "parser"
    assert d["preview"]["counts"]["valid"] == 5
    assert d["preview"]["entries"][3] == {"date": DAY, "start_time": "13:00", "end_time": "14:00",
                                          "activity": "Lunch", "notes": None}
    assert fake_ai.calls == []  # AI not needed


def test_xlsx_with_real_date_and_time_cells(client, fake_ai):
    from datetime import date, time
    rows = [["Date", "From", "To", "Task"],
            [date(2026, 12, 4), time(9), time(10), "Angular"],
            [date(2026, 12, 4), time(13), time(14), "Lunch"]]
    d = upload(client, xlsx_bytes(rows), "plan.xlsx").get_json()["data"]
    assert [e["start_time"] for e in d["preview"]["entries"]] == ["09:00", "13:00"]
    assert d["preview"]["entries"][0]["date"] == "2026-12-04"


def test_xlsx_time_range_column_and_date_carry_forward(client, fake_ai):
    rows = [["Date", "Time", "Activity"],
            ["04/12/2026", "9 AM - 10 AM", "Angular"],
            ["", "1 - 2 PM", "Lunch"]]
    d = upload(client, xlsx_bytes(rows), "plan2.xlsx").get_json()["data"]
    assert [(e["date"], e["start_time"], e["end_time"]) for e in d["preview"]["entries"]] == [
        ("2026-12-04", "09:00", "10:00"), ("2026-12-04", "13:00", "14:00")]


def test_wide_grid_format(client, fake_ai):
    rows = [["Time", "2026-12-07", "2026-12-08"],
            ["9 AM - 10 AM", "Angular", "Python"],
            ["10 AM - 11 AM", "Testing", ""]]
    d = upload(client, xlsx_bytes(rows), "grid.xlsx").get_json()["data"]
    assert d["preview"]["counts"]["valid"] == 3


def test_docx_table_and_paragraph_text(client, fake_ai):
    content = docx_bytes(
        table_rows=[["Date", "Time", "Activity"], ["05-12-2026", "9:00 AM - 10:30 AM", "Deep work"]],
        paragraphs=["Schedule", "06 Dec 2026", "2 PM - 3 PM Python Learning"],
    )
    d = upload(client, content, "plan.docx").get_json()["data"]
    got = {(e["date"], e["start_time"], e["activity"]) for e in d["preview"]["entries"]}
    assert ("2026-12-05", "09:00", "Deep work") in got
    assert ("2026-12-06", "14:00", "Python Learning") in got


def test_pdf_text_lines(client, fake_ai):
    content = pdf_bytes(["December Schedule", "2026-12-07", "9:00 AM - 10:00 AM Angular Development",
                         "1:00 PM - 2:00 PM Lunch", "2026-12-08 14:00 - 15:00 Python Learning"])
    d = upload(client, content, "plan.pdf").get_json()["data"]
    assert d["preview"]["counts"]["valid"] == 3, d
    assert d["preview"]["entries"][-1] == {"date": "2026-12-08", "start_time": "14:00", "end_time": "15:00",
                                           "activity": "Python Learning", "notes": None}


def test_ai_fallback_extraction_is_validated(client, fake_ai):
    fake_ai.json_responses.append({"entries": [
        {"date": "2026-12-09", "start_time": "09:00", "end_time": "10:00", "activity": "Gym"},
        {"date": "2026-12-09", "start_time": "11:00", "end_time": "10:00", "activity": "Bad order"},
        {"date": "not-a-date", "start_time": "09:00", "end_time": "10:00", "activity": "Bad date"},
        {"date": "2026-12-09", "start_time": "12:00", "end_time": "13:00", "activity": ""},
    ]})
    content = pdf_bytes(["On the ninth I go to the gym first thing in the morning for an hour"])
    d = upload(client, content, "free.pdf").get_json()["data"]
    assert d["extraction_method"] == "ai"
    assert d["preview"]["counts"] == {"valid": 1, "rejected": 3}
    reasons = " ".join(x["reason"] for x in d["preview"]["rejected"])
    assert "after start" in reasons and "Invalid date" in reasons and "Missing activity" in reasons


def test_unextractable_document_marked_failed(client, fake_ai):
    fake_ai.available = False
    d = upload(client, csv_bytes([["hello", "world"]]), "junk.csv").get_json()["data"]
    assert d["status"] == "failed"


# ---------- file validation

@pytest.mark.parametrize("content,name", [
    (b"hello", "notes.txt"),
    (b"not really a pdf", "fake.pdf"),
    (b"not a zip", "fake.xlsx"),
    (b"", "empty.csv"),
])
def test_invalid_files_rejected(client, content, name):
    r = upload(client, content, name)
    assert r.status_code == 422, r.get_json()


def test_missing_file_field(client):
    r = client.post("/api/v1/schedules/upload", data={}, content_type="multipart/form-data")
    assert r.status_code == 422


# ---------- approve / duplicates

def test_approve_saves_and_duplicate_import_prevented(client, fake_ai):
    result = upload_and_approve(client)
    assert result["saved"] == 5
    r = upload(client, csv_bytes(SAMPLE_ROWS), "plan-copy.csv")
    assert r.status_code == 409 and r.get_json()["error"]["code"] == "CONFLICT"


def test_overlapping_identical_entries_from_other_file_skipped(client, fake_ai):
    upload_and_approve(client)
    rows = SAMPLE_ROWS[:2] + [[DAY, "16:00", "17:00", "Review"]]
    doc_id = upload(client, csv_bytes(rows), "other.csv").get_json()["data"]["id"]
    res = client.post(f"/api/v1/schedules/documents/{doc_id}/approve", json={}).get_json()["data"]
    assert res["saved"] == 1 and len(res["skipped_duplicates"]) == 1


def test_approve_with_user_edited_entries(client, fake_ai):
    doc_id = upload(client, csv_bytes(SAMPLE_ROWS), "plan.csv").get_json()["data"]["id"]
    edited = [{"date": DAY, "start_time": "09:00", "end_time": "10:00", "activity": "Angular (edited)"},
              {"date": DAY, "start_time": "25:00", "end_time": "26:00", "activity": "invalid"}]
    res = client.post(f"/api/v1/schedules/documents/{doc_id}/approve", json={"entries": edited}).get_json()["data"]
    assert res["saved"] == 1 and len(res["rejected"]) == 1
    assert client.get("/api/v1/schedules/today").get_json()["data"]["items"][0]["activity"] == "Angular (edited)"


def test_reject_then_reupload_reprocesses(client, fake_ai):
    doc_id = upload(client, csv_bytes(SAMPLE_ROWS), "plan.csv").get_json()["data"]["id"]
    assert client.post(f"/api/v1/schedules/documents/{doc_id}/reject").status_code == 200
    r = upload(client, csv_bytes(SAMPLE_ROWS), "plan.csv")
    assert r.status_code == 201 and r.get_json()["data"]["status"] == "extracted"


# ---------- retrieval

def test_today_date_range_current_upcoming(client, fake_ai):
    upload_and_approve(client)
    today = client.get("/api/v1/schedules/today").get_json()["data"]
    assert len(today["items"]) == 5
    assert [i["timing"] for i in today["items"]][:2] == ["current", "upcoming"]
    assert client.get(f"/api/v1/schedules?date={DAY}").get_json()["data"]["has_schedule"]
    rng = client.get(f"/api/v1/schedules?start_date=2026-12-01&end_date=2026-12-31").get_json()
    assert rng["meta"]["count"] == 5
    cur = client.get("/api/v1/schedules/current").get_json()["data"]["current"]
    assert cur[0]["activity"] == "Angular Development"
    nxt = client.get("/api/v1/schedules/upcoming").get_json()["data"]
    assert nxt[0]["activity"] == "API Integration"
    at = client.get("/api/v1/schedules/at?time=13:15").get_json()["data"]["items"]
    assert at[0]["activity"] == "Lunch"


def test_range_validation(client):
    assert client.get("/api/v1/schedules?start_date=2026-12-10&end_date=2026-12-01").status_code == 422
    assert client.get("/api/v1/schedules?start_date=2026-01-01&end_date=2026-12-31").status_code == 422
    assert client.get("/api/v1/schedules").status_code == 422
    assert client.get("/api/v1/schedules?date=31-31-2026").status_code == 422


# ---------- modifications + versions

def _item_id(client, activity):
    items = client.get("/api/v1/schedules/today").get_json()["data"]["items"]
    return next(i["id"] for i in items if i["activity"] == activity)


def test_update_preserves_original_and_records_change(client, fake_ai):
    upload_and_approve(client)
    lunch = _item_id(client, "Lunch")
    r = client.patch(f"/api/v1/schedules/items/{lunch}", json={"start_time": "13:30", "reason": "Late meeting"})
    d = r.get_json()["data"]
    assert r.status_code == 200
    assert d["item"]["start_time"] == "13:30" and d["item"]["end_time"] == "14:30"  # duration kept
    assert d["item"]["original"]["start_time"] == "13:00" and d["item"]["version"] == 2
    assert d["warnings"] and "Python Learning" in d["warnings"][0]
    detail = client.get(f"/api/v1/schedules/items/{lunch}").get_json()["data"]
    assert detail["changes"][0]["reason"] == "Late meeting"
    assert detail["changes"][0]["old_values"]["start_time"] == "13:00"
    changes = client.get("/api/v1/schedules/changes").get_json()["data"]
    assert changes[0]["activity"] == "Lunch"


def test_update_validation(client, fake_ai):
    upload_and_approve(client)
    lunch = _item_id(client, "Lunch")
    assert client.patch(f"/api/v1/schedules/items/{lunch}", json={"end_time": "12:00"}).status_code == 422
    assert client.patch(f"/api/v1/schedules/items/{lunch}", json={"start_time": "13:00"}).status_code == 422
    assert client.patch(f"/api/v1/schedules/items/{lunch}", json={"start_time": "23:30"}).status_code == 422
    assert client.patch("/api/v1/schedules/items/99999", json={"activity": "x"}).status_code == 404


def test_soft_delete_and_restore(client, fake_ai):
    upload_and_approve(client)
    lunch = _item_id(client, "Lunch")
    r = client.delete(f"/api/v1/schedules/items/{lunch}", json={"reason": "Skipping lunch"})
    assert r.get_json()["data"]["status"] == "cancelled"
    assert len(client.get("/api/v1/schedules/today").get_json()["data"]["items"]) == 4
    assert client.delete(f"/api/v1/schedules/items/{lunch}").status_code == 409
    assert client.post(f"/api/v1/schedules/items/{lunch}/restore").status_code == 200
    types = [c["change_type"] for c in client.get(f"/api/v1/schedules/changes?item_id={lunch}").get_json()["data"]]
    assert types == ["restore", "delete"]


def test_manual_item_create_and_duplicate(client):
    body = {"date": DAY, "start_time": "18:00", "end_time": "19:00", "activity": "Gym"}
    assert client.post("/api/v1/schedules/items", json=body).status_code == 201
    assert client.post("/api/v1/schedules/items", json=body).status_code == 409


def test_deactivated_plan_hidden(client, fake_ai):
    plan_id = upload_and_approve(client)["plan"]["id"]
    client.patch(f"/api/v1/schedules/plans/{plan_id}", json={"is_active": False})
    assert client.get("/api/v1/schedules/today").get_json()["data"]["has_schedule"] is False
