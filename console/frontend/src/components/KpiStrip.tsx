import type { SummaryResponse } from "../lib/api";

function fmtUsd(v: number | null | undefined): string {
  if (v == null) return "—";
  return `$${v < 10 ? v.toFixed(4) : v < 1000 ? v.toFixed(2) : Math.round(v).toLocaleString()}`;
}

export default function KpiStrip({ summary }: { summary: SummaryResponse | null }) {
  const totalTokens = summary ? summary.total_prompt_tokens + summary.total_completion_tokens : null;

  return (
    <div className="kpi">
      <div className="k">
        <span className="k-l">Saved vs. frontier</span>
        <span className="k-v green">{summary ? fmtUsd(summary.saved_usd) : "…"}</span>
        <span className="k-s">
          {summary?.saved_pct != null
            ? `${summary.saved_pct.toFixed(1)}% of all-frontier cost avoided`
            : summary?.frontier_fallback_model
              ? "—"
              : "no frontier fallback configured"}
        </span>
      </div>
      <div className="k">
        <span className="k-l">Spend · actual</span>
        <span className="k-v">{summary ? fmtUsd(summary.total_spend_usd) : "…"}</span>
        <span className="k-s">window: {summary ? `${summary.window_hours}h` : "…"}</span>
      </div>
      <div className="k">
        <span className="k-l">Requests</span>
        <span className="k-v">{summary ? summary.total_requests.toLocaleString() : "…"}</span>
        <span className="k-s">
          {summary ? `${(summary.cache_hit_rate * 100).toFixed(0)}% cache hit` : "…"}
        </span>
      </div>
      <div className="k">
        <span className="k-l">Latency P95</span>
        <span className="k-v amber">
          {summary?.p95_latency_s != null ? `${Math.round(summary.p95_latency_s * 1000)} ms` : "—"}
        </span>
        <span className="k-s">
          {summary?.p50_latency_s != null ? `P50 ${Math.round(summary.p50_latency_s * 1000)} ms` : "—"}
        </span>
      </div>
      <div className="k">
        <span className="k-l">Cache hit rate</span>
        <span className="k-v cyan">{summary ? `${(summary.cache_hit_rate * 100).toFixed(1)}%` : "…"}</span>
        <span className="k-s">LiteLLM response cache</span>
      </div>
      <div className="k">
        <span className="k-l">GPU utilisation</span>
        <span className="k-v violet">
          {summary?.gpu_utilization_pct != null ? `${summary.gpu_utilization_pct.toFixed(0)}%` : "—"}
        </span>
        <span className="k-s">
          {summary?.gpu_memory_used_gb != null
            ? `${summary.gpu_memory_used_gb.toFixed(1)} / ${summary.gpu_memory_total_gb?.toFixed(0) ?? "—"} GiB VRAM`
            : "—"}
        </span>
      </div>
      <div className="k k7">
        <span className="k-l">Tokens</span>
        <span className="k-v">{totalTokens != null ? `${(totalTokens / 1000).toFixed(0)}k` : "…"}</span>
        <span className="k-s">
          {summary ? `${summary.total_prompt_tokens.toLocaleString()} in / ${summary.total_completion_tokens.toLocaleString()} out` : "…"}
        </span>
      </div>
    </div>
  );
}
