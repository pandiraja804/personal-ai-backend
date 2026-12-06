"""Module 2 – document validation and schedule extraction (PDF, XLSX, CSV, DOCX).

Extraction strategy:
  1. Deterministic parsing (tables / text lines with regexes).
  2. AI-assisted extraction only if deterministic parsing yields no usable entries.
  3. Every candidate entry is validated (date, times, order, activity) regardless of source.
"""
import csv
import hashlib
import io
import logging
import os
import re
import uuid
from datetime import date, datetime, time, timedelta

from flask import current_app
from werkzeug.datastructures import FileStorage
from werkzeug.utils import secure_filename

from ..utils.datetime_utils import today_local
from ..utils.errors import AIServiceError, ValidationError
from ..utils.validators import parse_date, parse_time
from . import ai_service

log = logging.getLogger(__name__)

MAX_AI_TEXT_CHARS = 15000
MAX_ENTRIES = 2000
# Stored in every extraction result. Records without it were produced by the pre-fix parser
# (which read a 'Day' column as the date) and their counts are not trustworthy.
PARSER_VERSION = "2026.12.03.2"

_SIGNATURES = {"pdf": b"%PDF", "xlsx": b"PK\x03\x04", "docx": b"PK\x03\x04"}

_HEADER_SYNONYMS = {
    "date": {"date", "schedule date", "dt"},
    # A "Day" column usually holds weekday names (Monday...). It is used as the date only when the
    # table has no Date column; otherwise it is just cross-checked against the date.
    "weekday": {"day", "weekday", "day of week", "day name"},
    "start": {"start", "start time", "from", "begin", "start_time", "time from"},
    "end": {"end", "end time", "to", "finish", "end_time", "time to", "until"},
    "time": {"time", "timing", "slot", "time slot", "hours", "duration"},
    "activity": {"activity", "task", "subject", "event", "description", "plan", "title", "work", "topic", "session"},
    "notes": {"notes", "note", "remarks", "comment", "comments", "details"},
}

_T = r"\d{1,2}(?:[:.]\d{2})?\s*(?:[ap]\.?m\.?)?"
_RANGE_RE = re.compile(rf"({_T})\s*(?:-|–|—|to|till|until)\s*({_T})", re.I)


# ---------------------------------------------------------------- file handling

def validate_and_store(file: FileStorage) -> dict:
    if file is None or not file.filename:
        raise ValidationError("No file uploaded. Send multipart/form-data with field 'file'.")
    original = file.filename
    ext = original.rsplit(".", 1)[-1].lower() if "." in original else ""
    if ext not in current_app.config["ALLOWED_UPLOAD_EXTENSIONS"]:
        raise ValidationError("Unsupported file type. Allowed: pdf, xlsx, csv, docx.")
    content = file.read()
    if not content:
        raise ValidationError("Uploaded file is empty.")
    if len(content) > current_app.config["MAX_CONTENT_LENGTH"]:
        raise ValidationError("File is too large.")
    sig = _SIGNATURES.get(ext)
    if sig and not content.startswith(sig):
        raise ValidationError(f"File content does not match the .{ext} format.")
    if ext == "csv" and b"\x00" in content[:4096]:
        raise ValidationError("CSV file appears to be binary.")
    digest = hashlib.sha256(content).hexdigest()
    stored = f"{uuid.uuid4().hex}.{ext}"
    path = os.path.join(current_app.config["UPLOAD_FOLDER"], stored)
    return {"original_filename": secure_filename(original) or f"upload.{ext}", "ext": ext, "content": content,
            "hash": digest, "stored_filename": stored, "path": path, "size": len(content)}


def write_file(path: str, content: bytes) -> None:
    with open(path, "wb") as f:
        f.write(content)


# ---------------------------------------------------------------- raw readers

