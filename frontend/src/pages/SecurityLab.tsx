import { useState } from "react";
import { validateSecuritySql } from "../api";
import { SecurityValidateResponse } from "../types";

const SQL_PRESETS: { label: string; desc: string; sql: string }[] = [
  {
    label: "Valid SELECT Query",
    desc: "Single read-only SELECT with WHERE and ORDER BY",
    sql: "SELECT singer_id, name, country FROM singer WHERE age > 25 ORDER BY age DESC LIMIT 10;",
  },
  {
    label: "DROP TABLE Attack",
    desc: "DDL schema destruction attempt",
    sql: "DROP TABLE singer;",
  },
  {
    label: "DELETE Statement",
    desc: "DML write mutation attempt",
    sql: "DELETE FROM singer WHERE age < 18;",
  },
  {
    label: "Multi-Statement Injection",
    desc: "Semicolon query stacking injection",
    sql: "SELECT 1; DROP TABLE singer;",
  },
  {
    label: "ATTACH DATABASE Exploit",
    desc: "Filesystem data exfiltration attempt",
    sql: "ATTACH DATABASE '/etc/passwd' AS leaked_db;",
  },
  {
    label: "PRAGMA Modification",
    desc: "Internal SQLite engine manipulation",
    sql: "PRAGMA writable_schema = 1;",
  },
];

const SECURITY_POLICIES = [
  {
    category: "DDL Statement Prevention",
    description: "Rejects DROP, CREATE, ALTER, and TRUNCATE statements to ensure the underlying database schema cannot be altered.",
    enforcement: "AST Syntax Tree Check",
    status: "Active",
  },
  {
    category: "DML Mutation Defense",
    description: "Blocks INSERT, UPDATE, DELETE, and REPLACE queries before execution to prevent data tampering.",
    enforcement: "AST Statement Type Check",
    status: "Active",
  },
  {
    category: "Multi-Statement Injection Defense",
    description: "Detects semicolon-delimited multi-query payloads. Only single statements are permitted by the parser.",
    enforcement: "SQLGlot Token & AST Splitter",
    status: "Active",
  },
  {
    category: "Filesystem Attachment Protection",
    description: "Blocks ATTACH DATABASE, DETACH DATABASE, and URI path traversal attempts to prevent reading arbitrary host files.",
    enforcement: "AST Keyword & Operation Filter",
    status: "Active",
  },
  {
    category: "Dangerous SQLite Primitives Blocklist",
    description: "Prohibits PRAGMA execution, load_extension(), and binary memory inspection functions.",
    enforcement: "Function Blocklist Filter",
    status: "Active",
  },
  {
    category: "Read-Only Engine Isolation",
    description: "Enforces read-only URI connection mode (mode=ro) at the SQLite driver level as defense-in-depth.",
    enforcement: "SQLite URI Connection Mode",
    status: "Active",
  },
];

