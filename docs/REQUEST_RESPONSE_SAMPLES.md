# Request & response samples (captured)

Captured on 2026-12-03 15:31 IST by calling the **running backend** (unmodified code) against its test database `personal_ai_assistant_test`, header `X-User-Id: 1`.

- Every response below is real output. Arrays longer than 2 items are shortened to 2 items plus a `"... N more"` marker; strings over 400 characters are cut with `…`.
- The OpenAI account had **no quota** at capture time, so AI-dependent paths show the real fallback behaviour (`ai_fallback_used: true`, keyword intent detection, rule-based recommendations, 503 `AI_QUOTA_EXCEEDED` for general chat). With a working key, `assistant_message.content` is AI-written and `metadata.intent_source` is `ai`, but **the response structure is identical**.
- JSON keys appear alphabetically because Flask 3.1 sorts them (see API_DOCUMENTATION.md §1).
- IDs and timestamps differ per run.


## Health

### Health check

`GET /api/v1/health`

Response `200`:
```json
{
  "data": {
    "database": "connected",
    "openai_configured": true,
    "server_time_local": "2026-12-03T15:31:28+05:30",
    "status": "ok",
    "timezone": "Asia/Kolkata"
  },
  "error": null,
  "success": true
}
```


## Module 6 – Profile & memory

### Get profile

`GET /api/v1/memory/profile`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": {
    "profile": {
      "bio": "Builds personal productivity tools.",
      "career_summary": null,
      "full_name": null,
      "interests": [],
      "learning_interests": [
        "AI agents",
        "RAG"
      ],
      "occupation": "Full-stack developer",
      "personal_goals": [
        "Become an AI engineer"
      ],
      "preferences": {
        "focus_time": "morning"
      },
      "skills": [
        "Python",
        "Angular",
        "... 1 more"
      ],
      "updated_at": "2026-12-03T10:00:19Z",
      "user_id": 1
    },
    "user": {
      "created_at": "2026-12-03T06:51:13Z",
      "email": null,
      "id": 1,
      "is_active": true,
      "name": "Raja",
      "preferred_language": "auto",
      "timezone": "Asia/Kolkata"
    }
  },
  "error": null,
  "success": true
}
```

### Update profile (PUT)

`PUT /api/v1/memory/profile`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "name": "Raja",
  "preferred_language": "auto",
  "occupation": "Full-stack developer",
  "skills": [
    "Python",
    "Angular",
    "MySQL"
  ],
  "learning_interests": [
    "AI agents",
    "RAG"
  ],
  "personal_goals": [
    "Become an AI engineer"
  ],
  "preferences": {
    "focus_time": "morning"
  }
}
```

Response `200`:
```json
{
  "data": {
    "profile": {
      "bio": "Builds personal productivity tools.",
      "career_summary": null,
      "full_name": null,
      "interests": [],
      "learning_interests": [
        "AI agents",
        "RAG"
      ],
      "occupation": "Full-stack developer",
      "personal_goals": [
        "Become an AI engineer"
      ],
      "preferences": {
        "focus_time": "morning"
      },
      "skills": [
        "Python",
        "Angular",
        "... 1 more"
      ],
      "updated_at": "2026-12-03T10:00:19Z",
      "user_id": 1
    },
    "user": {
      "created_at": "2026-12-03T06:51:13Z",
      "email": null,
      "id": 1,
      "is_active": true,
      "name": "Raja",
      "preferred_language": "auto",
      "timezone": "Asia/Kolkata"
    }
  },
  "error": null,
  "success": true
}
```

### Update profile (PATCH, partial)

`PATCH /api/v1/memory/profile`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "bio": "Builds personal productivity tools."
}
```

Response `200`:
```json
{
  "data": {
    "profile": {
      "bio": "Builds personal productivity tools.",
      "career_summary": null,
      "full_name": null,
      "interests": [],
      "learning_interests": [
        "AI agents",
        "RAG"
      ],
      "occupation": "Full-stack developer",
      "personal_goals": [
        "Become an AI engineer"
      ],
      "preferences": {
        "focus_time": "morning"
      },
      "skills": [
        "Python",
        "Angular",
        "... 1 more"
      ],
      "updated_at": "2026-12-03T10:00:19Z",
      "user_id": 1
    },
    "user": {
      "created_at": "2026-12-03T06:51:13Z",
      "email": null,
      "id": 1,
      "is_active": true,
      "name": "Raja",
      "preferred_language": "auto",
      "timezone": "Asia/Kolkata"
    }
  },
  "error": null,
  "success": true
}
```

### Update profile – validation error

`PATCH /api/v1/memory/profile`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "preferred_language": "fr"
}
```

Response `422`:
```json
{
  "data": null,
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "'preferred_language' must be one of en, ta, auto."
  },
  "success": false
}
```

### Create memory

`POST /api/v1/memory/memories`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "category": "goal",
  "title": "AWS certification 9c4e",
  "content": "Wants to pass AWS Solutions Architect by June (9c4e)",
  "importance": 5,
  "tags": [
    "career",
    "cloud"
  ]
}
```

Response `201`:
```json
{
  "data": {
    "category": "goal",
    "content": "Wants to pass AWS Solutions Architect by June (9c4e)",
    "created_at": "2026-12-03T10:01:28Z",
    "id": 4,
    "importance": 5,
    "is_active": true,
    "source": "user",
    "tags": [
      "career",
      "cloud"
    ],
    "title": "AWS certification 9c4e",
    "updated_at": "2026-12-03T10:01:28Z"
  },
  "error": null,
  "success": true
}
```

### Create memory – validation error

`POST /api/v1/memory/memories`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "category": "hobby",
  "content": "x"
}
```

Response `422`:
```json
{
  "data": null,
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "'category' must be one of preference, career, skill, interest, goal, learning, important_info, other."
  },
  "success": false
}
```

### List memories

`GET /api/v1/memory/memories`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": [
    {
      "category": "goal",
      "content": "Wants to pass AWS Solutions Architect by June (9c4e)",
      "created_at": "2026-12-03T10:01:28Z",
      "id": 4,
      "importance": 5,
      "is_active": true,
      "source": "user",
      "tags": [
        "career",
        "cloud"
      ],
      "title": "AWS certification 9c4e",
      "updated_at": "2026-12-03T10:01:28Z"
    },
    {
      "category": "other",
      "content": "I prefer studying in the morning (88f5)",
      "created_at": "2026-12-03T10:01:01Z",
      "id": 3,
      "importance": 3,
      "is_active": true,
      "source": "chat_confirmed",
      "tags": [],
      "title": "I prefer studying in the morning (88f5)",
      "updated_at": "2026-12-03T10:01:01Z"
    }
  ],
  "error": null,
  "success": true
}
```

### Search memories

`GET /api/v1/memory/memories?q=AWS`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": [
    {
      "category": "goal",
      "content": "Wants to pass AWS Solutions Architect by June (9c4e)",
      "created_at": "2026-12-03T10:01:28Z",
      "id": 4,
      "importance": 5,
      "is_active": true,
      "source": "user",
      "tags": [
        "career",
        "cloud"
      ],
      "title": "AWS certification 9c4e",
      "updated_at": "2026-12-03T10:01:28Z"
    }
  ],
  "error": null,
  "success": true
}
```

### Filter memories by category

`GET /api/v1/memory/memories?category=goal`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": [
    {
      "category": "goal",
      "content": "Wants to pass AWS Solutions Architect by June (9c4e)",
      "created_at": "2026-12-03T10:01:28Z",
      "id": 4,
      "importance": 5,
      "is_active": true,
      "source": "user",
      "tags": [
        "career",
        "cloud"
      ],
      "title": "AWS certification 9c4e",
      "updated_at": "2026-12-03T10:01:28Z"
    }
  ],
  "error": null,
  "success": true
}
```

### Get memory

`GET /api/v1/memory/memories/4`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": {
    "category": "goal",
    "content": "Wants to pass AWS Solutions Architect by June (9c4e)",
    "created_at": "2026-12-03T10:01:28Z",
    "id": 4,
    "importance": 5,
    "is_active": true,
    "source": "user",
    "tags": [
      "career",
      "cloud"
    ],
    "title": "AWS certification 9c4e",
    "updated_at": "2026-12-03T10:01:28Z"
  },
  "error": null,
  "success": true
}
```

### Update memory (PUT)

`PUT /api/v1/memory/memories/4`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "importance": 4,
  "tags": [
    "career"
  ]
}
```

Response `200`:
```json
{
  "data": {
    "category": "goal",
    "content": "Wants to pass AWS Solutions Architect by June (9c4e)",
    "created_at": "2026-12-03T10:01:28Z",
    "id": 4,
    "importance": 4,
    "is_active": true,
    "source": "user",
    "tags": [
      "career"
    ],
    "title": "AWS certification 9c4e",
    "updated_at": "2026-12-03T10:01:28Z"
  },
  "error": null,
  "success": true
}
```

### Archive memory (PATCH is_active=false)

`PATCH /api/v1/memory/memories/4`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "is_active": false
}
```

Response `200`:
```json
{
  "data": {
    "category": "goal",
    "content": "Wants to pass AWS Solutions Architect by June (9c4e)",
    "created_at": "2026-12-03T10:01:28Z",
    "id": 4,
    "importance": 4,
    "is_active": false,
    "source": "user",
    "tags": [
      "career"
    ],
    "title": "AWS certification 9c4e",
    "updated_at": "2026-12-03T10:01:28Z"
  },
  "error": null,
  "success": true
}
```

### List including archived

`GET /api/v1/memory/memories?include_inactive=true&q=AWS`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": [
    {
      "category": "goal",
      "content": "Wants to pass AWS Solutions Architect by June (9c4e)",
      "created_at": "2026-12-03T10:01:28Z",
      "id": 4,
      "importance": 4,
      "is_active": false,
      "source": "user",
      "tags": [
        "career"
      ],
      "title": "AWS certification 9c4e",
      "updated_at": "2026-12-03T10:01:28Z"
    }
  ],
  "error": null,
  "success": true
}
```

### Update memory – nothing to update

`PATCH /api/v1/memory/memories/4`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "unknown": 1
}
```

Response `422`:
```json
{
  "data": null,
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "No valid fields to update."
  },
  "success": false
}
```

### Delete memory

`DELETE /api/v1/memory/memories/4`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": {
    "deleted": 4
  },
  "error": null,
  "success": true
}
```

### Get deleted memory → 404

`GET /api/v1/memory/memories/4`

Headers: `X-User-Id: 1`

Response `404`:
```json
{
  "data": null,
  "error": {
    "code": "NOT_FOUND",
    "message": "Memory 4 not found."
  },
  "success": false
}
```


## Module 2 – Schedule upload & management

### Upload schedule (CSV)

`POST /api/v1/schedules/upload`

Headers: `X-User-Id: 1` · `Content-Type: multipart/form-data`

Multipart field `file` = `week_9c4e.csv`:
```
Date,Start Time,End Time,Activity
2026-12-04,09:00,10:00,Angular Development 9c4e
2026-12-04,10:00,11:00,API Integration 9c4e
2026-12-04,14:00,15:00,Python Learning 9c4e
2026-12-05,09:00,11:00,Sprint planning 9c4e
```

Response `201`:
```json
{
  "data": {
    "created_at": "2026-12-03T10:01:29Z",
    "error_message": null,
    "extraction_method": "parser",
    "file_size": 214,
    "file_type": "csv",
    "id": 8,
    "is_new_upload": true,
    "original_filename": "week_9c4e.csv",
    "preview": {
      "counts": {
        "rejected": 0,
        "valid": 4
      },
      "date_range": {
        "end": "2026-12-05",
        "start": "2026-12-04"
      },
      "entries": [
        {
          "activity": "Angular Development 9c4e",
          "date": "2026-12-04",
          "end_time": "10:00",
          "notes": null,
          "start_time": "09:00"
        },
        {
          "activity": "API Integration 9c4e",
          "date": "2026-12-04",
          "end_time": "11:00",
          "notes": null,
          "start_time": "10:00"
        },
        "... 2 more"
      ],
      "method": "parser",
      "rejected": [],
      "warnings": []
    },
    "status": "extracted"
  },
  "error": null,
  "success": true
}
```

### Upload the same file again before approving (re-shown preview)

`POST /api/v1/schedules/upload`

Headers: `X-User-Id: 1` · `Content-Type: multipart/form-data`

Response `200`:
```json
{
  "data": {
    "created_at": "2026-12-03T10:01:29Z",
    "error_message": null,
    "extraction_method": "parser",
    "file_size": 214,
    "file_type": "csv",
    "id": 8,
    "is_new_upload": false,
    "original_filename": "week_9c4e.csv",
    "preview": {
      "counts": {
        "rejected": 0,
        "valid": 4
      },
      "date_range": {
        "end": "2026-12-05",
        "start": "2026-12-04"
      },
      "entries": [
        {
          "activity": "Angular Development 9c4e",
          "date": "2026-12-04",
          "end_time": "10:00",
          "notes": null,
          "start_time": "09:00"
        },
        {
          "activity": "API Integration 9c4e",
          "date": "2026-12-04",
          "end_time": "11:00",
          "notes": null,
          "start_time": "10:00"
        },
        "... 2 more"
      ],
      "method": "parser",
      "rejected": [],
      "warnings": []
    },
    "status": "extracted"
  },
  "error": null,
  "success": true
}
```

### Preview extracted schedule

`GET /api/v1/schedules/documents/8/preview`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": {
    "created_at": "2026-12-03T10:01:29Z",
    "error_message": null,
    "extraction_method": "parser",
    "file_size": 214,
    "file_type": "csv",
    "id": 8,
    "original_filename": "week_9c4e.csv",
    "preview": {
      "counts": {
        "rejected": 0,
        "valid": 4
      },
      "date_range": {
        "end": "2026-12-05",
        "start": "2026-12-04"
      },
      "entries": [
        {
          "activity": "Angular Development 9c4e",
          "date": "2026-12-04",
          "end_time": "10:00",
          "notes": null,
          "start_time": "09:00"
        },
        {
          "activity": "API Integration 9c4e",
          "date": "2026-12-04",
          "end_time": "11:00",
          "notes": null,
          "start_time": "10:00"
        },
        "... 2 more"
      ],
      "method": "parser",
      "rejected": [],
      "warnings": []
    },
    "status": "extracted"
  },
  "error": null,
  "success": true
}
```

