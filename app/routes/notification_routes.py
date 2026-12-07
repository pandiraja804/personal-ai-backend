from flask import Blueprint, request

from ..services import notification_service as svc
from ..services import scheduler_service
from ..utils.current_user import get_current_user_id
from ..utils.response import success
from ..utils.validators import get_json_body, pagination_args, parse_int

bp = Blueprint("notifications", __name__)


@bp.get("/notifications")
def list_notifications():
    """Poll with ?since_id=<last seen id>&status=unread for browser notifications."""
    uid = get_current_user_id()
    limit, offset = pagination_args(50, 200)
    since = parse_int(request.args["since_id"], "since_id", 0) if request.args.get("since_id") else None
    items, total, unread = svc.list_for_user(uid, request.args.get("status"), since, limit, offset)
    return success(items, meta={"total": total, "unread": unread, "limit": limit, "offset": offset})


@bp.patch("/notifications/<int:notification_id>")
def update_notification(notification_id):
    body = get_json_body()
    return success(svc.set_status(get_current_user_id(), notification_id, body.get("status")).to_dict())


@bp.post("/notifications/<int:notification_id>/read")
def mark_read(notification_id):
    return success(svc.set_status(get_current_user_id(), notification_id, "read").to_dict())


@bp.post("/notifications/read-all")
def read_all():
    return success({"updated": svc.mark_all_read(get_current_user_id())})


@bp.get("/scheduler/status")
def scheduler_status():
    get_current_user_id()
    return success(scheduler_service.status())


@bp.post("/scheduler/run")
def run_now():
    """Manually trigger the idempotent reconcile pass for the calling user only (safe to call any time)."""
    user_id = get_current_user_id()
    return success(scheduler_service.reconcile(user_ids=[user_id]))
