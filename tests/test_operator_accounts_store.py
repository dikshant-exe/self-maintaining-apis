from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

import pytest

from api_steward.store import Store


def test_operator_account_migration_creates_schema_version_five(tmp_path):
    store = Store(str(tmp_path / "accounts.sqlite3"))

    assert store.schema_version() == 5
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
