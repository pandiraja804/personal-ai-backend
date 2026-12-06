# Angular integration guide

Recommendations for integrating an Angular frontend with this backend **as it is**, with no backend changes. Field
names and rules come from [API_DOCUMENTATION.md](API_DOCUMENTATION.md); real payloads are in
[REQUEST_RESPONSE_SAMPLES.md](REQUEST_RESPONSE_SAMPLES.md).

> Note: an Angular 17 app already exists at `D:\personal-ai-assistant-UI\personal-ai-ui\personal-ai-frontend`
> and follows these recommendations. Use this guide as the contract when extending it.

## 1. Base URL & environment

```ts
// src/environments/environment.ts
export const environment = {
  production: false,
  apiBaseUrl: 'http://127.0.0.1:5000/api/v1',   // app.py HOST/PORT + blueprint prefix
  defaultUserId: 1,                              // backend default when X-User-Id is absent
  timezone: 'Asia/Kolkata',                      // backend TIMEZONE; all plan dates/times are in this zone
  maxUploadMb: 10,                               // backend MAX_UPLOAD_MB
  notificationPollMs: 60_000,                    // notifications are poll-only
};
```

- **CORS:** the backend allows only the origins in `CORS_ORIGINS` (default `http://localhost:4200`). Run
  `ng serve` on port 4200, or ask for `CORS_ORIGINS` to be extended. Alternatively use an Angular dev proxy
  (`proxy.conf.json` mapping `/api` → `http://127.0.0.1:5000`) with `apiBaseUrl: '/api/v1'`; that avoids CORS
  entirely.
- Never put the OpenAI key or any backend secret in the frontend. The browser only needs the base URL.
- Provide the base URL through an `InjectionToken` so services never hard-code it.

## 2. HTTP service structure

One injectable per backend area plus a thin generic client:

| Angular service | Backend area | Endpoints |
|---|---|---|
| `ApiService` | envelope unwrapping, base URL | – |
| `ChatService` | `/chat/*` | 6 |
| `ScheduleService` | `/schedules/*` | 21 |
| `ActivityService` | `/activities/*` | 13 |
| `AssistantService` | `/assistant/*` | 8 |
| `ProductivityService` | `/productivity/*` | 9 |
| `MemoryService` | `/memory/*` | 9 (also caches the profile for header/greeting) |
| `NotificationService` | `/notifications*`, `/scheduler/*`, `/health` | 7 |

Envelope unwrapping:

```ts
interface ApiEnvelope<T> { success: boolean; data: T; error: { code: string; message: string; details?: unknown } | null; meta?: Record<string, unknown>; }

get<T>(path: string, params?: Record<string, string | number | boolean | undefined>) {
  return this.http.get<ApiEnvelope<T>>(this.base + path, { params: clean(params) }).pipe(map(r => r.data));
}
getWithMeta<T, M>(path: string, params?: …) {        // lists with meta.total / meta.unread / meta.start_date
  return this.http.get<ApiEnvelope<T>>(…).pipe(map(r => ({ data: r.data, meta: r.meta as M })));
}
postWithStatus<T>(path: string, body: unknown) {      // upload: 201 new vs 200 re-shown preview
  return this.http.post<ApiEnvelope<T>>(…, body, { observe: 'response' }).pipe(map(r => ({ status: r.status, data: r.body!.data })));
}
```

Use `getWithMeta` for: `GET /chat/sessions`, `/chat/sessions/{id}/messages`, `/schedules/week`, `/schedules?start_date&end_date`,
`/activities/history`, `/activities/missed`, `/notifications`.

## 3. Interfaces

Mirror the schemas in API_DOCUMENTATION.md §10. Points that are easy to get wrong:

