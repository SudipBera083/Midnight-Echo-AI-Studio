from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class CheckpointStore:
    """SQLite WAL-mode checkpoint storage for crash-safe desktop job recovery."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS job_checkpoints (
                    job_uuid TEXT PRIMARY KEY,
                    backend_job_id INTEGER NOT NULL,
                    project_id INTEGER NOT NULL,
                    current_step TEXT NOT NULL DEFAULT 'IDLE',
                    completed_steps TEXT NOT NULL DEFAULT '[]',
                    checkpoint_data TEXT NOT NULL DEFAULT '{}',
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    last_heartbeat TEXT,
                    status TEXT NOT NULL DEFAULT 'IDLE',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_checkpoints_status ON job_checkpoints(status);"
            )

    def get_journal_mode(self) -> str:
        with self._connect() as conn:
            row = conn.execute("PRAGMA journal_mode;").fetchone()
            return str(row[0]).lower() if row else ""

    def upsert_job(
        self,
        *,
        job_uuid: str,
        backend_job_id: int,
        project_id: int,
        current_step: str,
        status: str,
        checkpoint_data: dict[str, Any] | None = None,
        completed_steps: list[str] | None = None,
        retry_count: int = 0,
    ) -> dict[str, Any]:
        now = _utc_now_iso()
        data_json = json.dumps(checkpoint_data or {})
        steps_json = json.dumps(completed_steps or [])
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT job_uuid FROM job_checkpoints WHERE job_uuid = ?", (job_uuid,)
            ).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE job_checkpoints
                    SET backend_job_id = ?, project_id = ?, current_step = ?, status = ?,
                        checkpoint_data = ?, completed_steps = ?, retry_count = ?, updated_at = ?
                    WHERE job_uuid = ?
                    """,
                    (
                        backend_job_id,
                        project_id,
                        current_step,
                        status,
                        data_json,
                        steps_json,
                        retry_count,
                        now,
                        job_uuid,
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO job_checkpoints (
                        job_uuid, backend_job_id, project_id, current_step, completed_steps,
                        checkpoint_data, retry_count, last_heartbeat, status, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)
                    """,
                    (
                        job_uuid,
                        backend_job_id,
                        project_id,
                        current_step,
                        steps_json,
                        data_json,
                        retry_count,
                        status,
                        now,
                        now,
                    ),
                )
        return self.get_job(job_uuid)  # type: ignore[return-value]

    def _row_to_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "job_uuid": row["job_uuid"],
            "backend_job_id": row["backend_job_id"],
            "project_id": row["project_id"],
            "current_step": row["current_step"],
            "completed_steps": json.loads(row["completed_steps"] or "[]"),
            "checkpoint_data": json.loads(row["checkpoint_data"] or "{}"),
            "retry_count": row["retry_count"],
            "last_heartbeat": row["last_heartbeat"],
            "status": row["status"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def get_job(self, job_uuid: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM job_checkpoints WHERE job_uuid = ?", (job_uuid,)
            ).fetchone()
            return self._row_to_dict(row) if row else None

    def mark_step_completed(
        self,
        job_uuid: str,
        step: str,
        *,
        next_step: str | None = None,
        status: str | None = None,
        extra_data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        job = self.get_job(job_uuid)
        if not job:
            raise KeyError(f"Job '{job_uuid}' not found in checkpoint store.")
        completed = list(job["completed_steps"])
        if step not in completed:
            completed.append(step)
        data = dict(job["checkpoint_data"])
        if extra_data:
            data.update(extra_data)
        now = _utc_now_iso()
        new_step = next_step if next_step is not None else step
        new_status = status if status is not None else job["status"]
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE job_checkpoints
                SET completed_steps = ?, current_step = ?, status = ?, checkpoint_data = ?, updated_at = ?
                WHERE job_uuid = ?
                """,
                (json.dumps(completed), new_step, new_status, json.dumps(data), now, job_uuid),
            )
        return self.get_job(job_uuid)  # type: ignore[return-value]

    def update_status(self, job_uuid: str, status: str, *, current_step: str | None = None) -> dict[str, Any]:
        now = _utc_now_iso()
        with self._connect() as conn:
            if current_step is not None:
                conn.execute(
                    "UPDATE job_checkpoints SET status = ?, current_step = ?, updated_at = ? WHERE job_uuid = ?",
                    (status, current_step, now, job_uuid),
                )
            else:
                conn.execute(
                    "UPDATE job_checkpoints SET status = ?, updated_at = ? WHERE job_uuid = ?",
                    (status, now, job_uuid),
                )
        res = self.get_job(job_uuid)
        if not res:
            raise KeyError(f"Job '{job_uuid}' not found.")
        return res

    def record_heartbeat(self, job_uuid: str) -> None:
        now = _utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                "UPDATE job_checkpoints SET last_heartbeat = ?, updated_at = ? WHERE job_uuid = ?",
                (now, now, job_uuid),
            )

    def increment_retry(self, job_uuid: str) -> int:
        now = _utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                "UPDATE job_checkpoints SET retry_count = retry_count + 1, updated_at = ? WHERE job_uuid = ?",
                (now, job_uuid),
            )
            row = conn.execute(
                "SELECT retry_count FROM job_checkpoints WHERE job_uuid = ?", (job_uuid,)
            ).fetchone()
            return int(row[0]) if row else 0

    def list_unfinished_jobs(self) -> list[dict[str, Any]]:
        terminal = ("COMPLETED", "FAILED", "CANCELLED")
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM job_checkpoints WHERE status NOT IN (?, ?, ?) ORDER BY created_at ASC",
                terminal,
            ).fetchall()
            return [self._row_to_dict(r) for r in rows]
