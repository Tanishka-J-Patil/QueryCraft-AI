
======================================================================
0. PROJECT SUMMARY
======================================================================
QueryCraft AI is an API-backed natural-language database assistant with two separate paths:

1. Database question answering (NL-to-SQL): the user asks an English question about the
   selected SQLite database. The system inspects the real schema, decides whether the question
   is answerable, generates SQL, validates it, executes it read-only, and returns the SQL plus
   the actual result rows.
2. General-purpose question answering: for questions unrelated to the database (for example
   "What is machine learning?") it answers like a normal LLM chat. This path must never
   generate or execute SQL and never touch the database.

Live users can type any question; the system is NOT limited to Spider questions. Spider is
used only for offline benchmarking.

The project compares three database-query configurations:
- A0 Direct baseline: question + bounded schema text -> model generates SQL -> validate -> execute.
- A1 Schema-aware fixed pipeline: inspect schema, select relevant tables/columns, find join
  paths, build a structured query plan, validate the plan, generate SQL, validate SQL, execute,
  bounded repair (max 2).
- A2 Cost-aware routing: A1 pipeline plus a deterministic router that uses the small model for
  simple questions, the strong model for complex ones, and escalates once on a recoverable
  small-model failure.

Decisions already made:
- Database engine: SQLite. API framework: FastAPI. SQL parsing/validation: SQLGlot.
- Provider: Groq. Small model (A2 simple / general default): openai/gpt-oss-20b.
  Strong model: openai/gpt-oss-120b. Both IDs must stay configurable via .env.
- Benchmark: Spider development split, 75 questions (NOT 50, NOT 200), seed 42, configurable
  size, one fixed manifest shared by A0, A1 and A2. The 75 limit applies only to the offline
  benchmark, not to live user questions.
- Gold SQL is used only by the offline evaluator, never in generation prompts or app routes.
- Implementation style: small modules, tests, phase gates, no unnecessary frameworks.
- Do NOT add: Docker, React, SQLAlchemy, PostgreSQL, Redis, vector databases, LangChain,
  LangGraph, CrewAI, AutoGen, agent frameworks, or a graph library (a small adjacency
  structure with breadth-first search is enough). Ask me first if you think one is needed.

======================================================================
1. PRODUCT BEHAVIOUR
======================================================================
A live user can: select one database from the configured registry, enter a free-text
question, submit it, see whether it was treated as a database or general question, see
generated SQL and real execution results for database questions, see a normal answer for
general questions, and see clear errors (unanswerable by schema, quota exhausted, failed
request). Example prompts may be shown as suggestions but must not restrict input.

Behaviour examples:
- Answerable database question ("Which department has the highest average salary?"):
  classify as database, inspect schema, confirm required data exists, plan with real table and
  column names, generate read-only SQL, parse and validate, execute against SQLite, return SQL,
  columns, rows, row count and status. Results must come from actual execution.
- Unsupported by schema ("Show employee passport numbers" when no such column exists): say the
  selected database does not contain the required information. Do not invent columns or SQL.
- Live external data ("Show the weather in Pune"): there is no live-data integration, so say
  it cannot retrieve live data. Never invent current facts.
- General question ("Explain supervised vs unsupervised learning"): classify general, send to
  the configured model, return a normal answer, no database inspection, no SQL, record usage.
- Ambiguous ("Show the best one"): ask a short clarification instead of guessing.

The app must not: restrict users to Spider questions; treat all English as SQL; send unrelated
questions through SQL generation; execute model output before validation; fabricate results
when execution fails; invent tables, columns, relationships or live facts; send gold SQL or
gold rows to the model; retry quota-exhausted requests endlessly; silently switch providers or
model IDs; expose the API key to a browser; silently add databases, services or frameworks.

======================================================================
2. ARCHITECTURE
======================================================================
Request flow: FastAPI validation -> request coordinator -> intent decision (database /
general / unclear). General path: Groq client -> answer -> usage ledger. Database path:
database registry -> schema inspection/cache -> schema relevance and answerability ->
configuration (A0/A1/A2) -> model routing (A2 only) -> SQL generation or plan -> SQLGlot
validation -> read-only SQLite execution -> bounded repair/escalation -> result formatting ->
usage ledger.

