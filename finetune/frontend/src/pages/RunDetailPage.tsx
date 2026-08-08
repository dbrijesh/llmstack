import { useEffect, useMemo, useState } from "react";
import { useParams } from "react-router-dom";
import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, RunResponse, TERMINAL_STATUSES } from "../lib/api";
import { useRunStream } from "../hooks/useRunStream";
import StatusBadge from "../components/StatusBadge";

interface ChartPoint {
  step: number;
  loss?: number;
  eval_loss?: number;
  learning_rate?: number;
}

function buildChartData(events: ReturnType<typeof useRunStream>["events"]): ChartPoint[] {
  const byStep = new Map<number, ChartPoint>();
  for (const ev of events) {
    if (typeof ev.step !== "number") continue;
    if (ev.event !== "log" && ev.event !== "eval") continue;
    const point = byStep.get(ev.step) || { step: ev.step };
    if (ev.event === "log") {
      if (typeof ev.loss === "number") point.loss = ev.loss;
      if (typeof ev.learning_rate === "number") point.learning_rate = ev.learning_rate;
    } else if (ev.event === "eval" && typeof ev.eval_loss === "number") {
      point.eval_loss = ev.eval_loss;
    }
    byStep.set(ev.step, point);
  }
  return [...byStep.values()].sort((a, b) => a.step - b.step);
}

function logLine(ev: ReturnType<typeof useRunStream>["events"][number], i: number) {
  let text: string;
  let cls = "";
  switch (ev.event) {
    case "stage":
      text = `[stage] ${ev.stage}${ev.train_examples !== undefined ? ` — ${ev.train_examples} train / ${ev.eval_examples ?? 0} eval examples` : ""}${ev.trainable_params !== undefined ? ` — ${ev.trainable_params} trainable params` : ""}`;
      cls = "line-stage";
      break;
    case "log":
      text = `[step ${ev.step}] loss=${ev.loss?.toFixed?.(4) ?? ev.loss} lr=${ev.learning_rate}`;
      break;
    case "eval":
      text = `[step ${ev.step}] eval_loss=${ev.eval_loss?.toFixed?.(4) ?? ev.eval_loss}`;
      break;
    case "checkpoint":
      text = `[checkpoint] saved at step ${ev.step}`;
      break;
    case "error":
      text = `[error] ${ev.message}`;
      cls = "line-error";
      break;
    case "done":
      text = `[done] adapter saved to ${ev.output_dir ?? ev.deployed_model_name ?? "disk"}`;
      break;
    case "cancelled":
      text = "[cancelled] run was cancelled";
      cls = "line-error";
      break;
    default:
      text = `[${ev.event}] ${JSON.stringify(ev)}`;
  }
  return (
    <div key={i} className={cls}>
      {text}
    </div>
  );
}

export default function RunDetailPage() {
  const { runId } = useParams<{ runId: string }>();
  const [run, setRun] = useState<RunResponse | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [actionPending, setActionPending] = useState(false);
  const { events, endStatus } = useRunStream(runId);

  const refetch = () => {
    if (!runId) return;
    api
      .getRun(runId)
      .then(setRun)
      .catch((err) => setLoadError((err as Error).message));
  };

  useEffect(refetch, [runId]);
  useEffect(() => {
    if (endStatus) refetch();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [endStatus]);

  const chartData = useMemo(() => buildChartData(events), [events]);
  const displayStatus = run?.status;
  const isTerminal = displayStatus ? TERMINAL_STATUSES.includes(displayStatus) : false;

  const handleCancel = async () => {
    if (!runId) return;
    setActionPending(true);
    try {
      await api.cancelRun(runId);
      refetch();
    } catch (err) {
      alert((err as Error).message);
    } finally {
      setActionPending(false);
    }
  };

  const handleRedeploy = async () => {
    if (!runId) return;
    setActionPending(true);
    try {
      const updated = await api.redeployRun(runId);
      setRun(updated);
    } catch (err) {
      alert((err as Error).message);
    } finally {
      setActionPending(false);
    }
  };

  if (loadError) return <div className="error-banner">{loadError}</div>;
  if (!run) return <div className="empty-state">Loading…</div>;

  return (
    <div>
      <div className="card">
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <h2 style={{ margin: 0 }}>{run.name}</h2>
          <StatusBadge status={run.status} />
        </div>
        <div className="hint" style={{ marginTop: 8 }}>
          Base model: {run.base_model_id} · Dataset: {run.train_dataset_source}:{run.train_dataset_ref}
        </div>

        {run.error_message && <div className="error-banner" style={{ marginTop: 16 }}>{run.error_message}</div>}

        {run.status === "succeeded" && run.deployed_model_name && (
          <div className="hint" style={{ marginTop: 16, color: "var(--success)" }}>
            Deployed as <code>{run.deployed_model_name}</code> — selectable in Open WebUI now.
          </div>
        )}

        <div style={{ marginTop: 16, display: "flex", gap: 10 }}>
          {!isTerminal && (
            <button className="danger" onClick={handleCancel} disabled={actionPending}>
              Cancel run
            </button>
          )}
          {run.status === "succeeded_deploy_failed" && (
            <button className="primary" onClick={handleRedeploy} disabled={actionPending}>
              Retry deploy
            </button>
          )}
        </div>
      </div>

      <div className="card">
        <h2>Training progress</h2>
        {chartData.length === 0 ? (
          <div className="empty-state">No metrics yet.</div>
        ) : (
          <ResponsiveContainer width="100%" height={280}>
            <LineChart data={chartData} margin={{ top: 8, right: 16, bottom: 0, left: 0 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
              <XAxis dataKey="step" stroke="var(--text-dim)" fontSize={12} />
              <YAxis stroke="var(--text-dim)" fontSize={12} />
              <Tooltip
                contentStyle={{ background: "var(--bg-panel-raised)", border: "1px solid var(--border)", borderRadius: 8 }}
              />
              <Legend />
              <Line type="monotone" dataKey="loss" name="train loss" stroke="#7c6cf2" dot={false} strokeWidth={2} />
              <Line type="monotone" dataKey="eval_loss" name="eval loss" stroke="#3ecf8e" dot={false} strokeWidth={2} />
            </LineChart>
          </ResponsiveContainer>
        )}
      </div>

      <div className="card">
        <h2>Log</h2>
        <div className="log-tail">
          {events.length === 0 ? <div className="hint">Waiting for events…</div> : events.map((ev, i) => logLine(ev, i))}
        </div>
      </div>
    </div>
  );
}
