from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

import pytest

from api_steward.store import Store


@pytest.mark.parametrize("starting_version", [2, 3, 4])
def test_each_legacy_schema_version_upgrades_to_current_without_losing_records(
    tmp_path,
    starting_version,
):
    database_path = str(tmp_path / f"schema-v{starting_version}.sqlite3")
    store = Store(database_path)
    now = datetime.now(timezone.utc)
    incident_id = store.open_or_update_incident(
        "migration-api",
        "5xx_rate",
        "warning",
        "Migration preservation test",
        {"sample_count": 12},
        now,
    )
    with store.connect() as db:
        db.execute(
            """INSERT INTO events
               (event_id, service, route, method, status_code, latency_ms, observed_at)
               VALUES ('kept-event', 'migration-api', '/health', 'GET', 200, 8.5, ?)""",
            (now.isoformat(),),
        )
        db.execute(
            """INSERT INTO action_dry_runs
               (incident_id, action_name, status, created_at)
               VALUES (?, 'notify_owner', 'simulated', ?)""",
            (incident_id, now.isoformat()),
        )

    # Recreate the pre-v7 action table so the upgrade must add the audit fields.
    with sqlite3.connect(database_path) as db:
        db.execute(
            """CREATE TABLE action_dry_runs_legacy (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                incident_id INTEGER NOT NULL,
                action_name TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(incident_id) REFERENCES incidents(id)
            )"""
        )
        db.execute(
            """INSERT INTO action_dry_runs_legacy
               (id, incident_id, action_name, status, created_at)
               SELECT id, incident_id, action_name, status, created_at
               FROM action_dry_runs"""
        )
        db.execute("DROP TABLE action_dry_runs")
        db.execute("ALTER TABLE action_dry_runs_legacy RENAME TO action_dry_runs")

        if starting_version <= 2:
            db.execute("DROP TABLE operator_sessions")
        if starting_version <= 3:
            db.execute("DROP TABLE operator_login_attempts")
        if starting_version <= 4:
            db.execute("DROP TABLE operator_users")

        if starting_version <= 5:
            columns = {
                row[1] for row in db.execute("PRAGMA table_info(operator_sessions)").fetchall()
            } if starting_version >= 3 else set()
            if "user_id" in columns:
                db.execute(
                    """CREATE TABLE operator_sessions_legacy (
                        session_hash TEXT PRIMARY KEY,
                        credential_fingerprint TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        expires_at TEXT NOT NULL
                    )"""
                )
                db.execute(
                    """INSERT INTO operator_sessions_legacy
                       SELECT session_hash, credential_fingerprint, created_at, expires_at
                       FROM operator_sessions"""
                )
                db.execute("DROP TABLE operator_sessions")
                db.execute(
                    "ALTER TABLE operator_sessions_legacy RENAME TO operator_sessions"
                )

        db.execute(f"PRAGMA user_version = {starting_version}")

    upgraded = Store(database_path)
    assert upgraded.schema_version() == 7
    with upgraded.connect() as db:
        assert tuple(db.execute(
            "SELECT service, route, status_code FROM events WHERE event_id = 'kept-event'"
        ).fetchone()) == ("migration-api", "/health", 200)
        assert db.execute(
            "SELECT title FROM incidents WHERE id = ?", (incident_id,)
        ).fetchone()[0] == "Migration preservation test"
        action = db.execute(
            "SELECT action_name, policy_version, idempotency_key FROM action_dry_runs"
        ).fetchone()
        assert tuple(action) == ("notify_owner", "policy-v1", None)
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
