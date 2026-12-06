# Backend architecture

Flask 3.1 · SQLAlchemy 2.1 / Flask-SQLAlchemy 3.1 · MySQL 8 (PyMySQL) · Alembic (Flask-Migrate) · APScheduler 3.11 ·
OpenAI SDK · openpyxl / python-docx / pypdf · Python 3.13. Pinned versions are in `requirements.txt`.

## 1. Project layout

```
app.py                       entry point: create_app(); app.run(host=$HOST|127.0.0.1, port=$PORT|5000, debug=config.DEBUG)
app/
  __init__.py                application factory (create_app)
  config/settings.py         env-driven config classes: Development / Production / Testing
  extensions.py              db (SQLAlchemy), migrate (Migrate), cors (CORS) instances
  models/                    SQLAlchemy models (16 tables) + to_dict() serialisers
  routes/                    9 thin blueprints, all mounted at /api/v1
  services/                  business logic (all DB writes happen here)
  utils/                     response envelope, errors, validators, datetime, language detection, current user
migrations/                  Alembic environment + 1 revision (48e1e0ba42e3_initial_schema)
tests/                       pytest suite (MySQL test DB, mocked OpenAI; optional live OpenAI tests)
uploads/                     stored uploaded files (random UUID names, git-ignored)
docs/                        API docs, samples, Postman collection, sample upload files
```

## 2. Application factory (`app/__init__.py`)

`create_app(config_name=None)`:
1. Loads the config class for `config_name` or `FLASK_ENV` (`development` default → `DEBUG=True`).
2. Configures logging; `httpx`, `httpcore` and `openai` loggers are set to WARNING so headers and API keys are not logged.
3. Raises `RuntimeError` if `SECRET_KEY` is missing.
4. Creates `UPLOAD_FOLDER`.
5. Initialises SQLAlchemy and Flask-Migrate; enables Flask-CORS for `r"/api/*"` with `origins = CORS_ORIGINS`.
6. Imports the models, then the service modules that register chat intent handlers and context providers
   (`assistant_service`, `chat_integrations`, `memory_service`, `productivity_service`).
7. Registers the blueprints (`register_blueprints`) and the error handlers (`register_error_handlers`).
8. Starts the APScheduler background scheduler unless `SCHEDULER_ENABLED=false` or `TESTING`.

The schema is **never** created at startup; it is managed with `flask db upgrade`.

## 3. Configuration (`app/config/settings.py`)

All values come from environment variables, loaded from `.env` via python-dotenv. Placeholder values from
`.env.example` are treated as unset.

| Setting | Env var | Default |
|---|---|---|
| `SECRET_KEY` | `SECRET_KEY` | **required** |
| DB URI | `DATABASE_HOST/PORT/NAME/USER/PASSWORD` | `localhost:3306/personal_ai_assistant`, `charset=utf8mb4`, `pool_pre_ping`, `pool_recycle=280` |
| `OPENAI_API_KEY`, `OPENAI_MODEL`, `OPENAI_TIMEOUT_SECONDS` | same | none, `gpt-4o-mini`, `30` |
| `UPLOAD_FOLDER`, `MAX_CONTENT_LENGTH` | `UPLOAD_FOLDER`, `MAX_UPLOAD_MB` | `uploads`, 10 MB |
| `ALLOWED_UPLOAD_EXTENSIONS` | – | `pdf, xlsx, csv, docx` |
| `TIMEZONE` | `TIMEZONE` | `Asia/Kolkata` |
| `TRACKING_START_HOUR`, `TRACKING_END_HOUR` | same | `9`, `21` |
| `SCHEDULER_ENABLED` | same | `true` |
| `CORS_ORIGINS` | `CORS_ORIGINS` (comma-separated) | `http://localhost:4200` |
| `LOG_LEVEL` | same | `INFO` |
| `JSON_SORT_KEYS` | – | `False`, but ignored by Flask ≥ 2.3, so responses are key-sorted |
| `DEBUG` | via `FLASK_ENV` | `True` for development, `False` for production |

`TestingConfig` uses `TEST_DATABASE_NAME` (default `personal_ai_assistant_test`), a fixed secret and a fake OpenAI
key, and disables the scheduler.

## 4. Request lifecycle

```
HTTP request
  → Flask-CORS (only /api/*)
  → blueprint route (app/routes/*.py)         thin: parse query/body, call get_current_user_id()
      → utils/current_user.get_current_user_id()   X-User-Id → users row (auto-creates user 1 if table empty)
      → utils/validators.*                         get_json_body, parse_date/time/int, optional_str, pagination_args
      → services/*                                 business rules, ownership checks, DB writes (commit inside service)
  → utils/response.success(data, status, meta)    {"success": true, "data", "error": null, "meta"?}
Exceptions
  AppError subclasses → error(message, status, code, details)   (422/404/409/503/…)
  HTTPException       → error(description, code, NAME_IN_CAPS)  (404/405/413/…)
  any other           → rollback + log + 500 INTERNAL_ERROR "An unexpected error occurred."
```

