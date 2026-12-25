from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

import pytest

from api_steward.store import Store


def test_operator_account_migration_creates_schema_version_seven(tmp_path):
    store = Store(str(tmp_path / "accounts.sqlite3"))

    assert store.schema_version() == 7
    with store.connect() as db:
        columns = {
            row["name"]
            for row in db.execute("PRAGMA table_info(operator_users)").fetchall()
        }
    assert {
        "id",
        "username",
        "password_hash",
        "role",
        "is_active",
        "created_at",
        "updated_at",
    } <= columns


def test_operator_accounts_are_case_insensitive_and_password_hash_is_not_returned_by_list(tmp_path):
    store = Store(str(tmp_path / "accounts.sqlite3"))
    now = datetime.now(timezone.utc)
    user_id = store.create_operator_user(
        "OpsAdmin",
        "pbkdf2_sha256$310000$example$hash",
        "admin",
        now,
    )

    assert user_id > 0
    assert store.get_operator_user("opsadmin")["username"] == "OpsAdmin"
    assert "password_hash" not in store.list_operator_users()[0].keys()
    with pytest.raises(sqlite3.IntegrityError):
        store.create_operator_user(
            "OPSADMIN",
            "pbkdf2_sha256$310000$example$hash",
            "viewer",
            now,
        )


@pytest.mark.parametrize("role", ["admin", "operator", "viewer"])
def test_operator_account_role_and_active_state_can_be_updated(tmp_path, role):
    store = Store(str(tmp_path / "accounts.sqlite3"))
    now = datetime.now(timezone.utc)
    user_id = store.create_operator_user(
        "reviewer",
        "pbkdf2_sha256$310000$example$hash",
        "viewer",
        now,
    )

    assert store.update_operator_user(user_id, role=role, is_active=False, now=now)
    updated = store.get_operator_user_by_id(user_id)
    assert updated["role"] == role
    assert updated["is_active"] == 0


def test_operator_account_update_rejects_unknown_roles_and_empty_changes(tmp_path):
    store = Store(str(tmp_path / "accounts.sqlite3"))
    now = datetime.now(timezone.utc)
    user_id = store.create_operator_user(
        "operator1",
        "pbkdf2_sha256$310000$example$hash",
        "operator",
        now,
    )

    with pytest.raises(ValueError, match="role must be"):
        store.update_operator_user(user_id, role="superuser", now=now)
    assert not store.update_operator_user(user_id, now=now)
    assert store.get_operator_user_by_id(user_id)["role"] == "operator"


def test_schema_v5_upgrade_adds_user_binding_without_losing_legacy_sessions(tmp_path):
    database_path = str(tmp_path / "v5-upgrade.sqlite3")
    store = Store(database_path)
    now = datetime.now(timezone.utc)
    session_hash = "a" * 64
    fingerprint = "b" * 64
    store.create_operator_session(session_hash, fingerprint, now, now.replace(year=now.year + 1))

    # Rebuild the session table in its exact pre-v6 shape to exercise the real upgrade.
    with sqlite3.connect(database_path) as db:
        db.execute(
            """CREATE TABLE operator_sessions_v5 (
                session_hash TEXT PRIMARY KEY,
                credential_fingerprint TEXT NOT NULL,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL
            )"""
        )
        db.execute(
            """INSERT INTO operator_sessions_v5
               SELECT session_hash, credential_fingerprint, created_at, expires_at
               FROM operator_sessions"""
        )
        db.execute("DROP TABLE operator_sessions")
        db.execute("ALTER TABLE operator_sessions_v5 RENAME TO operator_sessions")
        db.execute("PRAGMA user_version = 5")

    upgraded = Store(database_path)
    assert upgraded.schema_version() == 7
    with upgraded.connect() as db:
        columns = {row["name"] for row in db.execute("PRAGMA table_info(operator_sessions)")}
        row = db.execute(
            "SELECT session_hash, user_id FROM operator_sessions WHERE session_hash = ?",
            (session_hash,),
        ).fetchone()
    assert "user_id" in columns
    assert row is not None
    assert row["session_hash"] == session_hash
    assert row["user_id"] is None


