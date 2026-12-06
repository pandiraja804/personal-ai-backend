# Frontend module → backend API mapping

All paths are relative to `/api/v1`. Status legend:
- ✅ **Available**: an API exists and returns what the feature needs.
- 🟡 **Partial**: achievable with existing APIs, but with a limitation or extra client-side work.
- ❌ **Missing**: no backend support; a backend change is required.

"Integrate now?" answers whether the Angular feature can be built **without backend changes**.

---

## Module 1 – Dashboard

No dashboard/aggregate endpoint exists. Compose the dashboard from these existing calls, in parallel.

| Feature | Status | Endpoint(s) | Notes | Integrate now? |
|---|---|---|---|---|
| Daily summary (focus, productive/learning/distraction minutes, adherence, missed check-ins) | ✅ | `GET /productivity/reports/daily/live` | Measured on the fly, no AI. A stored summary with AI feedback is `GET /productivity/reports/daily` (404 until generated). | Yes |
| Today's schedule (timeline) | ✅ | `GET /assistant/today` (adds `completed_or_past` / `pending`) or `GET /schedules/today` | Items carry `timing`. Cancelled items and paused plans are excluded. | Yes |
| Current activity | ✅ | `GET /assistant/current` | `current[]` and `next` | Yes |
| Upcoming activities | ✅ | `GET /assistant/next?limit=3` or `GET /schedules/upcoming?limit=3` | | Yes |
| Productivity overview / weekly chart | ✅ | `GET /productivity/trends?days=7` or `GET /productivity/weekly` | `trends.series` contains only days with data; fill the gaps client-side | Yes |
| Greeting / user name | ✅ | `GET /memory/profile` | `profile.full_name` or `user.name` | Yes |
| Today's goals | ✅ | `GET /activities/goals` | | Yes |
| Notifications badge | ✅ | `GET /notifications?limit=20` → `meta.unread` | Polling only | Yes |
| Single "dashboard" endpoint | ❌ | — | Not implemented (optional optimisation) | n/a |

## Module 2 – AI Chatbot

| Feature | Status | Endpoint(s) | Notes | Integrate now? |
|---|---|---|---|---|
| Send message / receive AI response | ✅ | `POST /chat/messages` | Returns both stored messages, `intent`, `language`, module `data`, `ai_fallback_used` | Yes |
| Conversation list | ✅ | `GET /chat/sessions` | Paginated, with `message_count` | Yes |
| Conversation history | ✅ | `GET /chat/sessions/{id}/messages` | Oldest first; `metadata.data` keeps the module payload | Yes |
| New conversation | ✅ | omit `session_id`, or `POST /chat/sessions` | | Yes |
| Clear / delete conversation | ✅ | `DELETE /chat/sessions/{id}` | Deletes the whole session; there is no single-message delete | Yes |
| Search past messages | ✅ | `GET /chat/history/search?q=` | ≥ 2 chars, max 20 results | Yes |
| Context & memory integration | ✅ (server-side) | — | The backend injects profile, relevant memories, the today snapshot and past messages into every AI reply automatically; nothing to send | Yes |
| Save memory from chat | ✅ | `POST /chat/messages` ("remember that …") | Saved immediately (`source: chat_confirmed`), returned in `data.memory` | Yes |
| Schedule change via chat with yes/no confirmation | 🟡 | `POST /chat/messages` + optional `/assistant/actions/*` | Works when AI intent extraction is available. With AI down, the keyword fallback cannot extract the activity or new time, so changes via chat fail. A client-side command parser calling `/assistant/schedule-update` is required for an AI-independent experience. | Yes (with client logic) |
| Motivation / focus mode | 🟡 | `POST /chat/messages` | No `mode` parameter; intent comes from the message text. `MOTIVATION` has **no fallback**, so it returns 503 when AI is down | Yes |
| Tamil / Tanglish | 🟡 | `POST /chat/messages` | Reply language is auto-detected per message; the profile's `preferred_language` is **ignored** by the chatbot | Yes (auto-detect only) |
| Graceful AI outage | 🟡 | — | General chat and motivation return 502/503/504 **after** saving the user message; schedule/report/memory intents fall back to DB answers | Yes (client must handle) |
| Streaming responses | ❌ | — | Not implemented | No |
| Rename session / edit or delete single messages | ❌ | — | Not implemented | No |

## Module 3 – My Schedule

