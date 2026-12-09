# Long-term Personal Memory

The assistant remembers durable facts the user shares in chat (name, location, role, company, experience,
skills, projects, learning, goals, answer preferences, decisions) in PostgreSQL, per user, across
conversations, browser refreshes and server restarts.

## Flow

```
POST /api/v1/chat/messages
  1. save user message
  2. classify intent (OpenAI, keyword fallback)
  3. memory_extraction.extract_and_store(user_id, message)
       gate     looks_like_disclosure(): first-person statements only; questions/requests/greetings skipped
       extract  OpenAI JSON (MEMORY_AI_EXTRACTION) with the user's existing keys -> rules fallback
       store    memory_service.upsert_extracted(): one ACTIVE row per (user_id, memory_key)
                same value -> unchanged | new value -> old row archived (is_active=false), new row added
  4. statement mis-classified as a query (e.g. "My goal is ...") -> answered as GENERAL_CHAT acknowledgement
  5. intent handler + context providers (relevant memories only) -> reply
  6. reply.data.memory_saved = [{id, category, title, content, memory_key, action}] -> UI badge
```

## Storage (`personal_memories`, migration `e5f2a8c1d3b9`)

| column | purpose |
|---|---|
| `memory_key` | `category:slug` fact id, e.g. `career:company`, `learning:machine_learning` |
| `confidence` | extraction confidence (0..1), facts below 0.6 are dropped |
| `source` | `user` (Personal Memory page), `chat_confirmed` ("remember that ..."), `chat_auto` (automatic) |
| `is_active` | `false` = superseded value kept as history |

Partial unique index `uq_personal_memories_user_key_active (user_id, memory_key) WHERE is_active AND memory_key IS NOT NULL`
guarantees no duplicate current facts. New categories: `personal_profile`, `project`, `decision`.

## Retrieval

* "Tell me about myself" / profile questions -> all current profile, career, skill, project, learning and goal memories.
* Topic questions ("What am I learning?", "my projects") -> that category only, plus keyword matches.
* Past-tense questions ("Where did I work before?") -> archived history of that category.
* Answer-style preferences ("simple explanations with practical examples") are added to every prompt.
* Unrelated memories are never injected.

## Settings

| env | default | |
|---|---|---|
| `MEMORY_AUTO_EXTRACT` | `true` | `false` = only explicit "remember that ..." saves |
| `MEMORY_AI_EXTRACTION` | `true` | `false` = rules only (tests use rules) |

## Deploy

Run `flask --app app db upgrade` (Render's start command already does). The migration is additive
(two nullable columns, widened CHECK constraints, one index); existing rows are untouched.
