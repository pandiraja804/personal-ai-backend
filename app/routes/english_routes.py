"""English Learning Assistant API (/api/v1/english/...).

Stage 1: learner profile. Stage 2: vocabulary. Grammar, AI teacher, conversation practice, quiz and the
progress dashboard are added in later stages under the same prefix. Every per-user endpoint acts on the
signed-in user only; the word list itself is shared and can be changed only by administrators.
"""
from flask import Blueprint, request

from ..services import english_progress_service as progress
from ..services import english_vocabulary_service as vocab
from ..utils.current_user import get_current_user_id
from ..utils.response import success
from ..utils.validators import get_json_body, pagination_args, parse_int

bp = Blueprint("english", __name__)


# ---------------------------------------------------------------- learner profile

@bp.get("/english/progress/profile")
def get_profile():
    return success(progress.profile_dict(get_current_user_id()))


@bp.route("/english/progress/profile", methods=["PUT", "PATCH"])
def update_profile():
    return success(progress.update_profile(get_current_user_id(), get_json_body()))


# ---------------------------------------------------------------- vocabulary

def _flag(name: str) -> bool:
    return request.args.get(name, "").lower() in ("1", "true", "yes")


@bp.get("/english/vocabulary")
def list_vocabulary():
    uid = get_current_user_id()
    limit, offset = pagination_args(default_limit=30, max_limit=100)
    words, total = vocab.list_words(uid, q=request.args.get("q") or None,
                                    difficulty=request.args.get("difficulty") or None,
                                    part_of_speech=request.args.get("part_of_speech") or None,
                                    status=request.args.get("status") or None, saved_only=_flag("saved"),
                                    limit=limit, offset=offset)
    return success(words, meta={"total": total, "limit": limit, "offset": offset})


@bp.get("/english/vocabulary/search")
def search_vocabulary():
    limit = parse_int(request.args.get("limit", 20), "limit", 1, 50)
    return success(vocab.search(get_current_user_id(), request.args.get("q", ""), limit))


@bp.get("/english/vocabulary/daily")
def daily_vocabulary():
    return success(vocab.daily_words(get_current_user_id()))


@bp.get("/english/vocabulary/word-of-the-day")
def word_of_the_day():
    return success(vocab.word_of_the_day(get_current_user_id()))


@bp.get("/english/vocabulary/review")
def review_vocabulary():
    limit = parse_int(request.args.get("limit", 20), "limit", 1, 50)
    return success(vocab.review_due(get_current_user_id(), limit))


@bp.post("/english/vocabulary/review")
def record_review():
    body = get_json_body()
    return success(vocab.record_review(get_current_user_id(), body.get("word_id"), body.get("remembered")))


@bp.post("/english/vocabulary/save")
def save_word():
    body = get_json_body()
    word, created = vocab.save_word(get_current_user_id(), body.get("word_id"), body.get("note"))
    return success(word, 201 if created else 200)


@bp.delete("/english/vocabulary/save/<int:word_id>")
def unsave_word(word_id):
    return success(vocab.unsave_word(get_current_user_id(), word_id))


@bp.post("/english/vocabulary/learned")
def mark_learned():
    body = get_json_body()
    return success(vocab.set_learned(get_current_user_id(), body.get("word_id"), body.get("learned", True)))


@bp.get("/english/vocabulary/<int:word_id>")
def get_word(word_id):
    return success(vocab.get_word(get_current_user_id(), word_id))


# Shared word list: administrators only.
@bp.post("/english/vocabulary")
def create_word():
    get_current_user_id()
    vocab.require_admin()
    return success(vocab.create_word(get_json_body()).to_dict(), 201)


@bp.route("/english/vocabulary/<int:word_id>", methods=["PUT", "PATCH"])
def update_word(word_id):
    get_current_user_id()
    vocab.require_admin()
    return success(vocab.update_word(word_id, get_json_body()).to_dict())


@bp.delete("/english/vocabulary/<int:word_id>")
def delete_word(word_id):
    get_current_user_id()
    vocab.require_admin()
    vocab.delete_word(word_id)
    return success({"deleted": word_id})