| Feature | Status | Endpoint(s) | Notes | Integrate now? |
|---|---|---|---|---|
| Upload schedule (PDF, XLSX, CSV, DOCX) | ✅ | `POST /schedules/upload` (multipart `file`) | 10 MB limit; `.xls/.doc` not accepted | Yes |
| Extract schedule information | ✅ | (same response, `preview`) | Deterministic parser; AI fallback only when 0 valid entries | Yes |
| Review extracted activities (incl. rejected rows and reasons, overlap warnings) | ✅ | `GET /schedules/documents/{id}/preview` | `preview.entries / rejected / warnings / counts` | Yes |
| Edit entries before import | ✅ | `POST /schedules/documents/{id}/approve` with `entries` | The backend re-validates the edited list | Yes |
| Import & save | ✅ | `POST /schedules/documents/{id}/approve` | Skips identical existing entries (`skipped_duplicates`) | Yes |
| Discard a preview | ✅ | `POST /schedules/documents/{id}/reject` | | Yes |
| Duplicate-upload warning | ✅ | 409 on upload | `details: {document_id, imported_at}` | Yes |
| Excel with both "Date" and "Day" columns | 🟡 | upload + approve with `entries` | Backend limitation: "Day" overwrites "Date" → all rows rejected. Workaround: parse the sheet client-side and send `entries` on approve (approve accepts `failed` documents) | Yes (with client parsing) |
| List uploaded documents | ✅ | `GET /schedules/documents` | | Yes |
| Delete an uploaded document | ❌ | — | Not implemented | No |
| List plans | ✅ | `GET /schedules/plans` | `item_count` includes cancelled items | Yes |
| Enable / disable plan | ✅ | `PATCH /schedules/plans/{id}` `{is_active}` | | Yes |
| Delete / rename plan | ❌ | — | Not implemented (deactivate only) | No |
| Day / week / range views | ✅ | `GET /schedules?date=`, `/schedules/week?date=`, `/schedules?start_date&end_date` | Range ≤ 62 days | Yes |
| Add activity | ✅ | `POST /schedules/items` | Goes into the "Manual entries YYYY-MM" plan; returns overlap warnings | Yes |
| Edit activity / mark completed or skipped | ✅ | `PATCH /schedules/items/{id}` | Original values preserved; versioned | Yes |
| Delete activity | 🟡 | `DELETE /schedules/items/{id}` | **Soft cancel** only (restorable); no hard delete | Yes |
| Restore cancelled activity | ✅ | `POST /schedules/items/{id}/restore` | Cancelled items are hidden from day views; keep their ids client-side or use `/schedules/changes` | Yes |
| Change history | ✅ | `GET /schedules/items/{id}`, `GET /schedules/changes` | | Yes |
| Bulk edit / bulk delete | ❌ | — | Not implemented (loop over single-item calls) | Partly |

## Module 4 – Activity Tracker

| Feature | Status | Endpoint(s) | Notes | Integrate now? |
|---|---|---|---|---|
| Hourly check-in (last finished hour) | ✅ | `POST /activities/checkins` `{response}` | AI/keyword classification; 409 if already checked in | Yes |
| Check-in for a specific earlier hour | ✅ | `POST /activities/checkins` `{response, date, start_time}` | ≤ 7 days back, on the hour, inside the tracking window; replaces a `missed_checkin` | Yes |
| Hours waiting for a check-in (reminders) | ✅ | `GET /activities/checkins/pending` + `GET /notifications` | | Yes |
| Hour-by-hour timeline (completed / missed / pending) | ✅ | `GET /activities?date=` (activities + slots) + `GET /schedules?date=` for planned names | Merge slots, logs and planned items client-side | Yes |
| Correct an activity / fill in a missed hour | ✅ | `PATCH /activities/{id}` | Revision history kept | Yes |
| Activity history | ✅ | `GET /activities/history` | Filters: date range, category; paginated | Yes |
| Missed check-ins list | ✅ | `GET /activities/missed` | | Yes |
| Planned vs actual | ✅ | `GET /productivity/plan-vs-actual` or `live.plan_vs_actual` | | Yes |
| Daily goals (create / list / status / priority / delete) | ✅ | `/activities/goals` (POST, GET), `/activities/goals/{id}` (PATCH, DELETE) | Max 10 per day | Yes |
| Today's progress | 🟡 | `GET /activities` (slot statuses) + `GET /productivity/reports/daily/live` | No single "progress %" field; the check-in rate is a client-side count of slots | Yes |
| Delete an activity log | ❌ | — | Not implemented (correct it instead) | No |

## Module 5 – Schedule Assistant

| Feature | Status | Endpoint(s) | Notes | Integrate now? |
|---|---|---|---|---|
| Ask questions about the schedule | ✅ | `POST /chat/messages` (TODAY/TOMORROW/WEEK/CURRENT/NEXT/AT-TIME intents) | Answers come from the DB and work without AI (fallback text) | Yes |
| Now / next / today / tomorrow panels | ✅ | `GET /assistant/current`, `/assistant/next`, `/assistant/today`, `/assistant/tomorrow` | | Yes |
| Request a schedule change (structured) | ✅ | `POST /assistant/schedule-update` | Results: `pending_confirmation`, `ambiguous`, `not_found`, `no_changes` | Yes |
| Request a change in natural language | 🟡 | `POST /chat/messages` | Depends on AI intent extraction (see Module 2) | Yes (with client logic) |
| Confirmation before applying | ✅ | `GET /assistant/actions/pending`, `POST /assistant/actions/{id}/confirm`, `…/cancel` | 15-minute TTL; 409 if stale | Yes |
| Updated schedule after confirmation | ✅ | Confirm response `item` + refetch `GET /assistant/today` | | Yes |
| Overlap / conflict warning | ✅ | `warnings` in the proposal and confirm responses | Informational; the other item is never changed | Yes |
| Propose adding a new entry | ❌ | — | The assistant proposes only update/cancel; use `POST /schedules/items` directly | Partly |
| Schedule suggestions / optimisation | ❌ | — | No suggestion endpoint; only free-form AI chat (`GENERAL_CHAT`) | No |

