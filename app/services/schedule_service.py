"""Module 2 (+ queries used by Module 4) – schedule plans, items, versions and change history."""
import logging
import os
from datetime import date, datetime, time, timedelta

from sqlalchemy import and_, func, select
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..models import ScheduleChange, ScheduleItem, SchedulePlan, UploadedDocument
from ..utils.datetime_utils import now_local, today_local
from ..utils.errors import ConflictError, NotFoundError, ValidationError
from ..utils.validators import parse_date, parse_time, validate_time_range
from . import document_service

log = logging.getLogger(__name__)

MAX_RANGE_DAYS = 62
EDITABLE_FIELDS = ("schedule_date", "start_time", "end_time", "activity", "notes", "status")


# ---------------------------------------------------------------- upload lifecycle

def upload_document(user_id: int, file, week_start: str | None = None) -> tuple[UploadedDocument, bool]:
    """Returns (document, created). Duplicate (same file hash) is rejected if already approved.
    week_start (optional) is the week a weekday-based timetable ("Monday 9-10 Gym") is placed on."""
    if week_start:
        parse_date(week_start, "week_start")  # 422 before anything is stored
    info = document_service.validate_and_store(file)
    existing = db.session.scalar(select(UploadedDocument).where(
        UploadedDocument.user_id == user_id, UploadedDocument.file_hash == info["hash"]))
    if existing:
        if existing.status == "approved":
            raise ConflictError("This schedule document was already imported.",
                                {"document_id": existing.id, "imported_at": existing.updated_at.isoformat(timespec="seconds") + "Z"})
        if existing.status in ("uploaded", "extracted"):
            return existing, False  # re-show the pending preview
        doc = existing  # rejected/failed earlier: re-process
        doc.status, doc.error_message = "uploaded", None
    else:
        doc = UploadedDocument(user_id=user_id, original_filename=info["original_filename"],
                               stored_filename=info["stored_filename"], file_type=info["ext"],
                               file_size=info["size"], file_hash=info["hash"], status="uploaded")
        db.session.add(doc)
        try:
            db.session.flush()
        except IntegrityError:
            db.session.rollback()
            raise ConflictError("This document is already being processed.")
        document_service.write_file(info["path"], info["content"])
    try:
        preview = document_service.extract_schedule(info["ext"], info["content"], week_start=week_start)
        doc.extracted_data = preview
        doc.extraction_method = preview["method"]
        doc.status = "extracted" if preview["entries"] else "failed"
        if not preview["entries"]:
            doc.error_message = "No valid schedule entries could be extracted."
    except ValidationError as exc:
        doc.status, doc.error_message = "failed", exc.message
    db.session.commit()
    return doc, True


def get_document(user_id: int, document_id: int) -> UploadedDocument:
    doc = db.session.get(UploadedDocument, document_id)
    if not doc or doc.user_id != user_id:
        raise NotFoundError(f"Document {document_id} not found.")
    return doc


def list_documents(user_id: int) -> list[dict]:
    rows = db.session.scalars(select(UploadedDocument).where(UploadedDocument.user_id == user_id)
                              .order_by(UploadedDocument.id.desc())).all()
    return [d.to_dict() for d in rows]