### List uploaded documents

`GET /api/v1/schedules/documents`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": [
    {
      "created_at": "2026-12-03T10:01:29Z",
      "error_message": null,
      "extraction_method": "parser",
      "file_size": 214,
      "file_type": "csv",
      "id": 8,
      "original_filename": "week_9c4e.csv",
      "status": "extracted"
    },
    {
      "created_at": "2026-12-03T10:00:35Z",
      "error_message": "No valid schedule entries could be extracted.",
      "extraction_method": "parser",
      "file_size": 97,
      "file_type": "csv",
      "id": 7,
      "original_filename": "with_day_88f5.csv",
      "status": "rejected"
    },
    "... 6 more"
  ],
  "error": null,
  "success": true
}
```

### Approve & save (optional edited entries)

`POST /api/v1/schedules/documents/8/approve`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "title": "December plan 9c4e",
  "entries": [
    {
      "activity": "Angular Development 9c4e",
      "date": "2026-12-04",
      "end_time": "10:00",
      "notes": null,
      "start_time": "09:00"
    },
    {
      "activity": "API Integration 9c4e",
      "date": "2026-12-04",
      "end_time": "11:00",
      "notes": null,
      "start_time": "10:00"
    },
    {
      "activity": "Python Learning 9c4e",
      "date": "2026-12-04",
      "end_time": "15:00",
      "notes": null,
      "start_time": "14:00"
    },
    {
      "activity": "Sprint planning 9c4e",
      "date": "2026-12-05",
      "end_time": "11:00",
      "notes": null,
      "start_time": "09:00"
    }
  ]
}
```

Response `201`:
```json
{
  "data": {
    "plan": {
      "created_at": "2026-12-03T10:01:29Z",
      "document_id": 8,
      "end_date": "2026-12-05",
      "id": 7,
      "is_active": true,
      "item_count": 4,
      "source": "upload",
      "start_date": "2026-12-04",
      "title": "December plan 9c4e"
    },
    "rejected": [],
    "saved": 4,
    "skipped_duplicates": [],
    "warnings": []
  },
  "error": null,
  "success": true
}
```

### Upload an already imported file → 409

`POST /api/v1/schedules/upload`

Headers: `X-User-Id: 1` · `Content-Type: multipart/form-data`

Response `409`:
```json
{
  "data": null,
  "error": {
    "code": "CONFLICT",
    "details": {
      "document_id": 8,
      "imported_at": "2026-12-03T10:01:29Z"
    },
    "message": "This schedule document was already imported."
  },
  "success": false
}
```

### Known limitation: table with both Date and Day columns

`POST /api/v1/schedules/upload`

Headers: `X-User-Id: 1` · `Content-Type: multipart/form-data`

The parser maps both `Date` and `Day` to the date field; the later `Day` column wins, so every row is rejected and the document status is `failed`.
```
Date,Day,Start Time,End Time,Activity
2026-12-04,Friday,09:00 AM,10:00 AM,HMIS project work 9c4e
```

Response `201`:
```json
{
  "data": {
    "created_at": "2026-12-03T10:01:29Z",
    "error_message": "No valid schedule entries could be extracted.",
    "extraction_method": "parser",
    "file_size": 97,
    "file_type": "csv",
    "id": 9,
    "is_new_upload": true,
    "original_filename": "with_day_9c4e.csv",
    "preview": {
      "counts": {
        "rejected": 1,
        "valid": 0
      },
      "date_range": null,
      "entries": [],
      "method": "parser",
      "rejected": [
        {
          "entry": {
            "activity": "HMIS project work 9c4e",
            "date": "Friday",
            "end_time": "10:00 AM",
            "notes": null,
            "start_time": "09:00 AM"
          },
          "reason": "Invalid date 'Friday'",
          "row": 1
        }
      ],
      "warnings": [
        "AI-assisted extraction unavailable: AI service quota exhausted. Please check the OpenAI account billing."
      ]
    },
    "status": "failed"
  },
  "error": null,
  "success": true
}
```

### Reject a document

`POST /api/v1/schedules/documents/9/reject`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": {
    "created_at": "2026-12-03T10:01:29Z",
    "error_message": "No valid schedule entries could be extracted.",
    "extraction_method": "parser",
    "file_size": 97,
    "file_type": "csv",
    "id": 9,
    "original_filename": "with_day_9c4e.csv",
    "status": "rejected"
  },
  "error": null,
  "success": true
}
```

### Upload unsupported type → 422

`POST /api/v1/schedules/upload`

Headers: `X-User-Id: 1` · `Content-Type: multipart/form-data`

Response `422`:
```json
{
  "data": null,
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Unsupported file type. Allowed: pdf, xlsx, csv, docx."
  },
  "success": false
}
```

### Upload larger than MAX_UPLOAD_MB → 413

`POST /api/v1/schedules/upload`

Headers: `X-User-Id: 1` · `Content-Type: multipart/form-data`

Body is an 11 MB file (limit 10 MB).

Response `413`:
```json
{
  "data": null,
  "error": {
    "code": "REQUEST_ENTITY_TOO_LARGE",
    "message": "The data value transmitted exceeds the capacity limit."
  },
  "success": false
}
```

### List plans

`GET /api/v1/schedules/plans`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": [
    {
      "created_at": "2026-12-03T09:38:43Z",
      "document_id": 1,
      "end_date": "2026-12-13",
      "id": 2,
      "is_active": true,
      "item_count": 1,
      "source": "upload",
      "start_date": "2026-12-13",
      "title": "Personal_AI_Weekly_Schedule_07-13_Dec_2026"
    },
    {
      "created_at": "2026-12-03T09:42:23Z",
      "document_id": 3,
      "end_date": "2026-12-13",
      "id": 4,
      "is_active": true,
      "item_count": 0,
      "source": "upload",
      "start_date": "2026-12-07",
      "title": "weekly_simple"
    },
    "... 5 more"
  ],
  "error": null,
  "success": true
}
```

### Deactivate plan

`PATCH /api/v1/schedules/plans/7`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "is_active": false
}
```

Response `200`:
```json
{
  "data": {
    "created_at": "2026-12-03T10:01:29Z",
    "document_id": 8,
    "end_date": "2026-12-05",
    "id": 7,
    "is_active": false,
    "source": "upload",
    "start_date": "2026-12-04",
    "title": "December plan 9c4e"
  },
  "error": null,
  "success": true
}
```

### Activate plan

`PATCH /api/v1/schedules/plans/7`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "is_active": true
}
```

Response `200`:
```json
{
  "data": {
    "created_at": "2026-12-03T10:01:29Z",
    "document_id": 8,
    "end_date": "2026-12-05",
    "id": 7,
    "is_active": true,
    "source": "upload",
    "start_date": "2026-12-04",
    "title": "December plan 9c4e"
  },
  "error": null,
  "success": true
}
```

### Plan – validation error

`PATCH /api/v1/schedules/plans/7`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "is_active": "yes"
}
```

Response `422`:
```json
{
  "data": null,
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "'is_active' (boolean) is required."
  },
  "success": false
}
```

### Today's schedule

`GET /api/v1/schedules/today`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": {
    "date": "2026-12-03",
    "has_schedule": true,
    "items": [
      {
        "activity": "Tea break",
        "date": "2026-12-03",
        "end_time": "20:17",
        "id": 9,
        "is_revised": false,
        "notes": null,
        "original": {
          "activity": "Tea break",
          "date": "2026-12-03",
          "end_time": "20:17",
          "start_time": "20:02"
        },
        "plan_id": 1,
        "start_time": "20:02",
        "status": "planned",
        "timing": "upcoming",
        "version": 1
      },
      {
        "activity": "Study session",
        "date": "2026-12-03",
        "end_time": "21:32",
        "id": 7,
        "is_revised": true,
        "notes": null,
        "original": {
          "activity": "Study session",
          "date": "2026-12-03",
          "end_time": "23:02",
          "start_time": "21:02"
        },
        "plan_id": 1,
        "start_time": "21:02",
        "status": "planned",
        "timing": "upcoming",
        "version": 3
      }
    ],
    "weekday": "Thursday"
  },
  "error": null,
  "success": true
}
```

### Tomorrow's schedule

`GET /api/v1/schedules/tomorrow`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": {
    "date": "2026-12-04",
    "has_schedule": true,
    "items": [
      {
        "activity": "Angular Development fd1c",
        "date": "2026-12-04",
        "end_time": "10:00",
        "id": 46,
        "is_revised": false,
        "notes": null,
        "original": {
          "activity": "Angular Development fd1c",
          "date": "2026-12-04",
          "end_time": "10:00",
          "start_time": "09:00"
        },
        "plan_id": 5,
        "start_time": "09:00",
        "status": "planned",
        "timing": "upcoming",
        "version": 1
      },
      {
        "activity": "Angular Development 88f5",
        "date": "2026-12-04",
        "end_time": "10:00",
        "id": 50,
        "is_revised": false,
        "notes": null,
        "original": {
          "activity": "Angular Development 88f5",
          "date": "2026-12-04",
          "end_time": "10:00",
          "start_time": "09:00"
        },
        "plan_id": 6,
        "start_time": "09:00",
        "status": "planned",
        "timing": "upcoming",
        "version": 1
      },
      "... 8 more"
    ],
    "weekday": "Friday"
  },
  "error": null,
  "success": true
}
```

### This week's schedule

`GET /api/v1/schedules/week?date=2026-12-04`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": [
    {
      "date": "2026-11-30",
      "has_schedule": false,
      "items": [],
      "weekday": "Monday"
    },
    {
      "date": "2026-12-01",
      "has_schedule": false,
      "items": [],
      "weekday": "Tuesday"
    },
    "... 5 more"
  ],
  "error": null,
  "meta": {
    "end_date": "2026-12-06",
    "start_date": "2026-11-30"
  },
  "success": true
}
```

### Schedule by date