Responsibilities (a component must not do what is in brackets):
- API layer: validate input, return response [hold API keys client-side].
- Request coordinator: orchestrate [become one giant function].
- Intent decision: choose database/general/unclear [use an extra LLM call if deterministic
  logic suffices; add a model call only if tests show it is needed and I approve].
- Schema inspector: read SQLite schema and foreign keys [guess schema].
- Schema selector: find relevant tables/columns [omit required join relationships].
- Query planner: create the structured plan for A1 [execute SQL].
- Model router: choose small or strong for A2 [call both models on every request].
- Groq client: make provider requests, normalize errors [retry forever].
- SQL validator: enforce safe SQL [trust model output].
- SQLite executor: run validated SQL read-only [execute writes or multiple statements].
- Repair handler: repair a failed query within a fixed cap [loop without limit].
- General answer handler: answer non-database questions [access the database].
- Usage ledger: record model, tokens, latency, error, route [store secrets].
- Benchmark evaluator: compare against gold data [leak gold SQL into generation].

Intent decision output is structured: intent in {database, general, unclear}, confidence
(internal heuristic only, never presented as a calibrated probability), reason,
clarification_question. Rules: list/count/filter/compare/aggregate/rank/summarize requests
about records in the selected database are database questions; conceptual questions (for
example "What is normalization?") are general unless they explicitly ask about the selected
database; mixed requests: answer the general part and ask whether to also run a database query;
live external data without integration: explain the limitation; unanswerable by schema: return
a schema-grounded unsupported response, never fabricated SQL. Cover intent with unit tests for
paraphrases, ambiguous, mixed and unrelated inputs.

======================================================================
3. MODELS AND GROQ INTEGRATION
======================================================================
Environment (placeholders only in .env.example):
  LLM_PROVIDER=groq
  GROQ_API_KEY=
  SMALL_MODEL=openai/gpt-oss-20b
  STRONG_MODEL=openai/gpt-oss-120b
Model IDs can change: keep them configurable and record the date they were last tested.

Small model: straightforward questions, simple filters/projections, basic counts and
aggregations, low-complexity A2 requests, general questions by default.
Strong model: multi-table questions with several joins, nested queries, complex aggregations,
questions needing careful interpretation, A2 escalation after a defined small-model failure.
Do not assume the strong model is always more accurate; measure it.

A2 routing policy: estimate complexity from transparent features (likely table count, joins
required, aggregation/grouping, nested query or set operation, multiple conditions, ambiguous
or multi-step wording). Clearly simple -> small model. Clearly complex -> strong model. If the
small model returns invalid SQL, references nonexistent columns, or fails a recoverable
execution check -> escalate ONCE to the strong model. Do NOT escalate for: schema-unsupported
requests, unsafe SQL requests, authentication failure, exhausted quota, or provider outage
with no retry budget. Record routing reason, initial model, final model and escalation. The
router is deterministic and unit-testable and never calls both models for every question.

General questions: one model per request (default small, optional strong via config). Never
claim live web access or real-time data.

