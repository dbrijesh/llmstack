import type { RecentRequestsResponse } from "../lib/api";

function fmtTs(ts: string | null): string {
  if (!ts) return "—";
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return ts;
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function fmtTokens(n: number): string {
  return n >= 1000 ? `${(n / 1000).toFixed(1)}k` : String(n);
}

export default function RequestsTable({ recent }: { recent: RecentRequestsResponse | null }) {
  if (!recent || recent.requests.length === 0) {
    return <div className="empty-state">No requests in this window yet.</div>;
  }

  return (
    <>
      {recent.requests.map((r, i) => {
        const kind = r.cache_hit ? "cache" : r.kind === "external" ? "front" : "local";
        const savedCls = r.saved_usd == null ? "zero" : r.saved_usd > 0 ? "pos" : "neg";
        const savedTxt = r.cache_hit
          ? "cache · $0.0000"
          : r.saved_usd != null
            ? `${r.saved_usd >= 0 ? "+" : ""}$${r.saved_usd.toFixed(4)} saved`
            : `$${r.cost_usd.toFixed(4)}`;
        return (
          <div className={`rq ${kind}`} key={i}>
            <div className="rq-1">
              <span className="rq-cls">{r.kind}</span>
              <span className="rq-team">
                {fmtTokens(r.prompt_tokens)} in / {fmtTokens(r.completion_tokens)} out
              </span>
              <span className="rq-ms">{fmtTs(r.ts)}</span>
            </div>
            <div className="rq-2">
              <span className="rq-arw">▸</span>
              <span className="rq-model">{r.model}</span>
              <span className={`rq-save ${savedCls}`}>{savedTxt}</span>
            </div>
          </div>
        );
      })}
    </>
  );
}
