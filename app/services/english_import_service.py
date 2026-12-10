"""Bulk import of English vocabulary (CSV or JSON), safe to run any number of times.

Each word is identified by (normalised word, part of speech), the same key as the database's unique
constraint, so a re-run updates or skips existing words and never creates duplicates.

Accepted input
- JSON: a list of objects, or {"words": [...]}, with the field names below.
- CSV (UTF-8, header row): the same field names. List fields may be JSON ("[...]") or text separated by
  ";" (or "," for synonyms / antonyms). Examples may also be given as example_en / example_ta columns.

Fields: word*, part_of_speech*, tamil_meaning*, simple_definition, pronunciation_ipa, pronunciation_hint,
examples ([{"en", "ta"}]), synonyms, antonyms, difficulty (beginner|intermediate|advanced, also
easy|medium|hard), cefr_level (A1..C2), frequency_rank (>= 1).   * required

The whole import is one transaction: either every valid row is written or (on an unexpected error) none.
"""
import csv
import io
import json
import os
import re
from dataclasses import dataclass, field

from sqlalchemy import select, tuple_

from ..extensions import db
from ..models.english import CONTENT_SOURCES, LEVELS, PARTS_OF_SPEECH, EnglishVocabulary, normalize_word

MAX_EXAMPLES, MAX_RELATED = 5, 12
POS_ALIASES = {"n": "noun", "n.": "noun", "v": "verb", "v.": "verb", "adj": "adjective", "adj.": "adjective",
               "adv": "adverb", "adv.": "adverb", "prep": "preposition", "prep.": "preposition",
               "conj": "conjunction", "conj.": "conjunction", "pron": "pronoun", "pron.": "pronoun",
               "interj": "interjection", "det": "determiner", "phrasal verb": "phrasal_verb",
               "phrasal-verb": "phrasal_verb"}
DIFFICULTY_ALIASES = {"easy": "beginner", "basic": "beginner", "medium": "intermediate", "hard": "advanced"}
CEFR = ("A1", "A2", "B1", "B2", "C1", "C2")
WORD_RE = re.compile(r"^[A-Za-z][A-Za-z' .\-]*[A-Za-z.]$|^[A-Za-z]$")
UPDATABLE = ("word", "tamil_meaning", "simple_definition", "pronunciation_ipa", "pronunciation_hint", "examples",
             "synonyms", "antonyms", "difficulty", "cefr_level", "frequency_rank")


class RowError(Exception):
    pass


@dataclass
class ImportReport:
    total: int = 0
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    skipped_existing: int = 0
    rejected: list = field(default_factory=list)  # [{"row", "word", "errors"}]
    dry_run: bool = False

    def to_dict(self) -> dict:
        return {"total": self.total, "inserted": self.inserted, "updated": self.updated,
                "unchanged": self.unchanged, "skipped_existing": self.skipped_existing,
                "rejected": len(self.rejected), "dry_run": self.dry_run}


# ---------------------------------------------------------------- reading files

def read_file(path: str) -> list[dict]:
    ext = os.path.splitext(path)[1].lower()
    with open(path, encoding="utf-8-sig") as fh:
        raw = fh.read()
    if ext == ".json":
        return parse_json(raw)
    if ext == ".csv":
        return parse_csv(raw)
    raise RowError(f"Unsupported file type '{ext}': use .csv or .json")


def parse_json(raw: str) -> list[dict]:
    data = json.loads(raw)
    if isinstance(data, dict):
        data = data.get("words")
    if not isinstance(data, list):
        raise RowError("JSON must be a list of word objects or {\"words\": [...]}")
    return data


def parse_csv(raw: str) -> list[dict]:
    reader = csv.DictReader(io.StringIO(raw))
    if not reader.fieldnames or "word" not in [f.strip() for f in reader.fieldnames]:
        raise RowError("CSV needs a header row with at least: word, part_of_speech, tamil_meaning")
    return [{(k or "").strip(): v for k, v in row.items()} for row in reader]


# ---------------------------------------------------------------- validation

def _text(row, key, max_len, required=False):
    v = row.get(key)
    if v is None or (isinstance(v, str) and not v.strip()):
        if required:
            raise RowError(f"'{key}' is required")
        return None
    if not isinstance(v, str):
        raise RowError(f"'{key}' must be text")
    v = " ".join(v.split())
    if len(v) > max_len:
        raise RowError(f"'{key}' is longer than {max_len} characters")
    return v


def _list(row, key, sep):
    v = row.get(key)
    if v is None or v == "":
        return []
    if isinstance(v, str):
        s = v.strip()
        if s.startswith("["):
            try:
                v = json.loads(s)
            except json.JSONDecodeError:
                raise RowError(f"'{key}' is not valid JSON")
        else:
            v = [p for p in re.split(sep, s)]
    if not isinstance(v, list):
        raise RowError(f"'{key}' must be a list")
    return v


def _related(row, key):
    items = []
    for x in _list(row, key, r"[;,]"):
        if not isinstance(x, str):
            raise RowError(f"'{key}' must contain text")
        x = " ".join(x.split())
        if x and x.lower() not in [i.lower() for i in items]:
            if len(x) > 60:
                raise RowError(f"an item in '{key}' is longer than 60 characters")
            items.append(x)
    if len(items) > MAX_RELATED:
        raise RowError(f"'{key}' has more than {MAX_RELATED} items")
    return items


