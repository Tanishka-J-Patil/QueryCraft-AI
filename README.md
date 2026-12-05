# QueryCraft AI 🔍⚡

> **Intelligent, Cost-Aware Natural Language Database Assistant & Technical QA Engine**

QueryCraft AI is a production-grade, API-backed natural language query assistant for SQLite databases. Built on FastAPI and powered by Groq's open-weights model inference (`openai/gpt-oss-20b` and `openai/gpt-oss-120b`), QueryCraft AI combines schema-aware graph planning, SQL AST safety validation, and automated self-repair with cost-optimized model routing.

---

## 🌟 Key Highlights

- **Dual-Path Intent Routing**:
  - **Database Path (`database`)**: Automatically discovers SQLite schemas, resolves multi-table foreign key relationships, generates syntactically valid SQLite queries, enforces read-only execution, and returns structured row sets.
  - **General QA Path (`general`)**: Answers database theory and technical questions (e.g. normalization, indexing, query optimization) with **zero database access**. Honestly refuses live/real-time external data queries (e.g., weather, live stocks).
- **Three Pipeline Configurations**:
  - **`A0` Direct Baseline**: Schema-bounded prompt directly to the small model (`gpt-oss-20b`).
  - **`A1` Schema-Aware Pipeline**: Lexical schema pruning, BFS shortest-path join graph resolver, structured `QueryPlan` validation, AST checking, and bounded self-repair (max 2 attempts).
  - **`A2` Cost-Aware Dynamic Routing**: Deterministic complexity classifier routing simple queries to `gpt-oss-20b` and complex queries to `gpt-oss-120b`, with single recoverable escalation.
- **Enterprise-Grade Security (Zero-Trust SQL)**:
  - SQLGlot AST validation permitting only single `SELECT` or CTE queries.
  - Strict blocklist rejecting DDL, DML, multiple statements, attachments, and filesystem functions.
  - Read-only SQLite execution (`file:{path}?mode=ro`).
  - Strict query execution timeout (default 5.0s) and row return capping (default 200 rows).
  - Log redaction filter preventing API key or credential exposure.
- **Built-in Benchmark & Interactive Replay**:
  - Validated against a 75-question Spider benchmark across 18 distinct databases.
  - Zero gold-SQL leakage: Gold queries are isolated strictly to the offline evaluation harness.
  - Includes a self-contained, browser-based **Benchmark Replay Viewer** (`benchmark/replay/index.html`).

---

## 🏗 Architecture Overview

```
User Question
      │
      ▼
┌───────────────────────────────┐
│     Intent Classifier         │
└──────┬─────────────────┬──────┘
       │                 │
       ▼ (general)       ▼ (database)
┌──────────────┐   ┌────────────────────────────────┐
│  General QA  │   │     Selected Configuration     │
│ (Zero DB)    │   │      ┌────┬────┬────┐          │
└──────────────┘   │      │ A0 │ A1 │ A2 │          │
                   │      └────┴────┴────┘          │
                   └─────────────┬──────────────────┘
                                 │
                                 ▼
                   ┌────────────────────────────────┐
                   │    SQLGlot AST Safety Check    │
                   └─────────────┬──────────────────┘
                                 │ (Only Valid Read-Only SELECT)
                                 ▼
                   ┌────────────────────────────────┐
                   │ Read-Only SQLite Engine (URI)  │
                   └─────────────┬──────────────────┘
                                 │
                                 ▼
                     Formatted Rows & Metadata
```

---

## 🚀 Quick Start

