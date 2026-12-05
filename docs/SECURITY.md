# QueryCraft AI — Security Architecture & Threat Model

QueryCraft AI is designed under a **Zero-Trust SQL Execution Model**. The system treats all natural language inputs and model-generated outputs as untrusted data.

---

## 1. Multi-Layer SQL Defense Model

```mermaid
flowchart TD
    NL[User Question] --> Prompt[Prompt Assembly with Redacted Context]
    Prompt --> LLM[Model Generation]
    LLM --> Clean[Fence Stripping & Whitespace Normalization]
    Clean --> L1[Layer 1: SQLGlot AST Validation]
    L1 -- Reject Unsafe/DDL/Multi --> Err1[400 UNSAFE_SQL]
    L1 -- Pass Valid Read-Only SELECT --> L2[Layer 2: Read-Only SQLite Connection URI]
    L2 --> L3[Layer 3: Timeout Progress Handler]
    L3 -- Exceeds 5.0s --> Err2[408 SQL_TIMEOUT]
    L3 -- Complete --> L4[Layer 4: Hard Row Limit Truncation]
    L4 --> Response[Sanitized Execution Result]
```

### Layer 1: SQLGlot AST Validation (`app/services/sql_validator.py`)
- **Single-Statement Enforcement**: Parses SQL with SQLGlot dialect `sqlite`. Rejects semicolons and multi-statement payloads.
- **Strict Read-Only AST**: Rejects any statement that is not a `Select` or a read-only `Expression` (CTE `WITH ... SELECT`).
- **Disallowed Nodes**: Explicitly blocks `Insert`, `Update`, `Delete`, `Drop`, `Create`, `Alter`, `Command`, `Transaction`, `Pragma`, `Attach`, and file system calls.
- **SQL Injection Defenses**: Evaluated against 10 distinct prompt injection and SQL injection test suites in `tests/security/test_sql_security.py` (100% rejection rate).

### Layer 2: Read-Only SQLite Engine (`app/services/sql_executor.py`)
- **Immutable URI Mode**: Connections are opened strictly via `file:{path}?mode=ro` (URI connection). The SQLite engine itself rejects any write operations at the OS and VFS layer.
- **Query Timeout**: SQLite progress handler (`sqlite3.Connection.set_progress_handler`) terminates execution if running longer than `sql_timeout_seconds` (default: 5.0 seconds).
- **Hard Row Limits**: Maximum rows returned are capped by `max_result_rows` (default: 200). Queries returning large datasets are safely truncated without overflowing memory.

---

## 2. Model Key Isolation & Credential Security
- **Pydantic `SecretStr`**: The `GROQ_API_KEY` is loaded into Pydantic's `SecretStr` type.
- **Zero Accidental Logging**: `SecretStr` overrides `__repr__` and `__str__` to output `**********`.
- **Log Sanitization**: Application log formatters actively redact API keys, bearer tokens, and credentials before outputting to streams.
- **No Git Leakage**: `.gitignore` explicitly excludes `.env`, `*.env`, `data/usage.jsonl`, credentials, and temporary databases.

---

## 3. Honest Intent Boundary & No DB Bleed
- **Path Separation**: The `coordinate_query` orchestrator strictly partitions requests into `database` vs `general`.
- **Zero DB Access on General Path**: The general QA path (`app/services/general_qa.py`) does not instantiate database connections, execute SQL, or inspect schemas.
- **Honest Refusal**: Inquiries requesting live stock prices, weather, news, or external system state return an explicit disclaimer rather than hallucinating or attempting external network access.

---

## 4. Evaluator Isolation
- **Gold SQL Isolation**: Gold SQL queries from the Spider benchmark are never passed into model prompts or pipeline components.
- **Offline Evaluation Only**: Evaluator logic (`app/evaluation/`) runs strictly in evaluation mode to score generated queries against gold execution results using table-level multiset equivalence (`docs/EQUIVALENCE.md`).
