import type { BudgetsResponse, PolicyResponse, SummaryResponse } from "../lib/api";

interface Alert {
  kind: "w" | "e" | "i";
  title: string;
  detail: string;
}

export default function StatusPanel({
  error,
  summary,
  policy,
  budgets,
}: {
  error: string | null;
  summary: SummaryResponse | null;
  policy: PolicyResponse | null;
  budgets: BudgetsResponse | null;
}) {
  const alerts: Alert[] = [];

  if (error) {
    alerts.push({
      kind: "e",
      title: "DATA FETCH ERROR",
      detail: `Some console data failed to load (${error}) — showing whatever is available.`,
    });
  }

  for (const t of budgets?.teams ?? []) {
    if (t.max_budget && t.spend != null && t.spend / t.max_budget > 0.85) {
      alerts.push({
        kind: "w",
        title: "BUDGET THRESHOLD",
        detail: `Team ${t.team_alias ?? t.team_id} at ${((t.spend / t.max_budget) * 100).toFixed(0)}% of budget.`,
      });
    }
  }

  if (policy && !policy.frontier_fallback_model) {
    alerts.push({
      kind: "i",
      title: "NO FRONTIER FALLBACK",
      detail: "gateway.litellm.frontier_fallback_model is unset — no savings baseline to compare against.",
    });
  }

  if (policy && !policy.cache_enabled) {
    alerts.push({
      kind: "i",
      title: "RESPONSE CACHE DISABLED",
      detail: "gateway.litellm.cache is off — repeat requests always hit a backend.",
    });
  }

  if (summary && summary.total_requests === 0) {
    alerts.push({
      kind: "i",
      title: "NO TRAFFIC YET",
      detail: `No requests logged in the last ${summary.window_hours}h window.`,
    });
  }

  if (alerts.length === 0) {
    return <div className="empty-state">No active alerts.</div>;
  }

  return (
    <>
      {alerts.map((a, i) => (
        <div className={`al ${a.kind}`} key={i}>
          <div className="al-t">{a.title}</div>
          <div className="al-d">{a.detail}</div>
        </div>
      ))}
    </>
  );
}