`GET /api/v1/schedules?date=2026-12-04`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": {
    "date": "2026-12-04",
    "has_schedule": true,
    "items": [
      {
        "activity": "Angular Development fd1c",
        "date": "2026-12-04",
        "end_time": "10:00",
        "id": 46,
        "is_revised": false,
        "notes": null,
        "original": {
          "activity": "Angular Development fd1c",
          "date": "2026-12-04",
          "end_time": "10:00",
          "start_time": "09:00"
        },
        "plan_id": 5,
        "start_time": "09:00",
        "status": "planned",
        "timing": "upcoming",
        "version": 1
      },
      {
        "activity": "Angular Development 88f5",
        "date": "2026-12-04",
        "end_time": "10:00",
        "id": 50,
        "is_revised": false,
        "notes": null,
        "original": {
          "activity": "Angular Development 88f5",
          "date": "2026-12-04",
          "end_time": "10:00",
          "start_time": "09:00"
        },
        "plan_id": 6,
        "start_time": "09:00",
        "status": "planned",
        "timing": "upcoming",
        "version": 1
      },
      "... 8 more"
    ],
    "weekday": "Friday"
  },
  "error": null,
  "success": true
}
```

### Schedule by date range

`GET /api/v1/schedules?start_date=2026-12-03&end_date=2026-12-05`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": [
    {
      "activity": "Tea break",
      "date": "2026-12-03",
      "end_time": "20:17",
      "id": 9,
      "is_revised": false,
      "notes": null,
      "original": {
        "activity": "Tea break",
        "date": "2026-12-03",
        "end_time": "20:17",
        "start_time": "20:02"
      },
      "plan_id": 1,
      "start_time": "20:02",
      "status": "planned",
      "version": 1
    },
    {
      "activity": "Study session",
      "date": "2026-12-03",
      "end_time": "21:32",
      "id": 7,
      "is_revised": true,
      "notes": null,
      "original": {
        "activity": "Study session",
        "date": "2026-12-03",
        "end_time": "23:02",
        "start_time": "21:02"
      },
      "plan_id": 1,
      "start_time": "21:02",
      "status": "planned",
      "version": 3
    },
    "... 13 more"
  ],
  "error": null,
  "meta": {
    "count": 15,
    "end_date": "2026-12-05",
    "start_date": "2026-12-03"
  },
  "success": true
}
```

### Schedule without parameters → 422

`GET /api/v1/schedules`

Headers: `X-User-Id: 1`

Response `422`:
```json
{
  "data": null,
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Provide 'date' or both 'start_date' and 'end_date'."
  },
  "success": false
}
```

### Current scheduled activity

`GET /api/v1/schedules/current`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": {
    "current": [],
    "now": "2026-12-03T15:31+05:30"
  },
  "error": null,
  "success": true
}
```

### Upcoming activities

`GET /api/v1/schedules/upcoming?limit=2`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": [
    {
      "activity": "Tea break",
      "date": "2026-12-03",
      "end_time": "20:17",
      "id": 9,
      "is_revised": false,
      "notes": null,
      "original": {
        "activity": "Tea break",
        "date": "2026-12-03",
        "end_time": "20:17",
        "start_time": "20:02"
      },
      "plan_id": 1,
      "start_time": "20:02",
      "status": "planned",
      "version": 1
    },
    {
      "activity": "Study session",
      "date": "2026-12-03",
      "end_time": "21:32",
      "id": 7,
      "is_revised": true,
      "notes": null,
      "original": {
        "activity": "Study session",
        "date": "2026-12-03",
        "end_time": "23:02",
        "start_time": "21:02"
      },
      "plan_id": 1,
      "start_time": "21:02",
      "status": "planned",
      "version": 3
    }
  ],
  "error": null,
  "success": true
}
```

### What is scheduled at a time

`GET /api/v1/schedules/at?date=2026-12-04&time=9:30%20AM`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": {
    "date": "2026-12-04",
    "items": [
      {
        "activity": "Angular Development fd1c",
        "date": "2026-12-04",
        "end_time": "10:00",
        "id": 46,
        "is_revised": false,
        "notes": null,
        "original": {
          "activity": "Angular Development fd1c",
          "date": "2026-12-04",
          "end_time": "10:00",
          "start_time": "09:00"
        },
        "plan_id": 5,
        "start_time": "09:00",
        "status": "planned",
        "version": 1
      },
      {
        "activity": "Angular Development 88f5",
        "date": "2026-12-04",
        "end_time": "10:00",
        "id": 50,
        "is_revised": false,
        "notes": null,
        "original": {
          "activity": "Angular Development 88f5",
          "date": "2026-12-04",
          "end_time": "10:00",
          "start_time": "09:00"
        },
        "plan_id": 6,
        "start_time": "09:00",
        "status": "planned",
        "version": 1
      },
      "... 1 more"
    ],
    "time": "09:30"
  },
  "error": null,
  "success": true
}
```

### At time – missing time → 422

`GET /api/v1/schedules/at`

Headers: `X-User-Id: 1`

Response `422`:
```json
{
  "data": null,
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "'time' query parameter is required (HH:MM)."
  },
  "success": false
}
```

### Create manual entry

`POST /api/v1/schedules/items`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "date": "2026-12-04",
  "start_time": "18:00",
  "end_time": "19:00",
  "activity": "Gym 9c4e",
  "notes": "Leg day"
}
```

Response `201`:
```json
{
  "data": {
    "item": {
      "activity": "Gym 9c4e",
      "date": "2026-12-04",
      "end_time": "19:00",
      "id": 59,
      "is_revised": false,
      "notes": "Leg day",
      "original": {
        "activity": "Gym 9c4e",
        "date": "2026-12-04",
        "end_time": "19:00",
        "start_time": "18:00"
      },
      "plan_id": 1,
      "start_time": "18:00",
      "status": "planned",
      "version": 1
    },
    "warnings": [
      "Overlaps 'Gym 88f5' (18:30-19:30)"
    ]
  },
  "error": null,
  "success": true
}
```

### Create identical entry → 409

`POST /api/v1/schedules/items`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "date": "2026-12-04",
  "start_time": "18:00",
  "end_time": "19:00",
  "activity": "Gym 9c4e"
}
```

Response `409`:
```json
{
  "data": null,
  "error": {
    "code": "CONFLICT",
    "message": "An identical schedule entry already exists."
  },
  "success": false
}
```

### Create entry – end before start → 422

`POST /api/v1/schedules/items`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "date": "2026-12-04",
  "start_time": "10:00",
  "end_time": "09:00",
  "activity": "Reversed"
}
```

Response `422`:
```json
{
  "data": null,
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "End time 09:00 must be after start time 10:00"
  },
  "success": false
}
```

### Update entry (PATCH, only start moves → duration kept)

`PATCH /api/v1/schedules/items/59`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "start_time": "18:30",
  "reason": "Meeting ran late"
}
```

Response `200`:
```json
{
  "data": {
    "item": {
      "activity": "Gym 9c4e",
      "date": "2026-12-04",
      "end_time": "19:30",
      "id": 59,
      "is_revised": true,
      "notes": "Leg day",
      "original": {
        "activity": "Gym 9c4e",
        "date": "2026-12-04",
        "end_time": "19:00",
        "start_time": "18:00"
      },
      "plan_id": 1,
      "start_time": "18:30",
      "status": "planned",
      "version": 2
    },
    "warnings": [
      "Overlaps 'Gym 88f5' (18:30-19:30)"
    ]
  },
  "error": null,
  "success": true
}
```

### Update entry (PUT, same partial semantics)

`PUT /api/v1/schedules/items/59`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "notes": "Upper body"
}
```

Response `200`:
```json
{
  "data": {
    "item": {
      "activity": "Gym 9c4e",
      "date": "2026-12-04",
      "end_time": "19:30",
      "id": 59,
      "is_revised": true,
      "notes": "Upper body",
      "original": {
        "activity": "Gym 9c4e",
        "date": "2026-12-04",
        "end_time": "19:00",
        "start_time": "18:00"
      },
      "plan_id": 1,
      "start_time": "18:30",
      "status": "planned",
      "version": 3
    },
    "warnings": [
      "Overlaps 'Gym 88f5' (18:30-19:30)"
    ]
  },
  "error": null,
  "success": true
}
```

### Update entry – no changes → 422

`PATCH /api/v1/schedules/items/59`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "notes": "Upper body"
}
```

Response `422`:
```json
{
  "data": null,
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "No changes detected."
  },
  "success": false
}
```

### Cancel entry (soft delete)

`DELETE /api/v1/schedules/items/59`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "reason": "Not feeling well"
}
```

Response `200`:
```json
{
  "data": {
    "activity": "Gym 9c4e",
    "date": "2026-12-04",
    "end_time": "19:30",
    "id": 59,
    "is_revised": true,
    "notes": "Upper body",
    "original": {
      "activity": "Gym 9c4e",
      "date": "2026-12-04",
      "end_time": "19:00",
      "start_time": "18:00"
    },
    "plan_id": 1,
    "start_time": "18:30",
    "status": "cancelled",
    "version": 4
  },
  "error": null,
  "success": true
}
```

### Cancel again → 409

`DELETE /api/v1/schedules/items/59`

Headers: `X-User-Id: 1`

Response `409`:
```json
{
  "data": null,
  "error": {
    "code": "CONFLICT",
    "message": "Entry is already cancelled."
  },
  "success": false
}
```

### Restore cancelled entry

`POST /api/v1/schedules/items/59/restore`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "reason": "Feeling better"
}
```

Response `200`:
```json
{
  "data": {
    "activity": "Gym 9c4e",
    "date": "2026-12-04",
    "end_time": "19:30",
    "id": 59,
    "is_revised": true,
    "notes": "Upper body",
    "original": {
      "activity": "Gym 9c4e",
      "date": "2026-12-04",
      "end_time": "19:00",
      "start_time": "18:00"
    },
    "plan_id": 1,
    "start_time": "18:30",
    "status": "planned",
    "version": 5
  },
  "error": null,
  "success": true
}
```

### Entry with change history

`GET /api/v1/schedules/items/59`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": {
    "activity": "Gym 9c4e",
    "changes": [
      {
        "change_type": "create",
        "created_at": "2026-12-03T10:01:32Z",
        "id": 28,
        "item_id": 59,
        "new_values": {
          "activity": "Gym 9c4e",
          "date": "2026-12-04",
          "end_time": "19:00",
          "notes": "Leg day",
          "start_time": "18:00",
          "status": "planned"
        },
        "old_values": null,
        "reason": null,
        "source": "api",
        "version_after": 1
      },
      {
        "change_type": "update",
        "created_at": "2026-12-03T10:01:32Z",
        "id": 29,
        "item_id": 59,
        "new_values": {
          "activity": "Gym 9c4e",
          "date": "2026-12-04",
          "end_time": "19:30",
          "notes": "Leg day",
          "start_time": "18:30",
          "status": "planned"
        },
        "old_values": {
          "activity": "Gym 9c4e",
          "date": "2026-12-04",
          "end_time": "19:00",
          "notes": "Leg day",
          "start_time": "18:00",
          "status": "planned"
        },
        "reason": "Meeting ran late",
        "source": "api",
        "version_after": 2
      },
      "... 3 more"
    ],
    "date": "2026-12-04",
    "end_time": "19:30",
    "id": 59,
    "is_revised": true,
    "notes": "Upper body",
    "original": {
      "activity": "Gym 9c4e",
      "date": "2026-12-04",
      "end_time": "19:00",
      "start_time": "18:00"
    },
    "plan_id": 1,
    "start_time": "18:30",
    "status": "planned",
    "version": 5
  },
  "error": null,
  "success": true
}
```

### Change log

`GET /api/v1/schedules/changes?item_id=59`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": [
    {
      "activity": "Gym 9c4e",
      "change_type": "restore",
      "created_at": "2026-12-03T10:01:32Z",
      "id": 32,
      "item_id": 59,
      "new_values": {
        "activity": "Gym 9c4e",
        "date": "2026-12-04",
        "end_time": "19:30",
        "notes": "Upper body",
        "start_time": "18:30",
        "status": "planned"
      },
      "old_values": {
        "activity": "Gym 9c4e",
        "date": "2026-12-04",
        "end_time": "19:30",
        "notes": "Upper body",
        "start_time": "18:30",
        "status": "cancelled"
      },
      "reason": "Feeling better",
      "source": "api",
      "version_after": 5
    },
    {
      "activity": "Gym 9c4e",
      "change_type": "delete",
      "created_at": "2026-12-03T10:01:32Z",
      "id": 31,
      "item_id": 59,
      "new_values": {
        "activity": "Gym 9c4e",
        "date": "2026-12-04",
        "end_time": "19:30",
        "notes": "Upper body",
        "start_time": "18:30",
        "status": "cancelled"
      },
      "old_values": {
        "activity": "Gym 9c4e",
        "date": "2026-12-04",
        "end_time": "19:30",
        "notes": "Upper body",
        "start_time": "18:30",
        "status": "planned"
      },
      "reason": "Not feeling well",
      "source": "api",
      "version_after": 4
    },
    "... 3 more"
  ],
  "error": null,
  "success": true
}
```


## Module 4 – Schedule assistant

### Current & next activity

`GET /api/v1/assistant/current`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": {
    "current": [],
    "has_schedule_today": true,
    "next": {
      "activity": "Tea break",
      "date": "2026-12-03",
      "end_time": "20:17",
      "id": 9,
      "is_revised": false,
      "notes": null,
      "original": {
        "activity": "Tea break",
        "date": "2026-12-03",
        "end_time": "20:17",
        "start_time": "20:02"
      },
      "plan_id": 1,
      "start_time": "20:02",
      "status": "planned",
      "version": 1
    },
    "now": "2026-12-03T15:31+05:30"
  },
  "error": null,
  "success": true
}
```