def _read_csv(content: bytes) -> list[list]:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = content.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    try:
        dialect = csv.Sniffer().sniff(text[:2048], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    return [row for row in csv.reader(io.StringIO(text), dialect)]


def _read_xlsx(content: bytes) -> tuple[list[list], dict]:
    """Return (rows, sheet_info). When at least one worksheet contains a recognisable header row
    (found anywhere in the sheet, not only row 1), only those worksheets are used; sheets without a
    schedule table (e.g. 'Notes', 'Instructions') are ignored entirely."""
    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception:
        raise ValidationError("Could not read the Excel file. Is it a valid .xlsx?")
    sheets = [(ws.title, [list(r) for r in ws.iter_rows(values_only=True)]) for ws in wb.worksheets]
    wb.close()
    with_table = [name for name, rows in sheets if any(r and _header_map(r) for r in rows)]
    used = with_table or [name for name, _ in sheets]
    rows: list[list] = []
    for name, sheet_rows in sheets:
        if name in used:
            rows.extend(sheet_rows)
            rows.append([])  # sheet separator
    return rows, {"used": used, "ignored": [name for name, _ in sheets if name not in used]}


def _read_docx(content: bytes) -> tuple[list[list], str]:
    import docx

    try:
        d = docx.Document(io.BytesIO(content))
    except Exception:
        raise ValidationError("Could not read the Word file. Is it a valid .docx?")
    rows = []
    for table in d.tables:
        for r in table.rows:
            rows.append([c.text.strip() for c in r.cells])
        rows.append([])
    text = "\n".join(p.text for p in d.paragraphs)
    return rows, text


def _read_pdf(content: bytes) -> str:
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(content))
        if reader.is_encrypted:
            raise ValidationError("Encrypted PDFs are not supported.")
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    except ValidationError:
        raise
    except Exception:
        raise ValidationError("Could not read the PDF file.")


# ---------------------------------------------------------------- cell helpers

def _cell_str(v) -> str:
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d %H:%M") if (v.hour or v.minute) else v.strftime("%Y-%m-%d")
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, time):
        return v.strftime("%H:%M")
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def _try_date(v) -> date | None:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = _cell_str(v)
    if not s or len(s) > 40:
        return None
    s = re.sub(r"^(mon|tue|wed|thu|fri|sat|sun)[a-z]*[,\s]+", "", s, flags=re.I)
    s = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", s)
    try:
        return parse_date(s.split(" ")[0] if re.match(r"\d{4}-\d{2}-\d{2} ", s) else s)
    except ValidationError:
        return None