Key and model smoke test (scripts/check_groq.py): load GROQ_API_KEY from .env and fail if
missing; optionally list models; make one tiny completion to each model (prompt "Reply with
only: Working", small max_completion_tokens); print model ID, success/failure, latency and
token usage; never print the key or the environment; redact anything sensitive. A model-list
entry is not proof of inference access: only a successful completion counts. Run it only
after I approve live calls.

Rate limits: my console snapshot (17 Nov 2026) shows, for both models, 30 requests/min,
1,000 requests/day, 8,000 tokens/min, 200,000 tokens/day. Treat this as a dated snapshot, not
a guarantee, and do not assume other accounts have the same quota. Build application-side
limits below the provider limits, configurable via env, for example:
  APP_SMALL_RPM=20, APP_STRONG_RPM=20
  APP_SMALL_DAILY_REQUEST_BUDGET=700, APP_STRONG_DAILY_REQUEST_BUDGET=700
  APP_SMALL_TPM_TARGET=6000, APP_STRONG_TPM_TARGET=6000
  APP_MAX_CONCURRENT_LLM_REQUESTS=1
These are application safety targets, not Groq's limits; never hardcode them.
Required handling: respect Retry-After/reset headers when present; on transient rate limits
wait and retry within a small configured cap; on daily quota exhaustion stop requests for that
model (no repeated retries); invalid key -> stop and report a configuration error; unknown
model/permission error -> stop and report a model-access error; temporary 5xx -> bounded
exponential backoff with jitter; no concurrent retry storms; never silently switch provider;
small->strong fallback only for recoverable generation/validation problems and only if the
strong model has budget left (it is not a fix for account-wide exhaustion).

Usage ledger (JSONL, one record per model request): request_id (uuid), timestamp_utc, path
(database/general), configuration, model, routing_reason, escalated, attempt, prompt_tokens,
completion_tokens, total_tokens, latency_ms, status, error_type. Use real Groq usage values;
if usage is missing store null, never invent it. Never log API keys, authorization headers or
sensitive prompts. Benchmark records additionally hold question_id, db_id, generated_sql,
execution status, result hash, evaluator outcome, repair attempts, tool calls, and cost only if
pricing is verified (otherwise omit or label unavailable).

======================================================================
4. SPIDER DATASET
======================================================================
Spider is an offline text-to-SQL evaluation set, not a live-question whitelist. Expected layout
(Phase 0 must discover and record the real one): data/spider/dev.json, data/spider/tables.json,
data/spider/database/<db_id>/<db_id>.sqlite (plus schema.sql, which is not used at runtime).
Rules: use the development split only; do not load train or test files; never pass gold SQL,
gold rows or evaluator labels to the generation model; keep dataset files and databases out of
Git and unmodified; record dataset source/version and file hashes where practical; verify that
every selected question's database file exists; never silently skip a missing database, report
it. Create a committed manifest benchmark/manifest_75.json with: dataset version/hash, sample
size 75, seed 42, selected question IDs, database IDs, creation date, config/prompt version.
All configurations use the same manifest.
4.4 Dataset footprint (keep, prune, protect)
- Always keep dev.json and tables.json (tables.json is the schema and foreign-key evidence).
- After manifest_75.json is generated and verified, compute the set of db_ids used by the 75
  selected questions and report it (names and count). Those SQLite databases are the REQUIRED
  set. Keep every one of them, together with the data/spider/ folder layout.
- Keep the whole dataset outside Git: data/ stays in .gitignore. Never commit dev.json,
  tables.json or any .sqlite file. Only manifest_75.json and small docs/results files may be
  committed.
- Do NOT delete or move any original Spider file or the original download until the manifest is
  finalized, gold-vs-gold passes at 100%, and I explicitly approve. Pruning is optional: you
  may list the unused database folders and their total size, but you must ask me before
  removing anything, and the default action is to leave everything in place.
- Never read, load or copy train or test files, even if they exist in the folder.
- If any required database is missing or unreadable, report it by name. Do not skip the
  question silently and do not replace it with another one without my approval.
======================================================================
5. SQL SAFETY AND EXECUTION (mandatory in every configuration)
======================================================================
Allow only one read-only query. Reject: INSERT, UPDATE, DELETE, DROP, ALTER, CREATE, ATTACH,
DETACH, PRAGMA (unless an internal, non-user-generated safe pragma is required), multiple
statements, transaction control, extension loading, and any SQL that cannot be parsed
confidently. Use the SQLGlot AST (SQLite dialect), not substring checks.
Execution controls: SQLite read-only mode (URI mode=ro), PRAGMA query_only, a query timeout via
progress handler (default 5 s), maximum returned rows (default 200) with truncation metadata,
optional max cell length, query cancellation on timeout, no arbitrary filesystem paths from
users, database IDs mapped through a trusted registry (never concatenated into paths),
parameterized values where values are supplied separately. Never modify Spider databases.
Validation stages: 1) strip Markdown fences; 2) extract exactly one statement; 3) parse with
SQLGlot; 4) confirm SELECT or read-only WITH ... SELECT; 5) reject multiple statements;
6) check tables/columns against the selected schema where possible; 7) reject dangerous
constructs; 8) apply the row limit without changing semantics unexpectedly; 9) execute
read-only; 10) return results only after successful execution. Failed validation means do not
execute.
Normalized error codes: INVALID_SQL, UNSAFE_SQL, UNKNOWN_TABLE_OR_COLUMN, QUERY_TIMEOUT,
ROW_LIMIT_REACHED, DATABASE_NOT_FOUND, DATABASE_READ_ERROR, MODEL_RATE_LIMIT,
MODEL_DAILY_QUOTA, MODEL_AUTH_ERROR, MODEL_UNAVAILABLE, MODEL_PROVIDER_ERROR, INTENT_UNCLEAR,
SCHEMA_CANNOT_ANSWER. Return friendly messages with no stack traces, environment variables or
internal file paths.