### Next activities

`GET /api/v1/assistant/next?limit=2`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": {
    "next": [
      {
        "activity": "Tea break",
        "date": "2026-12-03",
        "end_time": "20:17",
        "id": 9,
        "is_revised": false,
        "notes": null,
        "original": {
          "activity": "Tea break",
          "date": "2026-12-03",
          "end_time": "20:17",
          "start_time": "20:02"
        },
        "plan_id": 1,
        "start_time": "20:02",
        "status": "planned",
        "version": 1
      },
      {
        "activity": "Study session",
        "date": "2026-12-03",
        "end_time": "21:32",
        "id": 7,
        "is_revised": true,
        "notes": null,
        "original": {
          "activity": "Study session",
          "date": "2026-12-03",
          "end_time": "23:02",
          "start_time": "21:02"
        },
        "plan_id": 1,
        "start_time": "21:02",
        "status": "planned",
        "version": 3
      }
    ],
    "now": "2026-12-03T15:31+05:30"
  },
  "error": null,
  "success": true
}
```

### Today's plan (past vs pending)

`GET /api/v1/assistant/today`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": {
    "completed_or_past": [],
    "date": "2026-12-03",
    "has_schedule": true,
    "items": [
      {
        "activity": "Tea break",
        "date": "2026-12-03",
        "end_time": "20:17",
        "id": 9,
        "is_revised": false,
        "notes": null,
        "original": {
          "activity": "Tea break",
          "date": "2026-12-03",
          "end_time": "20:17",
          "start_time": "20:02"
        },
        "plan_id": 1,
        "start_time": "20:02",
        "status": "planned",
        "timing": "upcoming",
        "version": 1
      },
      {
        "activity": "Study session",
        "date": "2026-12-03",
        "end_time": "21:32",
        "id": 7,
        "is_revised": true,
        "notes": null,
        "original": {
          "activity": "Study session",
          "date": "2026-12-03",
          "end_time": "23:02",
          "start_time": "21:02"
        },
        "plan_id": 1,
        "start_time": "21:02",
        "status": "planned",
        "timing": "upcoming",
        "version": 3
      }
    ],
    "pending": [
      {
        "activity": "Tea break",
        "date": "2026-12-03",
        "end_time": "20:17",
        "id": 9,
        "is_revised": false,
        "notes": null,
        "original": {
          "activity": "Tea break",
          "date": "2026-12-03",
          "end_time": "20:17",
          "start_time": "20:02"
        },
        "plan_id": 1,
        "start_time": "20:02",
        "status": "planned",
        "timing": "upcoming",
        "version": 1
      },
      {
        "activity": "Study session",
        "date": "2026-12-03",
        "end_time": "21:32",
        "id": 7,
        "is_revised": true,
        "notes": null,
        "original": {
          "activity": "Study session",
          "date": "2026-12-03",
          "end_time": "23:02",
          "start_time": "21:02"
        },
        "plan_id": 1,
        "start_time": "21:02",
        "status": "planned",
        "timing": "upcoming",
        "version": 3
      }
    ],
    "weekday": "Thursday"
  },
  "error": null,
  "success": true
}
```

### Tomorrow's plan

`GET /api/v1/assistant/tomorrow`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": {
    "completed_or_past": [],
    "date": "2026-12-04",
    "has_schedule": true,
    "items": [
      {
        "activity": "Angular Development fd1c",
        "date": "2026-12-04",
        "end_time": "10:00",
        "id": 46,
        "is_revised": false,
        "notes": null,
        "original": {
          "activity": "Angular Development fd1c",
          "date": "2026-12-04",
          "end_time": "10:00",
          "start_time": "09:00"
        },
        "plan_id": 5,
        "start_time": "09:00",
        "status": "planned",
        "timing": "upcoming",
        "version": 1
      },
      {
        "activity": "Angular Development 88f5",
        "date": "2026-12-04",
        "end_time": "10:00",
        "id": 50,
        "is_revised": false,
        "notes": null,
        "original": {
          "activity": "Angular Development 88f5",
          "date": "2026-12-04",
          "end_time": "10:00",
          "start_time": "09:00"
        },
        "plan_id": 6,
        "start_time": "09:00",
        "status": "planned",
        "timing": "upcoming",
        "version": 1
      },
      "... 9 more"
    ],
    "pending": [
      {
        "activity": "Angular Development fd1c",
        "date": "2026-12-04",
        "end_time": "10:00",
        "id": 46,
        "is_revised": false,
        "notes": null,
        "original": {
          "activity": "Angular Development fd1c",
          "date": "2026-12-04",
          "end_time": "10:00",
          "start_time": "09:00"
        },
        "plan_id": 5,
        "start_time": "09:00",
        "status": "planned",
        "timing": "upcoming",
        "version": 1
      },
      {
        "activity": "Angular Development 88f5",
        "date": "2026-12-04",
        "end_time": "10:00",
        "id": 50,
        "is_revised": false,
        "notes": null,
        "original": {
          "activity": "Angular Development 88f5",
          "date": "2026-12-04",
          "end_time": "10:00",
          "start_time": "09:00"
        },
        "plan_id": 6,
        "start_time": "09:00",
        "status": "planned",
        "timing": "upcoming",
        "version": 1
      },
      "... 9 more"
    ],
    "weekday": "Friday"
  },
  "error": null,
  "success": true
}
```

### Propose a change (nothing is applied yet)

`POST /api/v1/assistant/schedule-update`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "activity": "Python Learning 9c4e",
  "date": "2026-12-04",
  "new_start_time": "16:00",
  "reason": "Moved after review"
}
```

Response `201`:
```json
{
  "data": {
    "action": {
      "action_type": "schedule_change",
      "created_at": "2026-12-03T10:01:33Z",
      "expires_at": "2026-12-03T10:16:33Z",
      "id": 17,
      "payload": {
        "changes": {
          "activity": "Python Learning 9c4e",
          "date": "2026-12-04",
          "end_time": "17:00",
          "start_time": "16:00"
        },
        "expected_version": 1,
        "item_id": 57,
        "operation": "update",
        "reason": "Moved after review"
      },
      "resolved_at": null,
      "status": "pending",
      "summary": "Change 'Python Learning 9c4e' on 04 Dec from 2:00 PM-3:00 PM to 4:00 PM-5:00 PM"
    },
    "status": "pending_confirmation",
    "warnings": [
      "Overlaps 'Python Learning 88f5' (16:00-17:00)"
    ]
  },
  "error": null,
  "success": true
}
```

### Get pending action

`GET /api/v1/assistant/actions/pending`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": {
    "action_type": "schedule_change",
    "created_at": "2026-12-03T10:01:33Z",
    "expires_at": "2026-12-03T10:16:33Z",
    "id": 17,
    "payload": {
      "changes": {
        "activity": "Python Learning 9c4e",
        "date": "2026-12-04",
        "end_time": "17:00",
        "start_time": "16:00"
      },
      "expected_version": 1,
      "item_id": 57,
      "operation": "update",
      "reason": "Moved after review"
    },
    "resolved_at": null,
    "status": "pending",
    "summary": "Change 'Python Learning 9c4e' on 04 Dec from 2:00 PM-3:00 PM to 4:00 PM-5:00 PM"
  },
  "error": null,
  "success": true
}
```

### Confirm the change

`POST /api/v1/assistant/actions/17/confirm`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": {
    "action": {
      "action_type": "schedule_change",
      "created_at": "2026-12-03T10:01:33Z",
      "expires_at": "2026-12-03T10:16:33Z",
      "id": 17,
      "payload": {
        "changes": {
          "activity": "Python Learning 9c4e",
          "date": "2026-12-04",
          "end_time": "17:00",
          "start_time": "16:00"
        },
        "expected_version": 1,
        "item_id": 57,
        "operation": "update",
        "reason": "Moved after review"
      },
      "resolved_at": "2026-12-03T10:01:33Z",
      "status": "confirmed",
      "summary": "Change 'Python Learning 9c4e' on 04 Dec from 2:00 PM-3:00 PM to 4:00 PM-5:00 PM"
    },
    "item": {
      "activity": "Python Learning 9c4e",
      "date": "2026-12-04",
      "end_time": "17:00",
      "id": 57,
      "is_revised": true,
      "notes": null,
      "original": {
        "activity": "Python Learning 9c4e",
        "date": "2026-12-04",
        "end_time": "15:00",
        "start_time": "14:00"
      },
      "plan_id": 7,
      "start_time": "16:00",
      "status": "planned",
      "version": 2
    },
    "warnings": [
      "Overlaps 'Python Learning 88f5' (16:00-17:00)"
    ]
  },
  "error": null,
  "success": true
}
```

### Confirm again → 409

`POST /api/v1/assistant/actions/17/confirm`

Headers: `X-User-Id: 1`

Response `409`:
```json
{
  "data": null,
  "error": {
    "code": "CONFLICT",
    "message": "Action is already confirmed."
  },
  "success": false
}
```

### Propose a cancellation

`POST /api/v1/assistant/schedule-update`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "activity": "Sprint planning 9c4e",
  "date": "2026-12-05",
  "operation": "cancel"
}
```

Response `201`:
```json
{
  "data": {
    "action": {
      "action_type": "schedule_change",
      "created_at": "2026-12-03T10:01:33Z",
      "expires_at": "2026-12-03T10:16:33Z",
      "id": 18,
      "payload": {
        "item_id": 58,
        "operation": "cancel",
        "reason": null
      },
      "resolved_at": null,
      "status": "pending",
      "summary": "Cancel 'Sprint planning 9c4e' (9:00 AM-11:00 AM) on 05 Dec"
    },
    "status": "pending_confirmation",
    "warnings": []
  },
  "error": null,
  "success": true
}
```

### Cancel (discard) the pending action

`POST /api/v1/assistant/actions/18/cancel`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": {
    "action_type": "schedule_change",
    "created_at": "2026-12-03T10:01:33Z",
    "expires_at": "2026-12-03T10:16:33Z",
    "id": 18,
    "payload": {
      "item_id": 58,
      "operation": "cancel",
      "reason": null
    },
    "resolved_at": "2026-12-03T10:01:33Z",
    "status": "cancelled",
    "summary": "Cancel 'Sprint planning 9c4e' (9:00 AM-11:00 AM) on 05 Dec"
  },
  "error": null,
  "success": true
}
```

### Propose – activity not found (200)

`POST /api/v1/assistant/schedule-update`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "activity": "Underwater basket weaving",
  "date": "2026-12-04",
  "new_start_time": "11:00"
}
```

Response `200`:
```json
{
  "data": {
    "available": [
      {
        "activity": "Angular Development fd1c",
        "date": "2026-12-04",
        "end_time": "10:00",
        "id": 46,
        "is_revised": false,
        "notes": null,
        "plan_id": 5,
        "start_time": "09:00",
        "status": "planned",
        "version": 1
      },
      {
        "activity": "Angular Development 88f5",
        "date": "2026-12-04",
        "end_time": "10:00",
        "id": 50,
        "is_revised": false,
        "notes": null,
        "plan_id": 6,
        "start_time": "09:00",
        "status": "planned",
        "version": 1
      },
      "... 9 more"
    ],
    "date": "2026-12-04",
    "status": "not_found"
  },
  "error": null,
  "success": true
}
```

### Propose – ambiguous (200)

`POST /api/v1/assistant/schedule-update`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

`9c4e` appears in several activity names that day.

Request:
```json
{
  "activity": "9c4e",
  "date": "2026-12-04",
  "new_start_time": "20:00"
}
```

Response `200`:
```json
{
  "data": {
    "candidates": [
      {
        "activity": "Angular Development 9c4e",
        "date": "2026-12-04",
        "end_time": "10:00",
        "id": 55,
        "is_revised": false,
        "notes": null,
        "plan_id": 7,
        "start_time": "09:00",
        "status": "planned",
        "version": 1
      },
      {
        "activity": "API Integration 9c4e",
        "date": "2026-12-04",
        "end_time": "11:00",
        "id": 56,
        "is_revised": false,
        "notes": null,
        "plan_id": 7,
        "start_time": "10:00",
        "status": "planned",
        "version": 1
      },
      "... 2 more"
    ],
    "date": "2026-12-04",
    "status": "ambiguous"
  },
  "error": null,
  "success": true
}
```

### Propose – no changes requested (200)

`POST /api/v1/assistant/schedule-update`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "activity": "Angular Development 9c4e",
  "date": "2026-12-04"
}
```

