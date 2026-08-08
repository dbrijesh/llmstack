import type { RunStatus } from "../lib/api";

export default function StatusBadge({ status }: { status: RunStatus }) {
  return (
    <span className={`badge status-${status}`}>
      <span className="dot" />
      {status.replace(/_/g, " ")}
    </span>
  );
}
