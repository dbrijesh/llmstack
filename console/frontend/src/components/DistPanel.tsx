import type { FleetResponse, SummaryResponse } from "../lib/api";

const KIND_COLOR: Record<string, string> = {
  local: "#2E9E7E",
  external: "#D6453C",
};

export default function DistPanel({
  fleet,
  summary,
}: {
  fleet: FleetResponse | null;
  summary: SummaryResponse | null;
}) {
  const models = fleet?.models ?? [];
  const totalReqs = models.reduce((s, m) => s + m.requests, 0);

  if (models.length === 0) {
    return <div className="empty-state">No traffic recorded in this window yet.</div>;
  }

  const cacheHits = summary ? Math.round(summary.cache_hit_rate * summary.total_requests) : 0;
  const cachePct = summary && summary.total_requests ? summary.cache_hit_rate * 100 : 0;

  return (
    <div className="dist">
      {models.map((m) => {
        const pct = totalReqs ? (m.requests / totalReqs) * 100 : 0;
        return (
          <div className="dr" key={m.id}>
            <span className="dr-n">{m.id}</span>
            <span className="dr-bar">
              <i style={{ width: `${pct}%`, background: KIND_COLOR[m.kind] ?? "var(--muted)" }} />
            </span>
            <span className="dr-p">{pct.toFixed(1)}%</span>
            <span className="dr-c" style={{ color: m.kind === "external" ? "var(--red)" : "var(--text)" }}>
              ${m.spend_usd.toFixed(4)}
            </span>
          </div>
        );
      })}
      {summary && (
        <div className="dr" style={{ marginTop: 2, borderTop: "1px solid var(--hair)", paddingTop: 6 }}>
          <span className="dr-n" style={{ color: "var(--cyan)" }}>
            response cache
          </span>
          <span className="dr-bar">
            <i style={{ width: `${cachePct}%`, background: "#3FB8C4" }} />
          </span>
          <span className="dr-p">{cachePct.toFixed(1)}%</span>
          <span className="dr-c" style={{ color: "var(--cyan)" }}>
            {cacheHits.toLocaleString()} hits
          </span>
        </div>
      )}
    </div>
  );
}
