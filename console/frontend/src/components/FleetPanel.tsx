import type { FleetResponse } from "../lib/api";

export default function FleetPanel({ fleet }: { fleet: FleetResponse | null }) {
  if (!fleet || fleet.models.length === 0) {
    return <div className="empty-state">No models configured.</div>;
  }

  const hasGpu = fleet.gpu_utilization_pct != null || fleet.gpu_memory_used_gb != null;

  return (
    <>
      {hasGpu && (
        <div className="fc">
          <div className="fc-1">
            <span className="fc-st" />
            <span className="fc-n">cluster GPU</span>
            <span className="fc-g">aggregate, not per-model</span>
          </div>
          <div className="bar-row">
            <span>UTILISATION</span>
            <span>{fleet.gpu_utilization_pct?.toFixed(0) ?? "—"}%</span>
          </div>
          <div className="bar">
            <i className="vram" style={{ width: `${Math.min(fleet.gpu_utilization_pct ?? 0, 100)}%` }} />
          </div>
        </div>
      )}
      {fleet.models.map((m) => (
        <div className="fc" key={m.id}>
          <div className="fc-1">
            <span className="fc-st" />
            <span className="fc-n">{m.id}</span>
            <span className="fc-g">{m.kind}</span>
          </div>
          <div className="fc-m">
            <div className="fm">
              <span className="fm-l">Requests</span>
              <span className="fm-v">{m.requests.toLocaleString()}</span>
            </div>
            <div className="fm">
              <span className="fm-l">Spend</span>
              <span className="fm-v">${m.spend_usd.toFixed(4)}</span>
            </div>
            <div className="fm">
              <span className="fm-l">Cache hit</span>
              <span className="fm-v">{(m.cache_hit_rate * 100).toFixed(0)}%</span>
            </div>
            <div className="fm">
              <span className="fm-l">Tokens in/out</span>
              <span className="fm-v">
                {m.prompt_tokens.toLocaleString()}/{m.completion_tokens.toLocaleString()}
              </span>
            </div>
          </div>
        </div>
      ))}
    </>
  );
}
