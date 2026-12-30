import { useState, useEffect } from "react";
import { DatabaseInfo, DatabaseQueryResponse, TrajectoryStep, StepVisualStatus } from "../types";
import { fetchDatabases, executeQuery } from "../api";

const DATABASE_SUGGESTIONS: Record<string, string[]> = {
  concert_singer: [
    "What is the average and maximum age of all singers?",
    "Show all singers ordered by age descending.",
    "Which singer has performed in more than one concert?",
  ],
  flight_2: [
    "How many flights arrive in Aberdeen city?",
    "Give the code of the airport with the least flights.",
    "List the airlines that operate flights from San Francisco.",
  ],
  wta_1: [
    "Find the total number of players.",
    "Count the number of matches.",
    "Find the average age of losers and winners of all matches.",
  ],
  course_teach: [
    "Show different hometown of teachers and the count of teachers from each.",
    "Show names of teachers who teach at least two courses.",
  ],
  academic: [
    "How many authors are registered in the database?",
    "List the journals with more than 5 publications.",
  ],
};

const DEFAULT_SUGGESTIONS = [
  "What is the total count of records?",
  "List all records ordered by id limit 10.",
  "Find records with values greater than the average.",
];

function friendlyError(code?: string | null, message?: string | null): string {
  if (code === "PLANNER_FAILED" || code === "INVALID_SQL") {
    return "I couldn't build a reliable query for this question. Try rephrasing it.";
  }
  if (code === "MODEL_RATE_LIMIT" || code === "MODEL_DAILY_QUOTA") {
    return "The AI service is busy. Please try again in a minute.";
  }
  return message || "Something went wrong while answering your question.";
}

