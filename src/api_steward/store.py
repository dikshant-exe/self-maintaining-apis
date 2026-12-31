from __future__ import annotations

import json
import secrets
import sqlite3
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from api_steward.models import DependencySpan, RequestEvent


class RouteCardinalityExceeded(ValueError):
    """Raised when a service attempts to introduce too many route templates."""


class IdempotencyConflict(ValueError):
    """Raised when an idempotency key is reused for a different action."""


class IncidentNotOpen(ValueError):
    """Raised when an action is requested for an incident that is not open."""


class SimulationsDisabled(RuntimeError):
    """Raised when the durable global simulation gate is closed or unavailable."""


class Store:
    """Small SQLite store for the single-node development and self-hosted prototype."""

    def __init__(self, database_path: str) -> None:
        self.database_path = database_path
        Path(database_path).parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=5)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        connection.execute("PRAGMA synchronous = NORMAL")
        return connection

    def initialize(self) -> None:
        with self.connect() as db:
            current_schema = int(db.execute("PRAGMA user_version").fetchone()[0])
            if current_schema > 7:
                raise RuntimeError(
                    f"Database schema version {current_schema} is newer than this application supports"
                )
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS events (
                    event_id TEXT PRIMARY KEY,
                    service TEXT NOT NULL,
                    route TEXT NOT NULL,
                    method TEXT NOT NULL,
                    status_code INTEGER NOT NULL,
                    latency_ms REAL NOT NULL,
                    observed_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_events_service_time
                    ON events(service, observed_at);
                CREATE INDEX IF NOT EXISTS idx_events_service_route_time
                    ON events(service, route, observed_at);

                CREATE TABLE IF NOT EXISTS incidents (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    service TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    status TEXT NOT NULL,
                    title TEXT NOT NULL,
                    details TEXT NOT NULL,
                    opened_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL,
                    resolved_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_incidents_service_status
                    ON incidents(service, status);
                CREATE INDEX IF NOT EXISTS idx_incidents_kind_status
                    ON incidents(service, kind, status);

                CREATE TABLE IF NOT EXISTS action_dry_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    incident_id INTEGER NOT NULL,
                    action_name TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(incident_id) REFERENCES incidents(id)
                );

                CREATE TABLE IF NOT EXISTS ingest_usage (
                    service TEXT NOT NULL,
                    minute_bucket INTEGER NOT NULL,
                    request_count INTEGER NOT NULL DEFAULT 0,
                    event_count INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY(service, minute_bucket)
                );
                CREATE INDEX IF NOT EXISTS idx_ingest_usage_bucket
                    ON ingest_usage(minute_bucket);
                """
            )
            if current_schema < 2:
                db.execute("BEGIN IMMEDIATE")
                db.execute(
                    """CREATE TABLE IF NOT EXISTS dependency_spans (
                        trace_id TEXT NOT NULL,
                        span_id TEXT NOT NULL,
                        parent_span_id TEXT,
                        source_service TEXT NOT NULL,
                        dependency TEXT NOT NULL,
                        dependency_type TEXT NOT NULL,
                        operation TEXT NOT NULL,
                        status_code INTEGER,
                        is_error INTEGER NOT NULL,
                        latency_ms REAL NOT NULL,
                        observed_at TEXT NOT NULL,
                        PRIMARY KEY(trace_id, span_id)
                    )"""
                )
                db.execute(
                    """CREATE INDEX IF NOT EXISTS idx_dependency_source_time
                       ON dependency_spans(source_service, observed_at)"""
                )
                db.execute(
                    """CREATE INDEX IF NOT EXISTS idx_dependency_target_time
                       ON dependency_spans(dependency, observed_at)"""
                )
                db.execute("PRAGMA user_version = 2")
                # Commit v1 -> v2 before beginning v2 -> v3. If the process
                # stops between them, the next startup safely resumes at v3.
                db.commit()
            if current_schema < 3:
                db.execute("BEGIN IMMEDIATE")
                db.execute(
                    """CREATE TABLE IF NOT EXISTS operator_sessions (
                        session_hash TEXT PRIMARY KEY,
                        credential_fingerprint TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        expires_at TEXT NOT NULL
                    )"""
                )
                db.execute(
                    "CREATE INDEX IF NOT EXISTS idx_operator_sessions_expiry "
                    "ON operator_sessions(expires_at)"
                )
                db.execute(
                    "CREATE INDEX IF NOT EXISTS idx_operator_sessions_credential "
                    "ON operator_sessions(credential_fingerprint)"
                )
                db.execute("PRAGMA user_version = 3")
                db.commit()
            if current_schema < 4:
                db.execute("BEGIN IMMEDIATE")
                db.execute(
                    """CREATE TABLE IF NOT EXISTS operator_login_attempts (
                        client_fingerprint TEXT PRIMARY KEY,
                        window_started_at INTEGER NOT NULL,
                        failure_count INTEGER NOT NULL
                    )"""
                )
                db.execute(
                    "CREATE INDEX IF NOT EXISTS idx_operator_login_attempts_window "
                    "ON operator_login_attempts(window_started_at)"
                )
                db.execute("PRAGMA user_version = 4")
                db.commit()
            if current_schema < 5:
                db.execute("BEGIN IMMEDIATE")
                db.execute(
                    """CREATE TABLE IF NOT EXISTS operator_users (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        username TEXT NOT NULL COLLATE NOCASE UNIQUE,
                        password_hash TEXT NOT NULL,
                        role TEXT NOT NULL CHECK(role IN ('admin', 'operator', 'viewer')),
                        is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0, 1)),
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )"""
                )
                db.execute(
                    "CREATE INDEX IF NOT EXISTS idx_operator_users_active_role "
                    "ON operator_users(is_active, role)"
                )
                db.execute("PRAGMA user_version = 5")
                db.commit()
            if current_schema < 6:
                db.execute("BEGIN IMMEDIATE")
                columns = {
                    row["name"]
                    for row in db.execute("PRAGMA table_info(operator_sessions)").fetchall()
                }
                if "user_id" not in columns:
                    db.execute(
                        "ALTER TABLE operator_sessions ADD COLUMN user_id INTEGER "
                        "REFERENCES operator_users(id) ON DELETE CASCADE"
                    )
                db.execute(
                    "CREATE INDEX IF NOT EXISTS idx_operator_sessions_user "
                    "ON operator_sessions(user_id)"
                )
                db.execute("PRAGMA user_version = 6")
                db.commit()
            if current_schema < 7:
                db.execute("BEGIN IMMEDIATE")
                columns = {
                    row["name"]
                    for row in db.execute("PRAGMA table_info(action_dry_runs)").fetchall()
                }
                additions = {
                    "idempotency_key": "TEXT",
                    "policy_version": "TEXT NOT NULL DEFAULT 'policy-v1'",
                    "preconditions_json": "TEXT NOT NULL DEFAULT '[]'",
                    "postconditions_json": "TEXT NOT NULL DEFAULT '[]'",
                    "requested_by_user_id": (
                        "INTEGER REFERENCES operator_users(id) ON DELETE SET NULL"
                    ),
                }
                for column, definition in additions.items():
                    if column not in columns:
                        db.execute(
                            f"ALTER TABLE action_dry_runs ADD COLUMN {column} {definition}"
                        )
                db.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS idx_action_dry_runs_idempotency "
                    "ON action_dry_runs(idempotency_key) WHERE idempotency_key IS NOT NULL"
                )
                db.execute(
                    "CREATE INDEX IF NOT EXISTS idx_action_dry_runs_user "
                    "ON action_dry_runs(requested_by_user_id)"
                )
                db.execute("PRAGMA user_version = 7")
                db.commit()

            if current_schema < 8:
                db.execute("BEGIN IMMEDIATE")
                db.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS action_reviews (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        simulation_id INTEGER NOT NULL UNIQUE,
                        action_digest TEXT NOT NULL CHECK(length(action_digest) = 64),
                        state TEXT NOT NULL CHECK(
                            state IN ('pending_review', 'approved', 'rejected', 'expired', 'aborted')
                        ),
                        created_by_user_id INTEGER REFERENCES operator_users(id) ON DELETE SET NULL,
                        approved_by_user_id INTEGER REFERENCES operator_users(id) ON DELETE SET NULL,
                        created_at TEXT NOT NULL,
                        expires_at TEXT NOT NULL,
                        idempotency_key TEXT NOT NULL UNIQUE,
                        FOREIGN KEY(simulation_id) REFERENCES action_dry_runs(id) ON DELETE CASCADE
                    );
                    CREATE INDEX IF NOT EXISTS idx_action_reviews_state_expiry
                        ON action_reviews(state, expires_at);
                    CREATE TABLE IF NOT EXISTS action_review_audit (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        review_id INTEGER NOT NULL,
                        event TEXT NOT NULL,
                        actor_user_id INTEGER REFERENCES operator_users(id) ON DELETE SET NULL,
                        details_json TEXT NOT NULL DEFAULT '{}',
                        occurred_at TEXT NOT NULL,
                        FOREIGN KEY(review_id) REFERENCES action_reviews(id) ON DELETE CASCADE
                    );
                    CREATE INDEX IF NOT EXISTS idx_action_review_audit_review_time
                        ON action_review_audit(review_id, occurred_at);
                    CREATE TABLE IF NOT EXISTS system_controls (
                        id INTEGER PRIMARY KEY CHECK(id = 1),
                        simulations_enabled INTEGER NOT NULL CHECK(simulations_enabled IN (0, 1)),
                        updated_at TEXT NOT NULL,
                        updated_by_user_id INTEGER REFERENCES operator_users(id) ON DELETE SET NULL
                    );
                    """
                )
                db.execute(
                    """INSERT INTO system_controls
                       (id, simulations_enabled, updated_at, updated_by_user_id)
                       VALUES (1, 1, ?, NULL)
                       ON CONFLICT(id) DO NOTHING""",
                    (datetime.now(timezone.utc).isoformat(),),
                )
                db.execute("PRAGMA user_version = 8")
                db.commit()

    def schema_version(self) -> int:
        with self.connect() as db:
            return int(db.execute("PRAGMA user_version").fetchone()[0])

    def ensure_bootstrap_admin(
        self,
        username: str,
        password_hash: str,
        now: datetime,
    ) -> int | None:
        """Create the first administrator exactly once; never reset an existing account."""
        if not username or len(username) > 64 or len(password_hash) > 512:
            raise ValueError("invalid bootstrap administrator fields")
        timestamp = now.astimezone(timezone.utc).isoformat()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT id FROM operator_users LIMIT 1").fetchone()
            if existing is not None:
                return None
            cursor = db.execute(
                """INSERT INTO operator_users
                   (username, password_hash, role, is_active, created_at, updated_at)
                   VALUES (?, ?, 'admin', 1, ?, ?)""",
                (username, password_hash, timestamp, timestamp),
            )
            return int(cursor.lastrowid)

    def create_operator_user(
        self,
        username: str,
        password_hash: str,
        role: str,
        now: datetime,
    ) -> int:
        """Create one operator identity; uniqueness is case-insensitive in SQLite."""
        if role not in {"admin", "operator", "viewer"}:
            raise ValueError("role must be admin, operator or viewer")
        if not username or len(username) > 64 or len(password_hash) > 512:
            raise ValueError("invalid operator account fields")
        timestamp = now.astimezone(timezone.utc).isoformat()
        with self.connect() as db:
            cursor = db.execute(
                """INSERT INTO operator_users
                   (username, password_hash, role, is_active, created_at, updated_at)
                   VALUES (?, ?, ?, 1, ?, ?)""",
                (username, password_hash, role, timestamp, timestamp),
            )
            return int(cursor.lastrowid)

    def get_operator_user(self, username: str) -> sqlite3.Row | None:
        with self.connect() as db:
            return db.execute(
                """SELECT id, username, password_hash, role, is_active, created_at, updated_at
                   FROM operator_users WHERE username = ? COLLATE NOCASE""",
                (username,),
            ).fetchone()

    def get_operator_user_by_id(self, user_id: int) -> sqlite3.Row | None:
        with self.connect() as db:
            return db.execute(
                """SELECT id, username, password_hash, role, is_active, created_at, updated_at
                   FROM operator_users WHERE id = ?""",
                (user_id,),
            ).fetchone()

    def list_operator_users(self, limit: int = 200) -> list[sqlite3.Row]:
        if not 1 <= limit <= 500:
            raise ValueError("limit must be between 1 and 500")
        with self.connect() as db:
            return list(
                db.execute(
                    """SELECT id, username, role, is_active, created_at, updated_at
                       FROM operator_users ORDER BY id ASC LIMIT ?""",
                    (limit,),
                ).fetchall()
            )

    def update_operator_user(
        self,
        user_id: int,
        *,
        role: str | None = None,
        is_active: bool | None = None,
        password_hash: str | None = None,
        now: datetime,
    ) -> bool:
        """Update only supplied account fields and report whether a row existed."""
        if role is not None and role not in {"admin", "operator", "viewer"}:
            raise ValueError("role must be admin, operator or viewer")
        if password_hash is not None and len(password_hash) > 512:
            raise ValueError("password hash is too long")
        assignments: list[str] = []
        values: list[Any] = []
        if role is not None:
            assignments.append("role = ?")
            values.append(role)
        if is_active is not None:
            assignments.append("is_active = ?")
            values.append(int(is_active))
        if password_hash is not None:
            assignments.append("password_hash = ?")
            values.append(password_hash)
        if not assignments:
            return False
        assignments.append("updated_at = ?")
        values.append(now.astimezone(timezone.utc).isoformat())
        values.append(user_id)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute(
                "SELECT role, is_active FROM operator_users WHERE id = ?",
                (user_id,),
            ).fetchone()
            if current is None:
                return False
            demoting_last_admin = (
                current["role"] == "admin"
                and bool(current["is_active"])
                and (
                    role is not None and role != "admin"
                    or is_active is False
                )
            )
            if demoting_last_admin:
                active_admins = int(
                    db.execute(
                        "SELECT COUNT(*) FROM operator_users WHERE role = 'admin' AND is_active = 1"
                    ).fetchone()[0]
                )
                if active_admins <= 1:
                    raise ValueError("cannot demote or deactivate the last active administrator")
            cursor = db.execute(
                f"UPDATE operator_users SET {', '.join(assignments)} WHERE id = ?",  # nosec B608 - assignment names are fixed literals; values are bound
                values,
            )
            if cursor.rowcount == 1 and (is_active is False or password_hash is not None):
                db.execute(
                    "DELETE FROM operator_sessions WHERE user_id = ?",
                    (user_id,),
                )
            return cursor.rowcount == 1


    @staticmethod
    def _event_values(event: RequestEvent) -> tuple[Any, ...]:
        return (
            event.event_id,
            event.service,
            event.route,
            event.method,
            event.status_code,
            event.latency_ms,
            event.observed_at.astimezone(timezone.utc).isoformat(),
        )

    def insert_event(self, event: RequestEvent) -> bool:
        return self.insert_events([event]) == 1

    def insert_events(
        self,
        events: Iterable[RequestEvent],
        *,
        max_routes_per_service: int | None = None,
        route_window_days: int = 30,
    ) -> int:
        inserted, _ = self.insert_telemetry(
            events,
            (),
            max_routes_per_service=max_routes_per_service,
            route_window_days=route_window_days,
        )
        return inserted

    def insert_dependency_spans(self, spans: Iterable[DependencySpan]) -> int:
        _, inserted = self.insert_telemetry((), spans)
        return inserted

    def insert_telemetry(
        self,
        events: Iterable[RequestEvent],
        dependency_spans: Iterable[DependencySpan],
        *,
        max_routes_per_service: int | None = None,
        route_window_days: int = 30,
    ) -> tuple[int, int]:
        """Atomically persist request events and dependency evidence.

        Request idempotency, dependency idempotency and route-cardinality
        enforcement share one SQLite write transaction. A rejected route batch
        cannot leave request rows or dependency rows partially committed.
        """
        event_values = [self._event_values(event) for event in events]
        dependency_values = [
            (
                span.trace_id,
                span.span_id,
                span.parent_span_id,
                span.source_service,
                span.dependency,
                span.dependency_type,
                span.operation,
                span.status_code,
                int(span.is_error),
                span.latency_ms,
                span.observed_at.astimezone(timezone.utc).isoformat(),
            )
            for span in dependency_spans
        ]
        if not event_values and not dependency_values:
            return 0, 0
        if max_routes_per_service is not None and max_routes_per_service < 1:
            raise ValueError("max_routes_per_service must be positive")
        if route_window_days < 1:
            raise ValueError("route_window_days must be positive")

        routes_by_service: dict[str, set[str]] = {}
        for value in event_values:
            routes_by_service.setdefault(value[1], set()).add(value[2])
        route_cutoff = (
            datetime.now(timezone.utc) - timedelta(days=route_window_days)
        ).isoformat()

        def matching_routes(
            db: sqlite3.Connection,
            service: str,
            routes: set[str],
        ) -> set[str]:
            found: set[str] = set()
            ordered_routes = sorted(routes)
            # Stay below SQLite's common 999-parameter limit.
            for offset in range(0, len(ordered_routes), 800):
                chunk = ordered_routes[offset : offset + 800]
                placeholders = ",".join("?" for _ in chunk)
                rows = db.execute(
                    f"""SELECT DISTINCT route FROM events
                        WHERE service = ? AND observed_at >= ?
                          AND route IN ({placeholders})""",  # nosec B608 - placeholders are generated; route values are bound
                    (service, route_cutoff, *chunk),
                ).fetchall()
                found.update(row["route"] for row in rows)
            return found

        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            known_routes: dict[str, set[str]] = {}
            if max_routes_per_service is not None:
                for service, routes in routes_by_service.items():
                    known_routes[service] = matching_routes(db, service, routes)

            before_events = db.total_changes
            if event_values:
                db.executemany(
                    """INSERT OR IGNORE INTO events
                       (event_id, service, route, method, status_code, latency_ms, observed_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    event_values,
                )
            inserted_events = db.total_changes - before_events

            if max_routes_per_service is not None:
                for service, requested_routes in routes_by_service.items():
                    current_requested_routes = matching_routes(db, service, requested_routes)
                    newly_introduced = current_requested_routes - known_routes[service]
                    if not newly_introduced:
                        continue

                    row = db.execute(
                        """SELECT COUNT(DISTINCT route) AS total
                           FROM events WHERE service = ? AND observed_at >= ?""",
                        (service, route_cutoff),
                    ).fetchone()
                    route_count = int(row["total"] or 0)
                    if route_count > max_routes_per_service:
                        raise RouteCardinalityExceeded(
                            f"Service {service!r} would exceed the limit of "
                            f"{max_routes_per_service} normalized route templates "
                            f"within the {route_window_days}-day retention window"
                        )

            before_dependencies = db.total_changes
            if dependency_values:
                db.executemany(
                    """INSERT OR IGNORE INTO dependency_spans
                       (trace_id, span_id, parent_span_id, source_service, dependency,
                        dependency_type, operation, status_code, is_error, latency_ms, observed_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    dependency_values,
                )
            inserted_dependencies = db.total_changes - before_dependencies
            return inserted_events, inserted_dependencies

    def dependency_summaries_since(
        self,
        since: datetime,
        *,
        until: datetime | None = None,
        service: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        upper = (until or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
        query = """SELECT source_service, dependency, dependency_type, operation,
                          COUNT(*) AS call_count,
                          SUM(is_error) AS error_count,
                          AVG(latency_ms) AS average_latency_ms,
                          MAX(observed_at) AS latest_call_at
                   FROM dependency_spans
                   WHERE observed_at >= ? AND observed_at <= ?"""
        params: tuple[Any, ...] = (since.astimezone(timezone.utc).isoformat(), upper)
        if service:
            query += " AND source_service = ?"
            params = (*params, service)
        query += """ GROUP BY source_service, dependency, dependency_type, operation
                     ORDER BY call_count DESC, source_service ASC, dependency ASC
                     LIMIT ?"""
        params = (*params, limit)
        with self.connect() as db:
            rows = db.execute(query, params).fetchall()
        return [
            {
                "source_service": row["source_service"],
                "dependency": row["dependency"],
                "dependency_type": row["dependency_type"],
                "operation": row["operation"],
                "call_count": int(row["call_count"] or 0),
                "error_count": int(row["error_count"] or 0),
                "error_rate": (
                    round(int(row["error_count"] or 0) / int(row["call_count"]), 4)
                    if int(row["call_count"] or 0)
                    else 0.0
                ),
                "average_latency_ms": round(float(row["average_latency_ms"] or 0), 2),
                "latest_call_at": row["latest_call_at"],
            }
            for row in rows
        ]

    def recent_events(
        self, service: str, since: datetime, until: datetime | None = None
    ) -> list[sqlite3.Row]:
        upper_bound = until.astimezone(timezone.utc).isoformat() if until else None
        with self.connect() as db:
            if upper_bound:
                query = """SELECT * FROM events
                           WHERE service = ? AND observed_at >= ? AND observed_at <= ?
                           ORDER BY observed_at"""
                params = (service, since.astimezone(timezone.utc).isoformat(), upper_bound)
            else:
                query = "SELECT * FROM events WHERE service = ? AND observed_at >= ? ORDER BY observed_at"
                params = (service, since.astimezone(timezone.utc).isoformat())
            return list(db.execute(query, params).fetchall())

    def consume_ingest_quota(
        self,
        service: str,
        event_cost: int,
        now_epoch: int,
        max_requests_per_minute: int,
        max_events_per_minute: int,
    ) -> bool:
        """Atomically charge one service's fixed one-minute ingestion budget.

        BEGIN IMMEDIATE serializes competing writers so parallel requests cannot
        race past the configured per-service limit. Failed charges do not increment
        either counter.
        """
        if event_cost < 0:
            raise ValueError("event_cost cannot be negative")
        minute_bucket = now_epoch // 60
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                """SELECT request_count, event_count FROM ingest_usage
                   WHERE service = ? AND minute_bucket = ?""",
                (service, minute_bucket),
            ).fetchone()
            requests_used = int(row["request_count"]) if row else 0
            events_used = int(row["event_count"]) if row else 0
            if (
                requests_used + 1 > max_requests_per_minute
                or events_used + event_cost > max_events_per_minute
            ):
                return False

            db.execute(
                """INSERT INTO ingest_usage
                   (service, minute_bucket, request_count, event_count)
                   VALUES (?, ?, 1, ?)
                   ON CONFLICT(service, minute_bucket) DO UPDATE SET
                     request_count = request_count + 1,
                     event_count = event_count + excluded.event_count""",
                (service, minute_bucket, event_cost),
            )
            if minute_bucket % 60 == 0:
                db.execute(
                    "DELETE FROM ingest_usage WHERE minute_bucket < ?",
                    (minute_bucket - 24 * 60,),
                )
            return True

    def cleanup_retention(
        self,
        *,
        now: datetime,
        event_retention_days: int,
        resolved_incident_retention_days: int,
        dry_run_retention_days: int,
    ) -> dict[str, int]:
        """Prune expired telemetry and history in one transaction.

        Open incidents are never deleted. A resolved incident remains while any
        retained action record references it. Action records are pruned before
        resolved incidents to preserve the foreign-key relationship.
        """
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("retention cleanup time must be timezone-aware")
        if min(
            event_retention_days,
            resolved_incident_retention_days,
            dry_run_retention_days,
        ) < 1:
            raise ValueError("retention periods must be positive")

        current = now.astimezone(timezone.utc)
        event_cutoff = (current - timedelta(days=event_retention_days)).isoformat()
        incident_cutoff = (
            current - timedelta(days=resolved_incident_retention_days)
        ).isoformat()
        action_cutoff = (current - timedelta(days=dry_run_retention_days)).isoformat()
        quota_cutoff = int(current.timestamp() // 60) - 24 * 60

        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            deleted_events = db.execute(
                "DELETE FROM events WHERE observed_at < ?",
                (event_cutoff,),
            ).rowcount
            deleted_dependencies = db.execute(
                "DELETE FROM dependency_spans WHERE observed_at < ?",
                (event_cutoff,),
            ).rowcount
            deleted_actions = db.execute(
                "DELETE FROM action_dry_runs WHERE created_at < ?",
                (action_cutoff,),
            ).rowcount
            deleted_incidents = db.execute(
                """DELETE FROM incidents
                   WHERE status = 'resolved'
                     AND resolved_at IS NOT NULL
                     AND resolved_at < ?
                     AND NOT EXISTS (
                         SELECT 1 FROM action_dry_runs
                         WHERE action_dry_runs.incident_id = incidents.id
                     )""",
                (incident_cutoff,),
            ).rowcount
            deleted_quota_buckets = db.execute(
                "DELETE FROM ingest_usage WHERE minute_bucket < ?",
                (quota_cutoff,),
            ).rowcount

        return {
            "events": max(0, deleted_events),
            "dependency_spans": max(0, deleted_dependencies),
            "actions": max(0, deleted_actions),
            "incidents": max(0, deleted_incidents),
            "quota_buckets": max(0, deleted_quota_buckets),
        }

    def create_operator_session(
        self,
        session_hash: str,
        credential_fingerprint: str,
        created_at: datetime,
        expires_at: datetime,
        user_id: int | None = None,
    ) -> None:
        if len(session_hash) != 64 or len(credential_fingerprint) != 64:
            raise ValueError("session and credential fingerprints must be SHA-256 hex digests")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "DELETE FROM operator_sessions WHERE expires_at <= ?",
                (created_at.astimezone(timezone.utc).isoformat(),),
            )
            db.execute(
                """INSERT INTO operator_sessions
                   (session_hash, credential_fingerprint, created_at, expires_at, user_id)
                   VALUES (?, ?, ?, ?, ?)""",
                (
                    session_hash,
                    credential_fingerprint,
                    created_at.astimezone(timezone.utc).isoformat(),
                    expires_at.astimezone(timezone.utc).isoformat(),
                    user_id,
                ),
            )

    def reserve_operator_login_attempt(
        self,
        client_fingerprint: str,
        now_epoch: int,
        max_failures: int,
        window_seconds: int,
        *,
        max_tracked_clients: int = 10_000,
    ) -> tuple[int, bool]:
        """Atomically reserve a login attempt before password verification.

        Returns (retry_after, tracked). A full fingerprint table leaves a new
        client untracked so valid credentials can still authenticate; callers
        must apply the legacy capacity rejection after a failed verification.
        """
        if len(client_fingerprint) != 64:
            raise ValueError("client_fingerprint must be a SHA-256 hex digest")
        if max_failures < 1 or window_seconds < 1 or max_tracked_clients < 1:
            raise ValueError("login rate-limit bounds must be positive")

        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "DELETE FROM operator_login_attempts WHERE window_started_at <= ?",
                (now_epoch - window_seconds,),
            )
            row = db.execute(
                """SELECT window_started_at, failure_count
                   FROM operator_login_attempts WHERE client_fingerprint = ?""",
                (client_fingerprint,),
            ).fetchone()
            if row is None:
                tracked_clients = int(
                    db.execute("SELECT COUNT(*) FROM operator_login_attempts").fetchone()[0]
                )
                if tracked_clients >= max_tracked_clients:
                    return 0, False
                db.execute(
                    """INSERT INTO operator_login_attempts
                       (client_fingerprint, window_started_at, failure_count)
                       VALUES (?, ?, 1)""",
                    (client_fingerprint, now_epoch),
                )
                return 0, True

            elapsed = max(0, now_epoch - int(row["window_started_at"]))
            retry_after = max(1, window_seconds - elapsed)
            failure_count = int(row["failure_count"])
            if failure_count >= max_failures:
                return retry_after, True
            if failure_count >= max_failures - 1:
                db.execute(
                    """UPDATE operator_login_attempts
                       SET failure_count = failure_count + 1 WHERE client_fingerprint = ?""",
                    (client_fingerprint,),
                )
                return retry_after, True
            db.execute(
                """UPDATE operator_login_attempts
                   SET failure_count = failure_count + 1 WHERE client_fingerprint = ?""",
                (client_fingerprint,),
            )
            return 0, True

    def consume_operator_login_attempt(
        self,
        client_fingerprint: str,
        now_epoch: int,
        max_failures: int,
        window_seconds: int,
        *,
        authenticated: bool,
        max_tracked_clients: int = 10_000,
    ) -> int:
        """Record an untracked failed attempt or clear a client's bucket on success.

        The normal login path reserves tracked attempts through
        reserve_operator_login_attempt before password hashing. This method
        handles failed attempts that could not be tracked because the fingerprint
        table is full, and clears tracked buckets after successful verification.
        """
        if len(client_fingerprint) != 64:
            raise ValueError("client_fingerprint must be a SHA-256 hex digest")
        if max_failures < 1 or window_seconds < 1 or max_tracked_clients < 1:
            raise ValueError("login rate-limit bounds must be positive")

        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "DELETE FROM operator_login_attempts WHERE window_started_at <= ?",
                (now_epoch - window_seconds,),
            )
            row = db.execute(
                """SELECT window_started_at, failure_count
                   FROM operator_login_attempts WHERE client_fingerprint = ?""",
                (client_fingerprint,),
            ).fetchone()

            if row is None:
                if authenticated:
                    return 0
                tracked_clients = int(
                    db.execute("SELECT COUNT(*) FROM operator_login_attempts").fetchone()[0]
                )
                if tracked_clients >= max_tracked_clients:
                    return window_seconds
                db.execute(
                    """INSERT INTO operator_login_attempts
                       (client_fingerprint, window_started_at, failure_count)
                       VALUES (?, ?, 1)""",
                    (client_fingerprint, now_epoch),
                )
                return 0

            window_started_at = int(row["window_started_at"])
            failure_count = int(row["failure_count"])
            elapsed = max(0, now_epoch - window_started_at)
            retry_after = max(1, window_seconds - elapsed)

            if authenticated:
                db.execute(
                    "DELETE FROM operator_login_attempts WHERE client_fingerprint = ?",
                    (client_fingerprint,),
                )
                return 0

            # Keep the existing policy: the request reaching the threshold is
            # rejected before expensive password verification; later blocked
            # requests do not keep increasing the stored failure count.
            if failure_count >= max_failures:
                return retry_after
            if failure_count >= max_failures - 1:
                db.execute(
                    """UPDATE operator_login_attempts
                       SET failure_count = failure_count + 1 WHERE client_fingerprint = ?""",
                    (client_fingerprint,),
                )
                return retry_after

            db.execute(
                """UPDATE operator_login_attempts
                   SET failure_count = failure_count + 1 WHERE client_fingerprint = ?""",
                (client_fingerprint,),
            )
            return 0

    def get_operator_session(
        self,
        session_hash: str,
        credential_fingerprint: str,
        now: datetime,
    ) -> sqlite3.Row | None:
        with self.connect() as db:
            row = db.execute(
                """SELECT session_hash, expires_at, user_id FROM operator_sessions
                   WHERE session_hash = ? AND credential_fingerprint = ?""",
                (session_hash, credential_fingerprint),
            ).fetchone()
            if row is None:
                return None
            if datetime.fromisoformat(row["expires_at"]) <= now.astimezone(timezone.utc):
                db.execute("DELETE FROM operator_sessions WHERE session_hash = ?", (session_hash,))
                return None
            return row

    def revoke_operator_session(self, session_hash: str) -> None:
        with self.connect() as db:
            db.execute("DELETE FROM operator_sessions WHERE session_hash = ?", (session_hash,))

    def get_incident(self, incident_id: int) -> sqlite3.Row | None:
        with self.connect() as db:
            return db.execute("SELECT * FROM incidents WHERE id = ?", (incident_id,)).fetchone()

    def list_incidents(self, service: str | None = None, limit: int = 200) -> list[sqlite3.Row]:
        query = "SELECT * FROM incidents"
        params: tuple[Any, ...] = ()
        if service:
            query += " WHERE service = ?"
            params = (service,)
        query += " ORDER BY last_seen_at DESC, id DESC LIMIT ?"
        params = (*params, limit)
        with self.connect() as db:
            return list(db.execute(query, params).fetchall())

    def list_open_incidents(self, service: str) -> list[sqlite3.Row]:
        with self.connect() as db:
            return list(
                db.execute(
                    """SELECT * FROM incidents
                       WHERE service = ? AND status = 'open'
                       ORDER BY last_seen_at DESC, id DESC""",
                    (service,),
                ).fetchall()
            )

    def find_open_incident(self, service: str, kind: str) -> sqlite3.Row | None:
        with self.connect() as db:
            return db.execute(
                """SELECT * FROM incidents
                   WHERE service = ? AND kind = ? AND status = 'open'
                   ORDER BY id DESC LIMIT 1""",
                (service, kind),
            ).fetchone()

    def open_or_update_incident(
        self,
        service: str,
        kind: str,
        severity: str,
        title: str,
        details: dict[str, Any],
        now: datetime,
        last_seen_at: datetime | None = None,
    ) -> int:
        """Serialize the upsert and preserve separate detection/evidence timestamps."""
        detected_at = now.astimezone(timezone.utc).isoformat()
        observed_at = (last_seen_at or now).astimezone(timezone.utc).isoformat()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                """SELECT id FROM incidents
                   WHERE service = ? AND kind = ? AND status = 'open'
                   ORDER BY id DESC LIMIT 1""",
                (service, kind),
            ).fetchone()
            if existing:
                incident_id = int(existing["id"])
                db.execute(
                    """UPDATE incidents SET severity=?, title=?, details=?,
                       last_seen_at=CASE WHEN last_seen_at < ? THEN ? ELSE last_seen_at END
                       WHERE id=?""",
                    (severity, title, json.dumps(details, sort_keys=True), observed_at, observed_at, incident_id),
                )
                return incident_id
            cursor = db.execute(
                """INSERT INTO incidents
                   (service, kind, severity, status, title, details, opened_at, last_seen_at)
                   VALUES (?, ?, ?, 'open', ?, ?, ?, ?)""",
                (service, kind, severity, title, json.dumps(details, sort_keys=True), detected_at, observed_at),
            )
            return int(cursor.lastrowid)

    def resolve_incident(self, incident_id: int, now: datetime) -> None:
        with self.connect() as db:
            db.execute(
                "UPDATE incidents SET status='resolved', resolved_at=? WHERE id=? AND status='open'",
                (now.astimezone(timezone.utc).isoformat(), incident_id),
            )

    def active_incident_count(self, service: str) -> int:
        with self.connect() as db:
            row = db.execute(
                "SELECT COUNT(*) AS total FROM incidents WHERE service = ? AND status='open'",
                (service,),
            ).fetchone()
            return int(row["total"])

    def create_dry_run(
        self,
        incident_id: int,
        action_name: str,
        idempotency_key: str | None = None,
        policy_version: str = "policy-v1",
        preconditions: tuple[str, ...] = (),
        postconditions: tuple[str, ...] = (),
        requested_by_user_id: int | None = None,
    ) -> tuple[int, bool]:
        idempotency_key = idempotency_key or secrets.token_urlsafe(24)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                """SELECT id, incident_id, action_name FROM action_dry_runs
                   WHERE idempotency_key = ?""",
                (idempotency_key,),
            ).fetchone()
            if existing is not None:
                if (
                    int(existing["incident_id"]) != incident_id
                    or existing["action_name"] != action_name
                ):
                    raise IdempotencyConflict(
                        "Idempotency-Key was already used for a different action"
                    )
                return int(existing["id"]), True

            incident = db.execute(
                "SELECT status FROM incidents WHERE id = ?",
                (incident_id,),
            ).fetchone()
            if incident is None or incident["status"] != "open":
                raise IncidentNotOpen("The incident must still be open to create a simulation")

            cursor = db.execute(
                """INSERT INTO action_dry_runs
                   (incident_id, action_name, status, created_at, idempotency_key,
                    policy_version, preconditions_json, postconditions_json,
                    requested_by_user_id)
                   VALUES (?, ?, 'simulated', ?, ?, ?, ?, ?, ?)""",
                (
                    incident_id,
                    action_name,
                    datetime.now(timezone.utc).isoformat(),
                    idempotency_key,
                    policy_version,
                    json.dumps(preconditions),
                    json.dumps(postconditions),
                    requested_by_user_id,
                ),
            )
            return int(cursor.lastrowid), False

    @staticmethod
    def _dry_run_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["preconditions"] = json.loads(item.pop("preconditions_json", "[]"))
        item["postconditions"] = json.loads(item.pop("postconditions_json", "[]"))
        return item

    def get_dry_run_by_idempotency_key(self, idempotency_key: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM action_dry_runs WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
        return self._dry_run_to_dict(row) if row is not None else None

    def list_dry_runs(self) -> list[dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT * FROM action_dry_runs ORDER BY id DESC LIMIT 100"
            ).fetchall()
        return [self._dry_run_to_dict(row) for row in rows]

    def create_action_review(
        self,
        simulation_id: int,
        action_digest: str,
        idempotency_key: str,
        *,
        created_by_user_id: int | None,
        now: datetime,
        expires_at: datetime,
    ) -> tuple[int, bool]:
        """Create one review bound to an immutable simulation digest."""
        if (
            len(action_digest) != 64
            or any(character not in "0123456789abcdef" for character in action_digest)
        ):
            raise ValueError("action_digest must be a lowercase SHA-256 hex digest")
        if not 8 <= len(idempotency_key) <= 128:
            raise ValueError("invalid review idempotency key")
        created = now.astimezone(timezone.utc)
        expiry = expires_at.astimezone(timezone.utc)
        if expiry <= created:
            raise ValueError("review expiry must be in the future")
        created_text = created.isoformat()
        expiry_text = expiry.isoformat()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            control = db.execute(
                "SELECT simulations_enabled FROM system_controls WHERE id = 1"
            ).fetchone()
            if control is None or control["simulations_enabled"] != 1:
                raise SimulationsDisabled("Simulations are disabled or the safety control is unavailable")
            simulation = db.execute(
                "SELECT id FROM action_dry_runs WHERE id = ?",
                (simulation_id,),
            ).fetchone()
            if simulation is None:
                raise ValueError("simulation does not exist")
            existing = db.execute(
                """SELECT id, simulation_id, action_digest FROM action_reviews
                   WHERE idempotency_key = ?""",
                (idempotency_key,),
            ).fetchone()
            if existing is not None:
                if (
                    int(existing["simulation_id"]) != simulation_id
                    or existing["action_digest"] != action_digest
                ):
                    raise IdempotencyConflict("Review idempotency key was used for a different review")
                return int(existing["id"]), True
            existing_simulation = db.execute(
                """SELECT id, action_digest FROM action_reviews
                   WHERE simulation_id = ?""",
                (simulation_id,),
            ).fetchone()
            if existing_simulation is not None:
                if existing_simulation["action_digest"] != action_digest:
                    raise IdempotencyConflict("Simulation review digest does not match the existing review")
                return int(existing_simulation["id"]), True
            cursor = db.execute(
                """INSERT INTO action_reviews
                   (simulation_id, action_digest, state, created_by_user_id,
                    created_at, expires_at, idempotency_key)
                   VALUES (?, ?, 'pending_review', ?, ?, ?, ?)""",
                (
                    simulation_id,
                    action_digest,
                    created_by_user_id,
                    created_text,
                    expiry_text,
                    idempotency_key,
                ),
            )
            review_id = int(cursor.lastrowid)
            db.execute(
                """INSERT INTO action_review_audit
                   (review_id, event, actor_user_id, details_json, occurred_at)
                   VALUES (?, 'created', ?, '{}', ?)""",
                (review_id, created_by_user_id, created_text),
            )
            return review_id, False

    @staticmethod
    def _expire_action_reviews(db: sqlite3.Connection, now: datetime) -> None:
        timestamp = now.astimezone(timezone.utc).isoformat()
        expired = db.execute(
            """SELECT id FROM action_reviews
               WHERE state IN ('pending_review', 'approved') AND expires_at <= ?""",
            (timestamp,),
        ).fetchall()
        for row in expired:
            review_id = int(row["id"])
            db.execute(
                "UPDATE action_reviews SET state = 'expired' WHERE id = ?",
                (review_id,),
            )
            db.execute(
                """INSERT INTO action_review_audit
                   (review_id, event, actor_user_id, details_json, occurred_at)
                   VALUES (?, 'expired', NULL, '{}', ?)""",
                (review_id, timestamp),
            )

    def get_action_review(
        self,
        review_id: int,
        *,
        now: datetime | None = None,
    ) -> dict[str, Any] | None:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._expire_action_reviews(db, now or datetime.now(timezone.utc))
            row = db.execute(
                "SELECT * FROM action_reviews WHERE id = ?",
                (review_id,),
            ).fetchone()
        return dict(row) if row is not None else None

    def list_action_reviews(
        self,
        limit: int = 100,
        *,
        now: datetime | None = None,
    ) -> list[dict[str, Any]]:
        if not 1 <= limit <= 500:
            raise ValueError("limit must be between 1 and 500")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._expire_action_reviews(db, now or datetime.now(timezone.utc))
            rows = db.execute(
                "SELECT * FROM action_reviews ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def transition_action_review(
        self,
        review_id: int,
        target_state: str,
        *,
        actor_user_id: int | None,
        now: datetime,
    ) -> dict[str, Any] | None:
        """Apply one legal review transition and its audit event atomically."""
        if target_state not in {"approved", "rejected", "aborted"}:
            raise ValueError("unsupported review transition")
        timestamp = now.astimezone(timezone.utc).isoformat()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM action_reviews WHERE id = ?",
                (review_id,),
            ).fetchone()
            if row is None:
                return None
            current_state = row["state"]
            if current_state in {"pending_review", "approved"} and timestamp >= row["expires_at"]:
                db.execute(
                    "UPDATE action_reviews SET state = 'expired' WHERE id = ?",
                    (review_id,),
                )
                db.execute(
                    """INSERT INTO action_review_audit
                       (review_id, event, actor_user_id, details_json, occurred_at)
                       VALUES (?, 'expired', ?, '{}', ?)""",
                    (review_id, actor_user_id, timestamp),
                )
                updated = db.execute(
                    "SELECT * FROM action_reviews WHERE id = ?",
                    (review_id,),
                ).fetchone()
                return dict(updated)
            allowed = {
                "pending_review": {"approved", "rejected", "aborted"},
                "approved": {"aborted"},
            }
            if target_state not in allowed.get(current_state, set()):
                return dict(row)
            approved_by = actor_user_id if target_state == "approved" else row["approved_by_user_id"]
            db.execute(
                """UPDATE action_reviews
                   SET state = ?, approved_by_user_id = ?
                   WHERE id = ? AND state = ?""",
                (target_state, approved_by, review_id, current_state),
            )
            db.execute(
                """INSERT INTO action_review_audit
                   (review_id, event, actor_user_id, details_json, occurred_at)
                   VALUES (?, ?, ?, '{}', ?)""",
                (review_id, target_state, actor_user_id, timestamp),
            )
            updated = db.execute(
                "SELECT * FROM action_reviews WHERE id = ?",
                (review_id,),
            ).fetchone()
            return dict(updated)

    def simulations_enabled(self) -> bool:
        """Fail closed if the durable simulation control is absent or unreadable."""
        try:
            with self.connect() as db:
                row = db.execute(
                    "SELECT simulations_enabled FROM system_controls WHERE id = 1"
                ).fetchone()
            return row is not None and row["simulations_enabled"] in (0, 1) and bool(row["simulations_enabled"])
        except (sqlite3.Error, TypeError, ValueError):
            return False

    def set_simulations_enabled(
        self,
        enabled: bool,
        *,
        actor_user_id: int | None,
        now: datetime,
    ) -> None:
        """Persist the global simulation gate; disabling also aborts outstanding reviews."""
        if not isinstance(enabled, bool):
            raise ValueError("enabled must be a boolean")
        timestamp = now.astimezone(timezone.utc).isoformat()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                """INSERT INTO system_controls
                   (id, simulations_enabled, updated_at, updated_by_user_id)
                   VALUES (1, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                       simulations_enabled = excluded.simulations_enabled,
                       updated_at = excluded.updated_at,
                       updated_by_user_id = excluded.updated_by_user_id""",
                (int(enabled), timestamp, actor_user_id),
            )
            if not enabled:
                pending = db.execute(
                    """SELECT id FROM action_reviews
                       WHERE state IN ('pending_review', 'approved')"""
                ).fetchall()
                for row in pending:
                    review_id = int(row["id"])
                    db.execute(
                        "UPDATE action_reviews SET state = 'aborted' WHERE id = ?",
                        (review_id,),
                    )
                    db.execute(
                        """INSERT INTO action_review_audit
                           (review_id, event, actor_user_id, details_json, occurred_at)
                           VALUES (?, 'aborted_by_global_disable', ?, '{}', ?)""",
                        (review_id, actor_user_id, timestamp),
                    )

    def summary_since(
        self, since: datetime, service: str | None = None, until: datetime | None = None
    ) -> dict[str, Any]:
        upper = (until or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
        where = "observed_at >= ? AND observed_at <= ?"
        params: tuple[Any, ...] = (since.astimezone(timezone.utc).isoformat(), upper)
        if service:
            where += " AND service = ?"
            params = (*params, service)
        with self.connect() as db:
            row = db.execute(
                f"""SELECT COUNT(*) AS request_count,
                           SUM(CASE WHEN status_code BETWEEN 500 AND 599 THEN 1 ELSE 0 END) AS errors_5xx,
                           AVG(latency_ms) AS average_latency_ms,
                           MAX(observed_at) AS latest_event_at
                    FROM events WHERE {where}""",  # nosec B608 - where uses fixed fragments; values are bound
                params,
            ).fetchone()
        return {
            "request_count": int(row["request_count"] or 0),
            "errors_5xx": int(row["errors_5xx"] or 0),
            "average_latency_ms": float(row["average_latency_ms"] or 0),
            "latest_event_at": row["latest_event_at"],
        }

    def service_summaries_since(
        self, since: datetime, until: datetime | None = None
    ) -> list[dict[str, Any]]:
        upper = (until or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
        with self.connect() as db:
            rows = db.execute(
                """SELECT service, COUNT(*) AS request_count,
                          SUM(CASE WHEN status_code BETWEEN 500 AND 599 THEN 1 ELSE 0 END) AS errors_5xx,
                          AVG(latency_ms) AS average_latency_ms,
                          MAX(observed_at) AS latest_event_at,
                          COUNT(DISTINCT route) AS route_count
                   FROM events WHERE observed_at >= ? AND observed_at <= ?
                   GROUP BY service ORDER BY request_count DESC, service ASC""",
                (since.astimezone(timezone.utc).isoformat(), upper),
            ).fetchall()
        return [
            {
                "service": row["service"],
                "request_count": int(row["request_count"]),
                "errors_5xx": int(row["errors_5xx"] or 0),
                "average_latency_ms": float(row["average_latency_ms"] or 0),
                "latest_event_at": row["latest_event_at"],
                "route_count": int(row["route_count"] or 0),
            }
            for row in rows
        ]

    def route_summaries_since(
        self, service: str, since: datetime, until: datetime | None = None
    ) -> list[dict[str, Any]]:
        upper = (until or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
        with self.connect() as db:
            rows = db.execute(
                """SELECT route, method, COUNT(*) AS request_count,
                          SUM(CASE WHEN status_code BETWEEN 500 AND 599 THEN 1 ELSE 0 END) AS errors_5xx,
                          AVG(latency_ms) AS average_latency_ms,
                          MAX(observed_at) AS latest_event_at
                   FROM events WHERE service = ? AND observed_at >= ? AND observed_at <= ?
                   GROUP BY route, method ORDER BY request_count DESC, route ASC LIMIT 100""",
                (service, since.astimezone(timezone.utc).isoformat(), upper),
            ).fetchall()
        return [
            {
                "route": row["route"],
                "method": row["method"],
                "request_count": int(row["request_count"]),
                "errors_5xx": int(row["errors_5xx"] or 0),
                "error_rate_5xx": round(int(row["errors_5xx"] or 0) / int(row["request_count"]), 4),
                "average_latency_ms": round(float(row["average_latency_ms"] or 0), 2),
                "latest_event_at": row["latest_event_at"],
            }
            for row in rows
        ]

    def get_event(self, event_id: str) -> sqlite3.Row | None:
        with self.connect() as db:
            return db.execute(
                "SELECT * FROM events WHERE event_id = ?",
                (event_id,),
            ).fetchone()

    def dependencies_for_server_span(
        self,
        *,
        trace_id: str,
        span_id: str,
        source_service: str,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Return redacted CLIENT spans whose parent is this exact SERVER span."""
        with self.connect() as db:
            rows = db.execute(
                """SELECT span_id, dependency, dependency_type, operation,
                          status_code, is_error, latency_ms, observed_at
                   FROM dependency_spans
                   WHERE trace_id = ?
                     AND parent_span_id = ?
                     AND source_service = ?
                   ORDER BY observed_at ASC, span_id ASC
                   LIMIT ?""",
                (trace_id, span_id, source_service, limit),
            ).fetchall()
        return [
            {
                "span_id": row["span_id"],
                "dependency": row["dependency"],
                "dependency_type": row["dependency_type"],
                "operation": row["operation"],
                "status_code": int(row["status_code"]) if row["status_code"] is not None else None,
                "is_error": bool(row["is_error"]),
                "latency_ms": round(float(row["latency_ms"]), 2),
                "observed_at": row["observed_at"],
            }
            for row in rows
        ]

    def list_recent_events(
        self, limit: int = 100, service: str | None = None, until: datetime | None = None
    ) -> list[sqlite3.Row]:
        upper = (until or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
        query = "SELECT * FROM events WHERE observed_at <= ?"
        params: tuple[Any, ...] = (upper,)
        if service:
            query += " AND service = ?"
            params = (*params, service)
        query += " ORDER BY observed_at DESC LIMIT ?"
        params = (*params, limit)
        with self.connect() as db:
            return list(db.execute(query, params).fetchall())

    def timeline_since(self, since: datetime, bucket_count: int = 24) -> list[dict[str, Any]]:
        """Return bounded time buckets without selecting request payloads or raw attributes."""
        from api_steward.detector import percentile

        now = datetime.now(timezone.utc)
        start = since.astimezone(timezone.utc)
        span_seconds = max(1, int((now - start).total_seconds()))
        bucket_seconds = max(1, int(span_seconds / max(1, bucket_count)))
        with self.connect() as db:
            rows = db.execute(
                """SELECT status_code, latency_ms, observed_at FROM events
                   WHERE observed_at >= ? AND observed_at <= ? ORDER BY observed_at""",
                (start.isoformat(), now.isoformat()),
            ).fetchall()
        buckets: list[dict[str, Any]] = []
        for index in range(bucket_count):
            bucket_start = start.timestamp() + index * bucket_seconds
            buckets.append({
                "timestamp": datetime.fromtimestamp(bucket_start, timezone.utc).isoformat(),
                "requests": 0,
                "errors_5xx": 0,
                "latencies": [],
            })
        for row in rows:
            event_time = datetime.fromisoformat(row["observed_at"]).astimezone(timezone.utc).timestamp()
            index = min(bucket_count - 1, max(0, int((event_time - start.timestamp()) // bucket_seconds)))
            bucket = buckets[index]
            bucket["requests"] += 1
            if 500 <= int(row["status_code"]) <= 599:
                bucket["errors_5xx"] += 1
            bucket["latencies"].append(float(row["latency_ms"]))
        return [
            {
                "timestamp": bucket["timestamp"],
                "requests": bucket["requests"],
                "errors_5xx": bucket["errors_5xx"],
                "p95_latency_ms": round(percentile(bucket["latencies"], 0.95) or 0, 2),
            }
            for bucket in buckets
        ]
