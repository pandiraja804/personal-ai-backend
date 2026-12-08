# Authentication

Sign-up, sign-in and sessions for the Personal AI Assistant (Flask backend + Angular frontend).

- Backend: `app/routes/auth_routes.py`, `app/services/auth_service.py`, `app/utils/auth.py`,
  `app/utils/current_user.py`, `app/models/user.py`
- Frontend: `src/app/features/auth/` (login, signup), `core/services/auth.service.ts`,
  `core/guards/auth.guard.ts`, `core/interceptors/api.interceptors.ts`

## 1. API

Base URL: `http://127.0.0.1:5000/api/v1` (local) or `https://personal-ai-backend-2.onrender.com/api/v1` (Render).
Every response uses the envelope `{"success", "data", "error", "message"?}`. Errors look like
`{"success": false, "data": null, "error": {"code", "message", "details"?}}`.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/auth/register` | public | Create an account (does not sign in) |
| POST | `/auth/login` | public | Username **or** email + password -> JWT |
| GET | `/auth/me` | Bearer | The signed-in user |
| POST | `/auth/logout` | Bearer | Revoke every token of this user (all devices) |
| POST | `/auth/change-password` | Bearer | New password; returns a fresh token, revokes the others |

There is no `/auth/refresh`: access tokens last `AUTH_TOKEN_TTL_HOURS` (default 12 h); after that the
user signs in again.

### POST /auth/register

```json
{ "username": "admin2", "email": "admin2@example.com", "full_name": "Administrator",
  "password": "SecurePassword123", "confirm_password": "SecurePassword123" }
```

Rules (checked again on the server, whatever the client did):

| Field | Rule |
|---|---|
| username | required, 3-64 chars, `a-z 0-9 . _ -`, starts with a letter/digit; stored lower-case; unique ignoring case |
| email | required, valid address, max 254; stored lower-case; unique ignoring case |
| full_name | optional (defaults to the username), max 120 |
| password | 8-128 chars, at least one letter and one digit, must not contain the username |
| confirm_password | must equal password |

| Result | Status | `error.code` |
|---|---|---|
| Created | **201** `{"message": "Account created successfully", "data": {"user": {...}}}` | - |
| Invalid / missing fields | 422 | `VALIDATION_ERROR`, `details.fields.<field>` = message |
| Username or email taken | 409 | `CONFLICT`, `details.fields.username` / `.email` |
| `REGISTRATION_ENABLED=false` or `AUTH_REQUIRED=false` | 403 | `REGISTRATION_DISABLED` |
| Database insert failed for another reason | 500 | `REGISTRATION_FAILED` (retry) |
| Database down | 503 | `DB_UNAVAILABLE` |

New accounts: `role = 'user'`, `is_active = true`, `is_verified = false` (there is no e-mail verification flow yet).

### POST /auth/login

```json
{ "username": "admin2", "password": "SecurePassword123" }
```

`username` may also be the e-mail address (case-insensitive). The original `{"email", "password"}` body still works.

```json
{
  "success": true,
  "message": "Login successful",
  "data": {
    "access_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
    "token": "<same value, kept for older clients>",
    "token_type": "Bearer",
    "expires_in": 43200,
    "user": { "id": 2, "uuid": "…", "username": "admin2", "email": "admin2@example.com",
              "full_name": "Administrator", "name": "Administrator", "role": "user",
              "is_active": true, "is_verified": false, "last_login_at": "2026-12-08T12:04:14Z", "...": "..." }
  },
  "error": null
}
```

| Result | Status | `error.code` |
|---|---|---|
| Wrong password **or** unknown user (same message and timing) | 401 | `UNAUTHORIZED` "Invalid username or password." |
| Correct password, deactivated account | 403 | `ACCOUNT_DISABLED` |
| Empty fields | 422 | `VALIDATION_ERROR` |
| 5 failures for one login name within 15 min | 429 | `TOO_MANY_ATTEMPTS` |
| Database down | 503 | `DB_UNAVAILABLE` |

On success `users.last_login_at` is set. A password hash, or anything derived from it, is never returned.

## 2. Tokens and sessions

- **Format:** JWT, HS256, signed with `JWT_SECRET_KEY` (or `SECRET_KEY` when unset). Claims: `sub` (user id),
  `tv` (token version), `iat`, `nbf`, `exp`, `iss = personal-ai-backend`, `typ = access`, `jti`.
  The server accepts only HS256 (so `alg: none` and other keys are rejected) and allows 10 s of clock skew.
- **Revocation:** `tv` must equal `users.token_version`. Logout and change-password increase it, so every
  older token stops working immediately on every device.
- **Every protected endpoint** resolves the caller with `get_current_user()` from the Bearer token only
  (`X-User-Id` is ignored when `AUTH_REQUIRED=true`), and every query is filtered by that user's id.
- **Browser:** `AuthService` keeps `{token, expiresAt, user}` in `localStorage` under `pai.auth` (never the
  password). On reload the session is restored if it has not expired. `authInterceptor` adds
  `Authorization: Bearer …` to API calls only (never to other hosts, never to login/register). A 401 from
  any other endpoint clears the session and opens `/login?returnUrl=…`.
- **Guards:** `authGuard` protects every page under the main layout. `guestGuard` sends signed-in users
  from `/login` and `/signup` to `/dashboard`.
- **Why not HttpOnly cookies:** the frontend (`localhost:4200`, or another domain) and the API
  (`onrender.com`) are different sites. A cookie session would need `SameSite=None; Secure` cookies, which
  browsers increasingly block as third-party cookies, plus CSRF protection. Revisit this if the frontend and
  API are ever served from the same site. Until then the mitigations are short-lived tokens, server-side
  revocation, and no `innerHTML` rendering of user data.

## 3. Database (PostgreSQL)

Migration `migrations/versions/c4d8a2e6f1b7_user_account_fields.py` extends the existing `users` table.
It is additive only and creates no second auth table. Resulting structure:

| Column | Type | Constraints |
|---|---|---|
| id | integer (serial) | PRIMARY KEY |
| uuid | uuid | NOT NULL, UNIQUE (`uq_users_uuid`), default `gen_random_uuid()` |
| username | varchar(64) | UNIQUE (`uq_users_username`) + UNIQUE `lower(username)` (`uq_users_username_lower`) |
| email | varchar(255) | UNIQUE (`users_email_key`) + UNIQUE `lower(email)` (`uq_users_email_lower`) |
| password_hash | varchar(255) | Werkzeug scrypt hash; NULL = cannot sign in |
| name (API: `full_name`) | varchar(120) | NOT NULL |
| role | varchar(20) | NOT NULL, default `'user'`, CHECK in (`user`, `admin`), index |
| is_active | boolean | NOT NULL, index |
| is_verified | boolean | NOT NULL, default false |
| token_version | integer | NOT NULL, default 0 |
| preferred_language, timezone | varchar | NOT NULL (unchanged) |
| created_at, updated_at | timestamp (UTC) | NOT NULL |
| last_login_at | timestamp (UTC) | NULL until first sign-in |

`username` and `email` stay nullable in the database because older rows (e.g. the original "Default
User") may have neither. The register API always requires both. The migration also:
- back-fills `uuid` for existing rows,
- gives the `ADMIN_USERNAME` login (default `admin`) `role = 'admin'`,
- moves the `users.id` sequence past `MAX(id)`. It lagged behind rows inserted with explicit ids, which made
  the first new sign-up fail with a duplicate primary key.

Each step checks the live schema first, so the migration also succeeds on a database that already has some
of these objects. No other table is touched.

### Apply it

```bash
# optional backup first (Windows: "C:\Program Files\PostgreSQL\18\bin\pg_dump.exe")
pg_dump --format=custom --file=backups/pre_account_fields_migration_YYYYMMDD_HHMM.dump "$DATABASE_URL"

