import { Area, AreaChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import type { TimeseriesResponse } from "../lib/api";

function fmtTick(ts: string): string {
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return ts;
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

export default function CostChart({ timeseries }: { timeseries: TimeseriesResponse | null }) {
  const hasFrontier = !!timeseries?.frontier_fallback_model;
  const points = timeseries?.points ?? [];

  if (points.length === 0) {
    return <div className="empty-state">No spend recorded in this window yet.</div>;
  }

  return (
    <div style={{ width: "100%", height: "100%" }}>
      <ResponsiveContainer>
        <AreaChart data={points} margin={{ top: 6, right: 12, left: 0, bottom: 0 }}>
          <defs>
            <linearGradient id="actualFill" x1="0" y1="0" x2="0" y2="1">
              <stop offset="5%" stopColor="#2E9E7E" stopOpacity={0.45} />
              <stop offset="95%" stopColor="#2E9E7E" stopOpacity={0.03} />
            </linearGradient>
            <linearGradient id="frontierFill" x1="0" y1="0" x2="0" y2="1">
              <stop offset="5%" stopColor="#D6453C" stopOpacity={0.35} />
              <stop offset="95%" stopColor="#D6453C" stopOpacity={0.03} />
            </linearGradient>
          </defs>
          <XAxis dataKey="ts" tickFormatter={fmtTick} stroke="#727D97" fontSize={9} tickLine={false} axisLine={{ stroke: "#28303F" }} />
          <YAxis stroke="#727D97" fontSize={9} tickFormatter={(v) => `$${v}`} tickLine={false} axisLine={false} width={44} />
          <Tooltip
            contentStyle={{
              background: "#191F2C",
              border: "1px solid #28303F",
              borderRadius: 4,
              fontFamily: "'JetBrains Mono', monospace",
              fontSize: 11,
            }}
            labelFormatter={(v) => fmtTick(String(v))}
            formatter={(value: number, name: string) => [`$${value.toFixed(4)}`, name]}
          />
          {hasFrontier && (
            <Area
              type="monotone"
              dataKey="frontier_equivalent_cost_usd"
              name="All-frontier"
              stroke="#D6453C"
              fill="url(#frontierFill)"
              strokeWidth={1.5}
            />
          )}
          <Area
            type="monotone"
            dataKey="actual_cost_usd"
            name="Routed (actual)"
            stroke="#2E9E7E"
            fill="url(#actualFill)"
            strokeWidth={1.5}
          />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  );
}