Ownership: every service fetch checks `row.user_id == user_id` and raises `NotFoundError` otherwise, so other users'
ids look like non-existent ids.

## 5. Blueprints → services

| Blueprint (file) | Paths | Services |
|---|---|---|
| `health` (`health_routes.py`) | `/health` | – (direct `SELECT 1`) |
| `chat` (`chat_routes.py`) | `/chat/*` | `chat_service` (+ every registered intent handler) |
| `schedule` (`schedule_routes.py`) | `/schedules/*` | `schedule_service`, `document_service` |
| `activity` (`activity_routes.py`) | `/activities/*` | `activity_service` |
| `assistant` (`assistant_routes.py`) | `/assistant/*` | `assistant_service`, `schedule_service` |
| `productivity` (`productivity_routes.py`) | `/productivity/*` | `productivity_service` |
| `memory` (`memory_routes.py`) | `/memory/*` | `memory_service` |
| `notifications` (`notification_routes.py`) | `/notifications/*`, `/scheduler/*` | `notification_service`, `scheduler_service` |

## 6. Services

| Service | Responsibility |
|---|---|
| `ai_service` | The only OpenAI gateway. `chat_text`, `chat_json` (JSON mode). Maps SDK errors to `AIServiceError` (502/503/504, `AI_QUOTA_EXCEEDED`). `is_available()` = an API key is configured. |
| `intent_service` | Intent classification: AI JSON classification with a validated schema; on failure, a deterministic regex keyword classifier (extracts only a single `time` entity). |
| `chat_service` | Chat orchestration (see §7); sessions, messages, history search; system prompt with context providers; keyword retrieval of earlier conversations. |
| `chat_integrations` | `ACTIVITY_CHECKIN` and `DAILY_GOALS` intents; a "today snapshot" context provider. |
| `document_service` | Upload validation and storage; CSV/XLSX/DOCX/PDF readers; table and line parsers; AI extraction fallback; entry validation. |
| `schedule_service` | Upload lifecycle (upload/approve/reject), plans, item CRUD with versioning and the `schedule_changes` audit log, day/range/time lookups, overlap warnings. |
| `assistant_service` | Read handlers for schedule intents; `propose_change` → `PendingAction` → `confirm_action` / `cancel_action`; the yes/no confirmation hook used by chat. |
| `activity_service` | Check-in slots, goals, check-ins with AI/keyword classification, missed check-ins, corrections with revision history. |
| `productivity_service` | Deterministic metrics (interval merge, plan vs actual, adherence, focus ratio), daily reports, period analysis, trends, time wastage, AI/rule feedback; `PRODUCTIVITY_REPORT` intent. |
| `memory_service` | Profile, memories CRUD/search, relevant-memory retrieval and profile context for chat; `PERSONAL_MEMORY_QUERY` / `MEMORY_SAVE` intents. |
| `notification_service` | Idempotent notification creation (unique `dedupe_key`), listing, status changes. |
| `scheduler_service` | APScheduler jobs; DB-backed idempotent `reconcile()`; MySQL `GET_LOCK` single-runner guard. |

## 7. Chat pipeline (`chat_service.handle_message`)

1. Validate the message (non-empty, ≤ 4000) and resolve or create the session (title = first 60 characters).
2. Detect the language (`utils/language.detect_language`: Tamil script → `ta`, Tanglish word list → `tanglish`,
   otherwise `en`) and store the user message.
3. **Confirmation hook** (`assistant_service._confirmation_hook`): if the user has a pending action and the message
   is a bare yes/no, confirm or cancel it → intent `CONFIRMATION`.
4. Otherwise classify the intent (AI, falling back to keywords) and call the registered handler. Handlers return
   `HandlerResult(facts, data, fallback_reply, direct_reply, extra_instructions)`. Handlers read and write through
   the services; facts come from the DB ("answers come from the database").
5. Build the system prompt: persona + local time + language instruction + context providers (today snapshot,
   profile & relevant memories) + relevant past messages + handler facts/instructions. Then ask OpenAI for the reply.
6. If OpenAI fails: use `fallback_reply` when the handler has one (`ai_fallback_used: true`); otherwise commit the
   user message and re-raise → HTTP 502/503/504. `GENERAL_CHAT` and `MOTIVATION` have no fallback.
7. Store the assistant message with `metadata = {intent_source, confidence, ai_fallback?, data?}`.

Intent → handler module: schedule reads and updates → `assistant_service`; check-ins and goals →
`chat_integrations`; productivity reports → `productivity_service`; memory → `memory_service`; general chat and
motivation → `chat_service`.

## 8. Schedule change workflow (propose → confirm)