======================================================================
6. SCHEMA INSPECTION AND A1 PIPELINE
======================================================================
Schema inspector: use sqlite_master, PRAGMA table_info and PRAGMA foreign_key_list. Per table
store name, columns and declared types, primary-key columns, foreign keys, whether each
relationship is declared or inferred. Cache by database identity and modification time/hash;
do not rescan on every question.
Join paths: tables are nodes, declared foreign keys are edges (small adjacency structure +
BFS). Identify relevant tables; find the shortest valid path between required tables; if
multiple paths exist keep all plausible candidates for the planner; if no declared path exists
use only conservative, explainable inferred key relationships labelled "inferred"; if no safe
path exists, ask for clarification or report ambiguity. If a database lacks declared foreign
keys you may also use tables.json foreign keys as schema evidence (label the source).
Join tests required: one direct FK, two-hop join, multiple possible paths, two FKs between
the same pair of tables, self-referencing relationship, missing declared FKs, disconnected
tables, composite keys where present.
A1 steps: 1 schema inspection; 2 normalization to a stable internal format; 3 relevant table
selection (names, column names, lightweight lexical matching); 4 relationship discovery;
5 structured query plan; 6 plan validation (every table, column, join endpoint and
aggregation exists and joins are supported by schema evidence); 7 SQL generation from the
validated plan plus the schema subset; 8 SQL validation; 9 execution with timeout and row cap;
10 bounded repair, at most 2 attempts in total, only for correctable syntax/schema execution
errors, within API budget, never weakening safety; 11 result packaging.
The plan is an internal aid, not proof of correctness. Keep it small (Pydantic): intent,
tables, columns, joins, filters, group_by, aggregations, order_by, limit, assumptions,
clarification_question. No multi-agent planner.
A0 fairness: A0 uses a bounded safe schema representation and none of the retrieval/planning
features, but safety validation and read-only execution are still mandatory.

======================================================================
7. API (FastAPI, small and explicit, synchronous first version)
======================================================================
GET /health: status, provider, models_configured, database_registry_loaded. Never return the
key and never make a model call.
GET /api/databases: configured database IDs and safe display names only, no filesystem paths.
POST /api/query: request {question, database_id, configuration in A0|A1|A2}. database_id may
be optional for general questions; general requests are routed separately and identified in the
response. Database response fields: request_id, intent, configuration, model_used,
routing_reason, escalated, status, sql, columns, rows, row_count, truncated, latency_ms,
error. General response fields: request_id, intent=general, model_used, status, answer,
latency_ms, error. Unsupported-schema response: intent database, status unsupported, sql null,
rows empty, error {code SCHEMA_CANNOT_ANSWER, message}. Real responses contain real executed
rows, never placeholders. Do not add polling or job queues unless a need is demonstrated.
Diagnostics (token usage, model tests, account limits) are never public.
Validation: trim whitespace, reject empty questions, configurable max length (1,000 chars),
validate database ID against the registry, validate the configuration enum, limit body size,
add a request ID, consistent error shape.

======================================================================
8. REPOSITORY LAYOUT (adapt to the existing repo; create only what the current phase needs)
======================================================================
app/main.py; app/api/{routes.py,schemas.py}; app/core/{config.py,errors.py,logging_config.py};
app/services/{coordinator,intent,general_qa,schema_inspector,schema_selector,query_planner,
sql_generator,sql_validator,sql_executor,model_router,repair,result_formatter}.py;
app/providers/{groq_client.py,api_budget.py}; app/evaluation/{dataset,evaluator,runner,
metrics}.py; app/storage/usage_ledger.py; scripts/{inspect_spider,check_groq,run_smoke,
export_results}.py; tests/{unit,integration,security}; benchmark/{manifest_75.json,results/};
docs/{ARCHITECTURE,API,EQUIVALENCE,SECURITY,RESULTS}.md; pyproject.toml; .env.example;
.gitignore; README.md. Avoid one-file-per-trivial-function fragmentation.