Response `200`:
```json
{
  "data": {
    "item": {
      "activity": "Angular Development 9c4e",
      "date": "2026-12-04",
      "end_time": "10:00",
      "id": 55,
      "is_revised": false,
      "notes": null,
      "plan_id": 7,
      "start_time": "09:00",
      "status": "planned",
      "version": 1
    },
    "status": "no_changes"
  },
  "error": null,
  "success": true
}
```

### Propose – invalid new time → 422

`POST /api/v1/assistant/schedule-update`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "activity": "Angular Development 9c4e",
  "date": "2026-12-04",
  "new_start_time": "23:30"
}
```

Response `422`:
```json
{
  "data": null,
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Moving this entry would push it past midnight."
  },
  "success": false
}
```


## Module 3 – Activity tracker

### Create daily goals

`POST /api/v1/activities/goals`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "goals": [
    "Finish API integration 9c4e",
    {
      "goal": "Learn Python decorators 9c4e",
      "priority": 5
    }
  ]
}
```

Response `201`:
```json
{
  "data": {
    "created": [
      {
        "created_at": "2026-12-03T10:01:33Z",
        "date": "2026-12-03",
        "goal": "Finish API integration 9c4e",
        "id": 3,
        "priority": 3,
        "source": "api",
        "status": "pending"
      },
      {
        "created_at": "2026-12-03T10:01:33Z",
        "date": "2026-12-03",
        "goal": "Learn Python decorators 9c4e",
        "id": 4,
        "priority": 5,
        "source": "api",
        "status": "pending"
      }
    ],
    "goals": [
      {
        "created_at": "2026-12-03T10:00:40Z",
        "date": "2026-12-03",
        "goal": "Learn Python decorators 88f5",
        "id": 2,
        "priority": 5,
        "source": "api",
        "status": "pending"
      },
      {
        "created_at": "2026-12-03T10:01:33Z",
        "date": "2026-12-03",
        "goal": "Learn Python decorators 9c4e",
        "id": 4,
        "priority": 5,
        "source": "api",
        "status": "pending"
      },
      "... 1 more"
    ]
  },
  "error": null,
  "success": true
}
```

### Get goals

`GET /api/v1/activities/goals`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": [
    {
      "created_at": "2026-12-03T10:00:40Z",
      "date": "2026-12-03",
      "goal": "Learn Python decorators 88f5",
      "id": 2,
      "priority": 5,
      "source": "api",
      "status": "pending"
    },
    {
      "created_at": "2026-12-03T10:01:33Z",
      "date": "2026-12-03",
      "goal": "Learn Python decorators 9c4e",
      "id": 4,
      "priority": 5,
      "source": "api",
      "status": "pending"
    },
    "... 1 more"
  ],
  "error": null,
  "success": true
}
```

### Update goal status

`PATCH /api/v1/activities/goals/3`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "status": "achieved"
}
```

Response `200`:
```json
{
  "data": {
    "created_at": "2026-12-03T10:01:33Z",
    "date": "2026-12-03",
    "goal": "Finish API integration 9c4e",
    "id": 3,
    "priority": 3,
    "source": "api",
    "status": "achieved"
  },
  "error": null,
  "success": true
}
```

### Goal – validation error

`PATCH /api/v1/activities/goals/3`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "priority": 9
}
```

Response `422`:
```json
{
  "data": null,
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "'priority' must be an integer 1-5."
  },
  "success": false
}
```

### Hourly check-in (explicit hour)

`POST /api/v1/activities/checkins`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "response": "Built the Angular dashboard and fixed two bugs",
  "date": "2026-12-03",
  "start_time": "14:00"
}
```

Response `201`:
```json
{
  "data": {
    "ai_confidence": 0.5,
    "ai_description": null,
    "category": "productive_work",
    "category_label": "Productive Work",
    "classification_source": "fallback",
    "date": "2026-12-03",
    "end_time": "15:00",
    "id": 6,
    "is_corrected": false,
    "matches_plan": null,
    "revision_history": [],
    "schedule_item_id": null,
    "start_time": "14:00",
    "submitted_at": "2026-12-03T10:01:36Z",
    "updated_at": "2026-12-03T10:01:36Z",
    "user_response": "Built the Angular dashboard and fixed two bugs"
  },
  "error": null,
  "success": true
}
```

### Duplicate check-in → 409

`POST /api/v1/activities/checkins`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "response": "Same hour again",
  "date": "2026-12-03",
  "start_time": "14:00"
}
```

Response `409`:
```json
{
  "data": null,
  "error": {
    "code": "CONFLICT",
    "details": {
      "activity_id": 6
    },
    "message": "A check-in already exists for 2026-12-03 14:00-15:00. Use PUT /api/v1/activities/<id> to correct it."
  },
  "success": false
}
```

### Check-in for a future hour → 422

`POST /api/v1/activities/checkins`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "response": "Time travel",
  "date": "2026-12-04",
  "start_time": "10:00"
}
```

Response `422`:
```json
{
  "data": null,
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Cannot check in for a future hour."
  },
  "success": false
}
```

### Pending check-ins

`GET /api/v1/activities/checkins/pending`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": [],
  "error": null,
  "success": true
}
```

### Daily view (goals, activities, slots)

`GET /api/v1/activities?date=2026-12-03`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": {
    "activities": [
      {
        "ai_confidence": 0.5,
        "ai_description": null,
        "category": "productive_work",
        "category_label": "Productive Work",
        "classification_source": "fallback",
        "date": "2026-12-03",
        "end_time": "10:00",
        "id": 1,
        "is_corrected": false,
        "matches_plan": null,
        "revision_history": [],
        "schedule_item_id": null,
        "start_time": "09:00",
        "submitted_at": "2026-12-03T08:31:33Z",
        "updated_at": "2026-12-03T08:31:33Z",
        "user_response": "i am working on chatbot ai"
      },
      {
        "ai_confidence": 0.5,
        "ai_description": null,
        "category": "productive_work",
        "category_label": "Productive Work",
        "classification_source": "fallback",
        "date": "2026-12-03",
        "end_time": "11:00",
        "id": 3,
        "is_corrected": false,
        "matches_plan": null,
        "revision_history": [],
        "schedule_item_id": null,
        "start_time": "10:00",
        "submitted_at": "2026-12-03T08:35:51Z",
        "updated_at": "2026-12-03T08:35:51Z",
        "user_response": "personal Ai chat work"
      },
      "... 4 more"
    ],
    "categories": {
      "break": "Break",
      "distraction": "Distraction",
      "learning": "Learning",
      "missed_checkin": "Missed Check-in",
      "personal_activity": "Personal Activity",
      "productive_work": "Productive Work",
      "unclassified": "Unclassified"
    },
    "date": "2026-12-03",
    "goals": [
      {
        "created_at": "2026-12-03T10:00:40Z",
        "date": "2026-12-03",
        "goal": "Learn Python decorators 88f5",
        "id": 2,
        "priority": 5,
        "source": "api",
        "status": "pending"
      },
      {
        "created_at": "2026-12-03T10:01:33Z",
        "date": "2026-12-03",
        "goal": "Learn Python decorators 9c4e",
        "id": 4,
        "priority": 5,
        "source": "api",
        "status": "pending"
      },
      "... 1 more"
    ],
    "slots": [
      {
        "activity_log_id": null,
        "completed_at": "2026-12-03T10:00:40Z",
        "date": "2026-12-03",
        "end_time": "09:30",
        "id": 15,
        "prompted_at": "2026-12-03T07:05:39Z",
        "recovered": true,
        "slot_type": "daily_goal",
        "start_time": "09:00",
        "status": "completed"
      },
      {
        "activity_log_id": 1,
        "completed_at": "2026-12-03T08:31:33Z",
        "date": "2026-12-03",
        "end_time": "10:00",
        "id": 16,
        "prompted_at": "2026-12-03T07:05:39Z",
        "recovered": true,
        "slot_type": "hourly",
        "start_time": "09:00",
        "status": "completed"
      },
      "... 12 more"
    ]
  },
  "error": null,
  "success": true
}
```

### Check-in slots

`GET /api/v1/activities/slots?date=2026-12-03`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": [
    {
      "activity_log_id": null,
      "completed_at": "2026-12-03T10:00:40Z",
      "date": "2026-12-03",
      "end_time": "09:30",
      "id": 15,
      "prompted_at": "2026-12-03T07:05:39Z",
      "recovered": true,
      "slot_type": "daily_goal",
      "start_time": "09:00",
      "status": "completed"
    },
    {
      "activity_log_id": 1,
      "completed_at": "2026-12-03T08:31:33Z",
      "date": "2026-12-03",
      "end_time": "10:00",
      "id": 16,
      "prompted_at": "2026-12-03T07:05:39Z",
      "recovered": true,
      "slot_type": "hourly",
      "start_time": "09:00",
      "status": "completed"
    },
    "... 12 more"
  ],
  "error": null,
  "success": true
}
```

### Activity history

`GET /api/v1/activities/history?start_date=2026-11-26&end_date=2026-12-03&limit=5`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": [
    {
      "ai_confidence": 0.5,
      "ai_description": null,
      "category": "productive_work",
      "category_label": "Productive Work",
      "classification_source": "fallback",
      "date": "2026-12-03",
      "end_time": "15:00",
      "id": 6,
      "is_corrected": false,
      "matches_plan": null,
      "revision_history": [],
      "schedule_item_id": null,
      "start_time": "14:00",
      "submitted_at": "2026-12-03T10:01:36Z",
      "updated_at": "2026-12-03T10:01:36Z",
      "user_response": "Built the Angular dashboard and fixed two bugs"
    },
    {
      "ai_confidence": 0.5,
      "ai_description": null,
      "category": "learning",
      "category_label": "Learning",
      "classification_source": "fallback",
      "date": "2026-12-03",
      "end_time": "14:00",
      "id": 2,
      "is_corrected": true,
      "matches_plan": null,
      "revision_history": [
        {
          "ai_description": null,
          "at": "2026-12-03T10:00:40Z",
          "category": "break",
          "classification_source": "fallback",
          "reason": "It was mostly a tutorial",
          "user_response": "Lunch time i completed"
        },
        {
          "ai_description": null,
          "at": "2026-12-03T10:00:40Z",
          "category": "learning",
          "classification_source": "user",
          "reason": "user correction",
          "user_response": "Lunch time i completed"
        }
      ],
      "schedule_item_id": null,
      "start_time": "13:00",
      "submitted_at": "2026-12-03T08:33:57Z",
      "updated_at": "2026-12-03T10:00:43Z",
      "user_response": "Watched an Angular signals tutorial"
    },
    "... 3 more"
  ],
  "error": null,
  "meta": {
    "end_date": "2026-12-03",
    "limit": 5,
    "offset": 0,
    "start_date": "2026-11-26",
    "total": 6
  },
  "success": true
}
```

### Missed check-ins

`GET /api/v1/activities/missed`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": [],
  "error": null,
  "meta": {
    "total": 0
  },
  "success": true
}
```

### Get activity

`GET /api/v1/activities/6`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": {
    "ai_confidence": 0.5,
    "ai_description": null,
    "category": "productive_work",
    "category_label": "Productive Work",
    "classification_source": "fallback",
    "date": "2026-12-03",
    "end_time": "15:00",
    "id": 6,
    "is_corrected": false,
    "matches_plan": null,
    "revision_history": [],
    "schedule_item_id": null,
    "start_time": "14:00",
    "submitted_at": "2026-12-03T10:01:36Z",
    "updated_at": "2026-12-03T10:01:36Z",
    "user_response": "Built the Angular dashboard and fixed two bugs"
  },
  "error": null,
  "success": true
}
```

### Correct activity (PUT)