```ts
type ItemTiming = 'past' | 'current' | 'upcoming' | 'completed' | 'skipped';   // DayOverview items only
interface ScheduleItem { id: number; plan_id: number; date: string; start_time: string; end_time: string; activity: string;
  notes: string | null; status: 'planned' | 'completed' | 'skipped' | 'cancelled'; version: number; is_revised: boolean;
  original?: { date: string; start_time: string; end_time: string; activity: string }; timing?: ItemTiming; }

type ProposalResult =
  | { status: 'pending_confirmation'; action: PendingAction; warnings: string[] }
  | { status: 'ambiguous'; date: string; candidates: ScheduleItem[] }
  | { status: 'not_found'; date: string; available: ScheduleItem[] }
  | { status: 'no_changes'; item: ScheduleItem };

interface TrendDirection { direction: 'up' | 'down' | 'stable' | 'insufficient_data'; first_half_avg: number | null; second_half_avg: number | null; }
interface PeriodAnalysis { measured: { …; average_per_tracked_day: CategoryMinutes | null; most_often_incomplete: { activity: string; times: number }[];
  distraction_by_hour: Record<string, number> /* counts */; daily: PeriodDay[] /* days with data only */ };
  ai_generated: { summary: string | null; recommendations: { text: string; source: 'ai' | 'rules' }[] } }
```

- Nullable numbers: `focus_ratio_percent`, `adherence_percent`, `ai_confidence`, `matches_plan`, `generated_at`.
- `RejectedRow.entry` is an arbitrary object. **Render fields by name** (`date`, `start_time`, `end_time`, `activity`),
  never with `Object.values()`: keys arrive alphabetically, which puts `end_time` before `start_time`.
- `RejectedRow.row` is the index among parsed candidate rows, not the spreadsheet row number.

## 4. Interceptors

1. **User header interceptor:** add `X-User-Id` (from a user-context service, default 1) to requests whose URL starts
   with the API base URL. This is the only "authentication" the backend supports.
2. **Error interceptor:** convert `HttpErrorResponse` into one `AppError { status, code, message, details }` (§5).
3. **(SSR only)** If Angular SSR/prerender is enabled, skip API calls on the server (the user id lives in the browser).

There is no JWT/refresh-token flow to implement, and no 401 is ever returned today.

## 5. Error handling

| Situation | Detect | Recommended UI |
|---|---|---|
| Backend down / CORS | `status === 0` | "Can't reach the assistant backend" + retry |
| Validation | 422 `VALIDATION_ERROR` | Show `error.message` (already user-readable) next to the form |
| Not found | 404 | "It may have been deleted"; for `User N not found`, point to the user settings |
| Conflict | 409 | Show `error.message`; use `details` (`document_id`, `imported_at`, `activity_id`) for follow-up actions |
| Upload too large | 413 | "File too large (max 10 MB)"; also check the size client-side first |
| AI quota | 503 `AI_QUOTA_EXCEEDED` | "AI answers are temporarily unavailable"; keep the rest of the app usable |
| Other AI errors | 502/503/504 `AI_SERVICE_ERROR` | Show `error.message` (worded for users) |
| DB down | 503 `DB_UNAVAILABLE` (health only) | Status banner |
| Server bug | 500 `INTERNAL_ERROR` | Generic "Something went wrong" |

**Chat-specific:** after a 502/503/504 on `POST /chat/messages`, the user's message **is already stored** and no
reply is stored. Do not offer a blind "resend" (it would store the message twice); show an assistant-side notice
instead. Retry is safe only for `status === 0` (the request never reached the server).

## 6. Loading states

- Wrap each request in a small state holder (`loading`, `data`, `error`); cancel the previous request when a
  view reloads (`switchMap` or unsubscribe) to avoid out-of-order results.
- Dashboard: fire its calls in parallel and give each card its own loading/error state (see "Module 1 – Dashboard" in FRONTEND_API_MAPPING.md).
- Disable submit buttons while a mutation is in flight; this prevents double check-ins (409) and duplicate approvals.
- `POST /chat/messages`, `POST /activities/checkins`, uploads and report generation can take several seconds
  (OpenAI timeout 30 s with 2 retries). Show a typing or progress indicator.

## 7. File uploads

```ts
const form = new FormData();
form.append('file', file, file.name);          // the field name must be "file"
this.api.postWithStatus<UploadedDocument>('/schedules/upload', form);   // don't set Content-Type manually
```

Validate on the client before sending:
- extension `pdf | xlsx | csv | docx` (old `.xls`/`.doc` are rejected);
- size ≤ 10 MB and > 0.

