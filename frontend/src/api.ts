import {
  DatabaseInfo,
  DatabaseQueryResponse,
  BenchmarkSummary,
  ReplayData,
  SecurityValidateResponse,
} from "./types";

export async function fetchDatabases(): Promise<DatabaseInfo[]> {
  const res = await fetch("/api/databases");
  if (!res.ok) {
    throw new Error(`Failed to load databases (${res.status})`);
  }
  return res.json();
}

export async function executeQuery(
  question: string,
  databaseId?: string,
  configuration: "A0" | "A1" | "A2" = "A2"
): Promise<DatabaseQueryResponse> {
  const res = await fetch("/api/query", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      question,
      database_id: databaseId || null,
      configuration,
    }),
  });
  if (!res.ok && res.status >= 500) {
    throw new Error(`Server error (${res.status}). Server may be waking up or busy.`);
  }
  return res.json();
}

export async function fetchBenchmarkSummary(): Promise<BenchmarkSummary> {
  const res = await fetch("/api/benchmark/summary");
  if (!res.ok) {
    throw new Error(`Failed to load benchmark summary (${res.status})`);
  }
  return res.json();
}

export async function fetchBenchmarkReplay(): Promise<ReplayData> {
  const res = await fetch("/api/benchmark/replay");
  if (!res.ok) {
    throw new Error(`Failed to load benchmark replay (${res.status})`);
  }
  return res.json();
}

export async function validateSecuritySql(
  sql: string,
  databaseId?: string
): Promise<SecurityValidateResponse> {
  const res = await fetch("/api/security/validate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ sql, database_id: databaseId || null }),
  });
  if (!res.ok) {
    throw new Error(`Validation request failed (${res.status})`);
  }
  return res.json();
}
