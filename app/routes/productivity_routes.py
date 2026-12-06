from datetime import timedelta

from flask import Blueprint, request

from ..services import productivity_service as svc
from ..utils.current_user import get_current_user_id
from ..utils.datetime_utils import today_local
from ..utils.response import success
from ..utils.validators import get_json_body, parse_date, parse_int

bp = Blueprint("productivity", __name__)


def _d(name, default=None):
    return parse_date(request.args[name], name) if request.args.get(name) else default


def _flag(name, default=False) -> bool:
    v = request.args.get(name)
    return default if v is None else v.lower() in ("1", "true", "yes")


@bp.post("/productivity/reports/daily")
def generate_daily():
    uid = get_current_user_id()
    body = get_json_body(required=False)
    d = parse_date(body["date"]) if body.get("date") else today_local()
    include_ai = body.get("include_ai", True) is not False
    return success(svc.generate_daily_report(uid, d, include_ai).to_dict(), 201)


@bp.get("/productivity/reports/daily")
def get_daily():
    uid = get_current_user_id()
    return success(svc.get_daily_report(uid, _d("date", today_local())).to_dict())


@bp.get("/productivity/reports/daily/history")
def daily_history():
    uid = get_current_user_id()
    end = _d("end_date", today_local())
    start = _d("start_date", end - timedelta(days=30))
    return success(svc.list_daily_reports(uid, start, end))


@bp.get("/productivity/reports/daily/live")
def daily_live():
    """Measured metrics computed on the fly (not stored, no AI)."""
    uid = get_current_user_id()
    return success(svc.compute_daily(uid, _d("date", today_local())))


@bp.get("/productivity/weekly")
def weekly():
    uid = get_current_user_id()
    return success(svc.weekly(uid, _d("date", today_local()), _flag("include_ai")))


@bp.get("/productivity/monthly")
def monthly():
    uid = get_current_user_id()
    return success(svc.monthly(uid, _d("date", today_local()), _flag("include_ai")))


@bp.get("/productivity/plan-vs-actual")
def plan_vs_actual():
    uid = get_current_user_id()
    start = _d("start_date", today_local())
    end = _d("end_date", start)
    return success(svc.plan_vs_actual(uid, start, end))


@bp.get("/productivity/trends")
def trends():
    uid = get_current_user_id()
    days = parse_int(request.args.get("days", 30), "days", 7, 90)
    return success(svc.trends(uid, days))


@bp.get("/productivity/time-wastage")
def time_wastage():
    uid = get_current_user_id()
    end = _d("end_date", today_local())
    start = _d("start_date", end - timedelta(days=6))
    return success(svc.time_wastage(uid, start, end))
