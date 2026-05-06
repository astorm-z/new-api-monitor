from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator


class Database:
    def __init__(self, path: str):
        self.path = path

    def connect(self) -> sqlite3.Connection:
        db_path = Path(self.path)
        if db_path.parent and str(db_path.parent) not in {"", "."}:
            db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        return conn

    @contextmanager
    def session(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def init(self) -> None:
        with self.session() as conn:
            conn.executescript(
                """
                PRAGMA journal_mode=WAL;

                CREATE TABLE IF NOT EXISTS sites (
                    site_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    base_url TEXT NOT NULL,
                    updated_at INTEGER NOT NULL,
                    last_sync_at INTEGER DEFAULT 0,
                    last_sync_ok INTEGER DEFAULT 0,
                    last_error TEXT DEFAULT '',
                    consecutive_failures INTEGER DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS channels (
                    site_id TEXT NOT NULL,
                    channel_id INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    status TEXT DEFAULT '',
                    source TEXT DEFAULT '',
                    updated_at INTEGER NOT NULL,
                    PRIMARY KEY (site_id, channel_id)
                );

                CREATE TABLE IF NOT EXISTS status_records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    site_id TEXT NOT NULL,
                    channel_id INTEGER NOT NULL,
                    time_slot INTEGER NOT NULL,
                    total_requests INTEGER DEFAULT 0,
                    success_requests INTEGER DEFAULT 0,
                    error_requests INTEGER DEFAULT 0,
                    error_codes TEXT DEFAULT '{}',
                    avg_response_time INTEGER DEFAULT NULL,
                    response_time_count INTEGER DEFAULT 0,
                    created_at INTEGER NOT NULL,
                    UNIQUE(site_id, channel_id, time_slot)
                );

                CREATE INDEX IF NOT EXISTS idx_status_site_channel_time
                ON status_records(site_id, channel_id, time_slot);

                CREATE INDEX IF NOT EXISTS idx_status_time
                ON status_records(time_slot);

                CREATE TABLE IF NOT EXISTS alert_states (
                    alert_key TEXT PRIMARY KEY,
                    alert_type TEXT NOT NULL,
                    site_id TEXT NOT NULL,
                    channel_id INTEGER DEFAULT NULL,
                    level TEXT NOT NULL,
                    status TEXT NOT NULL,
                    title TEXT NOT NULL,
                    message TEXT NOT NULL,
                    metrics TEXT DEFAULT '{}',
                    first_triggered_at INTEGER NOT NULL,
                    last_triggered_at INTEGER NOT NULL,
                    last_notified_at INTEGER DEFAULT 0,
                    recovered_at INTEGER DEFAULT 0,
                    updated_at INTEGER NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_alert_status
                ON alert_states(status, updated_at);

                CREATE TABLE IF NOT EXISTS fetch_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    site_id TEXT NOT NULL,
                    channel_id INTEGER DEFAULT NULL,
                    target TEXT NOT NULL,
                    ok INTEGER NOT NULL,
                    message TEXT DEFAULT '',
                    started_at INTEGER NOT NULL,
                    finished_at INTEGER NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_fetch_runs_site_time
                ON fetch_runs(site_id, finished_at);
                """
            )

    def upsert_site(
        self,
        site_id: str,
        name: str,
        base_url: str,
        updated_at: int,
        *,
        last_sync_at: int | None = None,
        last_sync_ok: bool | None = None,
        last_error: str | None = None,
        consecutive_failures: int | None = None,
    ) -> None:
        with self.session() as conn:
            conn.execute(
                """
                INSERT INTO sites
                    (site_id, name, base_url, updated_at, last_sync_at, last_sync_ok,
                     last_error, consecutive_failures)
                VALUES (?, ?, ?, ?, COALESCE(?, 0), COALESCE(?, 0), COALESCE(?, ''), COALESCE(?, 0))
                ON CONFLICT(site_id) DO UPDATE SET
                    name = excluded.name,
                    base_url = excluded.base_url,
                    updated_at = excluded.updated_at,
                    last_sync_at = COALESCE(?, sites.last_sync_at),
                    last_sync_ok = COALESCE(?, sites.last_sync_ok),
                    last_error = COALESCE(?, sites.last_error),
                    consecutive_failures = COALESCE(?, sites.consecutive_failures)
                """,
                (
                    site_id,
                    name,
                    base_url,
                    updated_at,
                    last_sync_at,
                    1 if last_sync_ok is True else 0 if last_sync_ok is False else None,
                    last_error,
                    consecutive_failures,
                    last_sync_at,
                    1 if last_sync_ok is True else 0 if last_sync_ok is False else None,
                    last_error,
                    consecutive_failures,
                ),
            )

    def mark_site_sync(
        self,
        site_id: str,
        finished_at: int,
        ok: bool,
        message: str = "",
    ) -> int:
        with self.session() as conn:
            row = conn.execute(
                "SELECT consecutive_failures FROM sites WHERE site_id = ?", (site_id,)
            ).fetchone()
            previous = int(row["consecutive_failures"]) if row else 0
            failures = 0 if ok else previous + 1
            conn.execute(
                """
                UPDATE sites
                SET last_sync_at = ?, last_sync_ok = ?, last_error = ?, consecutive_failures = ?
                WHERE site_id = ?
                """,
                (finished_at, 1 if ok else 0, "" if ok else message, failures, site_id),
            )
            return failures

    def record_fetch_run(
        self,
        site_id: str,
        channel_id: int | None,
        target: str,
        ok: bool,
        message: str,
        started_at: int,
        finished_at: int,
    ) -> None:
        with self.session() as conn:
            conn.execute(
                """
                INSERT INTO fetch_runs
                    (site_id, channel_id, target, ok, message, started_at, finished_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    site_id,
                    channel_id,
                    target,
                    1 if ok else 0,
                    message[:1000],
                    started_at,
                    finished_at,
                ),
            )

    def has_successful_fetch_run(
        self,
        site_id: str,
        channel_id: int | None,
        target: str,
    ) -> bool:
        with self.session() as conn:
            row = conn.execute(
                """
                SELECT 1
                FROM fetch_runs
                WHERE site_id = ?
                  AND channel_id IS ?
                  AND target = ?
                  AND ok = 1
                LIMIT 1
                """,
                (site_id, channel_id, target),
            ).fetchone()
        return row is not None

    def upsert_channel(
        self,
        site_id: str,
        channel_id: int,
        name: str,
        status: str,
        source: str,
        updated_at: int,
    ) -> None:
        with self.session() as conn:
            conn.execute(
                """
                INSERT INTO channels (site_id, channel_id, name, status, source, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(site_id, channel_id) DO UPDATE SET
                    name = excluded.name,
                    status = excluded.status,
                    source = excluded.source,
                    updated_at = excluded.updated_at
                """,
                (site_id, channel_id, name, status, source, updated_at),
            )

    def replace_site_channels(
        self,
        site_id: str,
        channels: list[dict[str, Any]],
        updated_at: int,
    ) -> None:
        with self.session() as conn:
            for channel in channels:
                conn.execute(
                    """
                    INSERT INTO channels (site_id, channel_id, name, status, source, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(site_id, channel_id) DO UPDATE SET
                        name = excluded.name,
                        status = excluded.status,
                        source = excluded.source,
                        updated_at = excluded.updated_at
                    """,
                    (
                        site_id,
                        int(channel["id"]),
                        str(channel.get("name") or f"Channel {channel['id']}"),
                        str(channel.get("status", "")),
                        str(channel.get("source", "")),
                        updated_at,
                    ),
                )

    def get_sites(self) -> list[dict[str, Any]]:
        with self.session() as conn:
            rows = conn.execute("SELECT * FROM sites ORDER BY site_id").fetchall()
            return [dict(row) for row in rows]

    def get_site(self, site_id: str) -> dict[str, Any] | None:
        with self.session() as conn:
            row = conn.execute("SELECT * FROM sites WHERE site_id = ?", (site_id,)).fetchone()
            return dict(row) if row else None

    def get_channels(self, site_id: str | None = None) -> list[dict[str, Any]]:
        with self.session() as conn:
            if site_id is None:
                rows = conn.execute(
                    "SELECT * FROM channels ORDER BY site_id, channel_id"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM channels WHERE site_id = ? ORDER BY channel_id",
                    (site_id,),
                ).fetchall()
            return [dict(row) for row in rows]

    def upsert_status_record(
        self,
        site_id: str,
        channel_id: int,
        time_slot: int,
        total_requests: int,
        success_requests: int,
        error_requests: int,
        error_codes: dict[str, int],
        avg_response_time: int | None,
        response_time_count: int,
        created_at: int,
    ) -> None:
        with self.session() as conn:
            conn.execute(
                """
                INSERT INTO status_records
                    (site_id, channel_id, time_slot, total_requests, success_requests,
                     error_requests, error_codes, avg_response_time,
                     response_time_count, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(site_id, channel_id, time_slot) DO UPDATE SET
                    total_requests = excluded.total_requests,
                    success_requests = excluded.success_requests,
                    error_requests = excluded.error_requests,
                    error_codes = excluded.error_codes,
                    avg_response_time = excluded.avg_response_time,
                    response_time_count = excluded.response_time_count,
                    created_at = excluded.created_at
                """,
                (
                    site_id,
                    channel_id,
                    time_slot,
                    total_requests,
                    success_requests,
                    error_requests,
                    json.dumps(error_codes, ensure_ascii=False),
                    avg_response_time,
                    response_time_count,
                    created_at,
                ),
            )

    def get_status_records(
        self,
        start_time: int,
        end_time: int,
        *,
        site_id: str | None = None,
        channel_id: int | None = None,
    ) -> list[dict[str, Any]]:
        clauses = ["time_slot >= ?", "time_slot <= ?"]
        params: list[Any] = [start_time, end_time]
        if site_id is not None:
            clauses.append("site_id = ?")
            params.append(site_id)
        if channel_id is not None:
            clauses.append("channel_id = ?")
            params.append(channel_id)

        with self.session() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM status_records
                WHERE {" AND ".join(clauses)}
                ORDER BY site_id, channel_id, time_slot
                """,
                params,
            ).fetchall()

        records = []
        for row in rows:
            record = dict(row)
            record["error_codes"] = json.loads(record.get("error_codes") or "{}")
            records.append(record)
        return records

    def get_latest_status_slot(self, site_id: str, channel_id: int) -> int | None:
        with self.session() as conn:
            row = conn.execute(
                """
                SELECT MAX(time_slot) AS latest_slot
                FROM status_records
                WHERE site_id = ? AND channel_id = ?
                """,
                (site_id, channel_id),
            ).fetchone()
        if not row or row["latest_slot"] is None:
            return None
        return int(row["latest_slot"])

    def aggregate_channel_window(
        self,
        site_id: str,
        channel_id: int,
        start_time: int,
        end_time: int,
    ) -> dict[str, Any]:
        records = self.get_status_records(
            start_time, end_time, site_id=site_id, channel_id=channel_id
        )
        total = sum(int(item["total_requests"]) for item in records)
        success = sum(int(item["success_requests"]) for item in records)
        errors = sum(int(item["error_requests"]) for item in records)
        timing_sum = 0
        timing_count = 0
        error_codes: dict[str, int] = {}
        for item in records:
            count = int(item.get("response_time_count") or 0)
            avg = item.get("avg_response_time")
            if avg is not None and count > 0:
                timing_sum += int(avg) * count
                timing_count += count
            for code, code_count in item["error_codes"].items():
                error_codes[str(code)] = error_codes.get(str(code), 0) + int(code_count)

        avg_response_time = round(timing_sum / timing_count) if timing_count else None
        return {
            "total": total,
            "success": success,
            "errors": errors,
            "error_rate": (errors / total) if total else 0.0,
            "error_codes": error_codes,
            "avg_response_time": avg_response_time,
            "response_time_count": timing_count,
            "records_count": len(records),
        }

    def get_alert(self, alert_key: str) -> dict[str, Any] | None:
        with self.session() as conn:
            row = conn.execute(
                "SELECT * FROM alert_states WHERE alert_key = ?", (alert_key,)
            ).fetchone()
        if not row:
            return None
        alert = dict(row)
        alert["metrics"] = json.loads(alert.get("metrics") or "{}")
        return alert

    def upsert_alert(
        self,
        *,
        alert_key: str,
        alert_type: str,
        site_id: str,
        channel_id: int | None,
        level: str,
        status: str,
        title: str,
        message: str,
        metrics: dict[str, Any],
        first_triggered_at: int,
        last_triggered_at: int,
        last_notified_at: int,
        recovered_at: int,
        updated_at: int,
    ) -> None:
        with self.session() as conn:
            conn.execute(
                """
                INSERT INTO alert_states
                    (alert_key, alert_type, site_id, channel_id, level, status, title,
                     message, metrics, first_triggered_at, last_triggered_at,
                     last_notified_at, recovered_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(alert_key) DO UPDATE SET
                    alert_type = excluded.alert_type,
                    site_id = excluded.site_id,
                    channel_id = excluded.channel_id,
                    level = excluded.level,
                    status = excluded.status,
                    title = excluded.title,
                    message = excluded.message,
                    metrics = excluded.metrics,
                    first_triggered_at = excluded.first_triggered_at,
                    last_triggered_at = excluded.last_triggered_at,
                    last_notified_at = excluded.last_notified_at,
                    recovered_at = excluded.recovered_at,
                    updated_at = excluded.updated_at
                """,
                (
                    alert_key,
                    alert_type,
                    site_id,
                    channel_id,
                    level,
                    status,
                    title,
                    message,
                    json.dumps(metrics, ensure_ascii=False),
                    first_triggered_at,
                    last_triggered_at,
                    last_notified_at,
                    recovered_at,
                    updated_at,
                ),
            )

    def list_alerts(
        self,
        *,
        statuses: tuple[str, ...] = ("active",),
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        placeholders = ",".join("?" for _ in statuses)
        with self.session() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM alert_states
                WHERE status IN ({placeholders})
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (*statuses, limit),
            ).fetchall()
        alerts = []
        for row in rows:
            alert = dict(row)
            alert["metrics"] = json.loads(alert.get("metrics") or "{}")
            alerts.append(alert)
        return alerts

    def cleanup_old_data(self, before_timestamp: int) -> dict[str, int]:
        with self.session() as conn:
            status_cursor = conn.execute(
                "DELETE FROM status_records WHERE time_slot < ?", (before_timestamp,)
            )
            fetch_cursor = conn.execute(
                "DELETE FROM fetch_runs WHERE finished_at < ?", (before_timestamp,)
            )
            return {
                "status_records": status_cursor.rowcount,
                "fetch_runs": fetch_cursor.rowcount,
            }