`PUT /api/v1/activities/6`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "category": "learning",
  "reason": "It was mostly a tutorial"
}
```

Response `200`:
```json
{
  "data": {
    "ai_confidence": 1.0,
    "ai_description": null,
    "category": "learning",
    "category_label": "Learning",
    "classification_source": "user",
    "date": "2026-12-03",
    "end_time": "15:00",
    "id": 6,
    "is_corrected": true,
    "matches_plan": null,
    "revision_history": [
      {
        "ai_description": null,
        "at": "2026-12-03T10:01:36Z",
        "category": "productive_work",
        "classification_source": "fallback",
        "reason": "It was mostly a tutorial",
        "user_response": "Built the Angular dashboard and fixed two bugs"
      }
    ],
    "schedule_item_id": null,
    "start_time": "14:00",
    "submitted_at": "2026-12-03T10:01:36Z",
    "updated_at": "2026-12-03T10:01:36Z",
    "user_response": "Built the Angular dashboard and fixed two bugs"
  },
  "error": null,
  "success": true
}
```

### Correct activity (PATCH, new text → re-classified)

`PATCH /api/v1/activities/6`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "user_response": "Watched an Angular signals tutorial"
}
```

Response `200`:
```json
{
  "data": {
    "ai_confidence": 0.5,
    "ai_description": null,
    "category": "learning",
    "category_label": "Learning",
    "classification_source": "fallback",
    "date": "2026-12-03",
    "end_time": "15:00",
    "id": 6,
    "is_corrected": true,
    "matches_plan": null,
    "revision_history": [
      {
        "ai_description": null,
        "at": "2026-12-03T10:01:36Z",
        "category": "productive_work",
        "classification_source": "fallback",
        "reason": "It was mostly a tutorial",
        "user_response": "Built the Angular dashboard and fixed two bugs"
      },
      {
        "ai_description": null,
        "at": "2026-12-03T10:01:36Z",
        "category": "learning",
        "classification_source": "user",
        "reason": "user correction",
        "user_response": "Built the Angular dashboard and fixed two bugs"
      }
    ],
    "schedule_item_id": null,
    "start_time": "14:00",
    "submitted_at": "2026-12-03T10:01:36Z",
    "updated_at": "2026-12-03T10:01:38Z",
    "user_response": "Watched an Angular signals tutorial"
  },
  "error": null,
  "success": true
}
```

### Correct activity – nothing to change → 422

`PATCH /api/v1/activities/6`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "reason": "?"
}
```

Response `422`:
```json
{
  "data": null,
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Provide at least one of: category, user_response, description."
  },
  "success": false
}
```

### Delete goal

`DELETE /api/v1/activities/goals/3`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": {
    "deleted": 3
  },
  "error": null,
  "success": true
}
```


## Module 5 – Productivity

### Live daily metrics (not stored)

`GET /api/v1/productivity/reports/daily/live?date=2026-12-03`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": {
    "adherence_percent": null,
    "date": "2026-12-03",
    "distractions": [],
    "focus_ratio_percent": 100.0,
    "goals": [
      {
        "goal": "Learn Python decorators 88f5",
        "priority": 5,
        "status": "pending"
      },
      {
        "goal": "Learn Python decorators 9c4e",
        "priority": 5,
        "status": "pending"
      }
    ],
    "minutes": {
      "break": 0,
      "distraction": 0,
      "learning": 120,
      "personal_activity": 0,
      "productive_work": 240,
      "unclassified": 0
    },
    "missed_checkins": 0,
    "missed_minutes": 0,
    "plan_vs_actual": [
      {
        "actual": [],
        "date": "2026-12-03",
        "item_id": 9,
        "matched_minutes": 0,
        "planned": {
          "activity": "Tea break",
          "end_time": "20:17",
          "minutes": 15,
          "start_time": "20:02"
        },
        "status": "upcoming"
      },
      {
        "actual": [],
        "date": "2026-12-03",
        "item_id": 7,
        "matched_minutes": 0,
        "planned": {
          "activity": "Study session",
          "end_time": "21:32",
          "minutes": 30,
          "start_time": "21:02"
        },
        "status": "upcoming"
      }
    ],
    "planned": {
      "completed": 0,
      "incomplete": 0,
      "no_data": 0,
      "total": 2,
      "upcoming": 2
    },
    "tracked_minutes": 360
  },
  "error": null,
  "success": true
}
```

### Stored daily report – not generated yet → 404

`GET /api/v1/productivity/reports/daily?date=2026-01-01`

Headers: `X-User-Id: 1`

Response `404`:
```json
{
  "data": null,
  "error": {
    "code": "NOT_FOUND",
    "message": "No report generated for 2026-01-01. POST to /api/v1/productivity/reports/daily to create one."
  },
  "success": false
}
```

### Generate daily report (measured only)

`POST /api/v1/productivity/reports/daily`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "date": "2026-12-03",
  "include_ai": false
}
```

Response `201`:
```json
{
  "data": {
    "ai_generated": {
      "feedback": null,
      "recommendations": [
        {
          "source": "rules",
          "text": "No breaks were recorded. Short planned breaks help sustain focus."
        }
      ]
    },
    "date": "2026-12-03",
    "generated_at": "2026-12-03T10:01:38Z",
    "measured": {
      "goals": [
        {
          "goal": "Learn Python decorators 88f5",
          "priority": 5,
          "status": "pending"
        },
        {
          "goal": "Learn Python decorators 9c4e",
          "priority": 5,
          "status": "pending"
        }
      ],
      "minutes": {
        "break": 0,
        "distraction": 0,
        "learning": 120,
        "personal_activity": 0,
        "productive_work": 240,
        "tracked_total": 360,
        "unclassified": 0
      },
      "missed_checkins": 0,
      "missed_minutes_not_counted": 0,
      "plan_vs_actual": [
        {
          "actual": [],
          "date": "2026-12-03",
          "item_id": 9,
          "matched_minutes": 0,
          "planned": {
            "activity": "Tea break",
            "end_time": "20:17",
            "minutes": 15,
            "start_time": "20:02"
          },
          "status": "upcoming"
        },
        {
          "actual": [],
          "date": "2026-12-03",
          "item_id": 7,
          "matched_minutes": 0,
          "planned": {
            "activity": "Study session",
            "end_time": "21:32",
            "minutes": 30,
            "start_time": "21:02"
          },
          "status": "upcoming"
        }
      ],
      "planned_tasks": {
        "completed": 0,
        "incomplete": 0,
        "no_data": 0,
        "total": 2
      },
      "schedule_adherence_percent": null
    }
  },
  "error": null,
  "success": true
}
```

### Generate daily report with AI (AI unavailable → rule recommendations)

`POST /api/v1/productivity/reports/daily`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "date": "2026-12-03",
  "include_ai": true
}
```

Response `201`:
```json
{
  "data": {
    "ai_generated": {
      "feedback": null,
      "recommendations": [
        {
          "source": "rules",
          "text": "No breaks were recorded. Short planned breaks help sustain focus."
        }
      ]
    },
    "date": "2026-12-03",
    "generated_at": "2026-12-03T10:01:41Z",
    "measured": {
      "goals": [
        {
          "goal": "Learn Python decorators 88f5",
          "priority": 5,
          "status": "pending"
        },
        {
          "goal": "Learn Python decorators 9c4e",
          "priority": 5,
          "status": "pending"
        }
      ],
      "minutes": {
        "break": 0,
        "distraction": 0,
        "learning": 120,
        "personal_activity": 0,
        "productive_work": 240,
        "tracked_total": 360,
        "unclassified": 0
      },
      "missed_checkins": 0,
      "missed_minutes_not_counted": 0,
      "plan_vs_actual": [
        {
          "actual": [],
          "date": "2026-12-03",
          "item_id": 9,
          "matched_minutes": 0,
          "planned": {
            "activity": "Tea break",
            "end_time": "20:17",
            "minutes": 15,
            "start_time": "20:02"
          },
          "status": "upcoming"
        },
        {
          "actual": [],
          "date": "2026-12-03",
          "item_id": 7,
          "matched_minutes": 0,
          "planned": {
            "activity": "Study session",
            "end_time": "21:32",
            "minutes": 30,
            "start_time": "21:02"
          },
          "status": "upcoming"
        }
      ],
      "planned_tasks": {
        "completed": 0,
        "incomplete": 0,
        "no_data": 0,
        "total": 2
      },
      "schedule_adherence_percent": null
    }
  },
  "error": null,
  "success": true
}
```

### Retrieve stored daily report

`GET /api/v1/productivity/reports/daily?date=2026-12-03`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": {
    "ai_generated": {
      "feedback": null,
      "recommendations": [
        {
          "source": "rules",
          "text": "No breaks were recorded. Short planned breaks help sustain focus."
        }
      ]
    },
    "date": "2026-12-03",
    "generated_at": "2026-12-03T10:01:41Z",
    "measured": {
      "goals": [
        {
          "goal": "Learn Python decorators 88f5",
          "priority": 5,
          "status": "pending"
        },
        {
          "goal": "Learn Python decorators 9c4e",
          "priority": 5,
          "status": "pending"
        }
      ],
      "minutes": {
        "break": 0,
        "distraction": 0,
        "learning": 120,
        "personal_activity": 0,
        "productive_work": 240,
        "tracked_total": 360,
        "unclassified": 0
      },
      "missed_checkins": 0,
      "missed_minutes_not_counted": 0,
      "plan_vs_actual": [
        {
          "actual": [],
          "date": "2026-12-03",
          "item_id": 9,
          "matched_minutes": 0,
          "planned": {
            "activity": "Tea break",
            "end_time": "20:17",
            "minutes": 15,
            "start_time": "20:02"
          },
          "status": "upcoming"
        },
        {
          "actual": [],
          "date": "2026-12-03",
          "item_id": 7,
          "matched_minutes": 0,
          "planned": {
            "activity": "Study session",
            "end_time": "21:32",
            "minutes": 30,
            "start_time": "21:02"
          },
          "status": "upcoming"
        }
      ],
      "planned_tasks": {
        "completed": 0,
        "incomplete": 0,
        "no_data": 0,
        "total": 2
      },
      "schedule_adherence_percent": null
    }
  },
  "error": null,
  "success": true
}
```

### Daily report history

`GET /api/v1/productivity/reports/daily/history`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": [
    {
      "ai_generated": {
        "feedback": null,
        "recommendations": [
          {
            "source": "rules",
            "text": "No breaks were recorded. Short planned breaks help sustain focus."
          }
        ]
      },
      "date": "2026-12-03",
      "generated_at": "2026-12-03T10:01:41Z",
      "measured": {
        "goals": [
          {
            "goal": "Learn Python decorators 88f5",
            "priority": 5,
            "status": "pending"
          },
          {
            "goal": "Learn Python decorators 9c4e",
            "priority": 5,
            "status": "pending"
          }
        ],
        "minutes": {
          "break": 0,
          "distraction": 0,
          "learning": 120,
          "personal_activity": 0,
          "productive_work": 240,
          "tracked_total": 360,
          "unclassified": 0
        },
        "missed_checkins": 0,
        "missed_minutes_not_counted": 0,
        "plan_vs_actual": [
          {
            "actual": [],
            "date": "2026-12-03",
            "item_id": 9,
            "matched_minutes": 0,
            "planned": {
              "activity": "Tea break",
              "end_time": "20:17",
              "minutes": 15,
              "start_time": "20:02"
            },
            "status": "upcoming"
          },
          {
            "actual": [],
            "date": "2026-12-03",
            "item_id": 7,
            "matched_minutes": 0,
            "planned": {
              "activity": "Study session",
              "end_time": "21:32",
              "minutes": 30,
              "start_time": "21:02"
            },
            "status": "upcoming"
          }
        ],
        "planned_tasks": {
          "completed": 0,
          "incomplete": 0,
          "no_data": 0,
          "total": 2
        },
        "schedule_adherence_percent": null
      }
    }
  ],
  "error": null,
  "success": true
}
```

### Weekly analysis

`GET /api/v1/productivity/weekly?date=2026-12-03`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": {
    "ai_generated": {
      "recommendations": [],
      "summary": null
    },
    "measured": {
      "adherence_percent": null,
      "average_per_tracked_day": {
        "break": 0,
        "distraction": 0,
        "learning": 120,
        "personal_activity": 0,
        "productive_work": 240,
        "unclassified": 0
      },
      "daily": [
        {
          "adherence_percent": null,
          "date": "2026-12-03",
          "focus_ratio_percent": 100.0,
          "minutes": {
            "break": 0,
            "distraction": 0,
            "learning": 120,
            "personal_activity": 0,
            "productive_work": 240,
            "unclassified": 0
          },
          "missed_checkins": 0,
          "tracked_minutes": 360
        }
      ],
      "days_with_tracked_data": 1,
      "distraction_by_hour": {},
      "end_date": "2026-12-06",
      "focus_ratio_percent": 100.0,
      "minutes": {
        "break": 0,
        "distraction": 0,
        "learning": 120,
        "personal_activity": 0,
        "productive_work": 240,
        "unclassified": 0
      },
      "missed_checkins": 0,
      "missed_minutes_not_counted": 0,
      "most_often_incomplete": [],
      "period_type": "weekly",
      "planned_tasks": {
        "completed": 0,
        "incomplete": 0,
        "no_data": 0,
        "total": 2
      },
      "start_date": "2026-11-30",
      "tracked_minutes": 360
    }
  },
  "error": null,
  "success": true
}
```