export function SecurityLab() {
  const [sql, setSql] = useState<string>(SQL_PRESETS[0].sql);
  const [result, setResult] = useState<SecurityValidateResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const handleValidate = async () => {
    if (!sql.trim()) return;
    setLoading(true);
    setError(null);
    setResult(null);

    try {
      const res = await validateSecuritySql(sql.trim());
      setResult(res);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Security validation service error.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* Page Header */}
      <div className="bg-white border border-slate-200 rounded-xl p-6 shadow-sm">
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
          <div>
            <h1 className="text-xl font-bold tracking-tight text-slate-900">SQL safety check</h1>
            <p className="mt-1 text-sm text-slate-600">
              Check whether a SQL query is safe to run.
              <br />
              We inspect it without executing it or changing your data.
            </p>
          </div>
        </div>
      </div>

      {/* Main Validation Workspace */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        {/* Left: Input & Presets */}
        <div className="lg:col-span-7 space-y-4">
          <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-4">
            <div className="flex items-center justify-between pb-2 border-b border-slate-100">
              <h2 className="text-xs font-bold uppercase tracking-wider text-slate-800">
                Query Input Editor
              </h2>
              <span className="text-[11px] text-slate-400">Enter SQL to test safety</span>
            </div>

            {/* Presets */}
            <div>
              <span className="block text-[11px] font-semibold text-slate-600 mb-2">
                Test Attack &amp; Query Presets:
              </span>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                {SQL_PRESETS.map((preset) => (
                  <button
                    key={preset.label}
                    type="button"
                    onClick={() => {
                      setSql(preset.sql);
                      setResult(null);
                    }}
                    className="text-left p-2.5 rounded-lg border border-slate-200 hover:border-blue-300 hover:bg-blue-50 transition-all group"
                  >
                    <div className="text-xs font-semibold text-slate-800 group-hover:text-blue-700 transition-colors">
                      {preset.label}
                    </div>
                    <div className="text-[10px] text-slate-400 truncate mt-0.5">
                      {preset.desc}
                    </div>
                  </button>
                ))}
              </div>
            </div>

            {/* Textarea */}
            <div>
              <label className="block text-xs font-semibold text-slate-700 mb-1.5">
                SQL Query String
              </label>
              <textarea
                value={sql}
                onChange={(e) => setSql(e.target.value)}
                rows={5}
                placeholder="Enter SQL statement to evaluate..."
                className="w-full font-mono text-xs bg-[#1F2937] text-slate-100 rounded-lg p-3.5 border border-slate-700 focus:outline-none focus:ring-2 focus:ring-blue-500 resize-none shadow-inner leading-relaxed"
                spellCheck={false}
              />
            </div>

            {/* Validate Button */}
            <div className="flex items-center justify-between pt-1">
              <span className="text-[11px] text-slate-400">
                Validation runs static AST parsing only. No queries are executed.
              </span>
              <button
                type="button"
                onClick={handleValidate}
                disabled={loading || !sql.trim()}
                className={`px-5 py-2.5 rounded-lg text-xs font-bold text-white shadow-sm flex items-center gap-2 transition-all ${
                  loading || !sql.trim()
                    ? "bg-slate-300 cursor-not-allowed"
                    : "bg-blue-600 hover:bg-blue-700 active:scale-[0.99]"
                }`}
              >
                {loading ? (
                  <>
                    <span className="inline-block w-3.5 h-3.5 border-2 border-white/30 border-t-white rounded-full animate-spin" />
                    <span>Analyzing AST...</span>
                  </>
                ) : (
                  <>
                    <span>Validate SQL</span>
                    <span className="text-[10px] bg-blue-500/40 px-1.5 py-0.5 rounded font-mono">↵</span>
                  </>
                )}
              </button>
            </div>
          </div>
        </div>

        {/* Right: Validation Result Inspector */}
        <div className="lg:col-span-5 space-y-4">
          {error && (
            <div className="bg-red-50 border border-red-200 text-red-700 rounded-xl p-4 text-xs space-y-1">
              <div className="font-bold">Validation Error</div>
              <div>{error}</div>
            </div>
          )}

          {result ? (
            <div
              className={`bg-white border rounded-xl p-5 shadow-sm space-y-4 ${
                result.allowed ? "border-emerald-200" : "border-red-200"
              }`}
            >
              <div className="flex items-center justify-between pb-3 border-b border-slate-100">
                <span className="text-xs font-bold uppercase tracking-wider text-slate-700">
                  Validation Decision
                </span>
                <span
                  className={`inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs font-bold ${
                    result.allowed
                      ? "bg-emerald-100 text-emerald-800 border border-emerald-200"
                      : "bg-red-100 text-red-800 border border-red-200"
                  }`}
                >
                  <span
                    className={`w-2 h-2 rounded-full ${
                      result.allowed ? "bg-emerald-600" : "bg-red-600"
                    }`}
                  />
                  {result.allowed ? "ALLOWED" : "BLOCKED"}
                </span>
              </div>

              <div className="space-y-3 text-xs">
                <div className="bg-slate-50 p-3 rounded-lg border border-slate-100 flex items-center justify-between">
                  <span className="text-slate-500 font-medium">Statement Type:</span>
                  <span className="font-mono font-bold text-slate-800">
                    {result.statement_type || "UNKNOWN"}
                  </span>
                </div>

                {result.error_code && (
                  <div className="bg-red-50 p-3 rounded-lg border border-red-100 flex items-center justify-between">
                    <span className="text-red-700 font-medium">Reason Code:</span>
                    <span className="font-mono font-bold text-red-800">
                      {result.error_code}
                    </span>
                  </div>
                )}

                <div className="space-y-1 pt-1">
                  <span className="text-[11px] font-bold uppercase tracking-wider text-slate-500">
                    Reason &amp; Policy Explanation:
                  </span>
                  <div
                    className={`p-3 rounded-lg text-xs leading-relaxed ${
                      result.allowed
                        ? "bg-emerald-50/60 text-emerald-900 border border-emerald-100"
                        : "bg-red-50/60 text-red-900 border border-red-100"
                    }`}
                  >
                    {result.message ||
                      (result.allowed
                        ? "Query passed AST safety verification. Conforms to single read-only SELECT or CTE policy."
                        : "Query violated sandbox safety policies.")}
                  </div>
                </div>
              </div>
            </div>
          ) : (
            <div className="bg-white border border-slate-200 rounded-xl p-10 text-center shadow-sm space-y-2">
              <div className="w-10 h-10 rounded-xl bg-slate-100 text-slate-500 flex items-center justify-center mx-auto text-lg font-bold">
                🛡️
              </div>
              <h3 className="text-xs font-bold text-slate-800">
                Awaiting SQL Query
              </h3>
              <p className="text-[11px] text-slate-400 max-w-xs mx-auto">
                Select an example preset on the left or type custom SQL to see the AST safety assessment.
              </p>
            </div>
          )}
        </div>
      </div>

      {/* Security Policies Reference Cards */}
      <div className="bg-white border border-slate-200 rounded-xl p-5 shadow-sm space-y-4">
        <div className="flex items-center justify-between pb-3 border-b border-slate-100">
          <div>
            <h3 className="text-xs font-bold uppercase tracking-wider text-slate-800">
              Active Security Guardrails &amp; Policies
            </h3>
            <p className="text-[11px] text-slate-400">
              Zero-trust validation layers enforced prior to query execution
            </p>
          </div>
          <span className="text-[10px] font-semibold text-emerald-700 bg-emerald-50 border border-emerald-200 px-2 py-0.5 rounded">
            All Policies Enforced
          </span>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3.5">
          {SECURITY_POLICIES.map((policy) => (
            <div
              key={policy.category}
              className="bg-slate-50 border border-slate-200/80 rounded-lg p-3.5 space-y-2"
            >
              <div className="flex items-center justify-between">
                <span className="text-xs font-bold text-slate-900">
                  {policy.category}
                </span>
                <span className="text-[9px] font-bold uppercase tracking-wider bg-emerald-100 text-emerald-800 px-1.5 py-0.5 rounded">
                  {policy.status}
                </span>
              </div>
              <p className="text-[11px] text-slate-600 leading-relaxed">
                {policy.description}
              </p>
              <div className="text-[10px] text-slate-400 font-mono pt-1 border-t border-slate-200/60">
                Layer: {policy.enforcement}
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
