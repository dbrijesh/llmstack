"""SQLite (WAL mode) persistence for fine-tuning runs and their metrics.

Single-tenant, single-writer usage (MAX_CONCURRENT_JOBS defaults to 1) --
plain sqlite3 with a fresh connection per call is simpler than pooling and
avoids coupling this feature to LiteLLM's Postgres/migrations for no benefit.
"""
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from typing import Any, Iterator, Optional

from app.settings import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id                   TEXT PRIMARY KEY,
    name                 TEXT NOT NULL,
    status               TEXT NOT NULL,
    base_model_id        TEXT NOT NULL,
    config_json          TEXT NOT NULL,
    train_dataset_source TEXT NOT NULL,
    train_dataset_ref    TEXT NOT NULL,
    val_dataset_source   TEXT,
    val_dataset_ref      TEXT,
    output_dir           TEXT,
    error_message        TEXT,
    deployed_model_name  TEXT,
    created_at           REAL NOT NULL,
    started_at           REAL,
    finished_at          REAL
);

CREATE TABLE IF NOT EXISTS metrics (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id      TEXT NOT NULL REFERENCES runs(id),
    event       TEXT NOT NULL,
    step        INTEGER,
    epoch       REAL,
    payload_json TEXT NOT NULL,
    ts          REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_metrics_run_id ON metrics(run_id, id);
"""

# Terminal states a run can end in -- mirrors job_runner.py's state machine.
TERMINAL_STATUSES = {"succeeded", "succeeded_deploy_failed", "failed", "cancelled"}


@contextmanager
def _connect() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(settings.db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with _connect() as conn:
        conn.executescript(SCHEMA)


def create_run(
    *,
    name: str,
    base_model_id: str,
    config: dict[str, Any],
    train_dataset_source: str,
    train_dataset_ref: str,
    val_dataset_source: Optional[str],
    val_dataset_ref: Optional[str],
) -> str:
    run_id = f"run-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    with _connect() as conn:
        conn.execute(
            """INSERT INTO runs (
                id, name, status, base_model_id, config_json,
                train_dataset_source, train_dataset_ref,
                val_dataset_source, val_dataset_ref, created_at
            ) VALUES (?, ?, 'queued', ?, ?, ?, ?, ?, ?, ?)""",
            (
                run_id, name, base_model_id, json.dumps(config),
                train_dataset_source, train_dataset_ref,
                val_dataset_source, val_dataset_ref, time.time(),
            ),
        )
    return run_id


def get_run(run_id: str) -> Optional[dict]:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        return dict(row) if row else None


def list_runs() -> list[dict]:
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM runs ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]


def update_run(run_id: str, **fields: Any) -> None:
    if not fields:
        return
    cols = ", ".join(f"{k} = ?" for k in fields)
    with _connect() as conn:
        conn.execute(f"UPDATE runs SET {cols} WHERE id = ?", (*fields.values(), run_id))


def set_status(run_id: str, status: str, **extra: Any) -> None:
    fields = {"status": status, **extra}
    if status == "training" and "started_at" not in fields:
        fields["started_at"] = time.time()
    if status in TERMINAL_STATUSES and "finished_at" not in fields:
        fields["finished_at"] = time.time()
    update_run(run_id, **fields)


def insert_metric(run_id: str, event: dict[str, Any]) -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT INTO metrics (run_id, event, step, epoch, payload_json, ts) VALUES (?, ?, ?, ?, ?, ?)",
            (
                run_id,
                event.get("event", "unknown"),
                event.get("step"),
                event.get("epoch"),
                json.dumps(event),
                event.get("ts", time.time()),
            ),
        )


def list_metrics(run_id: str, since_id: int = 0) -> list[dict]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM metrics WHERE run_id = ? AND id > ? ORDER BY id ASC",
            (run_id, since_id),
        ).fetchall()
        return [dict(r) for r in rows]
