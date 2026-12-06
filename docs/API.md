# Personal AI Assistant – REST API v1

Base URL: `http://127.0.0.1:5000/api/v1`
Postman: import [`postman_collection.json`](postman_collection.json) (77 requests with recorded example responses).
Full request/response samples: [`API_SAMPLES.md`](API_SAMPLES.md).

## Conventions

| Topic | Rule |
|---|---|
| User | Header `X-User-Id` (integer, default `1`). User 1 is auto-created on first use. No authentication yet. |
| Body | JSON (`Content-Type: application/json`), except upload (`multipart/form-data`, field `file`). |
| Dates / times | `YYYY-MM-DD`, `HH:MM` (24 h), local **Asia/Kolkata** wall-clock. Audit timestamps (`created_at`, …) are UTC with a `Z` suffix. |
| Pagination | `limit`, `offset` where supported; totals in `meta`. |

Success envelope:
```json
{ "success": true, "data": { ... }, "error": null, "meta": { "total": 10 } }
```
Error envelope:
```json
{ "success": false, "data": null, "error": { "code": "VALIDATION_ERROR", "message": "…", "details": { } } }
```

| HTTP | `error.code` | When |
|---|---|---|
| 400 | `BAD_REQUEST` | Malformed request |
| 404 | `NOT_FOUND` | Unknown id / route, or record owned by another user |
| 409 | `CONFLICT` | Duplicate import, duplicate check-in, stale/resolved pending action |
| 413 | `REQUEST_ENTITY_TOO_LARGE` | Upload over `MAX_UPLOAD_MB` |
| 422 | `VALIDATION_ERROR` | Invalid field values |
| 502/503/504 | `AI_SERVICE_ERROR`, `AI_QUOTA_EXCEEDED` | OpenAI unavailable / no credits. Most chat answers still work via DB-based fallback replies. |
| 500 | `INTERNAL_ERROR` | Unexpected (details only in server log) |

## Endpoints

### Health
| Method | Path | Description |
|---|---|---|
| GET | `/health` | DB connectivity, OpenAI configured flag, server local time |

### Module 1 – Chatbot (central interface)
| Method | Path | Description |
|---|---|---|
| POST | `/chat/messages` | `{message, session_id?}` → detects intent, routes to the module, stores both messages |
| POST | `/chat/sessions` | Create session `{title?}` |
| GET | `/chat/sessions` | List sessions (with message counts) |
| GET | `/chat/sessions/{id}/messages` | Conversation history |
| DELETE | `/chat/sessions/{id}` | Delete a session and its messages |
| GET | `/chat/history/search?q=` | Search past messages |

Chat response `data`: `session_id, intent, language (en|ta|tanglish), user_message, assistant_message, data (module payload), ai_fallback_used`.
Intents: `GENERAL_CHAT, TODAY_PLAN, CURRENT_ACTIVITY, SCHEDULE_QUERY_TIME, NEXT_ACTIVITY, TOMORROW_PLAN, WEEK_PLAN, SCHEDULE_UPDATE, ACTIVITY_CHECKIN, DAILY_GOALS, PRODUCTIVITY_REPORT, PERSONAL_MEMORY_QUERY, MEMORY_SAVE, MOTIVATION`, plus `CONFIRMATION` when a yes/no resolves a pending change.

### Module 2 – Schedule upload & management
| Method | Path | Description |
|---|---|---|
| POST | `/schedules/upload` | Upload pdf/xlsx/csv/docx → extraction preview (nothing saved yet). 201 new, 200 re-shown pending preview, 409 already imported |
| GET | `/schedules/documents` | Uploaded documents |
| GET | `/schedules/documents/{id}/preview` | Extracted entries, rejected rows with reasons, warnings |
| POST | `/schedules/documents/{id}/approve` | `{title?, entries?}` save reviewed entries (re-validated; identical existing entries skipped) |
| POST | `/schedules/documents/{id}/reject` | Reject a preview |
| GET | `/schedules/plans` · PATCH `/schedules/plans/{id}` | List plans · `{is_active}` deactivate/activate |
| GET | `/schedules/today` · `/schedules/tomorrow` · `/schedules/week?date=` | Day/week views (items tagged `past/current/upcoming`) |
| GET | `/schedules?date=` or `?start_date=&end_date=` | By date / range (max 62 days) |
| GET | `/schedules/current` · `/schedules/upcoming?limit=` · `/schedules/at?time=&date=` | Time lookups |
| POST | `/schedules/items` | Manual entry `{date, start_time, end_time, activity, notes?}` |
| GET | `/schedules/items/{id}` | Entry with full change history |
| PUT/PATCH | `/schedules/items/{id}` | `{date?, start_time?, end_time?, activity?, notes?, status?, reason?}`; original preserved, version++ |
| DELETE | `/schedules/items/{id}` | Soft cancel `{reason?}` |
| POST | `/schedules/items/{id}/restore` | Undo cancel |
| GET | `/schedules/changes?item_id=&start_date=&end_date=` | Change log |

