# QueryCraft AI — Architecture

> Status: Phase 0 baseline — 2026-11-17

## Overview

QueryCraft AI is a FastAPI-backed natural-language database assistant.  
It supports two **fully separate** request paths:

1. **NL-to-SQL path** — inspects a real SQLite schema, generates validated SQL, executes read-only, returns actual rows.
2. **General-answer path** — answers conceptual/conversational questions via the LLM; never touches the database.

Three configurations are compared: **A0** (direct baseline), **A1** (schema-aware pipeline), **A2** (cost-aware routing).

---

## Request Flow

```
Client
  │
  ▼
FastAPI (validate input, attach request_id)
  │
  ▼
Request Coordinator
  │
  ├─► Intent Decision (deterministic rules)
  │       ├── general  ──► General Answer Handler ──► Groq Client ──► Usage Ledger
  │       ├── unclear  ──► Clarification response
  │       └── database ──► Database path (below)
  │
  └─► Database Path
        ├── Database Registry (ID → trusted path)
        ├── Schema Inspector (sqlite_master + PRAGMAs, cached)
        ├── Schema Selector (relevant tables/columns)
        │
        ├─[A0]─► SQL Generator (bounded schema prompt)
        ├─[A1]─► Query Planner → SQL Generator → Repair Handler (max 2)
        └─[A2]─► Model Router → (small or strong) → A1 pipeline → Repair/Escalate (once)
              │
              ▼
        SQL Validator (SQLGlot, AST-based, SQLite dialect)
              │
              ▼
        SQLite Executor (read-only URI, timeout, row cap)
              │
              ▼
        Result Formatter → Usage Ledger → Response
```

---

## Components and Responsibilities

| Component | Responsibility | Must NOT |
|---|---|---|
| API layer | Validate input, return response | Hold API keys client-side |
| Request coordinator | Orchestrate | Become one giant function |
| Intent decision | Classify database / general / unclear | Use an LLM call if deterministic logic suffices |
| Schema inspector | Read SQLite schema + FKs, cache by mtime/hash | Guess schema |
| Schema selector | Pick relevant tables/columns | Omit required joins |
| Query planner (A1) | Build structured plan | Execute SQL |
| Model router (A2) | Choose small or strong deterministically | Call both models per request |
| Groq client | Make provider requests, normalize errors | Retry forever |
| SQL validator | Enforce safe read-only SQL (SQLGlot AST) | Trust model output |
| SQLite executor | Run one validated SELECT read-only | Execute writes or multiple statements |
| Repair handler | Retry within fixed cap (max 2) | Loop without limit |
| General answer handler | Answer non-database questions | Access the database |
| Usage ledger | Record model, tokens, latency, error, route | Store secrets |
| Benchmark evaluator | Compare generated vs gold results | Leak gold SQL into generation |

---

## Configurations

| Config | Description | Models |
|---|---|---|
| A0 | Direct: question + bounded schema → SQL → validate → execute | Small (default) |
| A1 | Schema-aware pipeline: select tables → plan → SQL → repair (max 2) | Small (default) |
| A2 | A1 + cost-aware routing: simple→small, complex→strong, one escalation | Small or Strong |

---

## Repository Layout (target)

```
QueryCraft-AI/
├── app/
│   ├── main.py
│   ├── api/          routes.py, schemas.py
│   ├── core/         config.py, errors.py, logging_config.py
│   ├── services/     coordinator, intent, general_qa, schema_inspector,
│   │                 schema_selector, query_planner, sql_generator,
│   │                 sql_validator, sql_executor, model_router,
│   │                 repair, result_formatter
│   ├── providers/    groq_client.py, api_budget.py
│   ├── evaluation/   dataset, evaluator, runner, metrics
│   └── storage/      usage_ledger.py
├── scripts/          check_groq, inspect_spider, run_smoke, export_results
├── tests/            unit/, integration/, security/
├── benchmark/        manifest_75.json, results/
├── docs/             ARCHITECTURE.md, API.md, EQUIVALENCE.md, SECURITY.md, RESULTS.md
├── data/             (gitignored) spider/, usage.jsonl
├── PLAN.md
├── pyproject.toml
├── .env.example
├── .gitignore
└── README.md
```

---

## Spider Dataset Layout (discovered 2026-11-17)

```
data/spider/
├── dev.json           # 1,034 questions, 20 distinct db_ids
├── tables.json        # schema + FK evidence for all databases
└── database/
    └── <db_id>/
        └── <db_id>.sqlite   # all 20 dev db_ids present ✓
```

- **Total database folders on disk:** 166 (146 not referenced by dev.json — train/other splits)
- **Train/test files**: not read, not loaded, not committed
- **data/** is gitignored; no dataset file is committed

---

## Models (Groq, 2026-11-17)

| Role | Model ID | Used by |
|---|---|---|
| Small | `openai/gpt-oss-20b` | A0, A1, A2 simple, general questions |
| Strong | `openai/gpt-oss-120b` | A2 complex, A2 escalation |

Both IDs are configurable via `.env`. Rate limit snapshot (2026-11-17): 30 req/min, 1,000 req/day, 8,000 tok/min, 200,000 tok/day — treat as dated observation.

---

## Safety Rules (non-negotiable in every configuration)

- SQL validated with SQLGlot AST before execution (not substring checks)
- Only one `SELECT` (or read-only `WITH … SELECT`) per request
- SQLite opened in read-only URI mode + `PRAGMA query_only`
- Query timeout via progress handler (default 5 s)
- Row cap with truncation metadata (default 200)
- Database IDs mapped through a trusted registry — never concatenated into paths
- Gold SQL never sent to generation model