def approve_document(user_id: int, document_id: int, title: str | None = None,
                     entries: list | None = None) -> dict:
    doc = get_document(user_id, document_id)
    if doc.status == "approved":
        raise ConflictError("Document already approved and imported.")
    if doc.status == "rejected":
        raise ConflictError("Document was rejected. Upload it again to re-import.")
    source = entries if entries is not None else (doc.extracted_data or {}).get("entries", [])
    if not isinstance(source, list):
        raise ValidationError("'entries' must be a list.")
    checked = document_service.validate_entries(source)
    if not checked["entries"]:
        raise ValidationError("No valid entries to save.", {"rejected": checked["rejected"]})

    valid = checked["entries"]
    plan = SchedulePlan(user_id=user_id, document_id=doc.id, source="upload",
                        title=(title or os.path.splitext(doc.original_filename)[0])[:200],
                        start_date=parse_date(valid[0]["date"]),
                        end_date=max(parse_date(e["date"]) for e in valid))
    db.session.add(plan)
    db.session.flush()

    skipped, saved_dates = [], []
    for e in valid:
        d, st, et = parse_date(e["date"]), parse_time(e["start_time"]), parse_time(e["end_time"])
        existing = _find_identical_item(user_id, d, st, et, e["activity"], exclude_plan_id=plan.id)
        if existing:
            skipped.append({**e, "reason": "Identical entry already exists in another active schedule",
                            "existing_item_id": existing[0], "existing_plan_id": existing[1],
                            "existing_plan_title": existing[2]})
            continue
        db.session.add(ScheduleItem(plan_id=plan.id, user_id=user_id, original_date=d, original_start_time=st,
                                    original_end_time=et, original_activity=e["activity"], schedule_date=d,
                                    start_time=st, end_time=et, activity=e["activity"], notes=e.get("notes")))
        saved_dates.append(d)
    saved = len(saved_dates)
    approval = {"submitted": len(source), "valid": len(valid), "saved": saved, "skipped_duplicates": len(skipped),
                "rejected": len(checked["rejected"]),
                "entries_source": "client_reviewed" if entries is not None else "server_preview"}
    stats = {"total_rows": len(source), "valid_rows": len(valid), "rejected_rows": len(checked["rejected"]),
             "imported_rows": saved, "skipped_duplicates": len(skipped)}

    if saved == 0:
        # Nothing new: do not leave an empty plan behind or lock the document as "approved".
        db.session.rollback()
        doc = get_document(user_id, document_id)
        doc.extracted_data = {**(doc.extracted_data or {}), "last_approval_attempt": approval}
        db.session.commit()
        existing_plans: dict = {}
        for s in skipped:
            p = existing_plans.setdefault(s["existing_plan_id"], {"plan_id": s["existing_plan_id"],
                                                                  "title": s["existing_plan_title"], "entries": 0})
            p["entries"] += 1
        raise ConflictError(
            f"All {len(skipped)} entries already exist in your schedule, so nothing new was saved.",
            {"stats": stats, "skipped_duplicates": skipped, "existing_plans": list(existing_plans.values()),
             "rejected": checked["rejected"], "document_status": doc.status},
            code="ALL_DUPLICATES")

    plan.start_date, plan.end_date = min(saved_dates), max(saved_dates)
    doc.status = "approved"
    doc.extracted_data = {**(doc.extracted_data or {}), "approval": approval}
    db.session.commit()
    return {"plan": plan.to_dict(item_count=saved), "saved": saved, "skipped_duplicates": skipped,
            "rejected": checked["rejected"], "warnings": checked["warnings"], "stats": stats}


def reject_document(user_id: int, document_id: int) -> UploadedDocument:
    doc = get_document(user_id, document_id)
    if doc.status == "approved":
        raise ConflictError("Approved documents cannot be rejected; deactivate the plan instead.")
    doc.status = "rejected"
    db.session.commit()
    return doc


def _find_identical_item(user_id, d, st, et, activity, exclude_plan_id: int | None = None):
    """Return (item_id, plan_id, plan_title) of an identical active entry, or None.
    `exclude_plan_id` keeps a plan being imported from ever matching against itself."""
    q = (select(ScheduleItem.id, SchedulePlan.id, SchedulePlan.title).join(SchedulePlan)
         .where(ScheduleItem.user_id == user_id, ScheduleItem.schedule_date == d, ScheduleItem.start_time == st,
                # lower(): case-insensitive like MySQL's default collation, also on PostgreSQL
                ScheduleItem.end_time == et, func.lower(ScheduleItem.activity) == activity.lower(),
                ScheduleItem.status != "cancelled",
                SchedulePlan.is_active.is_(True)))
    if exclude_plan_id is not None:
        q = q.where(SchedulePlan.id != exclude_plan_id)
    row = db.session.execute(q.order_by(ScheduleItem.id).limit(1)).first()
    return tuple(row) if row else None


def _find_identical(user_id, d, st, et, activity) -> bool:
    return _find_identical_item(user_id, d, st, et, activity) is not None


