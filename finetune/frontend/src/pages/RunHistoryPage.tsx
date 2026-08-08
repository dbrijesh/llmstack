import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, RunResponse, TERMINAL_STATUSES } from "../lib/api";
import StatusBadge from "../components/StatusBadge";

const POLL_MS = 5000;

function formatTime(ts: number | null): string {
  if (!ts) return "—";
  return new Date(ts * 1000).toLocaleString();
}

export default function RunHistoryPage() {
  const [runs, setRuns] = useState<RunResponse[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    const load = () => {
      api
        .listRuns()
        .then((r) => !cancelled && setRuns(r))
        .catch((err) => !cancelled && setError((err as Error).message));
    };
    load();
    const id = setInterval(load, POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, []);

  return (
    <div className="card">
      <h2>Run history</h2>
      {error && <div className="error-banner">{error}</div>}
      {runs === null && !error && <div className="empty-state">Loading…</div>}
      {runs && runs.length === 0 && (
        <div className="empty-state">
          No runs yet — <Link to="/">start one</Link>.
        </div>
      )}
      {runs && runs.length > 0 && (
        <table>
          <thead>
            <tr>
              <th>Name</th>
              <th>Status</th>
              <th>Base model</th>
              <th>Started</th>
              <th>Finished</th>
              <th>Deployed as</th>
            </tr>
          </thead>
          <tbody>
            {runs.map((r) => (
              <tr key={r.id}>
                <td>
                  <Link to={`/runs/${r.id}`}>{r.name}</Link>
                </td>
                <td>
                  <StatusBadge status={r.status} />
                  {!TERMINAL_STATUSES.includes(r.status) && (
                    <span className="hint" style={{ marginLeft: 8 }}>
                      live
                    </span>
                  )}
                </td>
                <td>{r.base_model_id}</td>
                <td>{formatTime(r.started_at)}</td>
                <td>{formatTime(r.finished_at)}</td>
                <td>{r.deployed_model_name || "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