======================================================================
9. ENVIRONMENT AND DEPENDENCIES
======================================================================
.env.example (placeholders only): APP_ENV=development, APP_HOST=127.0.0.1, APP_PORT=8000,
LLM_PROVIDER=groq, GROQ_API_KEY=, SMALL_MODEL=openai/gpt-oss-20b,
STRONG_MODEL=openai/gpt-oss-120b, SPIDER_DIR=data/spider, DEFAULT_CONFIGURATION=A2,
MAX_QUESTION_CHARS=1000, MAX_RESULT_ROWS=200, SQL_TIMEOUT_SECONDS=5, MAX_REPAIR_ATTEMPTS=2,
the APP_* budget variables from section 3, USAGE_LEDGER_PATH=data/usage.jsonl,
BENCHMARK_SAMPLE_SIZE=75, BENCHMARK_SEED=42.
.gitignore at minimum: .env, .env.*, !.env.example, __pycache__/, .pytest_cache/, .venv/,
venv/, data/, *.sqlite-wal, *.sqlite-shm, *.log, .coverage, htmlcov/.
Dependencies, only what is needed: fastapi, uvicorn, pydantic, pydantic-settings, groq,
python-dotenv (if not covered), sqlglot, pytest, httpx, ruff. Pin versions after testing; do
not guess versions from old tutorials.
Phase 9 also reports: the list of required db_ids, how many databases are unused, and
confirms that no dataset file was deleted, moved or committed.
======================================================================
10. EVALUATION
======================================================================
Report per configuration: execution accuracy, execution success rate, SQL validation pass
rate, repair success rate, mean and median latency, mean and total tokens, A2 strong-model
usage/escalation rate, number of model calls, failure categories, cost only if verified.
Never report only one accuracy number (executing is not the same as correct).
Execution accuracy compares generated-SQL results with gold-SQL results on the same database:
ordered if the gold query has ORDER BY; otherwise unordered multiset (duplicates matter);
consistent NULL handling; documented numeric tolerance; explicit tie policy; compare values and
row multiplicity; record evaluator errors separately from model failures. Gold queries run only
in an evaluator-only path. Gold-vs-gold must score 100% on the selected questions; if not, fix
the evaluator before evaluating models. Write the rules in docs/EQUIVALENCE.md BEFORE running
any model evaluation.
Fair comparison: same question IDs, database files, safety rules, timeouts and row limits for
A0, A1, A2; record model IDs and prompt/config version; never change prompts mid-run (a change
means a new experiment version); report provider quota failures separately from SQL
correctness; never drop failed questions from the denominator without explanation.

======================================================================
11. TESTS
======================================================================
Unit: configuration (missing key detected, model IDs configurable, invalid limits rejected,
secrets absent from repr/logs); intent (database, general, ambiguous, mixed, live-data);
schema inspector (tables, columns, PKs, FKs, empty DB, missing DB, cache invalidation);
selector/graph (relevant tables, direct join, multi-hop, multiple paths, disconnected,
inferred relations marked); SQL validator (accept SELECT and read-only CTE; reject INSERT/
UPDATE/DELETE, DROP/ALTER/CREATE, ATTACH/DETACH, multiple statements, malformed SQL,
unsupported dialect syntax); executor (read-only connection, real rows, row cap, timeout,
missing DB, runtime error, no modification); router (simple -> small, complex -> strong,
small failure -> one escalation, no escalation for schema/unsafe/auth/quota, never more than
one escalation); Groq client and budget (success, token usage captured, 429, Retry-After,
daily budget exhaustion, auth error, unknown model, transient 5xx, retry cap, no key in logs);
evaluator (ordered, unordered multiset, duplicates, NULLs, tolerance, gold-vs-gold 100%).
Integration (mocked provider by default; real Groq calls are separate "live" tests needing my
approval): health, database registry, general question returns an answer with no SQL
execution, database question returns SQL and real rows, unsupported schema returns no SQL and
a reason, invalid SQL never executes, consistent error shapes, request ID present, usage
recorded.
Security: no arbitrary filesystem paths, no writes to SQLite, injection attempts rejected,
multi-statement output rejected, schema names treated as untrusted prompt data, API key absent
from responses and logs, overlong questions rejected, concurrency controlled, no stack traces
or secrets in errors. Also add an attack test of about 10 prompt-injection cases hidden in
table and column names and report the pass rate.