def test_dry_run_idempotency_persists_policy_evidence_and_actor(tmp_path):
    from api_steward.store import IdempotencyConflict

    store = Store(str(tmp_path / "actions.sqlite3"))
    now = datetime.now(timezone.utc)
    user_id = store.create_operator_user(
        "action.operator",
        "pbkdf2_sha256$310000$example$hash",
        "operator",
        now,
    )
    incident_id = store.open_or_update_incident(
        "checkout-api",
        "5xx_rate",
        "warning",
        "Elevated 5xx rate",
        {"sample_count": 10},
        now,
    )
    first_id, first_duplicate = store.create_dry_run(
        incident_id,
        "notify_owner",
        "same-action-key-0001",
        "policy-v1",
        ("incident_is_open", "action_is_allowlisted"),
        ("simulation_recorded", "no_external_side_effect"),
        user_id,
    )
    repeated_id, repeated_duplicate = store.create_dry_run(
        incident_id,
        "notify_owner",
        "same-action-key-0001",
        "policy-v1",
        ("incident_is_open", "action_is_allowlisted"),
        ("simulation_recorded", "no_external_side_effect"),
        user_id,
    )

    assert first_id == repeated_id
    assert first_duplicate is False
    assert repeated_duplicate is True
    action = store.list_dry_runs()[0]
    assert action["requested_by_user_id"] == user_id
    assert action["policy_version"] == "policy-v1"
    assert action["preconditions"] == ["incident_is_open", "action_is_allowlisted"]
    assert action["postconditions"] == ["simulation_recorded", "no_external_side_effect"]

    other_incident_id = store.open_or_update_incident(
        "checkout-api",
        "p95_latency",
        "warning",
        "Elevated latency",
        {"sample_count": 10},
        now,
    )
    with pytest.raises(IdempotencyConflict):
        store.create_dry_run(
            other_incident_id,
            "notify_owner",
            "same-action-key-0001",
            "policy-v1",
            (),
            (),
            user_id,
        )


def test_dry_run_store_rejects_incident_resolved_before_insert(tmp_path):
    from api_steward.store import IncidentNotOpen

    store = Store(str(tmp_path / "actions.sqlite3"))
    now = datetime.now(timezone.utc)
    incident_id = store.open_or_update_incident(
        "checkout-api",
        "5xx_rate",
        "warning",
        "Elevated 5xx rate",
        {"sample_count": 10},
        now,
    )
    store.resolve_incident(incident_id, now)

    with pytest.raises(IncidentNotOpen):
        store.create_dry_run(
            incident_id,
            "notify_owner",
            "resolved-action-key-001",
            "policy-v1",
            (),
            (),
            None,
        )


def test_schema_v6_upgrade_adds_policy_audit_fields_and_preserves_dry_runs(tmp_path):
    database_path = str(tmp_path / "v6-policy-upgrade.sqlite3")
    store = Store(database_path)
    now = datetime.now(timezone.utc)
    incident_id = store.open_or_update_incident(
        "checkout-api",
        "5xx_rate",
        "warning",
        "Elevated 5xx rate",
        {"sample_count": 10},
        now,
    )
    with store.connect() as db:
        db.execute(
            """INSERT INTO action_dry_runs
               (incident_id, action_name, status, created_at)
               VALUES (?, 'notify_owner', 'simulated', ?)""",
            (incident_id, now.isoformat()),
        )

    with sqlite3.connect(database_path) as db:
        db.execute(
            """CREATE TABLE action_dry_runs_v6 (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                incident_id INTEGER NOT NULL,
                action_name TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(incident_id) REFERENCES incidents(id)
            )"""
        )
        db.execute(
            """INSERT INTO action_dry_runs_v6
               SELECT id, incident_id, action_name, status, created_at
               FROM action_dry_runs"""
        )
        db.execute("DROP TABLE action_dry_runs")
        db.execute("ALTER TABLE action_dry_runs_v6 RENAME TO action_dry_runs")
        db.execute("PRAGMA user_version = 6")

    upgraded = Store(database_path)
    assert upgraded.schema_version() == 7
    action = upgraded.list_dry_runs()[0]
    assert action["action_name"] == "notify_owner"
    assert action["policy_version"] == "policy-v1"
    assert action["preconditions"] == []
    assert action["postconditions"] == []
    assert action["idempotency_key"] is None
    assert action["requested_by_user_id"] is None


def test_login_attempt_reservation_blocks_before_hashing_and_handles_capacity(tmp_path):
    store = Store(str(tmp_path / "login-reservation.sqlite3"))
    first = "a" * 64
    second = "b" * 64

    assert store.reserve_operator_login_attempt(
        first, 10_000, 2, 600, max_tracked_clients=1
    ) == (0, True)
    # At the threshold, the next attempt is blocked while remaining tracked.
    retry_after, tracked = store.reserve_operator_login_attempt(
        first, 10_001, 2, 600, max_tracked_clients=1
    )
    assert retry_after == 599
    assert tracked is True

    # A new fingerprint is not allocated when the table is full. The API can
    # still verify it, then allow valid credentials or reject invalid ones.
    assert store.reserve_operator_login_attempt(
        second, 10_002, 2, 600, max_tracked_clients=1
    ) == (0, False)
    assert store.consume_operator_login_attempt(
        second, 10_002, 2, 600, authenticated=False, max_tracked_clients=1
    ) == 600
    assert store.consume_operator_login_attempt(
        second, 10_002, 2, 600, authenticated=True, max_tracked_clients=1
    ) == 0
