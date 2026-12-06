# Database schema (MySQL 8, `utf8mb4`)

Managed by Flask-Migrate/Alembic (`migrations/`). Never created/dropped at app startup.
Timestamps `created_at/updated_at` are UTC; plan/activity `DATE`+`TIME` columns are Asia/Kolkata wall-clock.

```
users ─┬─< user_profiles (1:1)
       ├─< chat_sessions ─< chat_messages
       ├─< pending_actions >─ chat_sessions (nullable)
       ├─< uploaded_documents ─< schedule_plans (document_id SET NULL)
       │                           └─< schedule_items ─< schedule_changes
       ├─< daily_goals
       ├─< checkin_slots ──> activity_logs (SET NULL)
       ├─< activity_logs ──> schedule_items (SET NULL)
       ├─< daily_summaries
       ├─< productivity_scores
       ├─< personal_memories
       └─< notifications ──> checkin_slots (SET NULL)
```
All `user_id` foreign keys are `ON DELETE CASCADE`.

| Table | Purpose | Key constraints / indexes |
|---|---|---|
| `users` | Account | `email` unique; CHECK `preferred_language` |
| `user_profiles` | Structured profile (JSON lists for skills, interests, goals, learning, preferences) | `user_id` unique |
| `chat_sessions` | Conversations | idx `(user_id, last_message_at)` |
| `chat_messages` | Every user/assistant message, intent, language, metadata | CHECK role; idx `(session_id, created_at)`, `(user_id, created_at)` |
| `pending_actions` | AI-proposed changes awaiting confirmation (15 min TTL) | CHECK status; idx `(user_id, status)` |
| `uploaded_documents` | Uploaded files + extraction preview | unique `(user_id, file_hash)` → duplicate-import guard; `stored_filename` unique |
| `schedule_plans` | One imported/manual plan | idx `(user_id, start_date, end_date)` |
| `schedule_items` | `original_*` (immutable) + current revision, `version`, `status` | CHECK `end_time > start_time`; unique `(plan_id, original_date, original_start_time, original_activity)`; idx `(user_id, schedule_date, start_time)` |
| `schedule_changes` | Audit log: type, old/new values, reason, source (api/chat/system), version | idx `item_id`, `(user_id, created_at)` |
| `daily_goals` | Goals per day | CHECK status, priority 1-5; idx `(user_id, goal_date)` |
| `activity_logs` | Actual activity per interval, AI category/description/confidence, plan match, revision history | **unique `(user_id, activity_date, start_time)`** → no duplicate check-ins; CHECK category |
| `checkin_slots` | Persistent scheduler state per expected prompt | unique `(user_id, slot_date, slot_type, start_time)` |
| `daily_summaries` | Measured daily minutes per category, missed, plan adherence + separate AI feedback | unique `(user_id, summary_date)` |
| `productivity_scores` | Daily/weekly/monthly aggregates (focus ratio, adherence) | unique `(user_id, period_type, period_start)` |
| `personal_memories` | User-controlled memories | CHECK category, importance 1-5; idx `(user_id, category)` |
| `notifications` | Notification history | **unique `dedupe_key`** → no duplicate reminders across restarts |

Migration commands:
```
venv\Scripts\flask --app app db migrate -m "describe change"
venv\Scripts\flask --app app db upgrade
```