```
POST /assistant/schedule-update  or  chat SCHEDULE_UPDATE
   → find_target_items (activity word overlap, optional time) → not_found | ambiguous | single item
   → normalize_changes (validation; duration kept if only start moves) → no_changes | PendingAction
       PendingAction: payload {operation, item_id, changes, expected_version, reason}, expires in 15 min,
       older pending actions of the user are cancelled
POST /assistant/actions/{id}/confirm  or  chat "yes"
   → version check (409 if the item changed) → schedule_service.update_item / delete_item (source "chat")
   → schedule_changes row, item.version + 1
```

## 9. Background scheduler (`scheduler_service`)

The database is the source of truth: `checkin_slots` rows plus the unique `notifications.dedupe_key`. Every job
calls the idempotent `reconcile(now)`, which processes yesterday and today for every active user:

| When (local) | Event |
|---|---|
| `TRACKING_START_HOUR`:00 | daily goal prompt (skipped if goals already exist) |
| every hour start+1 … end | hourly check-in prompt for the previous hour (includes the planned activity) |
| catch-up | prompts more than 60 min overdue are grouped into one `missed_checkin_recovery` notification |
| `TRACKING_END_HOUR`:01 | daily closure |
| 23:30 | finalize: prompted-but-unanswered slots → `missed_checkin` activity logs; daily report (with AI feedback) → `daily_report` notification |
| every 15 min + 5 s after startup | recovery pass |

A MySQL `GET_LOCK('personal_ai_assistant_scheduler', 0)` held on a dedicated connection ensures only one process
runs the jobs. The scheduler is skipped for `flask` CLI commands and for the reloader parent process.

## 10. Data model

16 tables (see `docs/DATABASE.md` for constraints and indexes). Ownership graph:

```
users ─┬─ user_profiles (1:1)
       ├─ chat_sessions ─ chat_messages
       ├─ pending_actions (→ chat_sessions, nullable)
       ├─ uploaded_documents ─ schedule_plans (document_id SET NULL) ─ schedule_items ─ schedule_changes
       ├─ daily_goals
       ├─ checkin_slots ─→ activity_logs (SET NULL)
       ├─ activity_logs ─→ schedule_items (SET NULL)
       ├─ daily_summaries
       ├─ productivity_scores
       ├─ personal_memories
       └─ notifications ─→ checkin_slots (SET NULL)
```

| Table | Written by | Read by endpoints |
|---|---|---|
| `users`, `user_profiles` | current_user (auto user 1), memory_service | `/memory/profile` |
| `chat_sessions`, `chat_messages` | chat_service | `/chat/*` |
| `pending_actions` | assistant_service | `/assistant/actions/*`, chat confirmation |
| `uploaded_documents` | schedule_service | `/schedules/upload`, `/schedules/documents*` |
| `schedule_plans`, `schedule_items`, `schedule_changes` | schedule_service | `/schedules/*`, `/assistant/*`, productivity |
| `daily_goals`, `activity_logs`, `checkin_slots` | activity_service, scheduler | `/activities/*`, productivity |
| `daily_summaries` | productivity_service (`POST /productivity/reports/daily`, scheduler finalize) | `/productivity/reports/daily*` |
| `productivity_scores` | productivity_service (daily report, weekly, monthly) | **not exposed by any endpoint** |
| `personal_memories` | memory_service | `/memory/memories*`, chat context |
| `notifications` | scheduler via notification_service | `/notifications*` |

Conventions: audit timestamps are naive UTC (serialised with `Z`); plan and activity dates/times are local
wall-clock `DATE`/`TIME`. `schedule_items.original_*` columns are immutable. Corrections append to
`activity_logs.revision_history` (JSON).

## 11. AI usage and fallbacks

| Feature | AI call | When AI fails |
|---|---|---|
| Intent classification | `chat_json` | keyword classifier (`intent_source: "keyword"`) |
| Chat reply phrasing | `chat_text` | handler `fallback_reply`, or a 502/503/504 error for general chat / motivation |
| Activity classification | `chat_json` | keyword categories (`classification_source: "fallback"`) |
| Daily report feedback | `chat_json` | rule-based recommendations (`source: "rules"`) |
| Weekly/monthly summary | `chat_json` | `summary: null`, no recommendations |
| Document extraction | `chat_json` (only if the parsers find 0 valid entries) | warning `AI-assisted extraction unavailable: …`, document `failed` |

AI output is always validated or sanitised before use. AI never writes to the database directly: schedule changes
need explicit confirmation, and memories are saved only on an explicit "remember that…" request.

## 12. Tests

`tests/` contains about 185 tests across 11 files (app/models, chatbot, schedule, activity, assistant, productivity,
memory, integration, scheduler, live OpenAI (opt-in via `RUN_LIVE_OPENAI=1`), security). They run against
`personal_ai_assistant_test` only, which is truncated between tests, with OpenAI mocked.
