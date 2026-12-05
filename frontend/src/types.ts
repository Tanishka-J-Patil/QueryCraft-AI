export interface DatabaseInfo {
  id: string;
  display_name: string;
}

export type StepVisualStatus =
  | "pending"
  | "running"
  | "completed"
  | "success"
  | "failed"
  | "error"
  | "warning"
  | "skipped";

export interface TrajectoryStep {
  step: string;
  title: string;
  status: StepVisualStatus;
  detail?: string | null;
  duration_ms?: number | null;
  input?: Record<string, unknown> | null;
  output?: Record<string, unknown> | null;
}

export interface DatabaseQueryResponse {
  request_id: string;
  intent: "database" | "general";
  configuration: "A0" | "A1" | "A2";
  model_used: string;
  routing_reason?: string | null;
  escalated: boolean;
  status: "success" | "error" | "unsupported";
  sql?: string | null;
  columns: string[];
  rows: (string | number | null)[][];
  row_count: number;
  truncated: boolean;
  latency_ms: number;
  tokens_used?: number | null;
  trajectory?: TrajectoryStep[];
  plan?: Record<string, unknown> | null;
  repair_attempts?: number;
  error?: {
    code: string;
    message: string;
  } | null;
  answer?: string | null;
}

export interface BenchmarkSummaryItem {
  total_questions: number;
  executed_count: number;
  execution_success_rate: number;
  correct_count: number;
  execution_accuracy: number;
  avg_latency_ms: number;
  total_tokens?: number;
  avg_tokens: number;
}

export interface BenchmarkSummary {
  A0?: BenchmarkSummaryItem;
  A1?: BenchmarkSummaryItem;
  A2?: BenchmarkSummaryItem;
  metadata?: {
    version: string;
    created_at?: string;
  };
}

export interface ReplayQuestionRun {
  generated_sql?: string | null;
  status: string;
  model_used: string;
  is_correct: boolean;
  latency_ms: number;
  tokens_used: number;
  row_count: number;
  gold_row_count: number;
  error_code?: string | null;
  error_message?: string | null;
}

export interface ReplayQuestion {
  question_id: number;
  db_id: string;
  question: string;
  gold_sql: string;
  runs: Record<string, ReplayQuestionRun>;
}

export interface ReplayData {
  summary: BenchmarkSummary;
  questions: ReplayQuestion[];
  metadata?: {
    version: string;
    created_at?: string;
  };
}

export interface SecurityValidateResponse {
  allowed: boolean;
  statement_type?: string | null;
  error_code?: string | null;
  message?: string | null;
}