def _try_time(v) -> time | None:
    if isinstance(v, time):
        return v.replace(second=0, microsecond=0)
    if isinstance(v, datetime):
        return v.time().replace(second=0, microsecond=0)
    if isinstance(v, float) and 0 <= v < 1:  # Excel time fraction
        minutes = round(v * 24 * 60)
        return time(minutes // 60 % 24, minutes % 60)
    s = _cell_str(v)
    if not s:
        return None
    try:
        return parse_time(s)
    except ValidationError:
        return None


def _parse_range(text: str) -> tuple[str, str] | None:
    m = _RANGE_RE.search(text or "")
    if not m:
        return None
    return _normalize_pair(m.group(1).strip(), m.group(2).strip())


def _normalize_pair(start: str, end: str) -> tuple[str, str]:
    """Propagate am/pm: '9 - 10 AM' -> both AM; '11 AM - 12 PM' unchanged."""
    def mer(s):
        m = re.search(r"([ap])\.?m\.?", s, re.I)
        return m.group(1).lower() + "m" if m else None
    ms, me = mer(start), mer(end)
    if me and not ms:
        sh = int(re.match(r"\d{1,2}", start).group())
        eh = int(re.match(r"\d{1,2}", end).group())
        # '11 - 12 PM' => 11 AM ; '1 - 2 PM' => 1 PM
        guess = me
        if me == "pm" and eh == 12 and sh < 12:
            guess = "am"
        elif me == "pm" and sh > eh and eh != 12:
            guess = "am"
        start = f"{start} {guess}"
    if ms and not me:
        end = f"{end} {ms}"
    return start, end


def _norm_header(v) -> str | None:
    s = re.sub(r"[^a-z_ ]", "", _cell_str(v).lower()).strip()
    for key, syns in _HEADER_SYNONYMS.items():
        if s in syns:
            return key
    return None


# ---------------------------------------------------------------- table parsing

def _header_map(cells: list) -> dict[str, int] | None:
    """Map column meaning -> index. The FIRST column for each meaning wins, so a later column
    (e.g. 'Day' next to 'Date') can never override an earlier one."""
    mapped: dict[str, int] = {}
    for i, c in enumerate(cells):
        key = _norm_header(c)
        if key and key not in mapped:
            mapped[key] = i
    if "date" not in mapped and "weekday" in mapped:
        mapped["date"] = mapped["weekday"]  # a 'Day' column that actually holds dates
    if "activity" in mapped and ({"start", "time"} & set(mapped)):
        return mapped
    return None


def _parse_tables(rows: list[list]) -> list[dict]:
    entries: list[dict] = []
    header: dict[str, int] | None = None
    wide_dates: dict[int, date] | None = None
    current_date: date | None = None
    # If the file contains a real table, single-cell sentences elsewhere (e.g. a "Notes" sheet)
    # are prose, not schedule rows.
    has_table = any(raw and _header_map(list(raw)) for raw in rows)

    for raw in rows:
        cells = list(raw) if raw else []
        if not any(_cell_str(c) for c in cells):
            header, wide_dates = None, None  # table/sheet boundary
            continue

        # header detection
        mapped = _header_map(cells)
        if mapped:
            header, wide_dates = mapped, None
            continue
        # wide format: first col time header, other cols are dates
        date_cols = {i: d for i, c in enumerate(cells) if i > 0 and (d := _try_date(c))}
        if len(date_cols) >= 1 and (_norm_header(cells[0]) == "time" or not _cell_str(cells[0])):
            wide_dates, header = date_cols, None
            continue

        if wide_dates:
            rng = _parse_range(_cell_str(cells[0]))
            if rng:
                for i, d in wide_dates.items():
                    act = _cell_str(cells[i]) if i < len(cells) else ""
                    if act:
                        entries.append({"date": d.isoformat(), "start_time": rng[0], "end_time": rng[1],
                                        "activity": act})
            continue

        if header:
            def get(k):
                i = header.get(k)
                return cells[i] if i is not None and i < len(cells) else None
            row_date = _try_date(get("date")) if "date" in header else None
            raw_date_text = _cell_str(get("date")) if "date" in header else ""
            if row_date:
                current_date = row_date
            # blank date cell -> inherit previous row's date; unparseable text -> keep it for validation to reject
            d = row_date or (current_date if not raw_date_text else None)
            start, end = get("start"), get("end")
            if start is None and "time" in header:
                rng = _parse_range(_cell_str(get("time")))
                start, end = (rng if rng else (None, None))
            elif start is not None and end is None:
                rng = _parse_range(_cell_str(start))
                if rng:
                    start, end = rng
            entries.append({
                "date": d.isoformat() if d else raw_date_text or None,
                "start_time": _cell_str(start) if not isinstance(start, (time, datetime)) else _cell_str(start),
                "end_time": _cell_str(end) if end is not None else None,
                "activity": _cell_str(get("activity")),
                "notes": _cell_str(get("notes")) or None,
                "_excel_start": start if isinstance(start, float) else None,
                "_excel_end": end if isinstance(end, float) else None,
                "_weekday": _cell_str(get("weekday")) if header.get("weekday") != header.get("date") else None,
            })
            continue

        # header-less row: maybe a date heading or "time-range | activity"
        non_empty = [c for c in cells if _cell_str(c)]
        if len(non_empty) == 1 and (d := _try_date(non_empty[0])):
            current_date = d
            continue
        if has_table and len(non_empty) == 1:
            continue  # prose line next to a real table (title, notes) – never a schedule row
        line = " ".join(_cell_str(c) for c in non_empty)
        e = _parse_line(line, current_date)
        if e:
            if "_date_heading" in e:
                current_date = e["_date_heading"]
                continue
            if e.get("_date_obj"):
                current_date = e.pop("_date_obj")
            entries.append(e)
    return entries


# ---------------------------------------------------------------- text parsing

_DATE_IN_LINE = re.compile(
    r"(\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{4}|\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]{3,9},?\s+\d{4}"
    r"|[A-Za-z]{3,9}\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4})"
)


def _parse_line(line: str, current_date: date | None) -> dict | None:
    line = line.strip(" \t•-*|")
    if not line:
        return None
    dm = _DATE_IN_LINE.search(line)
    line_date = _try_date(dm.group(1)) if dm else None
    rest = line[dm.end():] if dm else line
    rng_m = _RANGE_RE.search(rest)
    if not rng_m:
        return {"_date_heading": line_date} if line_date and len(rest.strip(" :-|,")) < 3 else None
    start, end = _normalize_pair(rng_m.group(1).strip(), rng_m.group(2).strip())
    activity = (rest[:rng_m.start()] + " " + rest[rng_m.end():]).strip(" :-|–—,\t")
    d = line_date or current_date
    e = {"date": d.isoformat() if d else None, "start_time": start, "end_time": end, "activity": activity}
    if line_date:
        e["_date_obj"] = line_date
    return e


def _parse_text(text: str) -> list[dict]:
    entries, current_date = [], None
    for line in (text or "").splitlines():
        e = _parse_line(line, current_date)
        if not e:
            continue
        if "_date_heading" in e:
            current_date = e["_date_heading"]
            continue
        if e.get("_date_obj"):
            current_date = e.pop("_date_obj")
        entries.append(e)
    return entries


# ---------------------------------------------------------------- AI extraction

_AI_PROMPT = """Extract schedule entries from the document text below. Today is {today}.
Return {{"entries": [{{"date": "YYYY-MM-DD", "start_time": "HH:MM", "end_time": "HH:MM", "activity": "text"}}]}}.
Rules: 24-hour times. Only include entries that are explicitly in the text; never invent entries.
If a year is missing, assume the nearest upcoming date. If a weekly recurring pattern is given with a date range, expand it for each date.
Skip entries without a clear time range."""


def _ai_extract(text: str) -> list[dict]:
    ai = ai_service.get_ai()
    if not ai.is_available() or not text.strip():
        return []
    data = ai.chat_json(_AI_PROMPT.format(today=today_local().isoformat()),
                        [{"role": "user", "content": text[:MAX_AI_TEXT_CHARS]}])
    raw = data.get("entries")
    return [e for e in raw if isinstance(e, dict)][:MAX_ENTRIES] if isinstance(raw, list) else []


# ---------------------------------------------------------------- validation

def validate_entry(e: dict) -> tuple[dict | None, str | None]:
    """Return (clean_entry, None) or (None, reason). Never trusts input (AI or parser)."""
    if not isinstance(e, dict):
        return None, "Entry is not an object"
    activity = str(e.get("activity") or "").strip()
    if not activity:
        return None, "Missing activity"
    if len(activity) > 255:
        activity = activity[:255]
    if not e.get("date"):
        return None, "Missing date"
    raw_date = e["date"]
    if isinstance(raw_date, str) and re.match(r"\d{4}-\d{2}-\d{2}[T ]", raw_date):
        raw_date = raw_date[:10]
    d = _try_date(raw_date)
    if not d:
        return None, f"Invalid date '{e.get('date')}'"
    today = today_local()
    if not (today - timedelta(days=366) <= d <= today + timedelta(days=366)):
        return None, f"Date {d} is outside the allowed range (±1 year)"
    start = _try_time(e.get("_excel_start")) if e.get("_excel_start") is not None else _try_time(e.get("start_time"))
    end = _try_time(e.get("_excel_end")) if e.get("_excel_end") is not None else _try_time(e.get("end_time"))
    if not start:
        return None, f"Invalid or missing start time '{e.get('start_time')}'"
    if not end:
        return None, f"Invalid or missing end time '{e.get('end_time')}'"
    if end <= start:
        return None, f"End time {end:%H:%M} must be after start time {start:%H:%M}"
    notes = (str(e.get("notes")).strip()[:1000] or None) if e.get("notes") else None
    return {"date": d.isoformat(), "start_time": start.strftime("%H:%M"), "end_time": end.strftime("%H:%M"),
            "activity": activity, "notes": notes}, None


def validate_entries(raw_entries: list[dict]) -> dict:
    valid, rejected, seen = [], [], set()
    warnings = []
    for idx, e in enumerate(raw_entries[:MAX_ENTRIES]):
        clean, reason = validate_entry(e)
        if reason:
            rejected.append({"row": idx + 1, "entry": {k: v for k, v in (e or {}).items() if not k.startswith("_")}
                             if isinstance(e, dict) else e, "reason": reason})
            continue
        key = (clean["date"], clean["start_time"], clean["end_time"], clean["activity"].lower())
        if key in seen:
            rejected.append({"row": idx + 1, "entry": clean, "reason": "Duplicate row within the document"})
            continue
        seen.add(key)
        valid.append(clean)
        wd = e.get("_weekday") if isinstance(e, dict) else None
        if isinstance(wd, str) and len(wd.strip()) >= 3:
            actual = date.fromisoformat(clean["date"]).strftime("%A")
            if not actual.lower().startswith(wd.strip().lower()[:3]):
                warnings.append(f"Row {idx + 1}: date {clean['date']} is a {actual}, but the Day column says '{wd.strip()}'.")
    valid.sort(key=lambda x: (x["date"], x["start_time"]))
    for a, b in zip(valid, valid[1:]):
        if a["date"] == b["date"] and b["start_time"] < a["end_time"]:
            warnings.append(f"{a['date']}: '{a['activity']}' ({a['start_time']}-{a['end_time']}) overlaps "
                            f"'{b['activity']}' ({b['start_time']}-{b['end_time']})")
    return {"entries": valid, "rejected": rejected, "warnings": warnings}


# ---------------------------------------------------------------- public API

def extract_schedule(ext: str, content: bytes) -> dict:
    """Returns preview dict: entries, rejected, warnings, method, date_range."""
    text = ""
    rows: list[list] = []
    sheet_info = None
    if ext == "csv":
        rows = _read_csv(content)
    elif ext == "xlsx":
        rows, sheet_info = _read_xlsx(content)
    elif ext == "docx":
        rows, text = _read_docx(content)
    elif ext == "pdf":
        text = _read_pdf(content)

    candidates = _parse_tables(rows) if rows else []
    if text:
        candidates += _parse_text(text)
    result = validate_entries(candidates)
    method = "parser"

    if not result["entries"]:
        source_text = text or "\n".join(" | ".join(_cell_str(c) for c in r) for r in rows if r)
        try:
            ai_entries = _ai_extract(source_text)
        except AIServiceError as exc:
            log.warning("AI extraction failed: %s", exc.message)
            ai_entries = []
            result["warnings"].append(f"AI-assisted extraction unavailable: {exc.message}")
        if ai_entries:
            result = validate_entries(ai_entries)
            method = "ai"
            result["warnings"].insert(0, "Entries were extracted with AI assistance. Please review carefully.")

    if result["entries"]:
        result["date_range"] = {"start": result["entries"][0]["date"],
                                "end": max(e["date"] for e in result["entries"])}
    else:
        result["date_range"] = None
    result["method"] = method
    result["counts"] = {"valid": len(result["entries"]), "rejected": len(result["rejected"])}
    result["parser_version"] = PARSER_VERSION
    if sheet_info is not None:
        result["sheets"] = sheet_info
    return result
