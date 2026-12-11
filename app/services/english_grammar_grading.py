"""English Learning Assistant, stage 3: grammar question definitions and answer checking (no database access).

The four grammar question types, all stored in english_quiz_questions (prompt, options, answer):

- multiple_choice: 2-6 options; the answer is exactly one of them.
- identify_error:  the options are the parts of a sentence ("She" / "go" / "to school"); the answer is the wrong
                   part. The correction belongs in the explanation.
- translate:       multiple choice for now: a Tamil prompt and English options (AI-graded free text is stage 4).
- fill_blank:      the prompt marks the blank with ___; the answer is the missing text, or a list of accepted
                   alternatives. Optional options act as a word bank (every accepted answer must be one of them).

Choice answers must match an option exactly (the client sends the option back). Typed fill-in answers are
compared ignoring case, repeated spaces, curly quotes and surrounding punctuation.
"""
import re
import unicodedata

from ..utils.errors import ValidationError

GRAMMAR_QUESTION_TYPES = ("multiple_choice", "fill_blank", "identify_error", "translate")
CHOICE_TYPES = ("multiple_choice", "identify_error", "translate")
MIN_OPTIONS, MAX_OPTIONS = 2, 6
MAX_ACCEPTED = 10
MAX_ANSWER_LEN = 300
BLANK = re.compile(r"_{3,}")

_TYPOGRAPHIC = str.maketrans({"‘": "'", "’": "'", "‛": "'", "“": '"', "”": '"',
                              "–": "-", "—": "-"})
_EDGE = " .,!?;:\"'()"


def squash(value: str) -> str:
    """Trim and collapse runs of whitespace."""
    return " ".join(value.split())


def normalize_text(value: str) -> str:
    """Comparison key for typed answers: "  She's  GOING. " -> "she's going"."""
    text = unicodedata.normalize("NFKC", value).translate(_TYPOGRAPHIC)
    return squash(text).casefold().strip(_EDGE)


def _text(value, what: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{what} must be non-empty text.")
    value = squash(value)
    if len(value) > MAX_ANSWER_LEN:
        raise ValidationError(f"{what} must be at most {MAX_ANSWER_LEN} characters.")
    return value


def accepted_answers(answer) -> list[str]:
    return list(answer) if isinstance(answer, list) else [answer]


def clean_definition(qtype: str, prompt: str, options, answer) -> tuple[list[str] | None, str | list[str]]:
    """Validate a question's options and answer for its type; returns the cleaned (options, answer)."""
    if qtype not in GRAMMAR_QUESTION_TYPES:
        raise ValidationError(f"'type' must be one of: {', '.join(GRAMMAR_QUESTION_TYPES)}.")
    opts = None
    if options is not None:
        if not isinstance(options, list) or not MIN_OPTIONS <= len(options) <= MAX_OPTIONS:
            raise ValidationError(f"'options' must be a list of {MIN_OPTIONS} to {MAX_OPTIONS} choices.")
        opts = [_text(o, "Each option") for o in options]
        if len({normalize_text(o) for o in opts}) != len(opts):
            raise ValidationError("The options must all be different.")

    if qtype in CHOICE_TYPES:
        if opts is None:
            raise ValidationError(f"A {qtype} question needs 'options' ({MIN_OPTIONS} to {MAX_OPTIONS} choices).")
        if not isinstance(answer, str) or squash(answer) not in opts:
            raise ValidationError("'answer' must be exactly one of the options.")
        return opts, squash(answer)

    if not BLANK.search(prompt):
        raise ValidationError("A fill_blank prompt must mark the blank with ___ (three underscores).")
    accepted = accepted_answers(answer)
    if not isinstance(answer, (str, list)) or not 1 <= len(accepted) <= MAX_ACCEPTED:
        raise ValidationError(f"'answer' must be the missing text, or a list of up to {MAX_ACCEPTED} accepted "
                              "answers.")
    accepted = [_text(a, "Each accepted answer") for a in accepted]
    if len({normalize_text(a) for a in accepted}) != len(accepted):
        raise ValidationError("The accepted answers must all be different.")
    if opts is not None and any(a not in opts for a in accepted):
        raise ValidationError("With a word bank ('options'), every accepted answer must be one of the options.")
    return opts, accepted[0] if len(accepted) == 1 else accepted


def clean_submission(qtype: str, options: list[str] | None, given) -> str:
    """Validate a learner's answer before grading; returns it cleaned (stored as given, minus extra spaces)."""
    given = _text(given, "'answer'")
    if (qtype in CHOICE_TYPES or options) and given not in (options or []):
        raise ValidationError("'answer' must be one of the question's options.")
    return given


def is_correct(qtype: str, answer, given: str) -> bool:
    if qtype in CHOICE_TYPES:
        return given == answer
    return normalize_text(given) in {normalize_text(a) for a in accepted_answers(answer)}
