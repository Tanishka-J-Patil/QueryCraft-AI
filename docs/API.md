# QueryCraft AI — API Documentation

QueryCraft AI exposes a secure, high-performance RESTful API built with **FastAPI** for database-only Natural Language to SQL:
Schema-aware SQL generation, AST validation, and read-only SQLite execution with safety bounds.

---

## Base URL

By default, the server runs at:
```
http://127.0.0.1:8001
```

---

## Endpoints Summary

| Method | Endpoint | Description | Auth Required |
|---|---|---|---|
| `GET` | `/health` | Service health status, configured models, registry state | No |
| `GET` | `/api/databases` | List all discovered SQLite databases and statistics | No |
| `POST` | `/api/query` | Natural language database query interface | No (API key in `.env`) |

---

## 1. GET `/health`

Returns service health, LLM provider info, and whether databases are loaded.

### Request
```http
GET /health HTTP/1.1
Host: 127.0.0.1:8001
Accept: application/json
```

### Response (`200 OK`)
```json
{
  "status": "ok",
  "provider": "groq",
  "models_configured": true,
  "database_registry_loaded": true
}
```

---

## 2. GET `/api/databases`

Discovers and lists all SQLite databases available in the configured Spider directory, including file size, table counts, and row counts.

### Request
```http
GET /api/databases HTTP/1.1
Host: 127.0.0.1:8001
Accept: application/json
```

### Response (`200 OK`)
```json
[
  {
    "id": "concert_singer",
    "name": "Concert Singer",
    "path": "data/spider/database/concert_singer/concert_singer.sqlite",
    "size_bytes": 131072,
    "table_count": 4,
    "total_rows": 58
  },
  {
    "id": "flight_2",
    "name": "Flight 2",
    "path": "data/spider/database/flight_2/flight_2.sqlite",
    "size_bytes": 262144,
    "table_count": 3,
    "total_rows": 1240
  }
]
```

---

## 3. POST `/api/query`

Main query endpoint. Accepts natural language questions. It automatically routes the request according to intent classification:

### Request Body Schema (`QueryRequest`)

| Field | Type | Required | Default | Description |
|---|---|---|---|---|
| `question` | `string` | **Yes** | — | Natural language question (1–1000 chars). |
| `database_id` | `string` | **Yes** | — | Target database ID from `/api/databases`. |
| `configuration` | `string` | Optional | `"A2"` | Pipeline configuration: `"A0"`, `"A1"`, or `"A2"`. |

---

### Example A: Database Query (`intent = "database"`)

#### Request
```json
{
  "question": "Show all singers ordered by their age in descending order.",
  "database_id": "concert_singer",
  "configuration": "A2"
}
```

#### Response (`200 OK`)
```json
{
  "request_id": "1a2b3c4d-5e6f-7a8b-9c0d-1e2f3a4b5c6d",
  "intent": "database",
  "configuration": "A2",
  "model_used": "openai/gpt-oss-20b",
  "routing_reason": "simple_query_single_table",
  "escalated": false,
  "status": "success",
  "sql": "SELECT name, age FROM singer ORDER BY age DESC",
  "columns": ["name", "age"],
  "rows": [
    ["Joe Cocker", 70],
    ["David Bowie", 69],
    ["Alanis Morissette", 40]
  ],
  "row_count": 3,
  "truncated": false,
  "latency_ms": 420.2,
  "error": null
}
```

---

## Error Handling & Status Codes

QueryCraft AI uses standardized error envelopes for all failure modes:

```json
{
  "error": {
    "code": "DATABASE_NOT_FOUND",
    "message": "Database 'unknown_db' is not registered."
  }
}
```

### Standard Error Codes

| Error Code | HTTP Status | Description |
|---|---|---|
| `DATABASE_NOT_FOUND` | `404` | Requested database ID does not exist in registry. |
| `UNSUPPORTED_QUESTION` | `200` | Conceptual or unrelated question rejected before SQL generation. |
| `INTENT_UNCLEAR` | `400` | Question is empty, purely whitespace, or uninterpretable. |
| `INVALID_SQL` | `400` | Generated SQL failed AST parsing or syntax validation. |
| `UNSAFE_SQL` | `400` | SQL contained DDL/DML, multi-statement, or blocked constructs. |
| `SQL_EXECUTION_ERROR` | `400` | SQLite runtime error during query execution. |
| `SQL_TIMEOUT` | `408` | Query exceeded maximum allowed execution time (default: 5.0s). |
| `MODEL_RATE_LIMIT` | `429` | Application RPM target reached; wait before retrying. |
| `MODEL_DAILY_QUOTA` | `429` | Daily application request budget reached. |
| `INTERNAL_ERROR` | `500` | Unexpected server error. |
