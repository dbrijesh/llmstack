import { useEffect, useRef, useState } from "react";
import { streamUrl } from "../lib/api";

// Matches the FT_EVENT shapes emitted by finetune/app/training/callbacks.py
// (train_begin / log / eval / checkpoint / train_end / error) plus the
// job_runner.py-level stage/done/error/cancelled events -- kept as a loose
// shape since the payload varies by `event`, not strictly typed field-by-field.
export interface RunEvent {
  event: string;
  step?: number;
  epoch?: number;
  loss?: number;
  eval_loss?: number;
  learning_rate?: number;
  stage?: string;
  message?: string;
  [key: string]: unknown;
}

export type StreamState = "connecting" | "open" | "closed";

export function useRunStream(runId: string | undefined) {
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [streamState, setStreamState] = useState<StreamState>("connecting");
  const [endStatus, setEndStatus] = useState<string | null>(null);
  const sourceRef = useRef<EventSource | null>(null);

  useEffect(() => {
    if (!runId) return;
    setEvents([]);
    setStreamState("connecting");
    setEndStatus(null);

    const source = new EventSource(streamUrl(runId));
    sourceRef.current = source;

    source.onopen = () => setStreamState("open");
    source.onerror = () => {
      // EventSource auto-retries on transient errors; if the server closed
      // the stream deliberately (run reached a terminal state) we already
      // got an explicit "end" event below and call source.close() ourselves.
      if (source.readyState === EventSource.CLOSED) {
        setStreamState("closed");
      }
    };

    source.addEventListener("metric", (e) => {
      try {
        const payload = JSON.parse((e as MessageEvent).data) as RunEvent;
        setEvents((prev) => [...prev, payload]);
      } catch {
        // malformed payload -- drop it rather than crash the stream handler
      }
    });

    source.addEventListener("end", (e) => {
      try {
        const payload = JSON.parse((e as MessageEvent).data) as { status: string };
        setEndStatus(payload.status);
      } catch {
        // ignore
      }
      setStreamState("closed");
      source.close();
    });

    return () => {
      source.close();
      sourceRef.current = null;
    };
  }, [runId]);

  return { events, streamState, endStatus };
}
