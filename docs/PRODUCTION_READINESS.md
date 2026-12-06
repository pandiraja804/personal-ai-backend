# Security & production readiness

Status of the backend as implemented (inspected 2026-12-03). **✅ Implemented** means verified in code.
**⚠ Limitation** means it exists but has a gap. **❌ Not implemented** means absent. Recommendations are listed
separately and are **not** implemented.

## 1. Summary

| Area | Status | Evidence |
|---|---|---|
| User identification via `X-User-Id` | ⚠ Limitation | `app/utils/current_user.py`: header is trusted as-is; default `1`; user 1 auto-created if the users table is empty |
| JWT / session authentication | ❌ Not implemented | No auth library, no login, token or user-registration endpoints |
| Authorization (per-user data isolation) | ✅ Implemented | Every service checks `row.user_id == user_id` → 404; `tests/test_11_security.py` |
| Rate limiting | ❌ Not implemented | No limiter; OpenAI-backed endpoints are unthrottled |
| Input validation | ✅ Implemented | `app/utils/validators.py` + per-service checks; JSON-only error envelope |
| SQL injection protection | ✅ Implemented | SQLAlchemy ORM/bound parameters everywhere; raw SQL is only `SELECT 1` and a parameterised `GET_LOCK(:n, 0)`; LIKE wildcards escaped (`like_pattern`) |
| Upload size limit | ✅ Implemented | `MAX_CONTENT_LENGTH` = `MAX_UPLOAD_MB` (default 10 MB) → 413; re-checked after reading |
| Upload type validation | ✅ Implemented | Extension allowlist (pdf/xlsx/csv/docx) + magic-byte signature check + CSV binary check |
| Upload storage safety | ✅ Implemented | Stored under a random UUID filename; `secure_filename` on the original name; per-user SHA-256 dedupe |
| Zip-bomb protection (XLSX/DOCX) | ❌ Not implemented | Compressed size only; decompression ratio not checked (README "Known limitations") |
| Scanned-PDF OCR | ❌ Not implemented | Text-based PDFs only |
| CORS | ✅ Implemented (dev default) | Flask-CORS on `/api/*`, origins from `CORS_ORIGINS` (default `http://localhost:4200`); test `test_cors_only_allows_configured_origin` |
| Error hygiene | ✅ Implemented | Unhandled exceptions → generic 500 message, DB rollback, stack trace only in the server log; responses never contain secrets (`test_no_secrets_in_responses`) |
| Secrets management | ✅ Implemented | All secrets from env/`.env` (git-ignored); `SECRET_KEY` required at startup; OpenAI key never logged (HTTP client loggers set to WARNING) |
| Debug mode | ⚠ Limitation | `FLASK_ENV=development` (the default) → `DEBUG=True` |
| Production WSGI server | ❌ Not configured | `app.py` uses the Werkzeug development server; no waitress/gunicorn config, Dockerfile or service unit |
| HTTPS / TLS | ❌ Not configured | Plain HTTP on 127.0.0.1 |
| Background scheduler in multi-process deployments | ✅ Implemented | MySQL advisory lock ensures a single runner; idempotent, DB-backed jobs |
| Admin-like endpoint exposure | ⚠ Limitation | `POST /scheduler/run` processes **all** users and is callable by any caller with a valid `X-User-Id` |
| OpenAI integration | ✅ Implemented | Single gateway, timeouts (30 s, 2 retries), error mapping, deterministic fallbacks (§4) |
| Database migrations | ✅ Implemented | Alembic revision `48e1e0ba42e3`; no schema creation at startup |
| Logging / monitoring | ⚠ Limitation | stdlib logging to stdout only; no request IDs, metrics or alerting |
| Automated tests | ✅ Implemented | About 185 pytest tests (MySQL test DB, mocked OpenAI) |

## 2. Authentication & identity (details)

- Any client can act as any user by sending a different `X-User-Id`. The isolation between users protects data
  only from honest clients.
- There is no API to create users, so only user 1 (auto-created) or users inserted directly in the DB can be used.
- `users.email` exists but is unused by the API. `preferred_language` is stored but not used by the chatbot.
- **Recommendation:** add real authentication (JWT or a session cookie) and derive the user from the token. Keep
  `get_current_user_id()` as the single swap point so routes don't change. Add user registration/login endpoints
  and remove or restrict the `X-User-Id` override.

## 3. Endpoint-level risks

| Risk | Detail | Recommendation |
|---|---|---|
| Cost / abuse | `POST /chat/messages`, `POST /activities/checkins`, `POST /productivity/reports/daily`, weekly/monthly with `include_ai`, uploads (AI extraction fallback) can all trigger OpenAI calls with no rate limit | Add per-user rate limits (e.g. Flask-Limiter), a daily AI budget, and a request size cap for chat |
| Global scheduler trigger | `POST /scheduler/run` runs reconcile for every active user | Restrict it to an admin role or remove it in production |
| Health information | `/health` reveals the DB exception class name and whether an OpenAI key is set | Acceptable for internal use; consider a minimal public health check |
| Cross-session pending actions | A pending change is per user, not per session (the newest one wins); deleting a chat session deletes its pending actions | Document it in the UI; optionally scope pending actions to a session |
| Spreadsheet header mapping | "Day" is an alias of "Date" in `document_service._HEADER_SYNONYMS`, and later columns overwrite earlier ones | Map "day" to its own key and keep the first matching column (correctness, not security) |

## 4. OpenAI integration & fallback behaviour (verified)

| Condition | Mapped error | Effect |
|---|---|---|
| No API key | `AIServiceError` 503 "AI service is not configured…" | `is_available()` false → all AI paths skip straight to their fallbacks; only general chat and motivation return 503 |
| Invalid key | 502 `AI_SERVICE_ERROR` | fallbacks used where they exist |
| `insufficient_quota` | 503 `AI_QUOTA_EXCEEDED` | same (this was the live state on 2026-12-03) |
| Rate limit | 503 `AI_SERVICE_ERROR` | same |
| Timeout | 504 `AI_SERVICE_ERROR` | same |
| Connection error | 503 `AI_SERVICE_ERROR` | same |
| Malformed/empty output | 502 `AI_SERVICE_ERROR` | same |

The fallbacks per feature are in BACKEND_ARCHITECTURE.md §11. AI never writes to the database directly.

## 5. Production deployment checklist (recommendations — not implemented)

1. `FLASK_ENV=production` (`DEBUG=False`); strong random `SECRET_KEY`.
2. Serve with a production WSGI server (e.g. waitress on Windows, gunicorn on Linux) behind a reverse proxy with HTTPS.
   Keep exactly one process with `SCHEDULER_ENABLED=true` (the advisory lock also protects this).
3. Set `CORS_ORIGINS` to the real frontend origin(s) only.
4. Implement authentication and rate limiting (§2, §3); restrict `/scheduler/run`.
5. Run `flask db upgrade` on deploy; back up MySQL; use a least-privilege DB user.
6. Add XLSX/DOCX decompression-ratio checks and antivirus scanning if uploads come from untrusted sources.
7. Store uploads outside the web root (they are already not served by any route) and define a retention policy.
8. Structured logging with request IDs; monitor 5xx and AI error rates; alert on `AI_QUOTA_EXCEEDED`.
9. Pin and patch dependencies (`requirements.txt` is pinned).
10. Optionally fix the cosmetic `JSON_SORT_KEYS` setting (`app.json.sort_keys = False`) if key order matters to clients.
