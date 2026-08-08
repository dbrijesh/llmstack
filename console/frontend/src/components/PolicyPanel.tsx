import type { PolicyResponse } from "../lib/api";

export default function PolicyPanel({ policy }: { policy: PolicyResponse | null }) {
  if (!policy) {
    return <div className="empty-state">Loading…</div>;
  }

  const rows: { id: string; w: string; t: string }[] = [
    {
      id: "CACHE",
      w: policy.cache_enabled ? "LiteLLM response cache enabled" : "response cache disabled",
      t: policy.cache_enabled ? "identical requests served free" : "every request hits a backend",
    },
    {
      id: "FRONT",
      w: policy.frontier_fallback_model ? `frontier model: ${policy.frontier_fallback_model}` : "no frontier fallback configured",
      t: policy.frontier_fallback_model ? "used for oversized/failed-request routing" : "set gateway.litellm.frontier_fallback_model",
    },
  ];

  policy.fallback_chain.forEach((e) => {
    rows.push({ id: "FB", w: `${e.from} → ${e.to.join(", ")}`, t: "on backend error" });
  });
  policy.context_window_fallback_chain.forEach((e) => {
    rows.push({ id: "CTX", w: `${e.from} → ${e.to.join(", ")}`, t: "on context overflow" });
  });

  return (
    <>
      {rows.map((r, i) => (
        <div className="pr" key={i}>
          <span className="pr-id">{r.id}</span>
          <div className="pr-b">
            <div className="pr-w">{r.w}</div>
            <div className="pr-t">{r.t}</div>
          </div>
        </div>
      ))}
    </>
  );
}
