"""Consistent JSON response envelope: {success, data, error, meta}."""
from flask import jsonify


def success(data=None, status: int = 200, meta: dict | None = None, message: str | None = None):
    body = {"success": True, "data": data, "error": None}
    if message:
        body["message"] = message
    if meta:
        body["meta"] = meta
    return jsonify(body), status


def error(message: str, status: int = 400, code: str = "BAD_REQUEST", details=None):
    body = {
        "success": False,
        "data": None,
        "error": {"code": code, "message": message},
    }
    if details is not None:
        body["error"]["details"] = details
    return jsonify(body), status
