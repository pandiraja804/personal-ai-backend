# Personal AI Assistant – API Documentation (v1)

> Source of truth: the backend source code (`app/routes/*.py`, `app/services/*.py`, `app/models/*.py`,
> `app/utils/*.py`) as inspected on 2026-12-03. Every endpoint below was verified in code and against
> Flask's URL map (**73 method+path combinations, 58 distinct paths**). Captured live examples are in
> [REQUEST_RESPONSE_SAMPLES.md](REQUEST_RESPONSE_SAMPLES.md).

## Contents
1. [Conventions](#1-conventions)
2. [Health](#2-health)
3. [Module 1 – Chatbot](#3-module-1--chatbot)
4. [Module 2 – Schedule upload & management](#4-module-2--schedule-upload--management)
5. [Module 3 – Activity tracker](#5-module-3--activity-tracker)
6. [Module 4 – Schedule assistant](#6-module-4--schedule-assistant)
7. [Module 5 – Productivity analyzer](#7-module-5--productivity-analyzer)
8. [Module 6 – Personal memory & profile](#8-module-6--personal-memory--profile)
9. [Notifications & scheduler](#9-notifications--scheduler)
10. [Shared object schemas](#10-shared-object-schemas)

---

## 1. Conventions

### Base URL
`http://127.0.0.1:5000/api/v1` (development). Host/port come from env `HOST` (default `127.0.0.1`) and `PORT`
(default `5000`) in `app.py`; every blueprint is registered under `/api/v1` (`app/routes/__init__.py`).

### Headers
| Header | When | Notes |
|---|---|---|
| `X-User-Id: <int>` | Every endpoint except `/health` (which ignores it) | Optional; defaults to `1`. See [Authentication](#authentication). |
| `Content-Type: application/json` | Every request with a JSON body | Bodies are read with `request.get_json(silent=True)`; a missing/invalid body is a 422 where a body is required. |
| `Content-Type: multipart/form-data` | `POST /schedules/upload` only | One file part named **`file`**. |

### Authentication
**There is no authentication.** `app/utils/current_user.py` resolves the acting user from `X-User-Id`:
- missing header → user `1`;
- non-integer → **422** `VALIDATION_ERROR` "X-User-Id header must be an integer.";
- user `1` is auto-created (`name: "Default User"`) only if the `users` table is empty;
- any other id that does not exist, or an inactive user → **404** `NOT_FOUND` "User N not found." / "User N is inactive.";
- there is **no API to create users**, no login, no JWT, no sessions/cookies.

Every record is scoped to the resolved user; requesting another user's record id returns **404**
(covered by `tests/test_11_security.py`).

### Response envelope (`app/utils/response.py`)
Success:
```json
{ "success": true, "data": <object | array | null>, "error": null, "meta": { ... } }
```
- `meta` is present only on list endpoints that paginate or report ranges.
- `message` is never set by any current route.

Error:
```json
{ "success": false, "data": null, "error": { "code": "VALIDATION_ERROR", "message": "…", "details": { } } }
```
- `details` is present only when the service supplies it (e.g. duplicate check-in, duplicate upload).

> **Key order:** Flask 3.1 ignores the `JSON_SORT_KEYS=False` setting in `settings.py`, so JSON object keys are
> emitted **alphabetically**. Never rely on key order.

### Error codes (`app/utils/errors.py`, `app/services/ai_service.py`)
| HTTP | `error.code` | Raised when |
|---|---|---|
| 400 | `BAD_REQUEST` | Werkzeug 400 (rare) |
| 404 | `NOT_FOUND` | Unknown id, record of another user, unknown route, unknown user |
| 405 | `METHOD_NOT_ALLOWED` | Wrong HTTP method on an existing path |
| 409 | `CONFLICT` | Duplicate import / check-in / identical entry, stale or resolved pending action, invalid state transition |
| 413 | `REQUEST_ENTITY_TOO_LARGE` | Request body larger than `MAX_UPLOAD_MB` (default 10 MB), rejected by Werkzeug before the route runs |
| 422 | `VALIDATION_ERROR` | Any invalid input (bad JSON, missing field, bad date/time, out-of-range value) |
| 500 | `INTERNAL_ERROR` | Unhandled exception; message is always "An unexpected error occurred." |
| 502 | `AI_SERVICE_ERROR` | OpenAI auth failure / API error / empty or malformed response |
| 503 | `AI_SERVICE_ERROR` | OpenAI not configured, rate-limited, or unreachable |
| 503 | `AI_QUOTA_EXCEEDED` | OpenAI `insufficient_quota` |
| 503 | `DB_UNAVAILABLE` | `/health` only, when `SELECT 1` fails |
| 504 | `AI_SERVICE_ERROR` | OpenAI timeout |

**Which endpoints can return 502/503/504 AI errors?** Only `POST /chat/messages`, and only when the detected
intent has no deterministic fallback (`GENERAL_CHAT`, `MOTIVATION`). Every other AI use (intent classification,
activity classification, report feedback, document extraction) silently falls back to deterministic logic.

### Dates and times
| Kind | Format | Zone |
|---|---|---|
| Schedule/activity/goal dates | `YYYY-MM-DD` | Local wall-clock (config `TIMEZONE`, default `Asia/Kolkata`) |
| Schedule/activity times | `HH:MM` 24-hour | Local wall-clock |
| Audit timestamps (`created_at`, `updated_at`, `submitted_at`, `read_at`, `expires_at`, …) | ISO-8601 with `Z`, e.g. `2026-12-03T06:38:13Z` | **UTC** |
| `now` fields in assistant/schedule lookups | `2026-12-03T13:40+05:30` | Local with offset |

Accepted **input** formats (`app/utils/validators.py`):
- dates: `YYYY-MM-DD`, `DD-MM-YYYY`, `DD/MM/YYYY`, `DD.MM.YYYY`, `YYYY/MM/DD`, `07 Dec 2026`, `07 December 2026`,
  `Dec 07 2026`, `December 07 2026` (commas ignored);
- times: `HH:MM`, `HH:MM:SS`, `h:MM AM`, `h:MMAM`, `h AM`, `hAM`, `HH.MM`, `h.MM AM` (A.M./P.M. accepted).

Normalised output is always `YYYY-MM-DD` / `HH:MM`.

### Pagination
Endpoints that call `pagination_args()` accept `limit` and `offset` (integers, `offset ≥ 0`, `1 ≤ limit ≤ max`) and
return `meta.total`, `meta.limit`, `meta.offset`. Out-of-range values → 422.

### Side effects on GET
These GET endpoints write to the database (idempotently):
- `GET /activities`, `GET /activities/slots`, `GET /activities/checkins/pending` create the day's `checkin_slots` rows if missing.
- `GET /productivity/weekly`, `GET /productivity/monthly` upsert a `productivity_scores` row.
- `GET /memory/profile` creates an empty `user_profiles` row on first call.
- Any endpoint that resolves user `1` may create the default user if the `users` table is empty.

### Visibility rules for schedule items
All day/range/lookup queries (`items_for_date`, `items_in_range`, `next_items`) return only items that are
**not cancelled** and belong to an **active plan**. Cancelled items are visible only via
`GET /schedules/items/{id}` and `GET /schedules/changes`.

---

## 2. Health

### 2.1 Health check — `GET /health`
- **Files:** `app/routes/health_routes.py`. **Tables:** none (runs `SELECT 1`).
- **Headers:** none. **Auth:** none (does not resolve a user).
- **Response 200** `data`: `status` (`"ok"`), `database` (`"connected"`), `openai_configured` (bool: an API key is
  set; it does **not** prove the key works or has quota), `timezone`, `server_time_local` (ISO with offset).
- **Response 503** `DB_UNAVAILABLE`: `error.details` contains the same object with `status: "degraded"` and
  `database: "unavailable (<ExceptionClass>)"`.

---

## 3. Module 1 – Chatbot

Files: `app/routes/chat_routes.py`, `app/services/chat_service.py`, `intent_service.py`, `ai_service.py`,
`chat_integrations.py`, plus intent handlers in `assistant_service.py`, `memory_service.py`,
`productivity_service.py`. Tables: `chat_sessions`, `chat_messages`, and those touched by the handler.

### 3.1 Send message — `POST /chat/messages`
The central chatbot. It stores the user message, resolves a pending yes/no confirmation, classifies the intent
(AI, or a keyword fallback when AI fails), runs the module handler, phrases the reply (AI, or the handler's
deterministic fallback), and stores the reply.

| Body field | Type | Required | Rules |
|---|---|---|---|
| `message` | string | ✔ | Non-empty after trim, ≤ 4000 chars (`MAX_MESSAGE_LEN`) |
| `session_id` | integer | – | ≥ 1, must belong to the user. Omit it to create a session titled with the first 60 chars of the message. |

**Response 201** `data`:
| Field | Type | Meaning |
|---|---|---|
| `session_id` | int | Session used or created |
| `intent` | string | One of `GENERAL_CHAT, TODAY_PLAN, CURRENT_ACTIVITY, NEXT_ACTIVITY, TOMORROW_PLAN, SCHEDULE_QUERY_TIME, WEEK_PLAN, SCHEDULE_UPDATE, ACTIVITY_CHECKIN, DAILY_GOALS, PRODUCTIVITY_REPORT, PERSONAL_MEMORY_QUERY, MEMORY_SAVE, MOTIVATION`, or `CONFIRMATION` (a yes/no resolved a pending change) |
| `language` | string | `en`, `ta` (Tamil script) or `tanglish`; detected from the message text only (the profile's `preferred_language` is **not** used) |
| `user_message` | [ChatMessage](#chatmessage) | Stored user message |
| `assistant_message` | [ChatMessage](#chatmessage) | Stored reply; `metadata.intent_source` = `ai` / `keyword` / `rule`, `metadata.confidence`, `metadata.ai_fallback` (true if the deterministic reply was used), `metadata.data` (same as `data` below) |
| `data` | object \| null | Module payload, depending on intent (table below) |
| `ai_fallback_used` | bool | `true` when the AI phrasing failed and the deterministic `fallback_reply` was used |

`data` by intent (verified in the handlers):
| Intent | `data` |
|---|---|
| `TODAY_PLAN`, `TOMORROW_PLAN` | `{ "schedule": DayOverview }` |
| `WEEK_PLAN` | `{ "week": { "start", "end", "items": [ScheduleItem] } }`, or null when the week is empty |
| `CURRENT_ACTIVITY` | `{ "now", "current": [ScheduleItem], "next": ScheduleItem\|null, "has_schedule_today" }` |
| `SCHEDULE_QUERY_TIME` | `{ "date", "time", "items": [ScheduleItem] }`, or null when the day has no schedule |
| `NEXT_ACTIVITY` | `{ "now", "next": [ScheduleItem] }` (up to 3) |
| `SCHEDULE_UPDATE` | A [ProposalResult](#proposalresult), or `{ "status": "invalid", "error": "…" }` |
| `CONFIRMATION` | `{ "confirmed": ConfirmResult }`, `{ "cancelled": PendingAction }` or `{ "error": "…" }` |
| `ACTIVITY_CHECKIN` | `{ "activity": ActivityLog }`, or `{ "error", "activity_id"? }` |
| `DAILY_GOALS` | `{ "goals": [DailyGoal], "created": [DailyGoal] }` or `{ "goals": [...] }` |
| `PRODUCTIVITY_REPORT` | daily: `{ "measured": LiveDailyMetrics }`; weekly/monthly: the PeriodAnalysis object |
| `PERSONAL_MEMORY_QUERY` | `{ "memories": [Memory] }` (≤ 30) |
| `MEMORY_SAVE` | `{ "memory": Memory }`; the memory is saved immediately with `source: "chat_confirmed"` |
| `GENERAL_CHAT`, `MOTIVATION` | null |

**Confirmation rule:** if the user has a pending action (see [6.5](#65-propose-schedule-change--post-assistantschedule-update))
and the whole message matches yes (`yes, y, yeah, yep, ok, okay, sure, confirm(ed), do it, go ahead, apply, proceed,
haan, ha, aama, aamaa, ama, seri, sari, correct, yes please, ok pannu, pannu`) or no (`no, n, nope, cancel, don't,
do not, stop, vendam, venam, illa, illai, leave it, never mind`), it is applied or cancelled **before** intent
classification. Yes/no without a pending action is treated as a normal message.

**Errors:** 422 (`message` invalid, `session_id` not an int ≥ 1); 404 (session not found);
**502/503/504** AI errors when the intent is `GENERAL_CHAT` or `MOTIVATION` and OpenAI fails. In that case the
**user message has already been saved** and no assistant message is stored.

### 3.2 Create session — `POST /chat/sessions`
Body (optional JSON): `title` (string ≤ 200; empty → `"New conversation"`). **201** → [ChatSession](#chatsession) with
`message_count: 0`. Errors: 422 (`title` not a string or > 200).

### 3.3 List sessions — `GET /chat/sessions?limit=&offset=`
`limit` default 20, max 100. **200** → `[ChatSession]` (with `message_count`), newest activity first;
`meta: {total, limit, offset}`.

### 3.4 Get messages — `GET /chat/sessions/{session_id}/messages?limit=&offset=`
`limit` default 100, max 500. **200** → `[ChatMessage]` oldest first; `meta: {total, limit, offset}`. Errors: 404.

### 3.5 Delete session — `DELETE /chat/sessions/{session_id}`
Deletes the session and its messages (cascade). Pending actions linked to the session are also deleted
(FK `ON DELETE CASCADE`). **200** → `{ "deleted": <id> }`. Errors: 404.

### 3.6 Search history — `GET /chat/history/search?q=`
`q` must be ≥ 2 characters after trimming (else 422). Case-insensitive `LIKE` with escaped wildcards, across all of
the user's sessions, newest first, **max 20 results**. **200** → `[ChatMessage]` (no `meta`).

---

## 4. Module 2 – Schedule upload & management

Files: `app/routes/schedule_routes.py`, `app/services/schedule_service.py`, `app/services/document_service.py`.
Tables: `uploaded_documents`, `schedule_plans`, `schedule_items`, `schedule_changes`.

### 4.1 Upload document — `POST /schedules/upload`
`multipart/form-data`, field **`file`**.

Validation (`document_service.validate_and_store`):
- the file must be present with a filename;
- extension `pdf | xlsx | csv | docx` (case-insensitive; `.xls` / `.doc` rejected);
- non-empty;
- ≤ `MAX_UPLOAD_MB` MB (default 10; larger bodies get **413** from Werkzeug);
- magic bytes: PDF must start with `%PDF`, XLSX/DOCX with `PK\x03\x04`; CSV must not contain NUL bytes in the first 4 KB;
- the stored filename is a random UUID; the original name is passed through `secure_filename`.

Duplicate handling (SHA-256 of the content, per user):
| Existing document with the same hash | Result |
|---|---|
| none | new document → **201** |
| status `approved` | **409** `CONFLICT`, `details: {document_id, imported_at}` |
| status `uploaded`/`extracted` | the existing preview is returned again → **200**, `is_new_upload: false` |
| status `rejected`/`failed` | re-processed in place → **201** |

Extraction: tables (CSV/XLSX/DOCX tables) and text lines (DOCX/PDF) are parsed deterministically. Only if that
yields **zero** valid entries is AI extraction attempted. Every entry is validated: activity required (≤ 255);
date parsable and within ±366 days of today; start/end times parsable; end > start; duplicates within the
document are rejected.

**Response 201/200** `data` = [UploadedDocument](#uploadeddocument) **with `preview`** plus `is_new_upload` (bool).
`status` is `extracted` when ≥ 1 valid entry was found, else `failed` (with `error_message`). Nothing is written to
the schedule until approval.

Known parser limitation (verified): header aliases map both **"Date" and "Day"** to the date field, and the later
column wins. A sheet with columns `Date, Day, …` therefore gets weekday names as dates and every row is rejected
("Invalid date 'Monday'"). Sheets without a "Day" column parse correctly. See FRONTEND_INTEGRATION_GUIDE.md §9.

### 4.2 List documents — `GET /schedules/documents`
**200** → `[UploadedDocument]` (without `preview`), newest first. No pagination.

### 4.3 Document preview — `GET /schedules/documents/{doc_id}/preview`
**200** → UploadedDocument with `preview`. Errors: 404.

### 4.4 Approve document — `POST /schedules/documents/{doc_id}/approve`
| Body field | Type | Required | Rules |
|---|---|---|---|
| `title` | string | – | ≤ 200; default is the original filename without extension |
| `entries` | array of `{date, start_time, end_time, activity, notes?}` | – | If present it **replaces** the stored preview. Each entry is re-validated like upload entries. |

Behaviour: creates one `schedule_plans` row (`source: "upload"`, date range = min..max of valid entries); skips
entries identical (date, start, end, activity) to a non-cancelled item in any **active** plan; sets the document
status to `approved`. Allowed for documents in status `uploaded`, `extracted` **or `failed`**.

**201** `data`: `{ plan: SchedulePlan (with item_count = saved), saved: int, skipped_duplicates: [entry + reason],
rejected: [RejectedRow], warnings: [string] }`.

**Errors:** 404; 409 "Document already approved and imported." / "Document was rejected. Upload it again to re-import.";
422 "'entries' must be a list." / "No valid entries to save." (`details.rejected` lists the reasons) / `title` > 200.

### 4.5 Reject document — `POST /schedules/documents/{doc_id}/reject`
No body. **200** → UploadedDocument (`status: "rejected"`). Errors: 404; 409 if already approved.

### 4.6 List plans — `GET /schedules/plans`
**200** → `[SchedulePlan]` with `item_count` (counts **all** items, including cancelled ones), newest
`start_date` first.

### 4.7 Activate/deactivate plan — `PATCH /schedules/plans/{plan_id}`
Body: `{ "is_active": true|false }` (must be a boolean, else 422). **200** → SchedulePlan (without `item_count`).
Items of inactive plans disappear from every day/range/lookup view. Errors: 404, 422.

### 4.8 Today / tomorrow — `GET /schedules/today`, `GET /schedules/tomorrow`
**200** → [DayOverview](#dayoverview) (items carry `timing`).

### 4.9 Week — `GET /schedules/week?date=`
`date` optional (default today). Week = Monday–Sunday containing `date`. **200** → `[DayOverview]` × 7;
`meta: {start_date, end_date}`.

### 4.10 By date or range — `GET /schedules?date=` | `GET /schedules?start_date=&end_date=`
- `date` → **200** DayOverview.
- `start_date` + `end_date` → **200** `[ScheduleItem]` (no `timing`); `meta: {start_date, end_date, count}`;
  range ≤ 62 days and `end ≥ start` (else 422).
- Neither → **422** "Provide 'date' or both 'start_date' and 'end_date'."

### 4.11 Current — `GET /schedules/current`
**200** → `{ "now": "<local ISO>", "current": [ScheduleItem] }` (items with `start ≤ now < end`).

### 4.12 Upcoming — `GET /schedules/upcoming?limit=`
`limit` 1–20 (default 1). **200** → `[ScheduleItem]` (today after now, then future days).

### 4.13 At time — `GET /schedules/at?time=&date=`
`time` required (any accepted time format); `date` optional (default today). **200** →
`{ "date", "time": "HH:MM", "items": [ScheduleItem] }`. Errors: 422 (missing or invalid time).

### 4.14 Create item — `POST /schedules/items`
| Body field | Type | Required | Rules |
|---|---|---|---|
| `date` | string | ✔ | Accepted date format, within ±366 days of today |
| `start_time` | string | ✔ | Accepted time format |
| `end_time` | string | ✔ | Accepted time format, must be after `start_time` |
| `activity` | string | ✔ | Non-empty; truncated to 255 |
| `notes` | string | – | Truncated to 1000 |
| `reason` | string | – | Stored in the change log |

The item is added to the auto-created monthly plan `"Manual entries YYYY-MM"` (`source: "manual"`). A `create`
change record is written. **201** → `{ item: ScheduleItem, warnings: ["Overlaps 'X' (HH:MM-HH:MM)", …] }`.
**Errors:** 422 (message is the validation reason, e.g. "Invalid date '…'", "End time 09:00 must be after start
time 10:00"); 409 "An identical schedule entry already exists."

### 4.15 Get item (with history) — `GET /schedules/items/{item_id}`
**200** → ScheduleItem + `changes: [ScheduleChange]` (oldest first). Works for cancelled items too. Errors: 404.

### 4.16 Update item — `PUT` or `PATCH /schedules/items/{item_id}` (identical behaviour)
All fields optional (partial update): `date`, `start_time`, `end_time`, `activity` (1–255), `notes` (string or null;
truncated to 1000), `status` (`planned | completed | skipped`), `reason` (≤ 500).
- If only `start_time` changes, the duration is preserved (422 if it would pass midnight).
- `original_*` values are never changed; `version` +1; an `update` change record stores old/new snapshots.
- **200** → `{ item: ScheduleItem, warnings: [string] }`.
- **Errors:** 404; 409 "Cannot edit a cancelled entry. Restore it first."; 422 "No changes detected." / invalid
  values / "end_time must be after start_time." / "Request body must be valid JSON."

### 4.17 Cancel item — `DELETE /schedules/items/{item_id}`
Soft delete: `status → cancelled`, `version` +1, `delete` change record. Optional `reason` via JSON body
`{ "reason": "…" }` (≤ 500) or query `?reason=`. **200** → ScheduleItem. **Errors:** 404; 409 "Entry is already
cancelled." There is **no hard delete**.

### 4.18 Restore item — `POST /schedules/items/{item_id}/restore`
Optional body `{ "reason": "…" }` (≤ 500). `status → planned`, `version` +1. **200** → ScheduleItem.
**Errors:** 404; 409 "Entry is not cancelled."

### 4.19 Change log — `GET /schedules/changes?item_id=&start_date=&end_date=`
All parameters optional; date filters apply to the item's current `schedule_date`. Newest first, **max 100**.
**200** → `[ScheduleChange + "activity"]` (the item's current activity name).

---

## 5. Module 3 – Activity tracker

Files: `app/routes/activity_routes.py`, `app/services/activity_service.py`. Tables: `daily_goals`,
`activity_logs`, `checkin_slots`, `schedule_items` (read).

Config: tracking window `TRACKING_START_HOUR` (default 9) to `TRACKING_END_HOUR` (default 21). Slots per day:
one `daily_goal` (09:00–09:30), one `hourly` slot per hour 09:00–21:00, and one `closure` (21:00–21:30).

### 5.1 Create goals — `POST /activities/goals`
| Body field | Type | Required | Rules |
|---|---|---|---|
| `goals` | array of `string` or `{goal: string, priority?: int}` | ✔ | Non-empty list; each goal 1–500 chars; priority integer 1–5 (default 3); at most **10 goals per day** in total |
| `date` | string | – | Default today |

Goals whose text already exists for that day are silently skipped. Marks the day's `daily_goal` slot completed.
**201** → `{ created: [DailyGoal], goals: [DailyGoal] }` (all goals that day, priority desc).
**Errors:** 422 (rules above).

### 5.2 Get goals — `GET /activities/goals?date=`
**200** → `[DailyGoal]`, priority desc. Default date today.

### 5.3 Update goal — `PATCH /activities/goals/{goal_id}`
Body (any of): `status` (`pending | achieved | partial | not_achieved`), `goal` (1–500), `priority` (int 1–5).
**200** → DailyGoal. **Errors:** 404, 422. An empty object succeeds with no change.

### 5.4 Delete goal — `DELETE /activities/goals/{goal_id}`
Hard delete. **200** → `{ "deleted": <id> }`. Errors: 404.

### 5.5 Hourly check-in — `POST /activities/checkins`
| Body field | Type | Required | Rules |
|---|---|---|---|
| `response` | string | ✔ | 1–2000 chars after trim |
| `date` | string | – | Default today. If it is a past date, `start_time` is required. |
| `start_time` | string | – | Must be on the hour within the tracking window (09:00–20:00). Default: the most recently **finished** tracking hour. |

Rules (`resolve_slot_start`):
- 422 if no tracking hour has finished yet today;
- 422 for a future hour;
- 422 for dates older than 7 days;
- 422 for a past date without `start_time`.

The text is classified by AI (keyword fallback) into `productive_work | learning | distraction | break |
personal_activity | unclassified`. The planned item overlapping the hour is linked. A check-in for an hour that
was recorded as `missed_checkin` **replaces** the missed record (the previous values go to `revision_history`).
**201** → [ActivityLog](#activitylog).
**Errors:** 409 `CONFLICT` "A check-in already exists for YYYY-MM-DD HH:MM-HH:MM. Use PUT /api/v1/activities/<id>
to correct it." with `details: {activity_id}`; 422.

### 5.6 Pending check-ins — `GET /activities/checkins/pending?date=`
Hourly slots with status `pending`/`prompted`; for today only those already finished. **200** → `[CheckinSlot]`.

### 5.7 Daily view — `GET /activities?date=`
**200** → `{ date, goals: [DailyGoal], activities: [ActivityLog] (by start), slots: [CheckinSlot] (all types),
categories: {key: label} }`.

### 5.8 History — `GET /activities/history?start_date=&end_date=&category=&limit=&offset=`
Defaults: `end_date` = today, `start_date` = end − 30 days. `category` must be one of the 7 categories (incl.
`missed_checkin`). `limit` default 100, max 500. Newest first. **200** → `[ActivityLog]`;
`meta: {total, limit, offset, start_date, end_date}`. **Errors:** 422 (`end < start`, bad category).

### 5.9 Missed check-ins — `GET /activities/missed?start_date=&end_date=`
Same defaults; category fixed to `missed_checkin`; up to 500 rows. **200** → `[ActivityLog]`; `meta: {total}`.

### 5.10 Slots — `GET /activities/slots?date=`
**200** → `[CheckinSlot]` (creates them if missing).

### 5.11 Get activity — `GET /activities/{activity_id}`
**200** → ActivityLog. Errors: 404.

### 5.12 Correct activity — `PUT` or `PATCH /activities/{activity_id}`
| Body field | Type | Rules |
|---|---|---|
| `category` | string | One of the 6 user categories (not `missed_checkin`) |
| `user_response` | string | 1–2000 chars. If sent **without** `category`, the text is re-classified. |
| `description` or `ai_description` | string | Truncated to 500 |
| `reason` | string | ≤ 500 |

At least one of `category`, `user_response`, `description` is required. The previous values are appended to
`revision_history`; `is_corrected: true`; `classification_source` becomes `user` when `category` is sent. If the hour
was `missed`, its slot becomes `completed` once the category is no longer `missed_checkin`. **200** → ActivityLog.
**Errors:** 404, 422.

---

## 6. Module 4 – Schedule assistant

Files: `app/routes/assistant_routes.py`, `app/services/assistant_service.py`. Tables: `schedule_items`,
`schedule_changes`, `pending_actions`.

### 6.1 Current — `GET /assistant/current`
**200** → `{ now, current: [ScheduleItem], next: ScheduleItem|null, has_schedule_today: bool }`.

### 6.2 Next — `GET /assistant/next?limit=`
`limit` 1–20 (default 1). **200** → `{ now, next: [ScheduleItem] }`.

### 6.3 / 6.4 Day plan — `GET /assistant/today`, `GET /assistant/tomorrow`
**200** → DayOverview + `completed_or_past: [item]` (timing `past`/`completed`) + `pending: [item]`
(timing `current`/`upcoming`). Items with timing `skipped` appear in neither list.

### 6.5 Propose schedule change — `POST /assistant/schedule-update`
Never modifies the schedule. It validates the request and stores a **pending action** (TTL 15 minutes); any older
pending action of the user is cancelled.

| Body field | Type | Required | Meaning |
|---|---|---|---|
| `activity` | string ≤ 255 | ✔ in practice | Identifies the existing item (word match). Without it, `time` alone identifies the item only when exactly one item starts at or covers that time. |
| `date` | string | – | Day of the existing item (default today) |
| `time` | string | – | Time of the existing item (narrows the match) |
| `new_start_time` | string | – | New start (if alone, duration preserved) |
| `new_end_time` | string | – | New end |
| `new_date` | string | – | Move to another day |
| `new_activity` | string ≤ 255 | – | Rename |
| `reason` | string ≤ 255 | – | Stored with the change |
| `operation` | `"cancel"` | – | Propose cancelling the item |

All string fields are trimmed; empty strings are ignored.

**Response** `data` = [ProposalResult](#proposalresult): **201** when `status = pending_confirmation`, otherwise
**200** with `not_found` (`available` items listed), `ambiguous` (`candidates`) or `no_changes` (`item`).
**Errors:** 422 for invalid new values (e.g. "end_time must be after start_time.", "Moving this entry would push it
past midnight.").

> Only **update** and **cancel** can be proposed. There is no assistant endpoint to create entries
> (use `POST /schedules/items`).

### 6.6 Pending action — `GET /assistant/actions/pending`
**200** → the newest pending [PendingAction](#pendingaction), or `null`. An expired action is marked `expired` and
`null` is returned.

### 6.7 Confirm — `POST /assistant/actions/{action_id}/confirm`
Applies the change (`source: "chat"` in the change log). **200** → `{ action: PendingAction (confirmed),
item: ScheduleItem, warnings: [string] }`.
**Errors:**
- 404 (unknown action);
- 409 "Action is already confirmed|cancelled|expired.";
- 409 "The schedule entry changed since this was proposed. Please ask again." (the item's `version` changed; the action is cancelled);
- 409/422 if the underlying update fails (e.g. the item was cancelled meanwhile).

### 6.8 Cancel — `POST /assistant/actions/{action_id}/cancel`
**200** → PendingAction (`cancelled`). **Errors:** 404; 409 if it is no longer pending.

---

## 7. Module 5 – Productivity analyzer

Files: `app/routes/productivity_routes.py`, `app/services/productivity_service.py`. Tables: `activity_logs`,
`schedule_items`, `daily_goals` (read), `daily_summaries`, `productivity_scores` (write).

Measurement rules (from the module docstring and code):
- overlapping intervals are merged (the earlier record wins);
- `missed_checkin` minutes are counted separately and never as wasted time;
- breaks are never distraction;
- `focus_ratio_percent = (productive_work + learning) × 100 / tracked`, or null when nothing was tracked;
- `adherence_percent = completed × 100 / (completed + incomplete)`, excluding `no_data`/`upcoming`; null when that denominator is 0;
- plan-vs-actual status per planned item: `completed` (item status completed, or matched minutes ≥ 50% of planned minutes), `incomplete` (item skipped, or real check-ins that don't match), `upcoming` (not finished yet), `no_data`.

There is **no separate "productivity score"**; the focus ratio is the backend's score.

### 7.1 Generate daily report — `POST /productivity/reports/daily`
Body (optional): `date` (default today; a future date → 422), `include_ai` (default `true`; only literal `false`
disables it). Computes the metrics, stores/updates `daily_summaries` (one row per day) and the `daily`
`productivity_scores` row.

With `include_ai`, OpenAI writes `feedback` + recommendations (`source: "ai"`). If AI fails, `feedback` is null and
rule-based recommendations are stored (`source: "rules"`); the endpoint **does not fail** because of AI.
**201** → [DailyReport](#dailyreport).

### 7.2 Get stored daily report — `GET /productivity/reports/daily?date=`
**200** → DailyReport. **404** "No report generated for YYYY-MM-DD. POST to /api/v1/productivity/reports/daily to
create one."

### 7.3 Report history — `GET /productivity/reports/daily/history?start_date=&end_date=`
Defaults: end = today, start = end − 30 days. **200** → `[DailyReport]`, newest first. No pagination.

### 7.4 Live daily metrics — `GET /productivity/reports/daily/live?date=`
Computed on the fly, nothing stored, no AI. **200** → [LiveDailyMetrics](#livedailymetrics).

### 7.5 Weekly — `GET /productivity/weekly?date=&include_ai=`
Monday–Sunday week containing `date` (default today); days after today are not computed. `include_ai` truthy values:
`1`, `true`, `yes`. **200** → [PeriodAnalysis](#periodanalysis). Upserts the `weekly` `productivity_scores` row.

### 7.6 Monthly — `GET /productivity/monthly?date=&include_ai=`
Calendar month containing `date`. **200** → PeriodAnalysis. Upserts the `monthly` row.

> For weekly/monthly, when AI fails the result is `summary: null, recommendations: []` (rule recommendations are
> generated only for daily data).

### 7.7 Plan vs actual — `GET /productivity/plan-vs-actual?start_date=&end_date=`
Defaults: start = today, end = start. Range must be valid and ≤ 31 days (else 422). **200** → `[PlanVsActualRow]`.

### 7.8 Trends — `GET /productivity/trends?days=`
`days` 7–90 (default 30), ending today. `series` contains **only days with data** (tracked minutes or missed
check-ins). `trend[metric].direction` is `up | down | stable | insufficient_data` (fewer than 4 data points), for
`focus_ratio_percent, adherence_percent, distraction_minutes, productive_minutes, learning_minutes`.
**200** → `{ start_date, end_date, days_with_data, series: [TrendPoint], trend: {metric: {direction,
first_half_avg, second_half_avg}} }`.

### 7.9 Time wastage — `GET /productivity/time-wastage?start_date=&end_date=`
Defaults: end = today, start = end − 6 days. Only `distraction` check-ins count. **200** → `{ start_date, end_date,
distraction_minutes, occurrences, by_hour: {"HH:00": count}, by_weekday: {"Monday": count}, entries:
[ActivityLog] (≤ 100), note }`.
Note: `by_hour`/`by_weekday` values are **counts of check-ins**, not minutes.

---

## 8. Module 6 – Personal memory & profile

Files: `app/routes/memory_routes.py`, `app/services/memory_service.py`. Tables: `users`, `user_profiles`,
`personal_memories`.

### 8.1 Get profile — `GET /memory/profile`
**200** → `{ user: User, profile: UserProfile }` (the profile row is created on first call).

### 8.2 Update profile — `PUT` or `PATCH /memory/profile` (identical, partial)
| Field | Type | Rules |
|---|---|---|
| `name` | string | 1–120 (updates `users.name`) |
| `preferred_language` | string | `en | ta | auto` (stored only; not used by the chatbot) |
| `full_name`, `occupation` | string \| null | ≤ 150 |
| `career_summary`, `bio` | string \| null | ≤ 5000 |
| `skills`, `interests`, `personal_goals`, `learning_interests` | string[] | ≤ 50 items, each 1–200 chars, de-duplicated; the list **replaces** the stored one |
| `preferences` | object | ≤ 50 keys; key ≤ 100 chars; value string/number/bool with `str(value)` ≤ 500; **replaces** the stored object |

`email` and `timezone` cannot be changed through the API. **200** → `{ user, profile }`. **Errors:** 422.

### 8.3 Create memory — `POST /memory/memories`
| Field | Type | Required | Rules |
|---|---|---|---|
| `category` | string | ✔ | `preference, career, skill, interest, goal, learning, important_info, other` |
| `content` | string | ✔ | 1–5000 |
| `title` | string | – | 1–200; default is the first 80 chars of `content` |
| `importance` | int | – | 1–5 (default 3) |
| `tags` | string[] | – | ≤ 50 items, each 1–200 |

Always `source: "user"`. If an **active** memory with identical `content` exists, that memory is returned
unchanged (still 201). `is_active` is ignored on create (always true). **201** → Memory. **Errors:** 422.

### 8.4 List / search — `GET /memory/memories?category=&q=&include_inactive=`
`category` must be valid (else 422). `q` = case-insensitive substring match on title or content (wildcards
escaped). `include_inactive=1|true` also returns archived memories. Order: importance desc, then newest.
No pagination. **200** → `[Memory]`.

### 8.5 Get memory — `GET /memory/memories/{memory_id}`
**200** → Memory. Errors: 404.

### 8.6 Update / archive memory — `PUT` or `PATCH /memory/memories/{memory_id}` (identical, partial)
Any of `category`, `content`, `title`, `importance`, `tags`, `is_active` (bool; `false` archives, `true`
unarchives). Same rules as create. **200** → Memory. **Errors:** 404; 422 (invalid value, or "No valid fields to
update." for an empty/unknown body).

### 8.7 Delete memory — `DELETE /memory/memories/{memory_id}`
Permanent delete. **200** → `{ "deleted": <id> }`. Errors: 404.

---

## 9. Notifications & scheduler

Files: `app/routes/notification_routes.py`, `app/services/notification_service.py`,
`app/services/scheduler_service.py`. Tables: `notifications`, `checkin_slots`, `activity_logs`,
`daily_summaries`, `productivity_scores`.

Notifications are created only by the background scheduler. Types: `daily_goal_prompt`, `hourly_checkin_prompt`,
`missed_checkin_recovery`, `daily_closure`, `daily_report`. Delivery is by polling; there is no push or websocket.

### 9.1 List — `GET /notifications?status=&since_id=&limit=&offset=`
`status` ∈ `unread | read | dismissed`; `since_id` returns only ids greater than it (for polling); `limit` default 50,
max 200. Newest first. **200** → `[Notification]`; `meta: {total, unread, limit, offset}` (`unread` = all unread of the
user, independent of filters).

### 9.2 Set status — `PATCH /notifications/{id}`
Body `{ "status": "read" | "dismissed" | "unread" }`. `read_at` is set (or cleared for `unread`).
**200** → Notification. **Errors:** 404, 422.

### 9.3 Mark read — `POST /notifications/{id}/read`
**200** → Notification (`status: read`).

### 9.4 Mark all read — `POST /notifications/read-all`
**200** → `{ "updated": <count> }`.

### 9.5 Scheduler status — `GET /scheduler/status`
**200** → `{ running, last_reconcile, last_result, reason, jobs: [{id, next_run}], timezone, tracking_window }`.
`running` is false when `SCHEDULER_ENABLED=false`, in testing, or when another process holds the MySQL
`GET_LOCK`.

### 9.6 Run reconcile — `POST /scheduler/run`
Runs the idempotent catch-up pass **for all active users** (yesterday and today), even if the background scheduler
is not running. **200** → totals `{ goal_prompts, checkin_prompts, recovered_prompts, closures, missed_marked,
reports }` (empty object if there are no users). Requires only a valid `X-User-Id`.

---

## 10. Shared object schemas

All are produced by model `to_dict()` methods (`app/models/*.py`).

### ScheduleItem
```
id:int, plan_id:int, date:"YYYY-MM-DD", start_time:"HH:MM", end_time:"HH:MM", activity:str, notes:str|null,
status:"planned"|"completed"|"skipped"|"cancelled", version:int, is_revised:bool (version>1),
original:{date,start_time,end_time,activity}   // immutable original values
timing?: "past"|"current"|"upcoming"|"completed"|"skipped"   // only in DayOverview / assistant day plans
```
The `original` block is omitted (`to_dict(False)`) inside `ProposalResult.available/candidates/item`.

### DayOverview
`{ date, weekday:"Monday"…, has_schedule:bool, items:[ScheduleItem with timing] }`

### ScheduleChange
`{ id, item_id, change_type:"create"|"update"|"delete"|"restore", old_values:obj|null, new_values:obj|null,
reason, source:"api"|"chat"|"system", version_after:int, created_at }`. Snapshots contain `date, start_time,
end_time, activity, notes, status`.

### UploadedDocument
`{ id, original_filename, file_type, file_size, status:"uploaded"|"extracted"|"approved"|"rejected"|"failed",
extraction_method:"parser"|"ai"|null, error_message, created_at, preview? }`
`preview = { entries:[{date,start_time,end_time,activity,notes}], rejected:[RejectedRow], warnings:[str],
method, date_range:{start,end}|null, counts:{valid,rejected} }`
`RejectedRow = { row:int (1-based index among candidate rows, not the spreadsheet row), entry:object, reason:str }`

### SchedulePlan
`{ id, title, document_id|null, start_date, end_date, source:"upload"|"manual", is_active, created_at, item_count? }`

### ChatSession
`{ id, user_id, title, is_active, last_message_at|null, created_at, message_count? }`

### ChatMessage
`{ id, session_id, role:"user"|"assistant"|"system", content, intent|null, language:"en"|"ta"|"tanglish"|null,
metadata:{}, created_at }`

### PendingAction
`{ id, action_type:"schedule_change", payload:{operation:"update"|"cancel", item_id, changes?:{date,start_time,
end_time,activity}, expected_version?, reason}, summary, status:"pending"|"confirmed"|"cancelled"|"expired",
expires_at, resolved_at|null, created_at }`

### ProposalResult
```
{ status:"pending_confirmation", action:PendingAction, warnings:[str] }
{ status:"ambiguous", date, candidates:[ScheduleItem] }
{ status:"not_found", date, available:[ScheduleItem] }
{ status:"no_changes", item:ScheduleItem }
```

### DailyGoal
`{ id, date, goal, priority:1-5, status:"pending"|"achieved"|"partial"|"not_achieved", source:"api"|"chat", created_at }`

### ActivityLog
`{ id, date, start_time, end_time, user_response|null, category, category_label, ai_description|null,
ai_confidence|null, classification_source:"ai"|"user"|"system"|"fallback", schedule_item_id|null,
matches_plan:bool|null, is_corrected, revision_history:[{at,reason,category,user_response,ai_description,
classification_source}], submitted_at|null, updated_at }`
Categories: `productive_work` (Productive Work), `learning` (Learning), `distraction` (Distraction), `break` (Break),
`personal_activity` (Personal Activity), `unclassified` (Unclassified), `missed_checkin` (Missed Check-in, system only).

### CheckinSlot
`{ id, date, slot_type:"daily_goal"|"hourly"|"closure", start_time, end_time,
status:"pending"|"prompted"|"completed"|"missed", prompted_at, completed_at, recovered, activity_log_id }`

### LiveDailyMetrics
`{ date, minutes:{productive_work,learning,distraction,break,personal_activity,unclassified}, tracked_minutes,
missed_checkins, missed_minutes, focus_ratio_percent|null, planned:{total,completed,incomplete,no_data,upcoming},
adherence_percent|null, plan_vs_actual:[PlanVsActualRow], goals:[{goal,status,priority}],
distractions:[{start_time,response,description}] }`

### PlanVsActualRow
`{ item_id, date, planned:{start_time,end_time,activity,minutes}, status:"completed"|"incomplete"|"no_data"|"upcoming",
matched_minutes, actual:[{start_time,end_time,category,response}] }`

### DailyReport
`{ date, measured:{ minutes:{…, tracked_total}, missed_checkins, missed_minutes_not_counted,
planned_tasks:{total,completed,incomplete,no_data}, schedule_adherence_percent, plan_vs_actual:[…], goals:[…] },
ai_generated:{ feedback:str|null, recommendations:[{text, source:"ai"|"rules"}] }, generated_at }`

### PeriodAnalysis
`{ measured:{ period_type:"weekly"|"monthly", start_date, end_date, days_with_tracked_data, minutes:{…},
tracked_minutes, missed_checkins, missed_minutes_not_counted, focus_ratio_percent|null,
planned_tasks:{total,completed,incomplete,no_data}, adherence_percent|null, average_per_tracked_day:{…}|null,
most_often_incomplete:[{activity,times}], distraction_by_hour:{"HH:00":count},
daily:[{date,minutes,tracked_minutes,missed_checkins,focus_ratio_percent,adherence_percent}] },
ai_generated:{ summary:str|null, recommendations:[{text,source}] } }`
`daily` contains only days with data (tracked, missed or planned).

### TrendPoint
`{ date, focus_ratio_percent, adherence_percent, productive_minutes, learning_minutes, distraction_minutes,
tracked_minutes, missed_checkins }`

### User / UserProfile
User: `{ id, name, email|null, preferred_language:"en"|"ta"|"auto", timezone, is_active, created_at }`
UserProfile: `{ user_id, full_name, occupation, career_summary, bio, skills:[], interests:[], personal_goals:[],
learning_interests:[], preferences:{}, updated_at }`

### Memory
`{ id, category, title, content, importance:1-5, tags:[], source:"user"|"chat_confirmed", is_active, created_at, updated_at }`

### Notification
`{ id, type, title, message, payload:{…}, slot_id|null, status:"unread"|"read"|"dismissed", read_at|null, created_at }`
Payload by type:
- `daily_goal_prompt` → `{date, action:"chat"}`
- `hourly_checkin_prompt` → `{date, start_time, end_time, planned}`
- `missed_checkin_recovery` → `{date, slots:[HH:MM]}`
- `daily_closure` → `{date, open_checkins}`
- `daily_report` → `{date}`