### Monthly analysis (include_ai)

`GET /api/v1/productivity/monthly?date=2026-12-03&include_ai=true`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": {
    "ai_generated": {
      "recommendations": [],
      "summary": null
    },
    "measured": {
      "adherence_percent": null,
      "average_per_tracked_day": {
        "break": 0,
        "distraction": 0,
        "learning": 120,
        "personal_activity": 0,
        "productive_work": 240,
        "unclassified": 0
      },
      "daily": [
        {
          "adherence_percent": null,
          "date": "2026-12-03",
          "focus_ratio_percent": 100.0,
          "minutes": {
            "break": 0,
            "distraction": 0,
            "learning": 120,
            "personal_activity": 0,
            "productive_work": 240,
            "unclassified": 0
          },
          "missed_checkins": 0,
          "tracked_minutes": 360
        }
      ],
      "days_with_tracked_data": 1,
      "distraction_by_hour": {},
      "end_date": "2026-12-31",
      "focus_ratio_percent": 100.0,
      "minutes": {
        "break": 0,
        "distraction": 0,
        "learning": 120,
        "personal_activity": 0,
        "productive_work": 240,
        "unclassified": 0
      },
      "missed_checkins": 0,
      "missed_minutes_not_counted": 0,
      "most_often_incomplete": [],
      "period_type": "monthly",
      "planned_tasks": {
        "completed": 0,
        "incomplete": 0,
        "no_data": 0,
        "total": 2
      },
      "start_date": "2026-12-01",
      "tracked_minutes": 360
    }
  },
  "error": null,
  "success": true
}
```

### Plan vs actual

`GET /api/v1/productivity/plan-vs-actual?start_date=2026-12-03&end_date=2026-12-03`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": [
    {
      "actual": [],
      "date": "2026-12-03",
      "item_id": 9,
      "matched_minutes": 0,
      "planned": {
        "activity": "Tea break",
        "end_time": "20:17",
        "minutes": 15,
        "start_time": "20:02"
      },
      "status": "upcoming"
    },
    {
      "actual": [],
      "date": "2026-12-03",
      "item_id": 7,
      "matched_minutes": 0,
      "planned": {
        "activity": "Study session",
        "end_time": "21:32",
        "minutes": 30,
        "start_time": "21:02"
      },
      "status": "upcoming"
    }
  ],
  "error": null,
  "success": true
}
```

### Trends

`GET /api/v1/productivity/trends?days=14`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": {
    "days_with_data": 1,
    "end_date": "2026-12-03",
    "series": [
      {
        "adherence_percent": null,
        "date": "2026-12-03",
        "distraction_minutes": 0,
        "focus_ratio_percent": 100.0,
        "learning_minutes": 120,
        "missed_checkins": 0,
        "productive_minutes": 240,
        "tracked_minutes": 360
      }
    ],
    "start_date": "2026-11-20",
    "trend": {
      "adherence_percent": {
        "direction": "insufficient_data",
        "first_half_avg": null,
        "second_half_avg": null
      },
      "distraction_minutes": {
        "direction": "insufficient_data",
        "first_half_avg": null,
        "second_half_avg": null
      },
      "focus_ratio_percent": {
        "direction": "insufficient_data",
        "first_half_avg": null,
        "second_half_avg": null
      },
      "learning_minutes": {
        "direction": "insufficient_data",
        "first_half_avg": null,
        "second_half_avg": null
      },
      "productive_minutes": {
        "direction": "insufficient_data",
        "first_half_avg": null,
        "second_half_avg": null
      }
    }
  },
  "error": null,
  "success": true
}
```

### Trends – invalid days → 422

`GET /api/v1/productivity/trends?days=3`

Headers: `X-User-Id: 1`

Response `422`:
```json
{
  "data": null,
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "'days' must be >= 7."
  },
  "success": false
}
```

### Time wastage

`GET /api/v1/productivity/time-wastage`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": {
    "by_hour": {},
    "by_weekday": {},
    "distraction_minutes": 0,
    "end_date": "2026-12-03",
    "entries": [],
    "note": "Only check-ins classified as Distraction are counted. Missed check-ins and breaks are excluded.",
    "occurrences": 0,
    "start_date": "2026-11-27"
  },
  "error": null,
  "success": true
}
```


## Module 1 – Chatbot

### Create session

`POST /api/v1/chat/sessions`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "title": "Daily planning 9c4e"
}
```

Response `201`:
```json
{
  "data": {
    "created_at": "2026-12-03T10:01:44Z",
    "id": 12,
    "is_active": true,
    "last_message_at": null,
    "message_count": 0,
    "title": "Daily planning 9c4e",
    "user_id": 1
  },
  "error": null,
  "success": true
}
```

### Send message – today's plan (DB fallback reply)

`POST /api/v1/chat/messages`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "message": "What's my plan today?",
  "session_id": 12
}
```

Response `201`:
```json
{
  "data": {
    "ai_fallback_used": true,
    "assistant_message": {
      "content": "Your plan for today:\n- 8:02 PM to 8:17 PM: Tea break\n- 9:02 PM to 9:32 PM: Study session (revised; originally 9:02 PM-11:02 PM)",
      "created_at": "2026-12-03T10:01:49Z",
      "id": 51,
      "intent": "TODAY_PLAN",
      "language": "en",
      "metadata": {
        "ai_fallback": true,
        "confidence": 0.5,
        "data": {
          "schedule": {
            "date": "2026-12-03",
            "has_schedule": true,
            "items": [
              {
                "activity": "Tea break",
                "date": "2026-12-03",
                "end_time": "20:17",
                "id": 9,
                "is_revised": false,
                "notes": null,
                "original": {
                  "activity": "Tea break",
                  "date": "2026-12-03",
                  "end_time": "20:17",
                  "start_time": "20:02"
                },
                "plan_id": 1,
                "start_time": "20:02",
                "status": "planned",
                "timing": "upcoming",
                "version": 1
              },
              {
                "activity": "Study session",
                "date": "2026-12-03",
                "end_time": "21:32",
                "id": 7,
                "is_revised": true,
                "notes": null,
                "original": {
                  "activity": "Study session",
                  "date": "2026-12-03",
                  "end_time": "23:02",
                  "start_time": "21:02"
                },
                "plan_id": 1,
                "start_time": "21:02",
                "status": "planned",
                "timing": "upcoming",
                "version": 3
              }
            ],
            "weekday": "Thursday"
          }
        },
        "intent_source": "keyword"
      },
      "role": "assistant",
      "session_id": 12
    },
    "data": {
      "schedule": {
        "date": "2026-12-03",
        "has_schedule": true,
        "items": [
          {
            "activity": "Tea break",
            "date": "2026-12-03",
            "end_time": "20:17",
            "id": 9,
            "is_revised": false,
            "notes": null,
            "original": {
              "activity": "Tea break",
              "date": "2026-12-03",
              "end_time": "20:17",
              "start_time": "20:02"
            },
            "plan_id": 1,
            "start_time": "20:02",
            "status": "planned",
            "timing": "upcoming",
            "version": 1
          },
          {
            "activity": "Study session",
            "date": "2026-12-03",
            "end_time": "21:32",
            "id": 7,
            "is_revised": true,
            "notes": null,
            "original": {
              "activity": "Study session",
              "date": "2026-12-03",
              "end_time": "23:02",
              "start_time": "21:02"
            },
            "plan_id": 1,
            "start_time": "21:02",
            "status": "planned",
            "timing": "upcoming",
            "version": 3
          }
        ],
        "weekday": "Thursday"
      }
    },
    "intent": "TODAY_PLAN",
    "language": "en",
    "session_id": 12,
    "user_message": {
      "content": "What's my plan today?",
      "created_at": "2026-12-03T10:01:44Z",
      "id": 50,
      "intent": "TODAY_PLAN",
      "language": "en",
      "metadata": {},
      "role": "user",
      "session_id": 12
    }
  },
  "error": null,
  "success": true
}
```

### Send message – next activity

`POST /api/v1/chat/messages`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "message": "What should I do next?",
  "session_id": 12
}
```

Response `201`:
```json
{
  "data": {
    "ai_fallback_used": true,
    "assistant_message": {
      "content": "Your next task is Tea break at 20:02 on 2026-12-03.",
      "created_at": "2026-12-03T10:01:54Z",
      "id": 53,
      "intent": "NEXT_ACTIVITY",
      "language": "en",
      "metadata": {
        "ai_fallback": true,
        "confidence": 0.5,
        "data": {
          "next": [
            {
              "activity": "Tea break",
              "date": "2026-12-03",
              "end_time": "20:17",
              "id": 9,
              "is_revised": false,
              "notes": null,
              "original": {
                "activity": "Tea break",
                "date": "2026-12-03",
                "end_time": "20:17",
                "start_time": "20:02"
              },
              "plan_id": 1,
              "start_time": "20:02",
              "status": "planned",
              "version": 1
            },
            {
              "activity": "Study session",
              "date": "2026-12-03",
              "end_time": "21:32",
              "id": 7,
              "is_revised": true,
              "notes": null,
              "original": {
                "activity": "Study session",
                "date": "2026-12-03",
                "end_time": "23:02",
                "start_time": "21:02"
              },
              "plan_id": 1,
              "start_time": "21:02",
              "status": "planned",
              "version": 3
            },
            "... 1 more"
          ],
          "now": "2026-12-03T15:31+05:30"
        },
        "intent_source": "keyword"
      },
      "role": "assistant",
      "session_id": 12
    },
    "data": {
      "next": [
        {
          "activity": "Tea break",
          "date": "2026-12-03",
          "end_time": "20:17",
          "id": 9,
          "is_revised": false,
          "notes": null,
          "original": {
            "activity": "Tea break",
            "date": "2026-12-03",
            "end_time": "20:17",
            "start_time": "20:02"
          },
          "plan_id": 1,
          "start_time": "20:02",
          "status": "planned",
          "version": 1
        },
        {
          "activity": "Study session",
          "date": "2026-12-03",
          "end_time": "21:32",
          "id": 7,
          "is_revised": true,
          "notes": null,
          "original": {
            "activity": "Study session",
            "date": "2026-12-03",
            "end_time": "23:02",
            "start_time": "21:02"
          },
          "plan_id": 1,
          "start_time": "21:02",
          "status": "planned",
          "version": 3
        },
        "... 1 more"
      ],
      "now": "2026-12-03T15:31+05:30"
    },
    "intent": "NEXT_ACTIVITY",
    "language": "en",
    "session_id": 12,
    "user_message": {
      "content": "What should I do next?",
      "created_at": "2026-12-03T10:01:49Z",
      "id": 52,
      "intent": "NEXT_ACTIVITY",
      "language": "en",
      "metadata": {},
      "role": "user",
      "session_id": 12
    }
  },
  "error": null,
  "success": true
}
```

### Send message – save a memory

`POST /api/v1/chat/messages`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "message": "Remember that I prefer studying in the morning (9c4e)",
  "session_id": 12
}
```