======================================================================
12. PHASES AND ACCEPTANCE GATES
======================================================================
After every phase report in at most 5 lines: files changed, what was implemented, exact
commands run, passed/failed counts, known limitations, whether the next phase is safe. Then
STOP and wait for "continue". Never claim a test passed unless it actually ran.

Phase 0 - Audit (no LLM calls): inspect repo tree and git status; identify code to preserve;
locate Spider and report layout, number of dev questions and distinct db_ids, missing .sqlite
files; report Python version and dependencies; check .gitignore protects .env and data/;
create .env.example and a placeholder .env (never read/print real secrets); create concise
docs/ARCHITECTURE.md. Acceptance: real tree and Spider paths documented, missing files
reported, no API calls, no data committed, no destructive changes.
Phase 1 - Config and core models: packaging and pytest config, typed settings, .env.example,
.gitignore protections, request/response models, normalized errors, database registry
(IDs -> trusted paths), basic FastAPI app with /health, unit tests. Acceptance: app starts,
/health leaks nothing, invalid settings fail clearly, IDs cannot become arbitrary paths, tests
pass, no API calls.
Phase 2 - Schema inspection: tables, columns, PKs, FKs, schema representation, cache with
invalidation, safe prompt serialization, tests for missing/malformed databases. Acceptance:
schema matches real SQLite metadata, no guessing, FKs accurate, cache tests pass.
Phase 3 - SQL validation and safe execution: extraction, SQLGlot SQLite parsing, exactly one
read-only statement, reject dangerous AST nodes, read-only execution, timeout/progress
handling, row cap with truncation metadata, normalized errors, security tests. Acceptance:
destructive SQL never executes, multi-statement rejected, valid SELECT returns real rows,
read-only and timeout tests pass.
Phase 4 - Groq provider and budget manager: client wrapper, env-loaded key and model IDs,
scripts/check_groq.py, token usage and latency capture, normalized provider exceptions,
bounded retries and Retry-After handling, per-model budgets and concurrency limit, mocked
tests. Build with mocks only, then STOP so I can add my key and approve the tiny live test of
both models. Acceptance: explicit success/failure evidence per model, no key logged, 429 and
quota errors distinguished where possible, retry cap and daily budget work. If either model
fails, do not proceed to the benchmark.
Phase 5 - Intent and general path: deterministic intent decision, database/general/unclear,
general answer handler, general path never calls SQL generation or execution, honest handling
of live-data requests, response contracts, usage tracking. Keep it minimal. Acceptance:
"Explain SQL joins" gets a normal answer; "List all employees" enters the database path;
"What is the weather now?" does not fabricate weather; tests pass.
Phase 6 - A0: bounded schema prompt, SQL generation, validation and execution through the
mandatory safety components, record model and execution data, mocked integration tests.
Acceptance: one database question generates and executes SQL, unsupported schema reported,
invalid SQL rejected, no fabricated results, no full benchmark yet.
Phase 7 - A1: relevant table/column selection, relationship graph and join-path search,
structured plan, plan validation, SQL from plan, bounded repair (max 2, recoverable errors
only), record planner and repair metadata, tests for direct, multi-hop, ambiguous and
disconnected joins. Acceptance: plan references only real schema elements, join paths are
evidence-based, repair cap enforced, A1 returns executed rows.
Phase 8 - A2: deterministic complexity features and thresholds, simple -> small, complex ->
strong, one escalation on recoverable small-model failure, no escalation for quota/auth/
safety/schema errors, record reason, initial model, final model, escalation, tests for every
branch. Acceptance: no double-calling, budgets respected.
Phase 9 - Evaluator and manifest: Spider dev loader, fixed manifest_75.json (seed 42, exactly
75 valid questions unless I approve a different count), gold SQL executed only in the
evaluator, docs/EQUIVALENCE.md, gold-vs-gold at 100%, resumable JSONL run ledger, evaluator
unit tests, estimate worst-case request and token use from measured smoke usage. Acceptance:
every selected database exists, gold SQL isolated from generation, no real benchmark calls.
Then STOP, report the estimated API use and ask for approval.
Phase 10 - Smoke and benchmark (explicit approval before each stage): 3-5 real smoke
questions; manually inspect SQL, rows, tokens, latency, errors; fix defects; 15-question pilot
only after approval; review quotas and partial results; 75-question benchmark only after
explicit approval; resume from JSONL after interruption without repeating completed
questions; never exceed the daily application budget. Acceptance: every attempted question has
a ledger entry, failed calls recorded not hidden, metrics computed from real records, results
name model IDs and experiment version.
Phase 11 - Analysis, hardening, docs, static replay demo: compute accuracy and operational
metrics, compare A0/A1/A2 on identical questions, analyze failure categories with examples,
API validation and security tests, README with setup, architecture, API use, methodology,
measured results and limitations (keep measured results separate from goals; state the Groq
limits as a dated observation). Add a static benchmark replay viewer (HTML/CSS/JS) that reads
exported JSON, with a question picker and A0/A1/A2 tabs showing SQL, rows with correct/
incorrect markers, join path, plan, routing decision and a latency/tokens strip, plus a
results table page; label it "benchmark replay", not a live service. Add GitHub Actions CI
running pytest. Acceptance: reproducible metrics, no unsupported claims, security tests pass.
Phase 12 - Deployment: separate approval gate; skip unless I ask. If requested: hosted backend
required for arbitrary live questions, key only in host secrets, narrow CORS, request limits
and abuse protection, packaged or mounted SQLite files, re-test limits from the deployed
environment, do not claim deployment until a real health check succeeds.

