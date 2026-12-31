from __future__ import annotations

from datetime import datetime, timezone

from api_steward.store import Store


def test_schema_v8_creates_durable_simulation_controls(tmp_path):
    store = Store(str(tmp_path / "schema-v8.sqlite3"))

    assert store.schema_version() == 8
    assert store.simulations_enabled() is True

    with store.connect() as db:
        tables = {
            row["name"]
            for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
    assert {"action_reviews", "action_review_audit", "system_controls"} <= tables


def test_missing_simulation_control_fails_closed(tmp_path):
    store = Store(str(tmp_path / "missing-control.sqlite3"))
    with store.connect() as db:
        db.execute("DELETE FROM system_controls WHERE id = 1")

    assert store.simulations_enabled() is False


def test_disabling_simulations_persists_and_can_be_reenabled(tmp_path):
    store = Store(str(tmp_path / "toggle-control.sqlite3"))
    now = datetime.now(timezone.utc)

    store.set_simulations_enabled(False, actor_user_id=None, now=now)
    assert store.simulations_enabled() is False

    reopened = Store(str(tmp_path / "toggle-control.sqlite3"))
    assert reopened.simulations_enabled() is False

    reopened.set_simulations_enabled(True, actor_user_id=None, now=now)
    assert reopened.simulations_enabled() is True