venv\Scripts\flask --app app db upgrade      # local
venv\Scripts\flask --app app db current      # -> c4d8a2e6f1b7 (head)
```

Render runs `flask --app app db upgrade` in its start command (see `render.yaml`). After a deploy,
`GET /api/v1/health` should show `"schema_revision": "c4d8a2e6f1b7"` and `"schema_up_to_date": true`.

Rollback: `flask --app app db downgrade 9b3e5f1a2c64` drops only the four new columns and their indexes.

### Verification queries

```sql
-- 1. All registered users
SELECT id, username, email, name AS full_name, role, is_active, is_verified, created_at, last_login_at
FROM users ORDER BY created_at DESC;

-- 2. By username (case-insensitive, uses uq_users_username_lower)
SELECT id, username, email, name AS full_name, is_active, last_login_at
FROM users WHERE lower(username) = lower('admin2');

-- 3. By email
SELECT id, username, email FROM users WHERE lower(email) = lower('admin2@example.com');

-- 4. Duplicate usernames (expect no rows)
SELECT lower(username) AS username, count(*) FROM users
WHERE username IS NOT NULL GROUP BY 1 HAVING count(*) > 1;

-- 5. Duplicate emails (expect no rows)
SELECT lower(email) AS email, count(*) FROM users
WHERE email IS NOT NULL GROUP BY 1 HAVING count(*) > 1;

-- 6. Latest registrations
SELECT id, username, email, created_at FROM users ORDER BY created_at DESC, id DESC LIMIT 10;

