import type { SummaryResponse } from "../lib/api";

function ms(v: number | null | undefined): string {
  return v != null ? String(Math.round(v * 1000)) : "—";
}

export default function LatencyPanel({ summary }: { summary: SummaryResponse | null }) {
  const totalTokens = summary ? summary.total_prompt_tokens + summary.total_completion_tokens : null;
  const avgTps =
    summary && totalTokens != null && summary.window_hours > 0
      ? Math.round(totalTokens / (summary.window_hours * 3600))
      : null;

  return (
    <div className="lat">
      <div className="lq">
        <span className="lq-l">P50</span>
        <span className="lq-v">{summary ? ms(summary.p50_latency_s) : "—"}</span>
        <span className="lq-s">ms</span>
      </div>
      <div className="lq">
        <span className="lq-l">P95</span>
        <span className="lq-v">{summary ? ms(summary.p95_latency_s) : "—"}</span>
        <span className="lq-s">ms</span>
      </div>
      <div className="lq">
        <span className="lq-l">P99</span>
        <span className="lq-v">{summary ? ms(summary.p99_latency_s) : "—"}</span>
        <span className="lq-s">ms</span>
      </div>
      <div className="lq">
        <span className="lq-l">Avg throughput</span>
        <span className="lq-v">{avgTps != null ? avgTps.toLocaleString() : "—"}</span>
        <span className="lq-s">tok/s (window avg)</span>
      </div>
    </div>
  );
}
