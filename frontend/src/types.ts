export type RunStatus = "running" | "awaiting_answers" | "completed" | "failed";

export type EventKind = "node" | "interrupt" | "done" | "error";

export interface RunEvent {
  seq: number;
  node: string;
  label: string;
  kind: EventKind;
  detail: Record<string, unknown>;
}

export type Confidence = "High" | "Medium" | "Low";

export type HiringOutlook = "Favourable" | "Competitive" | "Hard to fill";

export interface Insight {
  text: string;
  confidence: Confidence;
  evidence_count: number;
}

export interface Recommendations {
  suggested_title: string;
  salary_band: string;
  top_skills: string[];
}

export interface MarketContextItem {
  text: string;
  sources: string[];
}

export interface RunNotes {
  questions_asked: string[];
  answers_given: string[];
  postings_analysed: number;
  assumptions: string[];
  retries: number;
}

export interface Brief {
  summary: string;
  insights: Insight[];
  recommendations: Recommendations;
  hiring_outlook: HiringOutlook;
  outlook_reason: string;
  market_context: MarketContextItem[];
  run_notes: RunNotes;
}

export interface SalaryStats {
  median?: number | null;
  p25?: number | null;
  p75?: number | null;
  currency?: string | null;
  period?: string | null;
  disclosed?: number | null;
}

export interface Analysis {
  relevant_postings?: number | null;
  distinct_employers?: number | null;
  salary?: SalaryStats | null;
  [key: string]: unknown;
}

export interface SearchPlan {
  titles?: string[] | null;
  location?: string | null;
  date_range_days?: number | null;
  target_count?: number | null;
  broaden_level?: number | null;
  [key: string]: unknown;
}

export interface SourceReport {
  source?: string | null;
  kept?: number | null;
  fetched?: number | null;
  [key: string]: unknown;
}

export interface ResearchSource {
  title: string;
  url: string;
  provider: string;
}

export interface RunResult {
  thread_id: string;
  status: RunStatus;
  role: string;
  location: string;
  details: string;
  min_postings: number;
  tool_call_cap: number;
  questions: string[];
  questions_asked: string[];
  answers: Record<string, string>;
  events: RunEvent[];
  postings_found: number;
  retry_count: number;
  analysis: Analysis;
  search_plan: SearchPlan;
  source_reports: SourceReport[];
  research_sources: ResearchSource[];
  assumptions: string[];
  tool_errors: string[];
  brief: Brief | null;
  brief_markdown: string | null;
  error: string | null;
}

export interface StartRequest {
  role: string;
  location: string;
  details?: string;
  min_postings?: number;
  max_tool_calls?: number;
}

export interface CreatedRun {
  thread_id: string;
  status: RunStatus;
}

export interface RunSummary {
  thread_id: string;
  role: string;
  location: string;
  status: RunStatus;
  created_at: string;
}

export interface Health {
  status: string;
  provider: string;
  model: string | null;
  llm_ready: boolean;
  search_ready: boolean;
  min_postings: number;
  tool_call_cap: number;
}