### 1. Prerequisites
- Python 3.11+
- Spider dataset (dev databases in `data/spider/database/`)
- A Groq API Key (get one free at [console.groq.com](https://console.groq.com))

### 2. Installation
```bash
# Clone the repository
git clone https://github.com/your-username/QueryCraft-AI.git
cd QueryCraft-AI

# Create and activate virtual environment
python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate

# Install dependencies in editable mode
pip install -e ".[dev]"
```

### 3. Environment Configuration
Copy `.env.example` to `.env` and set your Groq API key:
```bash
cp .env.example .env
```
Edit `.env`:
```ini
GROQ_API_KEY="gsk_your_actual_groq_api_key_here"
LLM_PROVIDER="groq"
SMALL_MODEL="openai/gpt-oss-20b"
STRONG_MODEL="openai/gpt-oss-120b"
SPIDER_DIR="data/spider"
```

### 4. Run the API Server & Frontend

#### Option A: Unified Full-Stack (Single Service Production)
Build the React SPA once, and FastAPI will serve the API, the React UI at `/`, and the replay viewer at `/replay`:
```bash
# 1. Build the React frontend
cd frontend
npm install
npm run build
cd ..

# 2. Start the FastAPI backend
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```
Open your browser at:
- **QueryCraft Studio (Trajectory Explorer, Analytics, Security Lab)**: `http://127.0.0.1:8000/`
- **Benchmark Replay Viewer**: `http://127.0.0.1:8000/replay/`
- **Interactive Swagger Docs**: `http://127.0.0.1:8000/docs`

#### Option B: Frontend Development Mode
Run the Vite dev server with hot reload (proxies API requests to port 8000):
```bash
# Terminal 1 (Backend):
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000

# Terminal 2 (Frontend):
cd frontend
npm run dev
```
Open `http://127.0.0.1:5173/` in your browser.

---

## 📡 API Usage & Examples

### Health Check
```bash
curl -X GET http://127.0.0.1:8000/health
```

### List Registered Databases
```bash
curl -X GET http://127.0.0.1:8000/api/databases
```

### Querying a Database
```bash
curl -X POST http://127.0.0.1:8000/api/query \
  -H "Content-Type: application/json" \
  -d '{
    "question": "What is the average age of all singers?",
    "database_id": "concert_singer",
    "configuration": "A2"
  }'
```

### Asking a General Conceptual Question
```bash
curl -X POST http://127.0.0.1:8000/api/query \
  -H "Content-Type: application/json" \
  -d '{
    "question": "Explain the difference between clustered and non-clustered indexes."
  }'
```

---

## 🧪 Testing

Run the automated test suite with `pytest`:

```bash
# Run unit tests
python -m pytest tests/unit -v

# Run SQL safety and injection defense tests
python -m pytest tests/security -v

# Run API integration tests
python -m pytest tests/integration -v

# Run complete test suite
python -m pytest tests/ -v
```

---

## 📊 Benchmark & Replay Viewer

QueryCraft AI includes an offline evaluation runner and a visual replay dashboard.

### Running the Spider Benchmark
```bash
# Run A0 Direct Baseline
python scripts/run_benchmark.py --config A0

# Run A1 Schema-Aware Pipeline
python scripts/run_benchmark.py --config A1

# Run A2 Cost-Aware Routing
python scripts/run_benchmark.py --config A2

# Export aggregated metrics and replay data
python scripts/export_results.py
```

### Viewing the Replay Dashboard
Open `benchmark/replay/index.html` in any modern web browser to explore:
- Execution accuracy and success rate cards across A0, A1, and A2.
- Interactive question selector filtered by status and difficulty.
- Side-by-side SQL diff comparing Generated SQL against Gold SQL.
- Latency and token consumption breakdowns.

---

## 📚 Documentation

- [Architecture Guide](docs/ARCHITECTURE.md): Deep dive into planner, graph BFS, router, and repair mechanisms.
- [API Reference](docs/API.md): Full schema definitions, HTTP endpoints, and error codes.
- [Security Model](docs/SECURITY.md): Multi-layer AST validation and read-only sandboxing details.
- [Execution Equivalence](docs/EQUIVALENCE.md): Multiset result comparison methodology.
- [Evaluation Results](docs/RESULTS.md): Detailed accuracy, latency, and cost benchmarking results.

---

## 📄 License
MIT License. See [LICENSE](LICENSE) for details.
