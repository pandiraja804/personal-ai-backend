"""English Learning Assistant, stage 3: grammar API (/api/v1/english/grammar/...).

Everyone signed in can read categories and lessons, practise, and see their own attempts and progress. Grammar
content (categories, lessons, questions) is shared, so only administrators change it; question listings
include the answers and are administrator-only too: learners get questions through practice, where answers
stay hidden until they answer. Attempts and progress are always those of the signed-in user.
"""
from flask import Blueprint, request

from ..services import english_grammar_content_service as content
from ..services import english_grammar_practice_service as practice
from ..services import english_grammar_progress_service as grammar_progress
from ..services.english_vocabulary_service import is_admin, require_admin
from ..utils.current_user import get_current_user_id
from ..utils.response import success
from ..utils.validators import get_json_body, pagination_args, parse_int

bp = Blueprint("english_grammar", __name__)

P = "/english/grammar"
CHANGE_CONTENT = "Only an administrator can change grammar content."
SEE_ANSWERS = "Only an administrator can list grammar questions with their answers."


def _admin(message: str = CHANGE_CONTENT) -> int:
    uid = get_current_user_id()  # 401 before 403
    require_admin(message)
    return uid


def _include_inactive() -> bool:
    """?include_inactive=true shows retired content too: administrators only."""
    if request.args.get("include_inactive", "").lower() in ("1", "true", "yes"):
        _admin("Only an administrator can see inactive grammar content.")
        return True
    return False


def _arg_id(name: str) -> int | None:
    value = request.args.get(name)
    return parse_int(value, name, 1) if value not in (None, "") else None


def _arg(name: str) -> str | None:
    return request.args.get(name) or None


def _page(items_total, limit, offset):
    items, total = items_total
    return success(items, meta={"total": total, "limit": limit, "offset": offset})


# ---------------------------------------------------------------- categories

@bp.get(f"{P}/categories")
def list_categories():
    uid = get_current_user_id()
    return success(content.list_categories(uid, _include_inactive()))


@bp.get(f"{P}/categories/<int:category_id>")
def get_category(category_id):
    uid = get_current_user_id()
    return success(content.get_category(uid, category_id, include_inactive=is_admin()))


@bp.post(f"{P}/categories")
def create_category():
    uid = _admin()
    return success(content.create_category(uid, get_json_body()), 201)


@bp.route(f"{P}/categories/<int:category_id>", methods=["PUT", "PATCH"])
def update_category(category_id):
    uid = _admin()
    return success(content.update_category(uid, category_id, get_json_body()))


@bp.delete(f"{P}/categories/<int:category_id>")
def delete_category(category_id):
    _admin()
    content.delete_category(category_id)
    return success({"deleted": category_id})


@bp.get(f"{P}/categories/<int:category_id>/lessons")
def list_category_lessons(category_id):
    uid = get_current_user_id()
    include_inactive = _include_inactive()
    content.category_or_404(category_id, include_inactive)
    limit, offset = pagination_args(default_limit=50, max_limit=100)
    return _page(content.list_lessons(uid, category_id=category_id, level=_arg("level"), status=_arg("status"),
                                      limit=limit, offset=offset, include_inactive=include_inactive), limit, offset)


@bp.get(f"{P}/categories/<int:category_id>/questions")
def list_category_questions(category_id):
    _admin(SEE_ANSWERS)
    limit, offset = pagination_args(default_limit=50, max_limit=100)
    return _page(content.list_category_questions(category_id, qtype=_arg("type"), level=_arg("level"),
                                                 limit=limit, offset=offset), limit, offset)


# ---------------------------------------------------------------- lessons

@bp.get(f"{P}/lessons")
def list_lessons():
    uid = get_current_user_id()
    include_inactive = _include_inactive()
    limit, offset = pagination_args(default_limit=50, max_limit=100)
    return _page(content.list_lessons(uid, category_id=_arg_id("category_id"), level=_arg("level"),
                                      status=_arg("status"), limit=limit, offset=offset,
                                      include_inactive=include_inactive), limit, offset)


@bp.get(f"{P}/lessons/<int:lesson_id>")
def get_lesson(lesson_id):
    uid = get_current_user_id()
    return success(content.get_lesson(uid, lesson_id, include_inactive=is_admin()))


@bp.post(f"{P}/lessons")
def create_lesson():
    uid = _admin()
    return success(content.create_lesson(uid, get_json_body()), 201)


@bp.route(f"{P}/lessons/<int:lesson_id>", methods=["PUT", "PATCH"])
def update_lesson(lesson_id):
    uid = _admin()
    return success(content.update_lesson(uid, lesson_id, get_json_body()))


@bp.delete(f"{P}/lessons/<int:lesson_id>")
def delete_lesson(lesson_id):
    _admin()
    content.delete_lesson(lesson_id)
    return success({"deleted": lesson_id})


@bp.get(f"{P}/lessons/<int:lesson_id>/questions")
def list_lesson_questions(lesson_id):
    _admin(SEE_ANSWERS)
    return success(content.list_lesson_questions(lesson_id))


@bp.put(f"{P}/lessons/<int:lesson_id>/questions/order")
def reorder_questions(lesson_id):
    _admin()
    return success(content.reorder_questions(lesson_id, get_json_body().get("question_ids")))


# ---------------------------------------------------------------- questions (administrators)

@bp.get(f"{P}/questions/<int:question_id>")
def get_question(question_id):
    _admin(SEE_ANSWERS)
    return success(content.question_dict(content.question_or_404(question_id)))


@bp.post(f"{P}/questions")
def create_question():
    _admin()
    return success(content.create_question(get_json_body()), 201)


@bp.route(f"{P}/questions/<int:question_id>", methods=["PUT", "PATCH"])
def update_question(question_id):
    _admin()
    return success(content.update_question(question_id, get_json_body()))


@bp.delete(f"{P}/questions/<int:question_id>")
def delete_question(question_id):
    _admin()
    content.delete_question(question_id)
    return success({"deleted": question_id})


# ---------------------------------------------------------------- practice and attempts (signed-in user only)

@bp.post(f"{P}/practice")
def start_practice():
    return success(practice.start_practice(get_current_user_id(), get_json_body()), 201)


@bp.post(f"{P}/attempts/<int:attempt_id>/answers")
def submit_answer(attempt_id):
    return success(practice.submit_answer(get_current_user_id(), attempt_id, get_json_body()), 201)


@bp.post(f"{P}/attempts/<int:attempt_id>/complete")
def complete_attempt(attempt_id):
    return success(practice.complete_attempt(get_current_user_id(), attempt_id))


@bp.get(f"{P}/attempts")
def list_attempts():
    uid = get_current_user_id()
    limit, offset = pagination_args(default_limit=20, max_limit=100)
    return _page(practice.list_attempts(uid, mode=_arg("mode"), lesson_id=_arg_id("lesson_id"),
                                        status=_arg("status"), limit=limit, offset=offset), limit, offset)


@bp.get(f"{P}/attempts/<int:attempt_id>")
def get_attempt(attempt_id):
    return success(practice.get_attempt(get_current_user_id(), attempt_id))


# ---------------------------------------------------------------- progress (signed-in user only)

@bp.get(f"{P}/progress")
def progress_summary():
    return success(grammar_progress.summary(get_current_user_id()))


@bp.get(f"{P}/progress/lessons")
def progress_lessons():
    uid = get_current_user_id()
    return success(grammar_progress.lessons(uid, category_id=_arg_id("category_id"), level=_arg("level")))


@bp.get(f"{P}/progress/categories")
def progress_categories():
    return success(grammar_progress.categories(get_current_user_id()))