# ---------------------------------------------------------------- plans

def list_plans(user_id: int) -> list[dict]:
    counts = (select(ScheduleItem.plan_id, func.count(ScheduleItem.id).label("n"))
              .group_by(ScheduleItem.plan_id).subquery())
    rows = db.session.execute(
        select(SchedulePlan, func.coalesce(counts.c.n, 0)).outerjoin(counts, counts.c.plan_id == SchedulePlan.id)
        .where(SchedulePlan.user_id == user_id).order_by(SchedulePlan.start_date.desc())).all()
    return [p.to_dict(item_count=n) for p, n in rows]


def set_plan_active(user_id: int, plan_id: int, active: bool) -> SchedulePlan:
    plan = db.session.get(SchedulePlan, plan_id)
    if not plan or plan.user_id != user_id:
        raise NotFoundError(f"Plan {plan_id} not found.")
    plan.is_active = active
    db.session.commit()
    return plan


def _manual_plan(user_id: int, d: date) -> SchedulePlan:
    title = f"Manual entries {d:%Y-%m}"
    # Only an ACTIVE manual plan: items added to a plan the user deactivated would be invisible.
    # (The deactivated plan and its items are left untouched; a fresh plan is started.)
    plan = db.session.scalar(select(SchedulePlan).where(SchedulePlan.user_id == user_id,
                                                        SchedulePlan.source == "manual", SchedulePlan.title == title,
                                                        SchedulePlan.is_active.is_(True))
                             .order_by(SchedulePlan.id.desc()).limit(1))
    if not plan:
        start = d.replace(day=1)
        end = (start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        plan = SchedulePlan(user_id=user_id, title=title, source="manual", start_date=start, end_date=end)
        db.session.add(plan)
        db.session.flush()
    return plan


# ---------------------------------------------------------------- items CRUD

def _active_items_query(user_id: int):
    return (select(ScheduleItem).join(SchedulePlan)
            .where(ScheduleItem.user_id == user_id, SchedulePlan.is_active.is_(True),
                   ScheduleItem.status != "cancelled"))


def get_item(user_id: int, item_id: int) -> ScheduleItem:
    item = db.session.get(ScheduleItem, item_id)
    if not item or item.user_id != user_id:
        raise NotFoundError(f"Schedule item {item_id} not found.")
    return item


def create_item(user_id: int, data: dict, source: str = "api") -> tuple[ScheduleItem, list[str]]:
    clean, reason = document_service.validate_entry(data)
    if reason:
        raise ValidationError(reason)
    d, st, et = parse_date(clean["date"]), parse_time(clean["start_time"]), parse_time(clean["end_time"])
    if _find_identical(user_id, d, st, et, clean["activity"]):
        raise ConflictError("An identical schedule entry already exists.")
    plan = _manual_plan(user_id, d)
    item = ScheduleItem(plan_id=plan.id, user_id=user_id, original_date=d, original_start_time=st,
                        original_end_time=et, original_activity=clean["activity"], schedule_date=d, start_time=st,
                        end_time=et, activity=clean["activity"], notes=clean.get("notes"))
    db.session.add(item)
    db.session.flush()
    db.session.add(ScheduleChange(item_id=item.id, user_id=user_id, change_type="create", old_values=None,
                                  new_values=_snapshot(item), reason=data.get("reason"), source=source,
                                  version_after=1))
    db.session.commit()
    return item, overlap_warnings(user_id, item)


def _snapshot(item: ScheduleItem) -> dict:
    return {"date": item.schedule_date.isoformat(), "start_time": item.start_time.strftime("%H:%M"),
            "end_time": item.end_time.strftime("%H:%M"), "activity": item.activity, "notes": item.notes,
            "status": item.status}


def normalize_changes(item: ScheduleItem, changes: dict) -> dict:
    """Validate a partial update. If only start_time moves, the duration is preserved."""
    out: dict = {}
    if "date" in changes and changes["date"] is not None:
        out["schedule_date"] = parse_date(changes["date"], "date")
    if changes.get("start_time") is not None:
        out["start_time"] = parse_time(changes["start_time"], "start_time")
    if changes.get("end_time") is not None:
        out["end_time"] = parse_time(changes["end_time"], "end_time")
    if "start_time" in out and "end_time" not in out:
        dur = datetime.combine(date.min, item.end_time) - datetime.combine(date.min, item.start_time)
        new_end = datetime.combine(date.min, out["start_time"]) + dur
        if new_end.date() != date.min:
            raise ValidationError("Moving this entry would push it past midnight.")
        out["end_time"] = new_end.time()
    if changes.get("activity") is not None:
        act = str(changes["activity"]).strip()
        if not act or len(act) > 255:
            raise ValidationError("'activity' must be 1-255 characters.")
        out["activity"] = act
    if "notes" in changes:
        out["notes"] = (str(changes["notes"]).strip()[:1000] or None) if changes["notes"] else None
    if changes.get("status") is not None:
        if changes["status"] not in ("planned", "completed", "skipped"):
            raise ValidationError("'status' must be planned, completed or skipped (use DELETE to cancel).")
        out["status"] = changes["status"]
    st = out.get("start_time", item.start_time)
    et = out.get("end_time", item.end_time)
    validate_time_range(st, et)
    return out


def update_item(user_id: int, item_id: int, changes: dict, reason: str | None, source: str = "api"
                ) -> tuple[ScheduleItem, list[str]]:
    item = get_item(user_id, item_id)
    if item.status == "cancelled":
        raise ConflictError("Cannot edit a cancelled entry. Restore it first.")
    new_vals = normalize_changes(item, changes)
    actually_changed = {k: v for k, v in new_vals.items() if getattr(item, k) != v}
    if not actually_changed:
        raise ValidationError("No changes detected.")
    old = _snapshot(item)
    for k, v in actually_changed.items():
        setattr(item, k, v)
    item.version += 1
    db.session.add(ScheduleChange(item_id=item.id, user_id=user_id, change_type="update", old_values=old,
                                  new_values=_snapshot(item), reason=(reason or None) and reason[:500],
                                  source=source, version_after=item.version))
    db.session.commit()
    return item, overlap_warnings(user_id, item)


def delete_item(user_id: int, item_id: int, reason: str | None, source: str = "api") -> ScheduleItem:
    """Soft delete: status -> cancelled; history preserved."""
    item = get_item(user_id, item_id)
    if item.status == "cancelled":
        raise ConflictError("Entry is already cancelled.")
    old = _snapshot(item)
    item.status = "cancelled"
    item.version += 1
    db.session.add(ScheduleChange(item_id=item.id, user_id=user_id, change_type="delete", old_values=old,
                                  new_values=_snapshot(item), reason=(reason or None) and reason[:500],
                                  source=source, version_after=item.version))
    db.session.commit()
    return item


def restore_item(user_id: int, item_id: int, reason: str | None) -> ScheduleItem:
    item = get_item(user_id, item_id)
    if item.status != "cancelled":
        raise ConflictError("Entry is not cancelled.")
    old = _snapshot(item)
    item.status = "planned"
    item.version += 1
    db.session.add(ScheduleChange(item_id=item.id, user_id=user_id, change_type="restore", old_values=old,
                                  new_values=_snapshot(item), reason=reason, source="api",
                                  version_after=item.version))
    db.session.commit()
    return item


def overlap_warnings(user_id: int, item: ScheduleItem) -> list[str]:
    others = db.session.scalars(_active_items_query(user_id).where(
        ScheduleItem.schedule_date == item.schedule_date, ScheduleItem.id != item.id,
        ScheduleItem.start_time < item.end_time, ScheduleItem.end_time > item.start_time)).all()
    return [f"Overlaps '{o.activity}' ({o.start_time:%H:%M}-{o.end_time:%H:%M})" for o in others]


def list_changes(user_id: int, item_id: int | None = None, start: date | None = None, end: date | None = None,
                 limit: int = 100) -> list[dict]:
    q = select(ScheduleChange, ScheduleItem.activity).join(ScheduleItem).where(ScheduleChange.user_id == user_id)
    if item_id:
        q = q.where(ScheduleChange.item_id == item_id)
    if start:
        q = q.where(ScheduleItem.schedule_date >= start)
    if end:
        q = q.where(ScheduleItem.schedule_date <= end)
    rows = db.session.execute(q.order_by(ScheduleChange.id.desc()).limit(limit)).all()
    return [{**c.to_dict(), "activity": act} for c, act in rows]


# ---------------------------------------------------------------- queries (used by Module 4)

def items_for_date(user_id: int, d: date) -> list[ScheduleItem]:
    return db.session.scalars(_active_items_query(user_id).where(ScheduleItem.schedule_date == d)
                              .order_by(ScheduleItem.start_time, ScheduleItem.id)).all()


def items_overlapping(user_id: int, d: date, window_start: time, window_end: time) -> list[ScheduleItem]:
    """Active items on `d` that overlap [window_start, window_end):
        item.start_time < window_end AND item.end_time > window_start
    Partially overlapping items are included. A window whose end <= start wraps past midnight
    (e.g. night 21:00-05:00) and is checked as [start, 24:00) OR [00:00, end)."""
    if window_end > window_start:
        overlap = and_(ScheduleItem.start_time < window_end, ScheduleItem.end_time > window_start)
    else:
        overlap = (ScheduleItem.end_time > window_start) | (ScheduleItem.start_time < window_end)
    return db.session.scalars(_active_items_query(user_id).where(ScheduleItem.schedule_date == d, overlap)
                              .order_by(ScheduleItem.start_time, ScheduleItem.id)).all()


def items_in_range(user_id: int, start: date, end: date) -> list[ScheduleItem]:
    if end < start:
        raise ValidationError("end_date must be on or after start_date.")
    if (end - start).days > MAX_RANGE_DAYS:
        raise ValidationError(f"Date range cannot exceed {MAX_RANGE_DAYS} days.")
    return db.session.scalars(_active_items_query(user_id).where(
        and_(ScheduleItem.schedule_date >= start, ScheduleItem.schedule_date <= end))
        .order_by(ScheduleItem.schedule_date, ScheduleItem.start_time)).all()


def items_at(user_id: int, d: date, t: time) -> list[ScheduleItem]:
    return [i for i in items_for_date(user_id, d) if i.start_time <= t < i.end_time]


def next_items(user_id: int, now: datetime | None = None, limit: int = 1, after_date: date | None = None,
               after_time: time | None = None) -> list[ScheduleItem]:
    """Upcoming items, never ones already marked completed or skipped.
    `after_date`/`after_time` ask for items starting at/after a reference point ("anything after that?")."""
    now = now or now_local()
    d = after_date or now.date()
    t = after_time if after_time is not None else now.time().replace(second=0, microsecond=0)
    start_cmp = ScheduleItem.start_time >= t if after_time is not None else ScheduleItem.start_time > t
    rows = db.session.scalars(_active_items_query(user_id).where(
        ScheduleItem.status.notin_(("completed", "skipped")),
        (ScheduleItem.schedule_date > d) | (and_(ScheduleItem.schedule_date == d, start_cmp)))
        .order_by(ScheduleItem.schedule_date, ScheduleItem.start_time).limit(limit)).all()
    return list(rows)


def day_overview(user_id: int, d: date | None = None, now: datetime | None = None) -> dict:
    """Plan for a day with each item tagged completed/current/upcoming relative to now."""
    now = now or now_local()
    d = d or now.date()
    items = items_for_date(user_id, d)
    t = now.time()
    out = []
    for i in items:
        if i.status in ("completed", "skipped"):
            timing = i.status
        elif d < now.date() or (d == now.date() and i.end_time <= t):
            timing = "past"
        elif d == now.date() and i.start_time <= t < i.end_time:
            timing = "current"
        else:
            timing = "upcoming"
        out.append({**i.to_dict(), "timing": timing})
    return {"date": d.isoformat(), "weekday": d.strftime("%A"), "items": out, "has_schedule": bool(out)}


def today_overview(user_id: int) -> dict:
    return day_overview(user_id, today_local())
