import { useState } from "react";
import BudgetsPanel from "../components/BudgetsPanel";
import CostChart from "../components/CostChart";
import DistPanel from "../components/DistPanel";
import FleetPanel from "../components/FleetPanel";
import KpiStrip from "../components/KpiStrip";
import LatencyPanel from "../components/LatencyPanel";
import PolicyPanel from "../components/PolicyPanel";
import RequestsTable from "../components/RequestsTable";
import StatusPanel from "../components/StatusPanel";
import { usePoll } from "../hooks/usePoll";
import { api } from "../lib/api";

const WINDOWS = [
  { label: "1h", hours: 1 },
  { label: "6h", hours: 6 },
  { label: "24h", hours: 24 },
];

export default function ConsolePage() {
  const [windowHours, setWindowHours] = useState(24);

  const summary = usePoll(() => api.summary(windowHours), [windowHours]);
  const timeseries = usePoll(() => api.timeseries(windowHours), [windowHours]);
  const fleet = usePoll(() => api.fleet(windowHours), [windowHours]);
  const policy = usePoll(() => api.policy(), []);
  const budgets = usePoll(() => api.budgets(), []);
  const recent = usePoll(() => api.recentRequests(50, windowHours), [windowHours]);

  const anyError = summary.error || timeseries.error || fleet.error || policy.error || budgets.error || recent.error;
  const healthy = !anyError;

  return (
    <>
      <div className="top">
        <div className="bd">
          Hexaware
          <i>PLATFORM CONSOLE</i>
        </div>
        <div className="tb-i">
          <span className="tb-l">Backend</span>
          <span className="tb-v">nginx → litellm → vllm</span>
        </div>
        <div className="tb-i">
          <span className="tb-l">Refresh</span>
          <span className="tb-v">every 5s</span>
        </div>
        <div className="top-r">
          {policy.data?.frontier_fallback_model && (
            <span className="pill">frontier: {policy.data.frontier_fallback_model}</span>
          )}
          <span className={`pill ${healthy ? "ok" : "err"}`}>
            <span className="dot" />
            {healthy ? "LIVE" : "DATA DEGRADED"}
          </span>
        </div>
      </div>

      <div className="ctl">
        <span className="ctl-l">Window</span>
        <div className="seg">
          {WINDOWS.map((w) => (
            <button
              key={w.hours}
              className={windowHours === w.hours ? "on" : ""}
              onClick={() => setWindowHours(w.hours)}
            >
              {w.label}
            </button>
          ))}
        </div>
        <span className={`tgl ${policy.data?.cache_enabled === false ? "off" : ""}`}>
          <span className="sw" />
          {policy.data?.cache_enabled === false ? "Response cache OFF" : "Response cache ON"}
        </span>
        <span className="note">
          LiteLLM spend log (Postgres) · Prometheus/DCGM · real routing policy from litellm-config.yaml
        </span>
      </div>

      {anyError && (
        <div className="error-banner">
          Some data failed to load ({anyError}) — showing whatever is available. Expected if the LiteLLM
          gateway or Prometheus aren't reachable yet.
        </div>
      )}

      <KpiStrip summary={summary.data} />

      <div className="main">
        <div className="col">
          <div className="sec" style={{ flex: 1 }}>
            <div className="sh">
              <span className="t">Recent requests</span>
              <span className="r">LiteLLM proxy · spend log</span>
            </div>
            <div className="sb">
              <RequestsTable recent={recent.data} />
            </div>
          </div>
          <div className="sec" style={{ height: 186 }}>
            <div className="sh">
              <span className="t">Traffic distribution &amp; cost</span>
              <span className="r">{summary.data ? `${summary.data.total_requests.toLocaleString()} routed` : ""}</span>
            </div>
            <div className="sb">
              <DistPanel fleet={fleet.data} summary={summary.data} />
            </div>
          </div>
        </div>

        <div className="col">
          <div className="sec" style={{ flex: 1 }}>
            <div className="sh">
              <span className="t">Model fleet</span>
              <span className="r">{fleet.data ? `${fleet.data.models.length} backends` : ""}</span>
            </div>
            <div className="sb">
              <FleetPanel fleet={fleet.data} />
            </div>
          </div>
        </div>

        <div className="col">
          <div className="sec" style={{ flex: 1.1 }}>
            <div className="sh">
              <span className="t">Routing policy</span>
              <span className="r">litellm-config.yaml</span>
            </div>
            <div className="sb">
              <PolicyPanel policy={policy.data} />
            </div>
          </div>
          <div className="sec" style={{ flex: 0.85 }}>
            <div className="sh">
              <span className="t">Team budgets</span>
              <span className="r">virtual keys</span>
            </div>
            <div className="sb">
              <BudgetsPanel budgets={budgets.data} />
            </div>
          </div>
          <div className="sec" style={{ flex: 0.85 }}>
            <div className="sh">
              <span className="t">Status</span>
              <span className="r" />
            </div>
            <div className="sb">
              <StatusPanel error={anyError ?? null} summary={summary.data} policy={policy.data} budgets={budgets.data} />
            </div>
          </div>
        </div>
      </div>

      <div className="btm">
        <div className="bp">
          <div className="bp-h">
            <span className="t">Cumulative cost · routed vs. all-frontier</span>
            <span className="r">
              {summary.data?.saved_usd != null ? `saving $${summary.data.saved_usd.toFixed(4)}` : ""}
            </span>
          </div>
          <div className="bp-b">
            <CostChart timeseries={timeseries.data} />
          </div>
        </div>
        <div className="bp">
          <div className="bp-h">
            <span className="t">Latency distribution</span>
            <span className="r">gateway, window</span>
          </div>
          <div className="bp-b" style={{ padding: 0 }}>
            <LatencyPanel summary={summary.data} />
          </div>
        </div>
      </div>
    </>
  );
}
