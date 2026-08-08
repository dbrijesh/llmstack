import type { BudgetsResponse } from "../lib/api";

export default function BudgetsPanel({ budgets }: { budgets: BudgetsResponse | null }) {
  if (!budgets || budgets.teams.length === 0) {
    return (
      <div className="empty-state">
        No teams found — create one with <code>./llmstack keys create --team ...</code>
      </div>
    );
  }

  return (
    <>
      {budgets.teams.map((t) => {
        const pct = t.max_budget ? Math.min(100, ((t.spend ?? 0) / t.max_budget) * 100) : 0;
        const hot = pct > 85;
        return (
          <div className={`bg ${hot ? "hot" : ""}`} key={t.team_id ?? t.team_alias}>
            <div className="bg-1">
              <span className="bg-n">{t.team_alias ?? t.team_id ?? "—"}</span>
              <span className="bg-v">
                ${t.spend?.toFixed(4) ?? "0.0000"} / {t.max_budget != null ? `$${t.max_budget.toFixed(2)}` : "unlimited"}
              </span>
            </div>
            {t.max_budget != null && (
              <div className="bg-bar">
                <i style={{ width: `${pct}%` }} />
              </div>
            )}
            <div className="bg-sub">
              {t.models.length > 0 ? t.models.join(", ") : "all models"}
              {t.max_budget != null ? ` · ${pct.toFixed(1)}% consumed` : ""}
            </div>
          </div>
        );
      })}
    </>
  );
}
