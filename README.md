# Personal AI Assistant – Backend

Flask + MySQL + OpenAI backend for a personal productivity assistant with six modules, all reachable through one
central chatbot: **AI chatbot**, **schedule upload & management**, **hourly activity tracker**, **schedule assistant**,
**productivity analyzer**, and **personal memory**. Supports English, Tamil and Tanglish. Timezone: Asia/Kolkata.

- API reference: [docs/API.md](docs/API.md) · samples: [docs/API_SAMPLES.md](docs/API_SAMPLES.md)
- Postman collection: [docs/postman_collection.json](docs/postman_collection.json) · sample upload files: [docs/samples/](docs/samples/)
- Database schema: [docs/DATABASE.md](docs/DATABASE.md)

## Setup

Requirements: Python 3.13, MySQL 8 (database `personal_ai_assistant` created), virtual env in `venv/`.

```powershell
venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env        # then fill in DATABASE_USER, DATABASE_PASSWORD, OPENAI_API_KEY, SECRET_KEY
venv\Scripts\flask --app app db upgrade
```

| Variable | Purpose |
|---|---|
| `FLASK_ENV` | `development` / `production` |
| `SECRET_KEY` | Flask secret (required) |
| `DATABASE_HOST/PORT/NAME/USER/PASSWORD` | MySQL connection |
| `TEST_DATABASE_NAME` | Test DB (default `personal_ai_assistant_test`) |
| `OPENAI_API_KEY`, `OPENAI_MODEL` | OpenAI (default model `gpt-4o-mini`) |
| `UPLOAD_FOLDER`, `MAX_UPLOAD_MB` | Upload storage (git-ignored) and size limit |
| `TIMEZONE` | `Asia/Kolkata` |
| `SCHEDULER_ENABLED`, `CORS_ORIGINS`, `LOG_LEVEL` | Optional |

## Run

```powershell
venv\Scripts\python app.py                 # http://127.0.0.1:5000/api/v1/health
```
The background scheduler starts with the app (single process guaranteed by a MySQL advisory lock).
`FLASK_RELOAD=true` enables the auto-reloader; `SCHEDULER_ENABLED=false` disables background jobs.

## Test

```powershell
venv\Scripts\python -m pytest                                      # 185 tests (+10 live skipped), MySQL test DB, mocked OpenAI
$env:RUN_LIVE_OPENAI=1; venv\Scripts\python -m pytest tests\test_10_live_openai.py -v   # optional real OpenAI calls
```
Tests run only against `personal_ai_assistant_test` (they refuse any other DB) and truncate it between tests.

## Architecture

```
app/
  __init__.py          app factory: config, db, migrations, CORS, blueprints, error handlers, scheduler
  config/settings.py   env-based config (development / production / testing)
  extensions.py        db, migrate, cors
  models/              SQLAlchemy models (16 tables)
  routes/              thin REST blueprints (validation → service → JSON envelope)
  services/
    ai_service.py          the only OpenAI gateway (error mapping, JSON mode)
    intent_service.py      AI intent classification + keyword fallback
    chat_service.py        central orchestrator, history, context providers, handler registry
    document_service.py    file validation, PDF/XLSX/CSV/DOCX parsing, AI-assisted extraction, entry validation
    schedule_service.py    plans, items, versions, change log, time lookups
    activity_service.py    goals, check-ins, AI classification, missed check-ins, corrections
    assistant_service.py   schedule Q&A + propose → confirm → apply changes
    productivity_service.py measured metrics, plan vs actual, reports, trends, AI feedback
    memory_service.py      profile + memories, memory retrieval for chat context
    chat_integrations.py   activity intents + "today snapshot" context for every reply
    scheduler_service.py   APScheduler + DB-backed idempotent reconcile / recovery
    notification_service.py notification history
  utils/               response envelope, errors, validators, datetime, language detection, current user
migrations/            Alembic
tests/                 pytest suite
```

Key decisions:
- **AI never writes directly.** The model classifies intent and proposes structured data; services validate everything
  before any DB write. Chat-driven schedule changes need an explicit "yes".
- **Answers come from the database.** Handlers pass verified facts to the model; when no schedule/data exists the
  model is told so explicitly. If OpenAI is down, factual fallback replies are generated from the DB.
- **Schedule versioning.** `schedule_items.original_*` is immutable; edits bump `version` and write `schedule_changes`.
- **Honest productivity math.** Interval union (no double counting); missed check-ins are "unknown", never wasted;
  breaks are never distractions; adherence excludes items without data; `measured` vs `ai_generated` are separate.
- **Scheduler state lives in MySQL** (`checkin_slots`, `notifications.dedupe_key`), so restarts recover missed
  prompts and duplicates are impossible.

## Scheduler (Asia/Kolkata)

| Time | Event |
|---|---|
| 09:00 | Daily goal prompt (includes yesterday's top recommendation) |
| 10:00 … 21:00 hourly | Check-in prompt for the previous hour (with the planned activity) |
| 21:00 | Daily closure |
| 23:30 | Finalize: prompted-but-unanswered hours → missed check-ins; daily report + AI feedback → notification |
| every 15 min + startup | Recovery pass (prompts > 60 min overdue are grouped into one notification) |

## Known limitations

- **No authentication yet**: the acting user comes from the `X-User-Id` header. Add JWT/session auth before exposing
  the API beyond localhost.
- **OpenAI account has no credits at the time of writing** (`429 insufficient_quota`): live AI paths are verified only
  with mocks; the app degrades to keyword intent detection and DB-based replies. Re-run
  `tests/test_10_live_openai.py` after adding credits.
- Scanned (image-only) PDFs are not OCR'd; only text-based PDFs are parsed.
- Conversation retrieval is keyword-based (no embeddings). `memory_service.relevant_memories` and
  `chat_service.relevant_past_messages` are the swap points for ChromaDB/RAG.
- Notifications are delivered by polling `GET /notifications`; browser push/websockets are left for the frontend phase.
- No rate limiting on the API (OpenAI-backed endpoints should get one before multi-user deployment).
- `.xlsx`/`.docx` uploads are size-limited (10 MB) but not checked for zip-bomb decompression ratios.
- `FLASK_ENV=development` enables debug mode; use `production` outside your own machine.
- The Flask development server is used; use a production WSGI server (e.g. waitress on Windows) with a single
  scheduler process for deployment.
