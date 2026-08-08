// Mirrors console/app/routes.py's response shapes exactly -- keep in sync by
// hand, same convention as finetune/frontend/src/lib/api.ts vs schemas.py.

export interface SummaryResponse {
  window_hours: number;
  total_spend_usd: number;
  total_requests: number;
  total_prompt_tokens: number;
  total_completion_tokens: number;
  cache_hit_rate: number;
  frontier_fallback_model: string | null;
  frontier_equivalent_cost_usd: number | null;
  saved_usd: number | null;
  saved_pct: number | null;
  gpu_utilization_pct: number | null;
  gpu_memory_used_gb: number | null;
  gpu_memory_total_gb: number | null;
  p50_latency_s: number | null;
  p95_latency_s: number | null;
  p99_latency_s: number | null;
}

export interface TimeseriesPoint {
  ts: string;
  actual_cost_usd: number;
  frontier_equivalent_cost_usd: number | null;
  requests: number;
}

export interface TimeseriesResponse {
  frontier_fallback_model: string | null;
  points: TimeseriesPoint[];
}

export interface ModelPricing {
  input_cost_per_token: number;
  output_cost_per_token: number;
}

export interface FleetModel {
  id: string;
  kind: "local" | "external";
  requests: number;
  prompt_tokens: number;
  completion_tokens: number;
  spend_usd: number;
  cache_hit_rate: number;
  pricing: ModelPricing;
}

export interface FleetResponse {
  models: FleetModel[];
  gpu_utilization_pct: number | null;
  gpu_memory_used_gb: number | null;
}

export interface FallbackEdge {
  from: string;
  to: string[];
}

export interface PolicyResponse {
  cache_enabled: boolean;
  frontier_fallback_model: string | null;
  fallback_chain: FallbackEdge[];
  context_window_fallback_chain: FallbackEdge[];
  local_models: string[];
  external_models: string[];
}

export interface TeamBudget {
  team_id: string | null;
  team_alias: string | null;
  max_budget: number | null;
  spend: number | null;
  models: string[];
}

export interface BudgetsResponse {
  teams: TeamBudget[];
}

export interface RecentRequest {
  ts: string | null;
  model: string;
  kind: "local" | "external";
  prompt_tokens: number;
  completion_tokens: number;
  cost_usd: number;
  saved_usd: number | null;
  cache_hit: boolean;
}

export interface RecentRequestsResponse {
  requests: RecentRequest[];
}

async function request<T>(path: string): Promise<T> {
  const resp = await fetch(path);
  if (!resp.ok) {
    throw new Error(`${path} -> ${resp.status}`);
  }
  return resp.json() as Promise<T>;
}

const BASE = "/console/api";

export const api = {
  summary: (hours = 24) => request<SummaryResponse>(`${BASE}/summary?hours=${hours}`),
  timeseries: (hours = 24) => request<TimeseriesResponse>(`${BASE}/timeseries?hours=${hours}`),
  fleet: (hours = 24) => request<FleetResponse>(`${BASE}/fleet?hours=${hours}`),
  policy: () => request<PolicyResponse>(`${BASE}/policy`),
  budgets: () => request<BudgetsResponse>(`${BASE}/budgets`),
  recentRequests: (limit = 50, hours = 24) =>
    request<RecentRequestsResponse>(`${BASE}/requests/recent?limit=${limit}&hours=${hours}`),
};