### Module 3 – Activity tracker
| Method | Path | Description |
|---|---|---|
| POST | `/activities/goals` | `{goals: [string \| {goal, priority 1-5}], date?}` |
| GET | `/activities/goals?date=` | Goals for a day |
| PATCH / DELETE | `/activities/goals/{id}` | `{status: pending\|achieved\|partial\|not_achieved, goal?, priority?}` |
| POST | `/activities/checkins` | `{response, date?, start_time?}` → AI-classified activity (default slot = last finished hour) |
| GET | `/activities/checkins/pending` | Finished hours awaiting a response |
| GET | `/activities?date=` | Daily view: goals, activities, slots |
| GET | `/activities/history?start_date=&end_date=&category=` | History |
| GET | `/activities/missed` | Missed check-ins |
| GET | `/activities/slots?date=` | Prompt slots and their status |
| GET | `/activities/{id}` | One activity |
| PUT/PATCH | `/activities/{id}` | Correct `{category?, user_response?, description?, reason?}`; previous values kept in `revision_history` |

Categories: `productive_work, learning, distraction, break, personal_activity, unclassified, missed_checkin` (the last is system-only).

### Module 4 – Schedule assistant
| Method | Path | Description |
|---|---|---|
| GET | `/assistant/current` | Current item + next item |
| GET | `/assistant/next?limit=` | Upcoming items |
| GET | `/assistant/today` · `/assistant/tomorrow` | Plan with `completed_or_past` and `pending` lists |
| POST | `/assistant/schedule-update` | `{activity, date?, time?, new_start_time?, new_end_time?, new_date?, new_activity?, reason?, operation?: "cancel"}` → `pending_confirmation` / `ambiguous` / `not_found` |
| GET | `/assistant/actions/pending` | Current pending action (or null) |
| POST | `/assistant/actions/{id}/confirm` · `/cancel` | Apply / discard (expires after 15 min; 409 if the entry changed meanwhile) |

### Module 5 – Productivity
| Method | Path | Description |
|---|---|---|
| POST | `/productivity/reports/daily` | `{date?, include_ai?}` generate + store |
| GET | `/productivity/reports/daily?date=` | Stored report (404 if not generated) |
| GET | `/productivity/reports/daily/history` | Stored reports in range |
| GET | `/productivity/reports/daily/live?date=` | Measured metrics on the fly (no AI, not stored) |
| GET | `/productivity/weekly?date=&include_ai=` · `/productivity/monthly?…` | Period analysis |
| GET | `/productivity/plan-vs-actual?start_date=&end_date=` | Per planned item: `completed / incomplete / no_data / upcoming` |
| GET | `/productivity/trends?days=7..90` | Daily series + first-half vs second-half direction |
| GET | `/productivity/time-wastage?start_date=&end_date=` | Distraction entries by hour / weekday |

Reports always separate `measured` (computed from records) from `ai_generated` (feedback; each recommendation has `source: ai | rules`).

### Module 6 – Personal memory
| Method | Path | Description |
|---|---|---|
| GET / PUT / PATCH | `/memory/profile` | User + profile (`name, preferred_language, full_name, occupation, career_summary, bio, skills[], interests[], personal_goals[], learning_interests[], preferences{}`) |
| POST | `/memory/memories` | `{category, content, title?, importance 1-5, tags[]}` |
| GET | `/memory/memories?category=&q=&include_inactive=` | List |
| GET / PUT / PATCH / DELETE | `/memory/memories/{id}` | Read / update (incl. `is_active`) / permanently delete |

Categories: `preference, career, skill, interest, goal, learning, important_info, other`.

### Scheduler & notifications
| Method | Path | Description |
|---|---|---|
| GET | `/notifications?status=&since_id=&limit=` | Poll notifications (`meta.unread` count) |
| POST | `/notifications/{id}/read` · PATCH `/notifications/{id}` | Mark read / `{status: read\|dismissed\|unread}` |
| POST | `/notifications/read-all` | Mark all read |
| GET | `/scheduler/status` | Running flag, jobs, next run times, last reconcile |
| POST | `/scheduler/run` | Run the idempotent reconcile pass now |

Notification types: `daily_goal_prompt, hourly_checkin_prompt, missed_checkin_recovery, daily_closure, daily_report`.