Handle the four outcomes:
| Response | Meaning | UI |
|---|---|---|
| 201, `status: extracted` | New preview | Show the editable preview (`preview.entries`), `rejected` with reasons, `warnings` |
| 200, `is_new_upload: false` | Same file uploaded before, not yet approved | Same preview + "uploaded earlier" note |
| 201, `status: failed` | Nothing extractable | Show `error_message`; `preview.rejected` explains why |
| 409 | Already imported | "Already imported on {details.imported_at}" |

Then `POST /schedules/documents/{id}/approve { title?, entries? }`. Send `entries` if the user edited rows. The
response's `skipped_duplicates`, `rejected` and `warnings` should be shown. Approve also works for `failed`
documents when you supply `entries` (see §9).

## 8. Response-mapping rules of thumb

- **Dates/times:** plan data is local `YYYY-MM-DD` / `HH:MM` (no timezone). Compute "today" in `Asia/Kolkata`, not the
  browser zone (`Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Kolkata' })`). Audit timestamps end in `Z` (UTC).
- **Minutes:** all productivity values are minutes; format them as hours client-side. Do not recompute metrics: use
  `focus_ratio_percent`, `adherence_percent` and `planned.*` as returned.
- **Hidden items:** day views exclude cancelled items and items of inactive plans. After `DELETE /schedules/items/{id}`,
  the item disappears from `GET /schedules?date=`; keep the returned object if you want to offer "restore".
- **Week views:** `GET /schedules/week` always returns 7 DayOverviews (Monday first); `trends.series` and
  `PeriodAnalysis.measured.daily` contain only days with data, so fill the gaps for charts.
- **Chat:** render `assistant_message.content` as plain text (it may contain newlines). Use `data` for rich cards
  (schedule list, pending change). When reloading history, the same payload is in `metadata.data`.
- **Pending changes:** one pending action per user (the newest wins), TTL 15 minutes. On page load,
  `GET /assistant/actions/pending` to restore a confirmation card. Confirm or cancel with the action id; treat 409 as
  "expired or changed – ask again".
- **Ignore key order:** JSON keys are alphabetical.

## 9. Known backend behaviours to design around

| Behaviour | Frontend approach |
|---|---|
| Spreadsheets with both "Date" and "Day" columns are mis-parsed ("Day" overwrites "Date") | Parse `.xlsx`/`.csv` in the browser by header name and send the rows as `entries` on approve (the server re-validates). Use the browser result only when it yields more valid rows than the server preview. |
| AI-down chat cannot extract schedule-change details (keyword fallback has no activity/new time) | Parse schedule commands client-side and call `/assistant/schedule-update` → `/confirm`; keep the yes/no context client-side |
| `GENERAL_CHAT` / `MOTIVATION` return 503 when AI is down | Show an "AI unavailable" notice; optionally answer plan questions from `/assistant/*` endpoints |
| `preferred_language` is not used by the chatbot | Present it as a saved preference, not as a reply-language switch |
| Yes/no is handled server-side only when a pending action exists | Don't send "yes" unless a pending action is shown; otherwise it becomes general chat |
| No users API | Treat the user id as a local setting (default 1) |
| GET endpoints with side effects (slots, profile, period scores) | Safe to call repeatedly (idempotent), but avoid polling them aggressively |

## 10. Suggested integration sequence

1. Environment, `ApiService`, interceptors, error model; wire `GET /health` into a status indicator.
2. **Personal Memory / Profile:** simple CRUD; the profile is needed for greetings.
3. **My Schedule:** day/week views, manual CRUD, then the upload → preview → approve flow. This produces the data
   every other module reads.
4. **Activity Tracker:** daily view, check-ins, corrections, goals.
5. **Schedule Assistant:** now/next/today panels, propose → confirm/cancel.
6. **Productivity:** live metrics, daily report generation, weekly/monthly, trends, time wastage.
7. **Dashboard:** composes 2–6.
8. **Chatbot:** sessions, history, search, intent payload cards, yes/no confirmation, AI-outage handling.
9. **Notifications & scheduler:** polling, mark read/dismiss, settings page.