## Module 6 – Productivity

| Feature | Status | Endpoint(s) | Notes | Integrate now? |
|---|---|---|---|---|
| Daily analytics | ✅ | `GET /productivity/reports/daily/live` | | Yes |
| Daily summary (stored, with AI feedback and recommendations) | ✅ | `POST` / `GET /productivity/reports/daily` | Generation never fails because of AI (rule fallback) | Yes |
| Daily report history | ✅ | `GET /productivity/reports/daily/history` | | Yes |
| Weekly analytics | ✅ | `GET /productivity/weekly` | Monday–Sunday | Yes |
| Monthly analytics | ✅ | `GET /productivity/monthly` | | Yes |
| Focus score | ✅ | `focus_ratio_percent` (live / weekly / monthly / trends) | There is no other "productivity score"; this is it | Yes |
| Productive / learning / distraction time | ✅ | `minutes.productive_work / learning / distraction` | Minutes; convert to hours client-side | Yes |
| Activity breakdown | ✅ | `minutes` object (6 categories) | | Yes |
| Schedule adherence | ✅ | `adherence_percent` | null when nothing is measurable | Yes |
| Completed / missed activities | ✅ | `planned.completed / incomplete / no_data`, `missed_checkins` | | Yes |
| Trends | ✅ | `GET /productivity/trends?days=7..90` | | Yes |
| Distraction patterns | ✅ | `GET /productivity/time-wastage` | Counts by hour/weekday | Yes |
| Personalised suggestions | ✅ | `ai_generated.recommendations` | `source: ai | rules` | Yes |
| Stored period scores (`productivity_scores`) | ❌ | — | Written but no read endpoint | No (use weekly/monthly) |

## Module 7 – Personal Memory

| Feature | Status | Endpoint(s) | Notes | Integrate now? |
|---|---|---|---|---|
| Create memory | ✅ | `POST /memory/memories` | An identical active content returns the existing memory | Yes |
| List memories | ✅ | `GET /memory/memories` | No pagination | Yes |
| Search memories | ✅ | `GET /memory/memories?q=` | Title/content substring | Yes |
| Filter by category | ✅ | `GET /memory/memories?category=` | | Yes |
| Update memory | ✅ | `PATCH /memory/memories/{id}` | | Yes |
| Delete memory | ✅ | `DELETE /memory/memories/{id}` | Permanent | Yes |
| Archive / unarchive | ✅ | `PATCH /memory/memories/{id}` `{is_active:false/true}` + `?include_inactive=true` to list them | | Yes |
| Memory categories list | 🟡 | — | Fixed set (`preference, career, skill, interest, goal, learning, important_info, other`); no endpoint, so hard-code it | Yes |
| Profile (name, occupation, bio, career, skills, interests, goals, learning interests) | ✅ | `GET` / `PUT` / `PATCH /memory/profile` | Lists replace the stored lists | Yes |
| Preferences (key/value) | ✅ | `preferences` object in the profile | Replaces the whole object | Yes |
| Reply language preference | 🟡 | `preferred_language` in the profile | Stored but **not used** by the chatbot | Partly |
| Memory used in chatbot | ✅ (server-side) | — | Relevant memories are injected automatically | Yes |

## Settings / cross-cutting

| Feature | Status | Endpoint(s) | Integrate now? |
|---|---|---|---|
| Backend health / AI configured | ✅ | `GET /health` | Yes |
| Scheduler status / manual catch-up | ✅ | `GET /scheduler/status`, `POST /scheduler/run` | Yes |
| Notifications list / read / dismiss / read-all | ✅ | `/notifications*` | Yes |
| Login / logout / register / user switching | ❌ | — (only the `X-User-Id` header) | No (header-based only) |

---

## Counts

- **73** method+path endpoints (58 distinct paths; PUT and PATCH share a handler on 4 paths → 69 distinct operations).
- By area: health 1 · chat 6 · schedules 21 · activities 13 · assistant 8 · productivity 9 · memory 9 ·
  notifications/scheduler 6.
- **All 73 can be integrated now** without backend changes.
- Missing backend functionality (❌ above): authentication/users, a dashboard aggregate, chat streaming and session
  rename, document/plan deletion, hard delete of items and activity logs, assistant-proposed creation and schedule
  suggestions, reading stored `productivity_scores`, push notifications.