export function Trajectories() {
  const [databases, setDatabases] = useState<DatabaseInfo[]>([]);
  const [dbState, setDbState] = useState<"loading" | "loaded" | "empty" | "error">("loading");
  const [dbError, setDbError] = useState<string | null>(null);

  const [selectedDb, setSelectedDb] = useState<string>("");
  const [question, setQuestion] = useState<string>("");
  const [configuration, setConfiguration] = useState<"A0" | "A1" | "A2">("A2");

  const [loading, setLoading] = useState<boolean>(false);
  const [loadingTime, setLoadingTime] = useState<number>(0);
  const [response, setResponse] = useState<DatabaseQueryResponse | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [copied, setCopied] = useState<boolean>(false);

  // In-memory run history (React state only)
  const [history, setHistory] = useState<{
    id: string;
    question: string;
    db: string;
    cfg: string;
    status: string;
    timestamp: string;
    response: DatabaseQueryResponse;
  }[]>([]);

  // Expanded steps tracker
  const [expandedSteps, setExpandedSteps] = useState<Record<string, boolean>>({});
  const [showTechnicalDetails, setShowTechnicalDetails] = useState(false);

  const loadDatabasesList = () => {
    setDbState("loading");
    setDbError(null);
    fetchDatabases()
      .then((dbs) => {
        setDatabases(dbs);
        if (dbs.length === 0) {
          setDbState("empty");
        } else {
          setDbState("loaded");
          setSelectedDb("");
        }
      })
      .catch((err) => {
        setDbState("error");
        setDbError(err instanceof Error ? err.message : "Failed to load database list.");
      });
  };

  useEffect(() => {
    loadDatabasesList();
  }, []);

  // Loading elapsed timer
  useEffect(() => {
    let interval: ReturnType<typeof setInterval>;
    if (loading) {
      setLoadingTime(0);
      interval = setInterval(() => {
        setLoadingTime((t) => t + 1);
      }, 1000);
    }
    return () => clearInterval(interval);
  }, [loading]);

  const toggleStep = (stepKey: string) => {
    setExpandedSteps((prev) => ({ ...prev, [stepKey]: !prev[stepKey] }));
  };

  const handleCopySql = (sqlText: string) => {
    navigator.clipboard.writeText(sqlText);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const handleRun = async () => {
    if (!question.trim()) return;
    if (!selectedDb) {
      setErrorMsg("Please select a target database before running the pipeline.");
      return;
    }

    setLoading(true);
    setErrorMsg(null);
    setResponse(null);
    setShowTechnicalDetails(false);
    setExpandedSteps({});

    try {
      const res = await executeQuery(question, selectedDb, configuration);
      setResponse(res);

      // Record in session run history
      setHistory((prev) => [
        {
          id: res.request_id || String(Date.now()),
          question,
          db: selectedDb,
          cfg: configuration,
          status: res.status,
          timestamp: new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" }),
          response: res,
        },
        ...prev.slice(0, 9),
      ]);
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : "";
      setErrorMsg(/rate.?limit|quota/i.test(message)
        ? friendlyError("MODEL_RATE_LIMIT")
        : message || "Something went wrong while answering your question.");
    } finally {
      setLoading(false);
    }
  };

  const currentSuggestions =
    selectedDb && DATABASE_SUGGESTIONS[selectedDb]
      ? DATABASE_SUGGESTIONS[selectedDb]
      : DEFAULT_SUGGESTIONS;

  const renderStatusBadge = (status: StepVisualStatus) => {
    switch (status) {
      case "success":
      case "completed":
        return (
          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-semibold bg-emerald-50 text-emerald-700 border border-emerald-200">
            <span className="w-1.5 h-1.5 rounded-full bg-emerald-500" />
            Completed
          </span>
        );
      case "error":
      case "failed":
        return (
          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-semibold bg-red-50 text-red-700 border border-red-200">
            <span className="w-1.5 h-1.5 rounded-full bg-red-500" />
            Failed
          </span>
        );
      case "running":
        return (
          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-semibold bg-blue-50 text-blue-700 border border-blue-200">
            <span className="w-1.5 h-1.5 rounded-full bg-blue-500 animate-pulse" />
            Running
          </span>
        );
      case "skipped":
        return (
          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-semibold bg-slate-100 text-slate-600 border border-slate-200">
            <span className="w-1.5 h-1.5 rounded-full bg-slate-400" />
            Skipped
          </span>
        );
      case "warning":
        return (
          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-semibold bg-amber-50 text-amber-700 border border-amber-200">
            <span className="w-1.5 h-1.5 rounded-full bg-amber-500" />
            Warning
          </span>
        );
      case "pending":
      default:
        return (
          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-semibold bg-slate-100 text-slate-600 border border-slate-200">
            <span className="w-1.5 h-1.5 rounded-full bg-slate-400" />
            Pending
          </span>
        );
    }
  };

  return (
    <div className="space-y-8">
      <section className="mx-auto max-w-4xl space-y-4 text-center">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-[#2D2835]">Ask your database</h1>
          <p className="mt-2 text-sm text-slate-600">
            Ask a question in everyday language. QueryCraft turns it into a read-only query and shows you the result.
          </p>
        </div>
        <ol className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-left">
          {[
            ["1", "Choose a database", "Pick the data you want to explore."],
            ["2", "Ask a question", "Write what you want to find out."],
            ["3", "Review the answer", "See the matching rows and query."],
          ].map(([number, title, description]) => (
            <li key={number} className="flex items-start gap-3 rounded-xl border border-[#E8E2F0] bg-white p-3.5">
              <span className="grid h-7 w-7 shrink-0 place-items-center rounded-full bg-[#716184] text-xs font-semibold text-white">
                {number}
              </span>
              <span>
                <span className="block text-sm font-medium text-[#2D2835]">{title}</span>
                <span className="mt-0.5 block text-xs text-slate-500">{description}</span>
              </span>
            </li>
          ))}
        </ol>
      </section>

      <div className="grid grid-cols-1 lg:grid-cols-12 overflow-hidden rounded-2xl border border-[#E8E2F0] bg-white shadow-sm">
        {/* Left Column: Query Configuration & History */}
        <div className="order-2 lg:order-1 lg:col-span-4 lg:col-start-1 lg:row-start-1 space-y-5 border-b border-[#E8E2F0] bg-[#F3EFF8] p-4 sm:p-5 lg:border-b-0 lg:border-r">
          {/* Configuration Card */}
          <div className="rounded-xl border border-[#E8E2F0] bg-white p-5 shadow-sm space-y-4">
            <div className="flex items-center justify-between pb-2 border-b border-slate-100">
              <h2 className="text-sm font-semibold text-[#2D2835] flex items-center gap-2">
                <span>Choose your data</span>
              </h2>
            </div>

            {/* Target Database Dropdown with explicit states */}
            <div>
              <label className="block text-xs font-semibold text-slate-700 mb-1.5">
                Database <span className="text-red-500">*</span>
              </label>
              {dbState === "loading" && (
                <div className="w-full text-xs bg-slate-50 border border-slate-200 rounded-lg p-2.5 text-slate-500 flex items-center gap-2">
                  <span className="w-3.5 h-3.5 border-2 border-blue-600 border-t-transparent rounded-full animate-spin" />
                  <span>Loading databases...</span>
                </div>
              )}

              {dbState === "error" && (
                <div className="w-full text-xs bg-red-50 border border-red-200 rounded-lg p-2.5 text-red-700 space-y-1.5">
                  <div className="font-medium">Failed to load databases</div>
                  <div className="text-[11px] text-red-600">{dbError}</div>
                  <button
                    type="button"
                    onClick={loadDatabasesList}
                    className="text-[11px] font-bold text-red-700 underline hover:text-red-900"
                  >
                    Retry loading
                  </button>
                </div>
              )}

              {dbState === "empty" && (
                <div className="w-full text-xs bg-amber-50 border border-amber-200 rounded-lg p-2.5 text-amber-800">
                  No databases are available right now.
                </div>
              )}

              {dbState === "loaded" && (
                <>
                  <select
                    value={selectedDb}
                    onChange={(e) => setSelectedDb(e.target.value)}
                    className="w-full text-xs bg-slate-50 border border-slate-300 rounded-lg p-2.5 text-slate-800 focus:outline-none focus:ring-2 focus:ring-blue-500 focus:bg-white transition-all"
                  >
                    <option value="" disabled>
                      Select a database
                    </option>
                    {databases.map((db) => (
                      <option key={db.id} value={db.id}>
                        {db.display_name}
                      </option>
                    ))}
                  </select>
                  {!selectedDb && (
                    <p className="mt-1.5 text-[11px] text-amber-700">
                      Please select a database before running a query.
                    </p>
                  )}
                </>
              )}
            </div>

            {/* Agent Strategy Selection */}
            <div>
              <label className="block text-xs font-semibold text-slate-700 mb-1.5">
                How should I answer?
              </label>
              <div className="grid grid-cols-3 gap-2">
                {(["A0", "A1", "A2"] as const).map((cfg) => {
                  const isSel = configuration === cfg;
                  return (
                    <button
                      key={cfg}
                      type="button"
                      onClick={() => setConfiguration(cfg)}
                      className={`py-2 px-2.5 rounded-lg text-xs font-semibold border transition-all text-center ${
                        isSel
                          ? "bg-blue-600 text-white border-blue-600 shadow-sm"
                          : "bg-white text-slate-700 border-slate-200 hover:bg-slate-50 hover:border-slate-300"
                      }`}
                    >
                      <div className="font-semibold">
                        {cfg === "A0" ? "Quick" : cfg === "A1" ? "Step-by-step" : "Auto"}
                      </div>
                      <div className="text-[10px] font-normal opacity-80 mt-0.5">({cfg})</div>
                    </button>
                  );
                })}
              </div>
              <div className="text-[11px] text-slate-500 mt-2 bg-slate-50 rounded-lg p-2 border border-slate-100">
                {configuration === "A0" && "A faster, direct answer for straightforward questions."}
                {configuration === "A1" && "Builds a plan first and checks the query before running it."}
                {configuration === "A2" && "Chooses an approach based on how complex your question is."}
              </div>
            </div>

            {/* Natural-Language Question Input */}
            <div>
              <label className="block text-xs font-semibold text-slate-700 mb-1.5">
                Your question <span className="text-red-500">*</span>
              </label>
              <textarea
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                placeholder="For example: What is the average age of all singers?"
                rows={3}
                className="w-full text-sm bg-slate-50 border border-slate-300 rounded-lg p-3 text-slate-900 placeholder-slate-400 focus:outline-none focus:ring-2 focus:ring-blue-500 focus:bg-white transition-all resize-none"
              />
            </div>

            {/* Example Database Questions */}
            <div>
              <span className="block text-[11px] font-semibold text-slate-500 mb-1.5">
                Try one of these:
              </span>
              <div className="space-y-1.5">
                {currentSuggestions.map((s, idx) => (
                  <button
                    key={idx}
                    type="button"
                    onClick={() => setQuestion(s)}
                    className="suggested-question w-full text-left text-sm bg-slate-50 hover:bg-blue-50 border border-slate-200 hover:border-blue-200 rounded-lg p-2 text-slate-700 transition-all truncate block"
                  >
                    "{s}"
                  </button>
                ))}
              </div>
            </div>

            {/* Run Button */}
            <button
              onClick={handleRun}
              disabled={loading || !question.trim() || !selectedDb || dbState !== "loaded"}
              className={`w-full py-2.5 rounded-lg text-xs font-bold text-white shadow-sm flex items-center justify-center gap-2 transition-all ${
                loading || !question.trim() || !selectedDb || dbState !== "loaded"
                  ? "bg-slate-300 cursor-not-allowed"
                  : "bg-blue-600 hover:bg-blue-700 active:scale-[0.99]"
              }`}
            >
              {loading ? (
                <>
                  <span className="inline-block w-3.5 h-3.5 border-2 border-white/30 border-t-white rounded-full animate-spin" />
                  <span>Finding your answer... ({loadingTime}s)</span>
                </>
              ) : (
                <>
                  <span>Get an answer</span>
                  <span className="text-[10px] bg-blue-500/40 px-1.5 py-0.5 rounded font-mono">↵</span>
                </>
              )}
            </button>

            {loading && loadingTime > 5 && (
              <p className="text-[11px] text-amber-700 bg-amber-50 border border-amber-200 rounded-lg p-2 text-center">
                This is taking a little longer. Complex questions can take more time to check.
              </p>
            )}
          </div>

          {/* Session History */}
          {history.length > 0 && (
            <div className="rounded-xl border border-[#E8E2F0] bg-white p-4 shadow-sm">
              <div className="flex items-center justify-between pb-2 border-b border-slate-100 mb-2">
                <h3 className="text-xs font-bold uppercase tracking-wider text-slate-700">
                  Recent Runs
                </h3>
                <span className="text-[10px] text-slate-400 font-mono">{history.length}</span>
              </div>
              <div className="space-y-1.5 max-h-48 overflow-y-auto pr-1">
                {history.map((h) => (
                  <button
                    key={h.id}
                    onClick={() => {
                      setQuestion(h.question);
                      setSelectedDb(h.db);
                      setConfiguration(h.cfg as "A0" | "A1" | "A2");
                      setResponse(h.response);
                    }}
                    className="w-full text-left p-2 rounded-lg border border-slate-100 hover:border-blue-200 hover:bg-blue-50 text-sm transition-all flex items-center justify-between"
                  >
                    <div className="truncate pr-2">
                      <span className="font-medium text-slate-800 truncate block">
                        {h.question}
                      </span>
                      <span className="text-[10px] text-slate-400">
                        {h.db} • {h.cfg} • {h.timestamp}
                      </span>
                    </div>
                    <span
                      className={`text-[9px] font-bold px-1.5 py-0.5 rounded ${
                        h.status === "success"
                          ? "bg-emerald-100 text-emerald-800"
                          : "bg-red-100 text-red-800"
                      }`}
                    >
                      {h.status}
                    </span>
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>

        {/* Answer and optional technical details */}
        <div className="order-1 lg:order-2 lg:col-span-8 lg:col-start-5 lg:row-start-1 space-y-5 bg-white p-4 sm:p-5">
          {/* Error Message */}
          {errorMsg && (
            <div role="alert" className="bg-white border border-slate-200 text-slate-700 rounded-xl p-4 text-sm">
              {errorMsg}
            </div>
          )}

          {response && (
            <section aria-labelledby="answer-heading" className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-4">
              <div>
                <h2 id="answer-heading" className="text-lg font-semibold text-slate-900">Answer</h2>
                <p className="mt-1 text-sm text-slate-600">
                  {response.status === "success"
                    ? response.row_count === 0
                      ? "The query ran but no rows matched. This database may have no data for this question."
                      : `Found ${response.row_count} row${response.row_count === 1 ? "" : "s"}.`
                    : response.status === "unsupported"
                      ? response.error?.message || "This question is not supported."
                      : friendlyError(response.error?.code, response.error?.message)}
                </p>
              </div>
              {response.rows?.length > 0 && (
                <div className="border border-slate-200 rounded-lg overflow-x-auto max-h-80">
                  <table className="w-full text-left text-sm text-slate-800 border-collapse">
                    <thead className="bg-slate-50 border-b border-slate-200 sticky top-0 text-xs font-semibold text-slate-700">
                      <tr>
                        {response.columns.map((col, idx) => (
                          <th key={idx} className="p-3 font-semibold border-r border-slate-200 last:border-r-0">{col}</th>
                        ))}
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {response.rows.map((row, rIdx) => (
                        <tr key={rIdx} className="hover:bg-slate-50 transition-colors">
                          {row.map((cell, cIdx) => (
                            <td key={cIdx} className="p-3 border-r border-slate-100 last:border-r-0">
                              {cell === null ? <span className="text-slate-400 italic">None</span> : String(cell)}
                            </td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              {response.truncated && (
                <p className="text-xs text-slate-500">Showing the first 200 rows.</p>
              )}
            </section>
          )}

          {response?.sql && (
            <details className="bg-white border border-slate-200 rounded-xl shadow-sm">
              <summary className="cursor-pointer px-5 py-4 text-sm font-medium text-slate-700">SQL used</summary>
              <div className="px-5 pb-5">
                <div className="flex justify-end mb-2">
                  <button
                    type="button"
                    onClick={() => handleCopySql(response.sql || "")}
                    className="text-xs font-medium text-blue-700 hover:text-blue-800"
                  >
                    {copied ? "Copied" : "Copy SQL"}
                  </button>
                </div>
                <pre className="sql-query bg-[#1F2937] text-slate-100 p-4 rounded-lg font-mono text-xs overflow-x-auto leading-relaxed">
                  {response.sql}
                </pre>
              </div>
            </details>
          )}

          {response && response.intent === "database" && (
            <details className="bg-white border border-slate-200 rounded-xl shadow-sm">
              <summary className="cursor-pointer px-5 py-4 text-sm font-medium text-slate-700">How it was answered</summary>
              <div className="px-5 pb-5 space-y-4">
                <button
                  type="button"
                  onClick={() => setShowTechnicalDetails((visible) => !visible)}
                  aria-expanded={showTechnicalDetails}
                  className="text-xs font-medium text-blue-700 hover:text-blue-800"
                >
                  {showTechnicalDetails ? "Hide technical details" : "Show technical details"}
                </button>

          {/* Compact Execution Summary */}
            <div className="bg-white border border-slate-200 rounded-xl p-4 shadow-sm">
              <div className="text-[11px] font-bold uppercase tracking-wider text-slate-500 mb-3">
                Execution Summary
              </div>
              <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-6 gap-3 text-center">
                <div className="bg-slate-50 border border-slate-100 rounded-lg p-2">
                  <div className="text-[10px] uppercase font-semibold text-slate-400">Strategy</div>
                  <div className="text-xs font-bold text-blue-700 mt-0.5">
                    {response.configuration}
                  </div>
                </div>

                <div className="bg-slate-50 border border-slate-100 rounded-lg p-2">
                  <div className="text-[10px] uppercase font-semibold text-slate-400">Model</div>
                  <div className="text-xs font-semibold text-slate-800 mt-0.5 font-mono truncate px-1">
                    {response.model_used.replace("openai/", "")}
                  </div>
                </div>

                <div className="bg-slate-50 border border-slate-100 rounded-lg p-2">
                  <div className="text-[10px] uppercase font-semibold text-slate-400">Latency</div>
                  <div className="text-xs font-semibold text-slate-800 mt-0.5 font-mono">
                    {response.latency_ms.toFixed(1)} ms
                  </div>
                </div>

                <div className="bg-slate-50 border border-slate-100 rounded-lg p-2">
                  <div className="text-[10px] uppercase font-semibold text-slate-400">Tokens</div>
                  <div className="text-xs font-semibold text-slate-800 mt-0.5 font-mono">
                    {response.tokens_used != null ? response.tokens_used : "N/A"}
                  </div>
                </div>

                <div className="bg-slate-50 border border-slate-100 rounded-lg p-2">
                  <div className="text-[10px] uppercase font-semibold text-slate-400">Repairs</div>
                  <div className="text-xs font-semibold text-slate-800 mt-0.5 font-mono">
                    {response.repair_attempts || 0}
                  </div>
                </div>

                <div className="bg-slate-50 border border-slate-100 rounded-lg p-2">
                  <div className="text-[10px] uppercase font-semibold text-slate-400">Escalated</div>
                  <div className="text-xs font-semibold text-slate-800 mt-0.5">
                    {response.escalated
                      ? `Yes (${response.model_used.replace("openai/", "")})`
                      : "No"}
                  </div>
                </div>
              </div>

              {response.routing_reason && (
                <div className="mt-3 pt-3 border-t border-slate-100 flex items-center gap-2 text-xs text-slate-600">
                  <span className="font-semibold text-slate-700">Router Decision:</span>
                  <span className="text-slate-600">{response.routing_reason}</span>
                </div>
              )}
            </div>

          {/* Agent Execution Trajectory Timeline */}
          {response.trajectory && response.trajectory.length > 0 && (
            <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-4">
              <div className="flex items-center justify-between border-b border-slate-100 pb-3">
                <div className="flex items-center gap-2">
                  <h3 className="text-xs font-bold uppercase tracking-wider text-slate-800">
                    How QueryCraft worked it out
                  </h3>
                  <span className="text-[10px] font-semibold text-blue-700 bg-blue-50 border border-blue-100 px-2 py-0.5 rounded-full">
                    {response.trajectory.length} Steps
                  </span>
                </div>
                <div className="text-xs text-slate-400">{response.trajectory.length} steps</div>
              </div>

              <div className="relative pl-6 space-y-4 before:content-[''] before:absolute before:left-2.5 before:top-2 before:bottom-2 before:w-0.5 before:bg-slate-200">
                {response.trajectory.map((step: TrajectoryStep, idx: number) => {
                  const stepKey = `step-${idx}`;
                  const isExpanded = !!expandedSteps[stepKey];
                  const hasDetails = step.input || step.output;

                  return (
                    <div key={idx} className="relative">
                      {/* Step Indicator Dot */}
                      <div
                        className={`absolute -left-6 top-1.5 w-3.5 h-3.5 rounded-full border-2 border-white shadow-sm ${
                          step.status === "success" || step.status === "completed"
                            ? "bg-emerald-500"
                            : step.status === "error" || step.status === "failed"
                            ? "bg-red-500"
                            : step.status === "warning"
                            ? "bg-amber-500"
                            : "bg-blue-500"
                        }`}
                      />

                      <div className="bg-slate-50 border border-slate-200 rounded-lg p-3 hover:border-slate-300 transition-all">
                        <div
                          className="flex items-center justify-between cursor-pointer select-none"
                          onClick={() => toggleStep(stepKey)}
                        >
                          <div className="flex items-center gap-2.5 flex-wrap">
                            <span className="text-xs font-bold text-slate-900">
                              {idx + 1}. {step.title}
                            </span>
                            {renderStatusBadge(step.status)}
                          </div>

                          <div className="flex items-center gap-3 text-xs text-slate-500">
                            {typeof step.duration_ms === "number" &&
                              Number.isFinite(step.duration_ms) &&
                              step.duration_ms >= 0 && (
                              <span className="font-mono text-[11px]">
                                {step.duration_ms.toFixed(1)} ms
                              </span>
                            )}
                            <span className="text-slate-400 text-xs">
                              {isExpanded ? "▲" : "▼"}
                            </span>
                          </div>
                        </div>

                        {step.detail && (
                          <p className="text-xs text-slate-600 mt-1.5 leading-relaxed">
                            {step.detail}
                          </p>
                        )}

                        {/* Expandable Inputs / Outputs */}
                        {showTechnicalDetails && isExpanded && hasDetails && (
                          <div className="mt-3 pt-3 border-t border-slate-200 grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
                            {step.input && (
                              <div className="space-y-1">
                                <span className="text-[10px] font-bold uppercase tracking-wider text-slate-500">
                                  Step Input
                                </span>
                                <pre className="bg-slate-100 text-slate-800 p-2.5 rounded-md text-[11px] font-mono overflow-x-auto max-h-40 border border-slate-200">
                                  {JSON.stringify(step.input, null, 2)}
                                </pre>
                              </div>
                            )}

                            {step.output && (
                              <div className="space-y-1">
                                <span className="text-[10px] font-bold uppercase tracking-wider text-slate-500">
                                  Step Output
                                </span>
                                <pre className="bg-slate-100 text-slate-800 p-2.5 rounded-md text-[11px] font-mono overflow-x-auto max-h-40 border border-slate-200">
                                  {JSON.stringify(step.output, null, 2)}
                                </pre>
                              </div>
                            )}
                          </div>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
          </div>
            </details>
          )}

          {/* Empty Ready State */}
          {!response && !loading && !errorMsg && (
            <div className="bg-white border border-slate-200 rounded-xl p-12 text-center shadow-sm space-y-3">
              <div className="w-12 h-12 rounded-xl bg-blue-50 border border-blue-100 text-blue-700 flex items-center justify-center mx-auto text-xl font-bold">
                ?
              </div>
              <h3 className="text-sm font-bold text-slate-800">Ready when you are</h3>
              <p className="text-sm text-slate-500 max-w-md mx-auto leading-relaxed">
                Choose a database, write a question in plain English, and select Get an answer.
              </p>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
