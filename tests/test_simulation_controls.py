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


def _simulation(store: Store, now: datetime) -> int:
    incident_id = store.open_or_update_incident(
        "checkout-api",
        "review_test",
        "warning",
        "Review test incident",
        {"sample_count": 10},
        now,
    )
    simulation_id, duplicate = store.create_dry_run(
        incident_id,
        "notify_owner",
        "review-simulation-key-0001",
        "policy-v1",
        ("incident_is_open",),
        ("no_external_side_effect",),
        None,
    )
    assert duplicate is False
    return simulation_id


def test_review_transitions_are_durable_and_audited(tmp_path):
    store = Store(str(tmp_path / "review-lifecycle.sqlite3"))
    now = datetime.now(timezone.utc)
    simulation_id = _simulation(store, now)

    review_id, duplicate = store.create_action_review(
        simulation_id,
        "a" * 64,
        "review-idempotency-0001",
        created_by_user_id=None,
        now=now,
        expires_at=now.replace(year=now.year + 1),
    )
    assert duplicate is False
    retry_id, duplicate = store.create_action_review(
        simulation_id,
        "a" * 64,
        "review-idempotency-0001",
        created_by_user_id=None,
        now=now,
        expires_at=now.replace(year=now.year + 1),
    )
    assert (retry_id, duplicate) == (review_id, True)

    approved = store.transition_action_review(
        review_id,
        "approved",
        actor_user_id=None,
        now=now,
    )
    assert approved is not None
    assert approved["state"] == "approved"

    aborted = store.transition_action_review(
        review_id,
        "aborted",
        actor_user_id=None,
        now=now,
    )
    assert aborted is not None
    assert aborted["state"] == "aborted"

    with store.connect() as db:
        events = [
            row["event"]
            for row in db.execute(
                "SELECT event FROM action_review_audit WHERE review_id = ? ORDER BY id",
                (review_id,),
            ).fetchall()
        ]
    assert events == ["created", "approved", "aborted"]


def test_review_expiry_is_enforced_on_read(tmp_path):
    store = Store(str(tmp_path / "review-expiry.sqlite3"))
    now = datetime.now(timezone.utc)
    simulation_id = _simulation(store, now)
    review_id, _ = store.create_action_review(
        simulation_id,
        "b" * 64,
        "review-expiry-key-0001",
        created_by_user_id=None,
        now=now,
        expires_at=now.replace(year=now.year + 1),
    )

    expired = store.get_action_review(
        review_id,
        now=now.replace(year=now.year + 2),
    )
    assert expired is not None
    assert expired["state"] == "expired"


def test_global_disable_aborts_pending_reviews_and_blocks_new_reviews(tmp_path):
    from datetime import timedelta

    import pytest

    from api_steward.store import SimulationsDisabled

    store = Store(str(tmp_path / "review-disable.sqlite3"))
    now = datetime.now(timezone.utc)
    simulation_id = _simulation(store, now)
    review_id, _ = store.create_action_review(
        simulation_id,
        "c" * 64,
        "review-disable-key-0001",
        created_by_user_id=None,
        now=now,
        expires_at=now + timedelta(days=1),
    )

    store.set_simulations_enabled(False, actor_user_id=None, now=now)
    assert store.simulations_enabled() is False
    assert store.get_action_review(review_id)["state"] == "aborted"
    with pytest.raises(SimulationsDisabled):
        store.create_action_review(
            simulation_id + 1,
            "d" * 64,
            "review-disabled-key-0001",
            created_by_user_id=None,
            now=now,
            expires_at=now + timedelta(days=1),
        )
