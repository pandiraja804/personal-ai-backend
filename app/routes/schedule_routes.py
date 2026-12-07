from datetime import timedelta

from flask import Blueprint, request

from ..services import schedule_service as svc
from ..utils.current_user import get_current_user_id
from ..utils.datetime_utils import now_local, today_local, week_bounds
from ..utils.errors import ValidationError
from ..utils.response import success
from ..utils.validators import get_json_body, optional_str, parse_date, parse_int

bp = Blueprint("schedule", __name__)


# ---- documents

@bp.post("/schedules/upload")
def upload():
    uid = get_current_user_id()
    # Optional form field: the week a weekday-based timetable ("Monday 9-10 Gym") belongs to.
    week_start = (request.form.get("week_start") or "").strip() or None
    doc, created = svc.upload_document(uid, request.files.get("file"), week_start=week_start)
    return success({**doc.to_dict(include_preview=True), "is_new_upload": created}, 201 if created else 200)


@bp.get("/schedules/documents")
def list_documents():
    return success(svc.list_documents(get_current_user_id()))


@bp.get("/schedules/documents/<int:doc_id>/preview")
def preview(doc_id):
    return success(svc.get_document(get_current_user_id(), doc_id).to_dict(include_preview=True))


@bp.post("/schedules/documents/<int:doc_id>/approve")
def approve(doc_id):
    uid = get_current_user_id()
    body = get_json_body(required=False)
    result = svc.approve_document(uid, doc_id, optional_str(body, "title", 200), body.get("entries"))
    return success(result, 201)


@bp.post("/schedules/documents/<int:doc_id>/reject")
def reject(doc_id):
    return success(svc.reject_document(get_current_user_id(), doc_id).to_dict())


# ---- plans

@bp.get("/schedules/plans")
def plans():
    return success(svc.list_plans(get_current_user_id()))


@bp.patch("/schedules/plans/<int:plan_id>")
def update_plan(plan_id):
    body = get_json_body()
    if not isinstance(body.get("is_active"), bool):
        raise ValidationError("'is_active' (boolean) is required.")
    return success(svc.set_plan_active(get_current_user_id(), plan_id, body["is_active"]).to_dict())


# ---- items / queries

@bp.get("/schedules/today")
def today():
    return success(svc.today_overview(get_current_user_id()))


@bp.get("/schedules/tomorrow")
def tomorrow():
    return success(svc.day_overview(get_current_user_id(), today_local() + timedelta(days=1)))


@bp.get("/schedules/week")
def week():
    uid = get_current_user_id()
    d = parse_date(request.args["date"]) if request.args.get("date") else today_local()
    start, end = week_bounds(d)
    return success([svc.day_overview(uid, start + timedelta(days=i)) for i in range(7)],
                   meta={"start_date": start.isoformat(), "end_date": end.isoformat()})


@bp.get("/schedules")
def by_date():
    uid = get_current_user_id()
    if request.args.get("date"):
        return success(svc.day_overview(uid, parse_date(request.args["date"])))
    if request.args.get("start_date") and request.args.get("end_date"):
        start, end = parse_date(request.args["start_date"], "start_date"), parse_date(request.args["end_date"], "end_date")
        items = svc.items_in_range(uid, start, end)
        return success([i.to_dict() for i in items],
                       meta={"start_date": start.isoformat(), "end_date": end.isoformat(), "count": len(items)})
    raise ValidationError("Provide 'date' or both 'start_date' and 'end_date'.")


@bp.get("/schedules/current")
def current():
    uid = get_current_user_id()
    now = now_local()
    items = svc.items_at(uid, now.date(), now.time())
    return success({"now": now.isoformat(timespec="minutes"), "current": [i.to_dict() for i in items]})


@bp.get("/schedules/upcoming")
def upcoming():
    uid = get_current_user_id()
    limit = parse_int(request.args.get("limit", 1), "limit", 1, 20)
    return success([i.to_dict() for i in svc.next_items(uid, limit=limit)])


@bp.get("/schedules/at")
def at_time():
    uid = get_current_user_id()
    from ..utils.validators import parse_time
    d = parse_date(request.args["date"]) if request.args.get("date") else today_local()
    if not request.args.get("time"):
        raise ValidationError("'time' query parameter is required (HH:MM).")
    t = parse_time(request.args["time"])
    return success({"date": d.isoformat(), "time": t.strftime("%H:%M"),
                    "items": [i.to_dict() for i in svc.items_at(uid, d, t)]})


@bp.post("/schedules/items")
def create_item():
    uid = get_current_user_id()
    item, warnings = svc.create_item(uid, get_json_body())
    return success({"item": item.to_dict(), "warnings": warnings}, 201)


@bp.get("/schedules/items/<int:item_id>")
def get_item(item_id):
    uid = get_current_user_id()
    item = svc.get_item(uid, item_id)
    return success({**item.to_dict(), "changes": [c.to_dict() for c in item.changes]})


@bp.route("/schedules/items/<int:item_id>", methods=["PUT", "PATCH"])
def update_item(item_id):
    uid = get_current_user_id()
    body = get_json_body()
    item, warnings = svc.update_item(uid, item_id, body, optional_str(body, "reason", 500))
    return success({"item": item.to_dict(), "warnings": warnings})


@bp.delete("/schedules/items/<int:item_id>")
def delete_item(item_id):
    uid = get_current_user_id()
    body = get_json_body(required=False)
    reason = optional_str(body, "reason", 500) or request.args.get("reason")
    return success(svc.delete_item(uid, item_id, reason).to_dict())


@bp.post("/schedules/items/<int:item_id>/restore")
def restore_item(item_id):
    body = get_json_body(required=False)
    return success(svc.restore_item(get_current_user_id(), item_id, optional_str(body, "reason", 500)).to_dict())


@bp.get("/schedules/changes")
def changes():
    uid = get_current_user_id()
    item_id = parse_int(request.args["item_id"], "item_id", 1) if request.args.get("item_id") else None
    start = parse_date(request.args["start_date"], "start_date") if request.args.get("start_date") else None
    end = parse_date(request.args["end_date"], "end_date") if request.args.get("end_date") else None
    return success(svc.list_changes(uid, item_id, start, end))
