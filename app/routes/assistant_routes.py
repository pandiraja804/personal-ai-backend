"""Module 4 – Schedule Assistant REST endpoints (the chatbot uses the same service)."""
from datetime import timedelta

from flask import Blueprint, request

from ..services import assistant_service as svc
from ..utils.current_user import get_current_user_id
from ..utils.datetime_utils import today_local
from ..utils.response import success
from ..utils.validators import get_json_body, optional_str, parse_int

bp = Blueprint("assistant", __name__)


@bp.get("/assistant/current")
def current():
    return success(svc.current_activity(get_current_user_id()))


@bp.get("/assistant/next")
def next_():
    limit = parse_int(request.args.get("limit", 1), "limit", 1, 20)
    return success(svc.next_activity(get_current_user_id(), limit))


@bp.get("/assistant/today")
def today():
    return success(svc.plan_for_day(get_current_user_id(), today_local()))


@bp.get("/assistant/tomorrow")
def tomorrow():
    return success(svc.plan_for_day(get_current_user_id(), today_local() + timedelta(days=1)))


@bp.post("/assistant/schedule-update")
def propose_update():
    """Body: {activity, date?, time?, new_start_time?, new_end_time?, new_date?, new_activity?, reason?, operation?}
    Returns a pending action that must be confirmed via /assistant/actions/<id>/confirm."""
    uid = get_current_user_id()
    body = get_json_body()
    entities = {k: optional_str(body, k, 255) for k in ("activity", "date", "time", "new_start_time", "new_end_time",
                                                        "new_date", "new_activity", "reason")}
    entities = {k: v for k, v in entities.items() if v}
    message = "cancel" if body.get("operation") == "cancel" else ""
    res = svc.propose_change(uid, None, entities, message)
    return success(res, 201 if res["status"] == "pending_confirmation" else 200)


@bp.get("/assistant/actions/pending")
def pending():
    action = svc.get_pending(get_current_user_id())
    return success(action.to_dict() if action else None)


@bp.post("/assistant/actions/<int:action_id>/confirm")
def confirm(action_id):
    return success(svc.confirm_action(get_current_user_id(), action_id))


@bp.post("/assistant/actions/<int:action_id>/cancel")
def cancel(action_id):
    return success(svc.cancel_action(get_current_user_id(), action_id))