def _examples(row):
    raw = _list(row, "examples", r";")
    if not raw and (row.get("example_en") or "").strip():
        raw = [{"en": row.get("example_en"), "ta": row.get("example_ta")}]
    out = []
    for ex in raw:
        if isinstance(ex, str):  # "English sentence | Tamil translation"
            en, _, ta = ex.partition("|")
            ex = {"en": en, "ta": ta}
        if not isinstance(ex, dict):
            raise RowError("each example must be {\"en\": ..., \"ta\": ...}")
        en = " ".join(str(ex.get("en") or "").split())
        ta = " ".join(str(ex.get("ta") or "").split())
        if not en:
            raise RowError("an example has no English sentence")
        if len(en) > 300 or len(ta) > 400:
            raise RowError("an example is too long (300 / 400 characters)")
        out.append({"en": en, "ta": ta or None})
    if len(out) > MAX_EXAMPLES:
        raise RowError(f"more than {MAX_EXAMPLES} examples")
    return out


def validate_row(row: dict) -> dict:
    """Clean one input row into the vocabulary fields; raises RowError listing the first problem."""
    if not isinstance(row, dict):
        raise RowError("row is not an object")
    word = _text(row, "word", 100, required=True)
    if not WORD_RE.match(word):
        raise RowError("'word' may contain only English letters, spaces, hyphens, apostrophes and dots")
    pos = (_text(row, "part_of_speech", 30, required=True) or "").lower()
    pos = POS_ALIASES.get(pos, pos.replace(" ", "_"))
    if pos not in PARTS_OF_SPEECH:
        raise RowError(f"'part_of_speech' must be one of: {', '.join(PARTS_OF_SPEECH)}")
    difficulty = (_text(row, "difficulty", 20) or "beginner").lower()
    difficulty = DIFFICULTY_ALIASES.get(difficulty, difficulty)
    if difficulty not in LEVELS:
        raise RowError(f"'difficulty' must be one of: {', '.join(LEVELS)}")
    cefr = _text(row, "cefr_level", 2)
    if cefr and cefr.upper() not in CEFR:
        raise RowError("'cefr_level' must be A1, A2, B1, B2, C1 or C2")
    rank = row.get("frequency_rank")
    if rank in (None, ""):
        rank = None
    else:
        try:
            rank = int(str(rank).strip())
        except ValueError:
            raise RowError("'frequency_rank' must be a whole number")
        if rank < 1:
            raise RowError("'frequency_rank' must be 1 or more")
    return {
        "word": word, "word_normalized": normalize_word(word), "part_of_speech": pos,
        "tamil_meaning": _text(row, "tamil_meaning", 500, required=True),
        "simple_definition": _text(row, "simple_definition", 1000),
        "pronunciation_ipa": _text(row, "pronunciation_ipa", 100),
        "pronunciation_hint": _text(row, "pronunciation_hint", 100),
        "examples": _examples(row), "synonyms": _related(row, "synonyms"), "antonyms": _related(row, "antonyms"),
        "difficulty": difficulty, "cefr_level": cefr.upper() if cefr else None, "frequency_rank": rank,
    }


# ---------------------------------------------------------------- import

def import_rows(rows: list, *, dry_run: bool = False, update_existing: bool = True, source: str = "import",
                reviewed: bool = True, batch_size: int = 500) -> ImportReport:
    if source not in CONTENT_SOURCES:
        raise RowError(f"source must be one of {CONTENT_SOURCES}")
    report = ImportReport(total=len(rows), dry_run=dry_run)
    clean: dict[tuple, tuple[int, dict]] = {}  # key -> (row number, values); first occurrence wins
    for n, row in enumerate(rows, start=1):
        try:
            values = validate_row(row)
        except RowError as exc:
            report.rejected.append({"row": n, "word": (row or {}).get("word") if isinstance(row, dict) else None,
                                    "errors": str(exc)})
            continue
        key = (values["word_normalized"], values["part_of_speech"])
        if key in clean:
            report.rejected.append({"row": n, "word": values["word"],
                                    "errors": f"duplicate of row {clean[key][0]} in this file"})
            continue
        clean[key] = (n, values)

    keys = list(clean)
    try:
        for i in range(0, len(keys), batch_size):
            chunk = keys[i:i + batch_size]
            existing = {(w.word_normalized, w.part_of_speech): w for w in db.session.scalars(
                select(EnglishVocabulary).where(tuple_(EnglishVocabulary.word_normalized,
                                                       EnglishVocabulary.part_of_speech).in_(chunk)))}
            for key in chunk:
                values = clean[key][1]
                current = existing.get(key)
                if current is None:
                    report.inserted += 1
                    db.session.add(EnglishVocabulary(**values, source=source, is_reviewed=reviewed))
                elif not update_existing:
                    report.skipped_existing += 1
                elif any(getattr(current, f) != values[f] for f in UPDATABLE):
                    report.updated += 1
                    for f in UPDATABLE:
                        setattr(current, f, values[f])
                else:
                    report.unchanged += 1
            db.session.flush()
        if dry_run:
            db.session.rollback()
        else:
            db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return report


def write_rejected_csv(report: ImportReport, path: str) -> None:
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["row", "word", "errors"])
        w.writeheader()
        w.writerows(report.rejected)


STARTER_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "english", "vocabulary")


def starter_rows() -> list[dict]:
    """The curated starter word list shipped with the app (app/data/english/vocabulary/*.json)."""
    rows: list[dict] = []
    for name in sorted(os.listdir(STARTER_DIR)):
        if name.endswith(".json"):
            rows.extend(read_file(os.path.join(STARTER_DIR, name)))
    return rows
