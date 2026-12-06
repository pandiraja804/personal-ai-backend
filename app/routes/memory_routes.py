from flask import Blueprint, request

from ..services import memory_service as svc
from ..utils.current_user import get_current_user_id
from ..utils.response import success
from ..utils.validators import get_json_body

bp = Blueprint("memory", __name__)


@bp.get("/memory/profile")
def get_profile():
    return success(svc.profile_dict(get_current_user_id()))


@bp.route("/memory/profile", methods=["PUT", "PATCH"])
def update_profile():
    return success(svc.update_profile(get_current_user_id(), get_json_body()))


@bp.post("/memory/memories")
def create_memory():
    return success(svc.create_memory(get_current_user_id(), get_json_body()).to_dict(), 201)


@bp.get("/memory/memories")
def list_memories():
    uid = get_current_user_id()
    return success(svc.list_memories(uid, request.args.get("category"), request.args.get("q"),
                                     request.args.get("include_inactive", "").lower() in ("1", "true")))


@bp.get("/memory/memories/<int:memory_id>")
def get_memory(memory_id):
    return success(svc.get_memory(get_current_user_id(), memory_id).to_dict())


@bp.route("/memory/memories/<int:memory_id>", methods=["PUT", "PATCH"])
def update_memory(memory_id):
    return success(svc.update_memory(get_current_user_id(), memory_id, get_json_body()).to_dict())


@bp.delete("/memory/memories/<int:memory_id>")
def delete_memory(memory_id):
    svc.delete_memory(get_current_user_id(), memory_id)
    return success({"deleted": memory_id})