-- 7. Passwords are hashed, not plain text (algorithm column shows e.g. scrypt:32768:8:1)
SELECT username, split_part(password_hash, '$', 1) AS algorithm, length(password_hash) AS hash_length,
       password_hash = 'SecurePassword123' AS stored_as_plain_text   -- must be false
FROM users WHERE password_hash IS NOT NULL ORDER BY id;

-- 8. id sequence is ahead of the data (next_id > max_id)
SELECT (SELECT MAX(id) FROM users) AS max_id,
       (SELECT last_value + CASE WHEN is_called THEN 1 ELSE 0 END FROM users_id_seq) AS next_id;
```

## 4. Configuration

| Variable | Default | Notes |
|---|---|---|
| `SECRET_KEY` | - (required) | >= 32 random chars. Signs JWTs unless `JWT_SECRET_KEY` is set. Changing it signs everyone out. |
| `JWT_SECRET_KEY` | unset | Optional separate JWT signing key. |
| `AUTH_REQUIRED` | `true` | Must be `true` in production; sign-up refuses to run without it. |
| `AUTH_TOKEN_TTL_HOURS` | `12` | Token lifetime (`expires_in`). |
| `REGISTRATION_ENABLED` | `true` | `false` turns off public sign-up (the API returns 403). |
| `LOGIN_MAX_ATTEMPTS` / `LOGIN_LOCKOUT_MINUTES` | `5` / `15` | Login throttling, per process. |
| `CORS_ORIGINS` | `http://localhost:4200` | Exact origins, comma-separated, no wildcard. Add the deployed frontend URL. |
| `DATABASE_URL` | - | Render: the *Internal* Database URL. `postgres://` is normalised to `postgresql+psycopg2://`. |
| `TEST_DATABASE_URL` | unset | Without it the test suite falls back to local **MySQL**. Point it at `…/personal_ai_assistant_test` on PostgreSQL. |

New Python dependency: `PyJWT==2.10.1` (in `requirements.txt`, which is now UTF-8).

## 5. Running and testing locally

```bash
# backend
cd D:\personal-ai-assistant
venv\Scripts\pip install -r requirements.txt
venv\Scripts\flask --app app db upgrade
venv\Scripts\python app.py                                   # http://127.0.0.1:5000

# tests (PostgreSQL test database; every table in it is emptied per test)
set TEST_DATABASE_URL=postgresql://USER:PASSWORD@localhost:5432/personal_ai_assistant_test
venv\Scripts\python -m pytest                                # auth: tests/test_17, 21, 22

# frontend
cd D:\personal-ai-assistant-UI\personal-ai-ui\personal-ai-frontend
npm start                       # uses the Render backend (environment.development.ts)
npx ng serve --configuration local   # uses http://127.0.0.1:5000 (environment.local.ts)
npx ng test --watch=false --browsers=ChromeHeadless
```

The production build (`ng build`) uses `environment.ts` (Render URL, no pre-filled login).

## 6. Render deployment

1. Push the backend. The build installs `requirements.txt` (now including PyJWT).
2. Check the service's **Start Command** in the dashboard (a dashboard-created service does not read
   `render.yaml`). It must be:
   `flask --app app db upgrade && flask --app app auth init-admin && gunicorn "app:create_app()" --workers 1 --threads 4 --timeout 120`
3. Environment: `SECRET_KEY` (keep the existing value), optional `REGISTRATION_ENABLED`, and `CORS_ORIGINS`
   listing every frontend origin, e.g. `http://localhost:4200,https://<your-frontend-domain>`.
4. After the deploy: `GET /health` shows `schema_revision = c4d8a2e6f1b7`, and `POST /auth/register` returns
   422 for an empty body (not 404).
5. Existing browser sessions hold old-format tokens; users are asked to sign in once again.

The free Render plan stops the service when idle. The first request then waits for the instance to boot
and run the start command, which can take 30-90 s. The login page says so after 6 s instead of only
showing "Signing in…".

## 7. Postman

`docs/postman_collection.json` has a **00. Auth** folder (sign up, duplicates, sign in by username/email,
wrong password, me, me without token, sign out). *Sign in* saves the JWT into `{{accessToken}}`. The
collection sends it as `Authorization: Bearer {{accessToken}}` on every other request. Set `baseUrl` to
the local or Render URL.

curl equivalents:

```bash
B=http://127.0.0.1:5000/api/v1
curl -X POST $B/auth/register -H "Content-Type: application/json" \
  -d '{"username":"admin2","email":"admin2@example.com","full_name":"Administrator","password":"SecurePassword123","confirm_password":"SecurePassword123"}'
curl -X POST $B/auth/login -H "Content-Type: application/json" -d '{"username":"admin2","password":"SecurePassword123"}'
curl $B/auth/me -H "Authorization: Bearer <access_token>"
curl -X POST $B/auth/logout -H "Authorization: Bearer <access_token>"
```
