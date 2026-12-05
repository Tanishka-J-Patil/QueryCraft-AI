import { useState, useEffect } from "react";
import {
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
  Legend,
} from "recharts";
import { BenchmarkSummary, ReplayData, ReplayQuestion } from "../types";
import { fetchBenchmarkSummary, fetchBenchmarkReplay } from "../api";

export function Results() {
  const [summary, setSummary] = useState<BenchmarkSummary | null>(null);
  const [replay, setReplay] = useState<ReplayData | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  const [selectedQuestion, setSelectedQuestion] = useState<ReplayQuestion | null>(null);
  const [searchFilter, setSearchFilter] = useState<string>("");

  useEffect(() => {
    setLoading(true);
    Promise.all([fetchBenchmarkSummary(), fetchBenchmarkReplay()])
      .then(([summaryData, replayData]) => {
        setSummary(summaryData);
        setReplay(replayData);
        if (replayData.questions && replayData.questions.length > 0) {
          setSelectedQuestion(replayData.questions[0]);
        }
      })
      .catch((err) => {
        setError(err instanceof Error ? err.message : "Failed to load benchmark results.");
      })
      .finally(() => {
        setLoading(false);
      });
  }, []);

  if (loading) {
    return (
      <div className="bg-white border border-slate-200 rounded-xl p-16 text-center shadow-sm">
        <div className="inline-block w-6 h-6 border-2 border-blue-600 border-t-transparent rounded-full animate-spin mb-3" />
        <h3 className="text-sm font-semibold text-slate-800">
          Loading final benchmark data...
        </h3>
        <p className="text-xs text-slate-500 mt-1">
          Fetching summary metrics and question runs.
        </p>
      </div>
    );
  }

  if (error || !summary || !replay) {
    return (
      <div className="bg-red-50 border border-red-200 rounded-xl p-6 text-center space-y-2">
        <div className="text-red-800 font-bold text-sm">Failed to Load Experiment Results</div>
        <p className="text-xs text-red-600">{error || "Benchmark data unavailable."}</p>
      </div>
    );
  }

  const benchmarkVersion = summary.metadata?.version || replay.metadata?.version;
  const benchmarkLabel = benchmarkVersion === "final"
    ? "Final benchmark results"
    : benchmarkVersion
      ? `Benchmark ${benchmarkVersion}`
      : "Final benchmark results";

  // Comparison chart data preparation
  const accuracyChartData = [
    {
      name: "A0 (Baseline)",
      accuracy: summary.A0?.execution_accuracy || 0,
      success: summary.A0?.execution_success_rate || 0,
    },
    {
      name: "A1 (Schema-Plan)",
      accuracy: summary.A1?.execution_accuracy || 0,
      success: summary.A1?.execution_success_rate || 0,
    },
    {
      name: "A2 (Adaptive)",
      accuracy: summary.A2?.execution_accuracy || 0,
      success: summary.A2?.execution_success_rate || 0,
    },
  ];

  const latencyChartData = [
    { name: "A0 (Direct)", latency: summary.A0?.avg_latency_ms || 0 },
    { name: "A1 (Plan-Repair)", latency: summary.A1?.avg_latency_ms || 0 },
    { name: "A2 (Adaptive)", latency: summary.A2?.avg_latency_ms || 0 },
  ];

  const tokenChartData = [
    { name: "A0 (Direct)", tokens: summary.A0?.avg_tokens || 0 },
    { name: "A1 (Plan-Repair)", tokens: summary.A1?.avg_tokens || 0 },
    { name: "A2 (Adaptive)", tokens: summary.A2?.avg_tokens || 0 },
  ];

  // Questions filtered
  const filteredQuestions = (replay.questions || []).filter((q) => {
    if (!searchFilter.trim()) return true;
    const term = searchFilter.toLowerCase();
    return (
      q.question.toLowerCase().includes(term) ||
      q.db_id.toLowerCase().includes(term) ||
      String(q.question_id).includes(term)
    );
  });

  const renderRunBadge = (run?: { is_correct: boolean; status: string }) => {
    if (!run) {
      return (
        <span className="text-[10px] font-mono text-slate-400 bg-slate-100 px-1.5 py-0.5 rounded">
          N/A
        </span>
      );
    }
    if (run.is_correct) {
      return (
        <span className="inline-flex items-center gap-1 text-[10px] font-semibold text-emerald-700 bg-emerald-50 border border-emerald-200 px-2 py-0.5 rounded">
          <span className="w-1.5 h-1.5 rounded-full bg-emerald-500" />
          Answered correctly
        </span>
      );
    }
    if (run.status === "success" && !run.is_correct) {
      return (
        <span className="inline-flex items-center gap-1 text-[10px] font-semibold text-amber-700 bg-amber-50 border border-amber-200 px-2 py-0.5 rounded">
          <span className="w-1.5 h-1.5 rounded-full bg-amber-500" />
          Ran without errors
        </span>
      );
    }
    return (
      <span className="inline-flex items-center gap-1 text-[10px] font-semibold text-red-700 bg-red-50 border border-red-200 px-2 py-0.5 rounded">
        <span className="w-1.5 h-1.5 rounded-full bg-red-500" />
        Did not run
      </span>
    );
  };

  return (
    <div className="space-y-6">
      {/* Experiment Overview Header */}
      <div className="bg-white border border-slate-200 rounded-xl p-6 shadow-sm">
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
          <div>
            <div className="flex items-center gap-2.5">
              <h1 className="text-xl font-bold tracking-tight text-slate-900">Results</h1>
              <span className="rounded-full border border-[#E8E2F0] bg-[#F3EFF8] px-2.5 py-1 text-[10px] font-medium text-[#5C4D71]">
                {benchmarkLabel}
              </span>
            </div>
            <p className="mt-1 text-xs text-slate-500">
              Saved benchmark measurements; execution success and answer correctness are reported separately.
            </p>
          </div>
        </div>
      </div>

      {/* Agent Comparison Cards: A0, A1, A2 */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-5">
        {/* A0 Card */}
        <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-4">
          <div className="flex items-center justify-between pb-3 border-b border-slate-100">
            <div>
              <h2 className="text-sm font-bold text-slate-900">A0 Direct Baseline</h2>
              <p className="text-[11px] text-slate-400">Zero-shot prompt to 20B</p>
            </div>
            <span className="text-[10px] font-mono font-bold bg-slate-100 text-slate-600 px-2 py-0.5 rounded">
              A0
            </span>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div className="bg-slate-50 p-3 rounded-lg border border-slate-100">
              <div className="text-[10px] uppercase font-semibold text-slate-400">Answered correctly</div>
              <div className="text-lg font-bold text-blue-700 mt-0.5">
                {summary.A0?.execution_accuracy.toFixed(1)}%
              </div>
              <div className="text-[10px] text-slate-500 mt-0.5">
                {summary.A0?.correct_count} / {summary.A0?.total_questions} correct
              </div>
            </div>

            <div className="bg-slate-50 p-3 rounded-lg border border-slate-100">
              <div className="text-[10px] uppercase font-semibold text-slate-400">Ran without errors</div>
              <div className="text-lg font-bold text-slate-800 mt-0.5">
                {summary.A0?.execution_success_rate.toFixed(1)}%
              </div>
              <div className="text-[10px] text-slate-500 mt-0.5">
                {summary.A0?.executed_count} executed
              </div>
            </div>

            <div className="bg-slate-50 p-3 rounded-lg border border-slate-100">
              <div className="text-[10px] uppercase font-semibold text-slate-400">Avg Latency</div>
              <div className="text-sm font-bold text-slate-800 mt-0.5 font-mono">
                {summary.A0?.avg_latency_ms.toFixed(0)} ms
              </div>
            </div>

            <div className="bg-slate-50 p-3 rounded-lg border border-slate-100">
              <div className="text-[10px] uppercase font-semibold text-slate-400">Avg Tokens</div>
              <div className="text-sm font-bold text-slate-800 mt-0.5 font-mono">
                {summary.A0?.avg_tokens.toFixed(0)}
              </div>
            </div>
          </div>
        </div>

        {/* A1 Card */}
        <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-4">
          <div className="flex items-center justify-between pb-3 border-b border-slate-100">
            <div>
              <h2 className="text-sm font-bold text-slate-900">A1 Schema-Plan Pipeline</h2>
              <p className="text-[11px] text-slate-400">Pruning + BFS Join + AST Repair</p>
            </div>
            <span className="text-[10px] font-mono font-bold bg-slate-100 text-slate-600 px-2 py-0.5 rounded">
              A1
            </span>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div className="bg-slate-50 p-3 rounded-lg border border-slate-100">
              <div className="text-[10px] uppercase font-semibold text-slate-400">Answered correctly</div>
              <div className="text-lg font-bold text-blue-700 mt-0.5">
                {summary.A1?.execution_accuracy.toFixed(1)}%
              </div>
              <div className="text-[10px] text-slate-500 mt-0.5">
                {summary.A1?.correct_count} / {summary.A1?.total_questions} correct
              </div>
            </div>

            <div className="bg-slate-50 p-3 rounded-lg border border-slate-100">
              <div className="text-[10px] uppercase font-semibold text-slate-400">Ran without errors</div>
              <div className="text-lg font-bold text-slate-800 mt-0.5">
                {summary.A1?.execution_success_rate.toFixed(1)}%
              </div>
              <div className="text-[10px] text-slate-500 mt-0.5">
                {summary.A1?.executed_count} executed
              </div>
            </div>

            <div className="bg-slate-50 p-3 rounded-lg border border-slate-100">
              <div className="text-[10px] uppercase font-semibold text-slate-400">Avg Latency</div>
              <div className="text-sm font-bold text-slate-800 mt-0.5 font-mono">
                {summary.A1?.avg_latency_ms.toFixed(0)} ms
              </div>
            </div>

            <div className="bg-slate-50 p-3 rounded-lg border border-slate-100">
              <div className="text-[10px] uppercase font-semibold text-slate-400">Avg Tokens</div>
              <div className="text-sm font-bold text-slate-800 mt-0.5 font-mono">
                {summary.A1?.avg_tokens.toFixed(0)}
              </div>
            </div>
          </div>
        </div>

        {/* A2 Card */}
        <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-4">
          <div className="flex items-center justify-between pb-3 border-b border-slate-100">
            <div>
              <h2 className="text-sm font-bold text-slate-900">A2 Cost-Aware Adaptive</h2>
              <p className="text-[11px] text-slate-400">Router (20B/120B) + Escalation</p>
            </div>
            <span className="text-[10px] font-mono font-bold bg-blue-50 text-blue-700 border border-blue-200 px-2 py-0.5 rounded">
              A2
            </span>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div className="bg-slate-50 p-3 rounded-lg border border-slate-100">
              <div className="text-[10px] uppercase font-semibold text-slate-400">Answered correctly</div>
              <div className="text-lg font-bold text-blue-700 mt-0.5">
                {summary.A2?.execution_accuracy.toFixed(1)}%
              </div>
              <div className="text-[10px] text-slate-500 mt-0.5">
                {summary.A2?.correct_count} / {summary.A2?.total_questions} correct
              </div>
            </div>

            <div className="bg-slate-50 p-3 rounded-lg border border-slate-100">
              <div className="text-[10px] uppercase font-semibold text-slate-400">Ran without errors</div>
              <div className="text-lg font-bold text-emerald-600 mt-0.5">
                {summary.A2?.execution_success_rate.toFixed(1)}%
              </div>
              <div className="text-[10px] text-slate-500 mt-0.5">
                {summary.A2?.executed_count} ran without errors
              </div>
            </div>

            <div className="bg-slate-50 p-3 rounded-lg border border-slate-100">
              <div className="text-[10px] uppercase font-semibold text-slate-400">Avg Latency</div>
              <div className="text-sm font-bold text-slate-800 mt-0.5 font-mono">
                {summary.A2?.avg_latency_ms.toFixed(0)} ms
              </div>
            </div>

            <div className="bg-slate-50 p-3 rounded-lg border border-slate-100">
              <div className="text-[10px] uppercase font-semibold text-slate-400">Avg Tokens</div>
              <div className="text-sm font-bold text-slate-800 mt-0.5 font-mono">
                {summary.A2?.avg_tokens.toFixed(0)}
              </div>
            </div>
          </div>
        </div>
      </div>

      {/* Comparison Charts */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
        {/* Answer and execution comparison */}
        <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-xs font-bold uppercase tracking-wider text-slate-700">
              Answered correctly and ran without errors (%)
            </h3>
          </div>
          <div className="h-60 w-full text-xs">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={accuracyChartData} margin={{ top: 10, right: 10, left: -20, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#F1F5F9" />
                <XAxis dataKey="name" tick={{ fontSize: 10 }} stroke="#94A3B8" />
                <YAxis domain={[0, "dataMax"]} tick={{ fontSize: 10 }} stroke="#94A3B8" />
                <Tooltip
                  formatter={(val: number) => [`${val}%`]}
                  contentStyle={{ backgroundColor: "#FFFFFF", borderRadius: "8px", border: "1px solid #E2E8F0", fontSize: "11px" }}
                />
                <Legend wrapperStyle={{ fontSize: "11px" }} />
                <Bar dataKey="accuracy" name="Answered correctly" fill="#716184" radius={[4, 4, 0, 0]} />
                <Bar dataKey="success" name="Ran without errors" fill="#94A3B8" radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        {/* Latency Chart */}
        <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-xs font-bold uppercase tracking-wider text-slate-700">
              Average Latency (ms)
            </h3>
          </div>
          <div className="h-60 w-full text-xs">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={latencyChartData} margin={{ top: 10, right: 10, left: -10, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#F1F5F9" />
                <XAxis dataKey="name" tick={{ fontSize: 10 }} stroke="#94A3B8" />
                <YAxis tick={{ fontSize: 10 }} stroke="#94A3B8" />
                <Tooltip
                  formatter={(val: number) => [`${val.toLocaleString()} ms`]}
                  contentStyle={{ backgroundColor: "#FFFFFF", borderRadius: "8px", border: "1px solid #E2E8F0", fontSize: "11px" }}
                />
                <Bar dataKey="latency" name="Latency (ms)" fill="#716184" radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        {/* Tokens Chart */}
        <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-xs font-bold uppercase tracking-wider text-slate-700">
              Average Tokens
            </h3>
          </div>
          <div className="h-60 w-full text-xs">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={tokenChartData} margin={{ top: 10, right: 10, left: -10, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#F1F5F9" />
                <XAxis dataKey="name" tick={{ fontSize: 10 }} stroke="#94A3B8" />
                <YAxis tick={{ fontSize: 10 }} stroke="#94A3B8" />
                <Tooltip
                  formatter={(val: number) => [`${val.toLocaleString()} tokens`]}
                  contentStyle={{ backgroundColor: "#FFFFFF", borderRadius: "8px", border: "1px solid #E2E8F0", fontSize: "11px" }}
                />
                <Bar dataKey="tokens" name="Average tokens" fill="#716184" radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
      </div>

      {/* Benchmark Questions Table & Inspector */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        {/* Table Column */}
        <div className="lg:col-span-7 bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-4">
          <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 pb-3 border-b border-slate-100">
            <div>
              <h3 className="text-sm font-semibold text-slate-800">
                Questions ({filteredQuestions.length} of {replay.questions.length})
              </h3>
              <p className="text-xs text-slate-500">Select a question to compare the saved runs.</p>
            </div>

            <input
              type="text"
              value={searchFilter}
              onChange={(e) => setSearchFilter(e.target.value)}
              placeholder="Search by question, db, or id..."
              className="text-sm bg-slate-50 border border-slate-200 rounded-lg px-3 py-2 focus:outline-none focus:ring-2 focus:ring-blue-500 w-full sm:w-64"
            />
          </div>

          <div className="border border-slate-200 rounded-lg overflow-x-auto max-h-[500px]">
            <table className="w-full text-left text-xs text-slate-800 border-collapse">
              <thead className="bg-slate-100 border-b border-slate-200 sticky top-0 text-[11px] font-bold text-slate-700">
                <tr>
                  <th className="p-2.5 w-12 text-center">ID</th>
                  <th className="p-2.5">Question &amp; Database</th>
                  <th className="p-2.5 w-16 text-center">A0</th>
                  <th className="p-2.5 w-16 text-center">A1</th>
                  <th className="p-2.5 w-16 text-center">A2</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {filteredQuestions.map((q) => {
                  const isSelected = selectedQuestion?.question_id === q.question_id;
                  return (
                    <tr
                      key={q.question_id}
                      onClick={() => setSelectedQuestion(q)}
                      className={`cursor-pointer transition-colors ${
                        isSelected
                          ? "bg-blue-50 font-medium"
                          : "hover:bg-slate-50/80"
                      }`}
                    >
                      <td className="p-2.5 text-center font-mono text-[11px] text-slate-500">
                        #{q.question_id}
                      </td>
                      <td className="p-2.5">
                        <div className="text-xs text-slate-900 line-clamp-1">{q.question}</div>
                        <div className="text-[10px] text-slate-400 font-mono mt-0.5">{q.db_id}</div>
                      </td>
                      <td className="p-2.5 text-center">{renderRunBadge(q.runs?.A0)}</td>
                      <td className="p-2.5 text-center">{renderRunBadge(q.runs?.A1)}</td>
                      <td className="p-2.5 text-center">{renderRunBadge(q.runs?.A2)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>

        {/* Inspection Panel Column */}
        <div className="lg:col-span-5 space-y-4">
          {selectedQuestion ? (
            <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-4">
              <div className="pb-3 border-b border-slate-100">
                <div className="flex items-center justify-between">
                  <span className="text-[10px] font-mono font-bold uppercase tracking-wider text-blue-700 bg-blue-50 border border-blue-200 px-2 py-0.5 rounded">
                    Question #{selectedQuestion.question_id} • {selectedQuestion.db_id}
                  </span>
                </div>
                <h4 className="text-xs font-bold text-slate-900 mt-2 leading-relaxed">
                  "{selectedQuestion.question}"
                </h4>
              </div>

              {/* Gold Reference SQL */}
              {selectedQuestion.gold_sql && (
                <div className="space-y-1">
                  <span className="text-[10px] font-bold uppercase tracking-wider text-slate-500">
                    Gold Reference SQL (Offline Eval)
                  </span>
                  <pre className="sql-query bg-slate-900 text-emerald-400 p-2.5 rounded-lg text-[11px] font-mono overflow-x-auto border border-slate-800 max-h-24">
                    {selectedQuestion.gold_sql}
                  </pre>
                </div>
              )}

              {/* Runs Comparison for A0, A1, A2 */}
              <div className="space-y-3">
                {(["A0", "A1", "A2"] as const).map((cfg) => {
                  const run = selectedQuestion.runs?.[cfg];
                  if (!run) {
                    return (
                      <div key={cfg} className="border border-slate-100 rounded-lg p-3 bg-slate-50 text-xs text-slate-400">
                        {cfg}: No run data available.
                      </div>
                    );
                  }

                  return (
                    <div
                      key={cfg}
                      className="border border-slate-200 rounded-lg p-3 space-y-2 bg-slate-50/50"
                    >
                      <div className="flex items-center justify-between">
                        <div className="flex items-center gap-2">
                          <span className="font-bold text-xs text-slate-800">{cfg} Run</span>
                          {renderRunBadge(run)}
                        </div>
                        <div className="text-[11px] text-slate-500 font-mono">
                          {run.latency_ms.toFixed(0)} ms · {run.tokens_used} tokens
                        </div>
                      </div>

                      <div className="text-[11px] text-slate-600 flex items-center justify-between">
                        <span>Model: <span className="font-mono text-slate-800">{run.model_used.replace("openai/", "")}</span></span>
                        <span>Rows: <span className="font-mono text-slate-800">{run.row_count}</span> (gold: {run.gold_row_count})</span>
                      </div>

                      {run.status !== "success" && (
                        <p className="text-xs text-slate-700" role="alert">
                          {run.error_message || run.error_code || "This run did not complete successfully."}
                        </p>
                      )}

                      <pre className="sql-query bg-[#1F2937] text-slate-100 p-2.5 rounded-md text-[11px] font-mono overflow-x-auto max-h-28 border border-slate-700">
                        {run.generated_sql || "No SQL was generated."}
                      </pre>
                    </div>
                  );
                })}
              </div>
            </div>
          ) : (
            <div className="bg-white border border-slate-200 rounded-xl p-8 text-center text-slate-400 text-xs">
              Select a question to inspect generated queries across all three agent strategies.
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
