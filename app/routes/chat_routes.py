from flask import Blueprint, request

from ..services import chat_service
from ..utils.current_user import get_current_user_id
from ..utils.response import success
from ..utils.validators import get_json_body, optional_str, pagination_args, parse_int

bp = Blueprint("chat", __name__)


@bp.post("/chat/messages")
def send_message():
    uid = get_current_user_id()
    body = get_json_body()
    sid = body.get("session_id")
    sid = parse_int(sid, "session_id", 1) if sid is not None else None
    aid = body.get("action_id")
    aid = parse_int(aid, "action_id", 1) if aid is not None else None
    result = chat_service.handle_message(uid, body.get("message"), sid, action_id=aid,
                                         client_message_id=body.get("client_message_id"))
    # A retried message that was already answered returns the stored reply (200, nothing new created).
    return success(result, 200 if result.get("duplicate") else 201)


@bp.post("/chat/sessions")
def create_session():
    uid = get_current_user_id()
    body = get_json_body(required=False)
    s = chat_service.create_session(uid, optional_str(body, "title", 200))
    return success(s.to_dict(message_count=0), 201)


@bp.get("/chat/sessions")
def list_sessions():
    uid = get_current_user_id()
    limit, offset = pagination_args(20, 100)
    items, total = chat_service.list_sessions(uid, limit, offset)
    return success(items, meta={"total": total, "limit": limit, "offset": offset})


@bp.get("/chat/sessions/<int:session_id>/messages")
def get_messages(session_id):
    uid = get_current_user_id()
    limit, offset = pagination_args(100, 500)
    items, total = chat_service.get_messages(uid, session_id, limit, offset)
    return success(items, meta={"total": total, "limit": limit, "offset": offset})


@bp.delete("/chat/sessions/<int:session_id>")
def delete_session(session_id):
    uid = get_current_user_id()
    chat_service.delete_session(uid, session_id)
    return success({"deleted": session_id})


@bp.get("/chat/history/search")
def search_history():
    uid = get_current_user_id()
    return success(chat_service.search_history(uid, request.args.get("q", "")))