Response `201`:
```json
{
  "data": {
    "ai_fallback_used": true,
    "assistant_message": {
      "content": "Got it, I'll remember: \"I prefer studying in the morning (9c4e)\". You can view or delete it any time in your memories.",
      "created_at": "2026-12-03T10:01:59Z",
      "id": 55,
      "intent": "MEMORY_SAVE",
      "language": "en",
      "metadata": {
        "ai_fallback": true,
        "confidence": 0.5,
        "data": {
          "memory": {
            "category": "other",
            "content": "I prefer studying in the morning (9c4e)",
            "created_at": "2026-12-03T10:01:56Z",
            "id": 5,
            "importance": 3,
            "is_active": true,
            "source": "chat_confirmed",
            "tags": [],
            "title": "I prefer studying in the morning (9c4e)",
            "updated_at": "2026-12-03T10:01:56Z"
          }
        },
        "intent_source": "keyword"
      },
      "role": "assistant",
      "session_id": 12
    },
    "data": {
      "memory": {
        "category": "other",
        "content": "I prefer studying in the morning (9c4e)",
        "created_at": "2026-12-03T10:01:56Z",
        "id": 5,
        "importance": 3,
        "is_active": true,
        "source": "chat_confirmed",
        "tags": [],
        "title": "I prefer studying in the morning (9c4e)",
        "updated_at": "2026-12-03T10:01:56Z"
      }
    },
    "intent": "MEMORY_SAVE",
    "language": "en",
    "session_id": 12,
    "user_message": {
      "content": "Remember that I prefer studying in the morning (9c4e)",
      "created_at": "2026-12-03T10:01:54Z",
      "id": 54,
      "intent": "MEMORY_SAVE",
      "language": "en",
      "metadata": {},
      "role": "user",
      "session_id": 12
    }
  },
  "error": null,
  "success": true
}
```

### Send message – general chat while AI quota is exhausted → 503

`POST /api/v1/chat/messages`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

The user message is stored before the AI call fails; no assistant message is stored.

Request:
```json
{
  "message": "Tell me something interesting about space",
  "session_id": 12
}
```

Response `503`:
```json
{
  "data": null,
  "error": {
    "code": "AI_QUOTA_EXCEEDED",
    "message": "AI service quota exhausted. Please check the OpenAI account billing."
  },
  "success": false
}
```

### Send message – validation error

`POST /api/v1/chat/messages`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "message": "   "
}
```

Response `422`:
```json
{
  "data": null,
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "'message' is required and must be a non-empty string."
  },
  "success": false
}
```

### List sessions

`GET /api/v1/chat/sessions?limit=5`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": [
    {
      "created_at": "2026-12-03T10:01:44Z",
      "id": 12,
      "is_active": true,
      "last_message_at": "2026-12-03T10:01:59Z",
      "message_count": 7,
      "title": "Daily planning 9c4e",
      "user_id": 1
    },
    {
      "created_at": "2026-12-03T09:58:32Z",
      "id": 10,
      "is_active": true,
      "last_message_at": "2026-12-03T09:59:04Z",
      "message_count": 5,
      "title": "Motivate me! I need some energy to keep going today.",
      "user_id": 1
    },
    "... 3 more"
  ],
  "error": null,
  "meta": {
    "limit": 5,
    "offset": 0,
    "total": 7
  },
  "success": true
}
```

### Conversation history

`GET /api/v1/chat/sessions/12/messages`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": [
    {
      "content": "What's my plan today?",
      "created_at": "2026-12-03T10:01:44Z",
      "id": 50,
      "intent": "TODAY_PLAN",
      "language": "en",
      "metadata": {},
      "role": "user",
      "session_id": 12
    },
    {
      "content": "Your plan for today:\n- 8:02 PM to 8:17 PM: Tea break\n- 9:02 PM to 9:32 PM: Study session (revised; originally 9:02 PM-11:02 PM)",
      "created_at": "2026-12-03T10:01:49Z",
      "id": 51,
      "intent": "TODAY_PLAN",
      "language": "en",
      "metadata": {
        "ai_fallback": true,
        "confidence": 0.5,
        "data": {
          "schedule": {
            "date": "2026-12-03",
            "has_schedule": true,
            "items": [
              {
                "activity": "Tea break",
                "date": "2026-12-03",
                "end_time": "20:17",
                "id": 9,
                "is_revised": false,
                "notes": null,
                "original": {
                  "activity": "Tea break",
                  "date": "2026-12-03",
                  "end_time": "20:17",
                  "start_time": "20:02"
                },
                "plan_id": 1,
                "start_time": "20:02",
                "status": "planned",
                "timing": "upcoming",
                "version": 1
              },
              {
                "activity": "Study session",
                "date": "2026-12-03",
                "end_time": "21:32",
                "id": 7,
                "is_revised": true,
                "notes": null,
                "original": {
                  "activity": "Study session",
                  "date": "2026-12-03",
                  "end_time": "23:02",
                  "start_time": "21:02"
                },
                "plan_id": 1,
                "start_time": "21:02",
                "status": "planned",
                "timing": "upcoming",
                "version": 3
              }
            ],
            "weekday": "Thursday"
          }
        },
        "intent_source": "keyword"
      },
      "role": "assistant",
      "session_id": 12
    },
    "... 5 more"
  ],
  "error": null,
  "meta": {
    "limit": 100,
    "offset": 0,
    "total": 7
  },
  "success": true
}
```

### Search chat history

`GET /api/v1/chat/history/search?q=plan`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": [
    {
      "content": "Your plan for today:\n- 8:02 PM to 8:17 PM: Tea break\n- 9:02 PM to 9:32 PM: Study session (revised; originally 9:02 PM-11:02 PM)",
      "created_at": "2026-12-03T10:01:49Z",
      "id": 51,
      "intent": "TODAY_PLAN",
      "language": "en",
      "metadata": {
        "ai_fallback": true,
        "confidence": 0.5,
        "data": {
          "schedule": {
            "date": "2026-12-03",
            "has_schedule": true,
            "items": [
              {
                "activity": "Tea break",
                "date": "2026-12-03",
                "end_time": "20:17",
                "id": 9,
                "is_revised": false,
                "notes": null,
                "original": {
                  "activity": "Tea break",
                  "date": "2026-12-03",
                  "end_time": "20:17",
                  "start_time": "20:02"
                },
                "plan_id": 1,
                "start_time": "20:02",
                "status": "planned",
                "timing": "upcoming",
                "version": 1
              },
              {
                "activity": "Study session",
                "date": "2026-12-03",
                "end_time": "21:32",
                "id": 7,
                "is_revised": true,
                "notes": null,
                "original": {
                  "activity": "Study session",
                  "date": "2026-12-03",
                  "end_time": "23:02",
                  "start_time": "21:02"
                },
                "plan_id": 1,
                "start_time": "21:02",
                "status": "planned",
                "timing": "upcoming",
                "version": 3
              }
            ],
            "weekday": "Thursday"
          }
        },
        "intent_source": "keyword"
      },
      "role": "assistant",
      "session_id": 12
    },
    {
      "content": "What's my plan today?",
      "created_at": "2026-12-03T10:01:44Z",
      "id": 50,
      "intent": "TODAY_PLAN",
      "language": "en",
      "metadata": {},
      "role": "user",
      "session_id": 12
    },
    "... 17 more"
  ],
  "error": null,
  "success": true
}
```

### Search – query too short → 422

`GET /api/v1/chat/history/search?q=a`

Headers: `X-User-Id: 1`

Response `422`:
```json
{
  "data": null,
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Query 'q' must be at least 2 characters."
  },
  "success": false
}
```

### Delete session

`DELETE /api/v1/chat/sessions/12`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": {
    "deleted": 12
  },
  "error": null,
  "success": true
}
```


## Notifications & scheduler

### Run scheduler reconcile now (all active users)

`POST /api/v1/scheduler/run`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": {
    "checkin_prompts": 0,
    "closures": 0,
    "goal_prompts": 0,
    "missed_marked": 0,
    "recovered_prompts": 0,
    "reports": 0
  },
  "error": null,
  "success": true
}
```

### Scheduler status

`GET /api/v1/scheduler/status`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": {
    "jobs": [
      {
        "id": "recovery",
        "next_run": "2026-12-03T15:38:57.927152+05:30"
      },
      {
        "id": "hourly_checkin",
        "next_run": "2026-12-03T16:00:05+05:30"
      },
      "... 3 more"
    ],
    "last_reconcile": "2026-12-03T15:32:03+05:30",
    "last_result": {
      "checkin_prompts": 0,
      "closures": 0,
      "goal_prompts": 0,
      "missed_marked": 0,
      "recovered_prompts": 0,
      "reports": 0
    },
    "reason": null,
    "running": true,
    "timezone": "Asia/Kolkata",
    "tracking_window": "09:00-21:00"
  },
  "error": null,
  "success": true
}
```

### Poll notifications

`GET /api/v1/notifications?limit=5`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": [
    {
      "created_at": "2026-12-03T09:30:05Z",
      "id": 6,
      "message": "It's 3:00 PM. What did you do between 2:00 PM and 3:00 PM?",
      "payload": {
        "date": "2026-12-03",
        "end_time": "15:00",
        "planned": null,
        "start_time": "14:00"
      },
      "read_at": "2026-12-03T10:01:09Z",
      "slot_id": 21,
      "status": "dismissed",
      "title": "Hourly check-in",
      "type": "hourly_checkin_prompt"
    },
    {
      "created_at": "2026-12-03T08:30:05Z",
      "id": 5,
      "message": "It's 2:00 PM. What did you do between 1:00 PM and 2:00 PM?",
      "payload": {
        "date": "2026-12-03",
        "end_time": "14:00",
        "planned": null,
        "start_time": "13:00"
      },
      "read_at": "2026-12-03T10:01:09Z",
      "slot_id": 20,
      "status": "read",
      "title": "Hourly check-in",
      "type": "hourly_checkin_prompt"
    },
    "... 3 more"
  ],
  "error": null,
  "meta": {
    "limit": 5,
    "offset": 0,
    "total": 6,
    "unread": 0
  },
  "success": true
}
```

### Mark notification read

`POST /api/v1/notifications/6/read`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": {
    "created_at": "2026-12-03T09:30:05Z",
    "id": 6,
    "message": "It's 3:00 PM. What did you do between 2:00 PM and 3:00 PM?",
    "payload": {
      "date": "2026-12-03",
      "end_time": "15:00",
      "planned": null,
      "start_time": "14:00"
    },
    "read_at": "2026-12-03T10:02:04Z",
    "slot_id": 21,
    "status": "read",
    "title": "Hourly check-in",
    "type": "hourly_checkin_prompt"
  },
  "error": null,
  "success": true
}
```

### Set notification status

`PATCH /api/v1/notifications/6`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "status": "dismissed"
}
```

Response `200`:
```json
{
  "data": {
    "created_at": "2026-12-03T09:30:05Z",
    "id": 6,
    "message": "It's 3:00 PM. What did you do between 2:00 PM and 3:00 PM?",
    "payload": {
      "date": "2026-12-03",
      "end_time": "15:00",
      "planned": null,
      "start_time": "14:00"
    },
    "read_at": "2026-12-03T10:02:04Z",
    "slot_id": 21,
    "status": "dismissed",
    "title": "Hourly check-in",
    "type": "hourly_checkin_prompt"
  },
  "error": null,
  "success": true
}
```

### Set notification status – invalid → 422

`PATCH /api/v1/notifications/1`

Headers: `X-User-Id: 1`, `Content-Type: application/json`

Request:
```json
{
  "status": "archived"
}
```

Response `422`:
```json
{
  "data": null,
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "'status' must be read, dismissed or unread."
  },
  "success": false
}
```

### Mark all read

`POST /api/v1/notifications/read-all`

Headers: `X-User-Id: 1`

Response `200`:
```json
{
  "data": {
    "updated": 0
  },
  "error": null,
  "success": true
}
```


## Common errors

### Non-integer X-User-Id → 422

`GET /api/v1/memory/profile`

Headers: `X-User-Id: abc`

Response `422`:
```json
{
  "data": null,
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "X-User-Id header must be an integer."
  },
  "success": false
}
```

### Unknown user → 404

`GET /api/v1/memory/profile`

Headers: `X-User-Id: 999999`

Response `404`:
```json
{
  "data": null,
  "error": {
    "code": "NOT_FOUND",
    "message": "User 999999 not found."
  },
  "success": false
}
```

### Unknown route → 404

`GET /api/v1/does-not-exist`

Headers: `X-User-Id: 1`

Response `404`:
```json
{
  "data": null,
  "error": {
    "code": "NOT_FOUND",
    "message": "The requested URL was not found on the server. If you entered the URL manually please check your spelling and try again."
  },
  "success": false
}
```

### Wrong method → 405

`DELETE /api/v1/schedules/today`

Headers: `X-User-Id: 1`

Response `405`:
```json
{
  "data": null,
  "error": {
    "code": "METHOD_NOT_ALLOWED",
    "message": "The method is not allowed for the requested URL."
  },
  "success": false
}
```

### Malformed JSON body → 422

`POST /api/v1/schedules/items`

Headers: `X-User-Id: 1`

Response `422`:
```json
{
  "data": null,
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Request body must be valid JSON."
  },
  "success": false
}
```
