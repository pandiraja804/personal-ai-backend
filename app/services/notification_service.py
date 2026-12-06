"""Notification history. Delivery is decoupled: the frontend polls these APIs today;
browser push / websockets can be added later by consuming the same rows."""
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..models import Notification
from ..models.notification import NOTIFICATION_STATUSES
from ..utils.datetime_utils import utcnow_naive
from ..utils.errors import NotFoundError, ValidationError


def create(user_id: int, ntype: str, title: str, message: str, dedupe_key: str, payload: dict | None = None,
           slot_id: int | None = None) -> Notification | None:
    """Idempotent: returns None if a notification with this dedupe_key already exists."""
    if db.session.scalar(select(Notification.id).where(Notification.dedupe_key == dedupe_key)):
        return None
    n = Notification(user_id=user_id, notification_type=ntype, title=title[:200], message=message,
                     dedupe_key=dedupe_key[:150], payload=payload, slot_id=slot_id)
    db.session.add(n)
    try:
        db.session.commit()
    except IntegrityError:  # another process created it first
        db.session.rollback()
        return None
    return n


def list_for_user(user_id: int, status: str | None, since_id: int | None, limit: int, offset: int):
    q = select(Notification).where(Notification.user_id == user_id)
    if status:
        if status not in NOTIFICATION_STATUSES:
            raise ValidationError(f"'status' must be one of {', '.join(NOTIFICATION_STATUSES)}.")
        q = q.where(Notification.status == status)
    if since_id:
        q = q.where(Notification.id > since_id)
    total = db.session.scalar(select(func.count()).select_from(q.subquery()))
    rows = db.session.scalars(q.order_by(Notification.id.desc()).limit(limit).offset(offset)).all()
    unread = db.session.scalar(select(func.count()).select_from(Notification).where(
        Notification.user_id == user_id, Notification.status == "unread"))
    return [n.to_dict() for n in rows], total, unread


def set_status(user_id: int, notification_id: int, status: str) -> Notification:
    if status not in ("read", "dismissed", "unread"):
        raise ValidationError("'status' must be read, dismissed or unread.")
    n = db.session.get(Notification, notification_id)
    if not n or n.user_id != user_id:
        raise NotFoundError(f"Notification {notification_id} not found.")
    n.status = status
    n.read_at = utcnow_naive() if status != "unread" else None
    db.session.commit()
    return n


def mark_all_read(user_id: int) -> int:
    res = db.session.execute(update(Notification).where(Notification.user_id == user_id,
                                                        Notification.status == "unread")
                             .values(status="read", read_at=utcnow_naive()))
    db.session.commit()
    return res.rowcount