======================================================================
13. API AND COST CONTROL
======================================================================
Before every live benchmark stage: check current Groq console limits and remaining quota;
estimate calls (A0 about one generation per question plus approved repairs; A1 planner plus
generation, keep the plan compact; A2 usually one call plus at most one escalation; general
questions one call); use measured token consumption from smoke tests, not guessed averages; set
a hard application budget; keep a reserve for debugging; stop when the budget is reached;
persist completed work so reruns never duplicate calls. Never claim 75 questions will fit the
quota; actual use varies with schema size, output length and repair/escalation.

======================================================================
14. DEFINITION OF DONE
======================================================================
Users can enter arbitrary questions and pick a configured database; database questions are
grounded in the inspected schema; general questions get normal answers without SQL; database
questions return SQL and real SQLite results; unsupported questions are reported honestly;
only validated read-only SQL executes; timeout and row limit work; the Groq key is
backend-only; both model IDs tested with my key; rate limits, retries, concurrency and daily
budgets handled; A2 uses small for suitable and strong for complex/recovery cases with bounded,
logged escalation; usage records hold real token and latency data; gold SQL never reaches
generation; gold-vs-gold passes; A0/A1/A2 use the same manifest; results are measured and
honestly reported; documentation covers architecture, setup, API, safety, evaluation and
limitations; no unapproved technology was added.

======================================================================
15. WORKING RULES (obey for the entire project)
======================================================================
1. Inspect the existing repo first; do not assume it is empty. If an existing implementation
   conflicts with this document, explain the conflict and wait before changing code.
2. Do not implement phases in one pass. Start with Phase 0 only.
3. No real Groq API calls until I approve each live step; Phase 4 uses mocks until I add my key
   and approve the tiny test. No 15-question or 75-question run without approval for that exact
   stage.
4. Never read, print, log, commit or expose .env or secrets. The key stays server-side.
5. Do not invent test results, model availability, quotas, accuracy, latency, tokens or cost.
6. Never use gold SQL in any generation prompt or application route.
7. Keep SQLite as the execution engine. Every database result comes from real safe execution.
8. Keep model IDs configurable. If Groq no longer supports an ID, stop and report; do not
   substitute silently.
9. Keep the general path distinct from the NL-to-SQL path.
10. Do not change git remotes, push, publish secrets, deploy or overwrite my data without
    explicit approval.
11. Token saving: after the first read do not re-read all of PLAN.md, read only the current
    phase section; keep replies short; show diffs or summaries instead of whole files; on a
    failing test show only its name and the error.
12. After each phase, report (max 5 lines) and STOP for "continue".
