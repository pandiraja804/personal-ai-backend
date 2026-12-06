from datetime import timedelta

from flask import Blueprint, request

from ..services import activity_service as svc
from ..utils.current_user import get_current_user_id
from ..utils.datetime_utils import today_local
from ..utils.response import success
from ..utils.validators import get_json_body, pagination_args, parse_date, parse_time

bp = Blueprint("activity", __name__)


def _date_arg(name="date", default=None):
    return parse_date(request.args[name], name) if request.args.get(name) else default


# ---- goals

@bp.post("/activities/goals")
def create_goals():
    uid = get_current_user_id()
    body = get_json_body()
    d = parse_date(body["date"]) if body.get("date") else None
    goals = svc.create_goals(uid, body.get("goals"), d)
    return success({"created": [g.to_dict() for g in goals],
                    "goals": svc.get_goals(uid, d or today_local())}, 201)


@bp.get("/activities/goals")
def get_goals():
    uid = get_current_user_id()
    return success(svc.get_goals(uid, _date_arg(default=today_local())))


@bp.patch("/activities/goals/<int:goal_id>")
def update_goal(goal_id):
    return success(svc.update_goal(get_current_user_id(), goal_id, get_json_body()).to_dict())


@bp.delete("/activities/goals/<int:goal_id>")
def delete_goal(goal_id):
    svc.delete_goal(get_current_user_id(), goal_id)
    return success({"deleted": goal_id})


# ---- check-ins

@bp.post("/activities/checkins")
def checkin():
    uid = get_current_user_id()
    body = get_json_body()
    d = parse_date(body["date"]) if body.get("date") else None
    start = parse_time(body["start_time"], "start_time") if body.get("start_time") else None
    row = svc.submit_checkin(uid, body.get("response"), d, start)
    return success(row.to_dict(), 201)


@bp.get("/activities/checkins/pending")
def pending():
    uid = get_current_user_id()
    return success(svc.pending_checkins(uid, _date_arg()))


@bp.get("/activities")
def daily():
    uid = get_current_user_id()
    return success(svc.daily_view(uid, _date_arg(default=today_local())))


@bp.get("/activities/history")
def history():
    uid = get_current_user_id()
    end = _date_arg("end_date", today_local())
    start = _date_arg("start_date", end - timedelta(days=30))
    limit, offset = pagination_args(100, 500)
    rows, total = svc.activities_in_range(uid, start, end, request.args.get("category"), limit, offset)
    return success([r.to_dict() for r in rows], meta={"total": total, "limit": limit, "offset": offset,
                                                      "start_date": start.isoformat(), "end_date": end.isoformat()})


@bp.get("/activities/missed")
def missed():
    uid = get_current_user_id()
    end = _date_arg("end_date", today_local())
    start = _date_arg("start_date", end - timedelta(days=30))
    rows, total = svc.activities_in_range(uid, start, end, "missed_checkin")
    return success([r.to_dict() for r in rows], meta={"total": total})


@bp.get("/activities/slots")
def slots():
    uid = get_current_user_id()
    return success(svc.slots_for_date(uid, _date_arg(default=today_local())))


@bp.get("/activities/<int:activity_id>")
def get_activity(activity_id):
    return success(svc.get_activity(get_current_user_id(), activity_id).to_dict())


@bp.route("/activities/<int:activity_id>", methods=["PUT", "PATCH"])
def correct(activity_id):
    return success(svc.correct_activity(get_current_user_id(), activity_id, get_json_body()).to_dict())
