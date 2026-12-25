from __future__ import annotations

from datetime import datetime, timezone

from api_steward.auth_security import hash_password


def test_account_login_creates_user_bound_session_and_reports_role(client):
    from api_steward.main import store

    user_id = store.create_operator_user(
        "viewer.one",
        hash_password("correct-horse-battery-staple"),
        "viewer",
        datetime.now(timezone.utc),
    )
    client.cookies.clear()

    login = client.post(
        "/v1/auth/login",
        json={"username": "VIEWER.ONE", "password": "correct-horse-battery-staple"},
    )

    assert login.status_code == 200
    client.headers["X-CSRF-Token"] = login.json()["csrf_token"]
    session = client.get("/v1/auth/session")
    assert session.status_code == 200
    assert session.json()["user"] == {
        "id": user_id,
        "username": "viewer.one",
        "role": "viewer",
    }
    assert session.json()["authenticated"] is True

    raw_cookie = client.cookies.get("api_steward_session")
    assert raw_cookie
    import hashlib

    session_hash = hashlib.sha256(raw_cookie.encode("utf-8")).hexdigest()
    with store.connect() as db:
        row = db.execute(
            "SELECT user_id FROM operator_sessions WHERE session_hash = ?",
            (session_hash,),
        ).fetchone()
    assert row is not None
    assert row["user_id"] == user_id


def test_account_session_is_revoked_when_user_is_deactivated(client):
    from api_steward.main import store

    user_id = store.create_operator_user(
        "temporary.operator",
        hash_password("correct-horse-battery-staple"),
        "operator",
        datetime.now(timezone.utc),
    )
    client.cookies.clear()
    login = client.post(
        "/v1/auth/login",
        json={"username": "temporary.operator", "password": "correct-horse-battery-staple"},
    )
    assert login.status_code == 200
    client.headers["X-CSRF-Token"] = login.json()["csrf_token"]
    assert client.get("/v1/overview").status_code == 200

    assert store.update_operator_user(
        user_id,
        is_active=False,
        now=datetime.now(timezone.utc),
    )
    assert client.get("/v1/auth/session").json()["authenticated"] is False
    assert client.get("/v1/overview").status_code == 401


def test_account_login_does_not_disclose_whether_username_exists(client):
    client.cookies.clear()
    unknown = client.post(
        "/v1/auth/login",
        json={"username": "missing.user", "password": "correct-horse-battery-staple"},
    )
    assert unknown.status_code == 401
    assert unknown.json()["detail"] == "Invalid username or password"


def test_bootstrap_admin_is_created_once_and_never_resets_existing_password(tmp_path):
    from api_steward.store import Store

    bootstrap_store = Store(str(tmp_path / "bootstrap.sqlite3"))
    now = datetime.now(timezone.utc)
    original_hash = hash_password("original-bootstrap-password")
    replacement_hash = hash_password("replacement-bootstrap-password")

    created_id = bootstrap_store.ensure_bootstrap_admin("first.admin", original_hash, now)
    second_attempt = bootstrap_store.ensure_bootstrap_admin(
        "first.admin", replacement_hash, now
    )

    assert created_id is not None
    assert second_attempt is None
    account = bootstrap_store.get_operator_user("first.admin")
    assert account is not None
    assert account["role"] == "admin"
    assert account["password_hash"] == original_hash


def test_admin_can_create_and_list_accounts_without_password_hashes(client):
    created = client.post(
        "/v1/admin/users",
        json={
            "username": "read.only",
            "password": "long-enough-account-password",
            "role": "viewer",
        },
    )
    assert created.status_code == 201
    assert created.json()["role"] == "viewer"
    assert "password_hash" not in created.json()

    listed = client.get("/v1/admin/users")
    assert listed.status_code == 200
    assert any(user["username"] == "read.only" for user in listed.json())
    assert "password_hash" not in str(listed.json())


def test_viewer_can_read_but_cannot_mutate_or_manage_accounts(client):
    client.post(
        "/v1/admin/users",
        json={
            "username": "read.only",
            "password": "long-enough-account-password",
            "role": "viewer",
        },
    )
    client.cookies.clear()
    login = client.post(
        "/v1/auth/login",
        json={"username": "read.only", "password": "long-enough-account-password"},
    )
    assert login.status_code == 200
    client.headers["X-CSRF-Token"] = login.json()["csrf_token"]

    assert client.get("/v1/overview").status_code == 200
    assert client.post("/v1/demo/seed").status_code == 403
    assert client.get("/v1/admin/users").status_code == 403
    assert client.post("/v1/auth/logout").status_code == 204


def test_last_active_admin_cannot_be_demoted_or_deactivated(client):
    from api_steward.main import store

    admin_id = store.create_operator_user(
        "sole.admin",
        hash_password("long-enough-account-password"),
        "admin",
        datetime.now(timezone.utc),
    )
    client.cookies.clear()
    login = client.post(
        "/v1/auth/login",
        json={"username": "sole.admin", "password": "long-enough-account-password"},
    )
    assert login.status_code == 200
    client.headers["X-CSRF-Token"] = login.json()["csrf_token"]

    demote = client.patch(
        f"/v1/admin/users/{admin_id}",
        json={"role": "viewer"},
    )
    assert demote.status_code == 409
    deactivate = client.patch(
        f"/v1/admin/users/{admin_id}",
        json={"is_active": False},
    )
    assert deactivate.status_code == 409
    assert store.get_operator_user_by_id(admin_id)["role"] == "admin"
    assert store.get_operator_user_by_id(admin_id)["is_active"] == 1


def test_account_authentication_works_without_legacy_shared_secret(client, monkeypatch):
    from dataclasses import replace

    from api_steward.main import settings, store

    user_id = store.create_operator_user(
        "account.only",
        hash_password("long-enough-account-password"),
        "operator",
        datetime.now(timezone.utc),
    )
    monkeypatch.setattr(
        "api_steward.main.settings",
        replace(settings, operator_access_token=""),
    )
    client.cookies.clear()

    login = client.post(
        "/v1/auth/login",
        json={"username": "account.only", "password": "long-enough-account-password"},
    )
    assert login.status_code == 200
    client.headers["X-CSRF-Token"] = login.json()["csrf_token"]
    session = client.get("/v1/auth/session").json()
    assert session["user"]["id"] == user_id
    assert client.get("/v1/overview").status_code == 200
    assert client.post("/v1/demo/seed").status_code == 202


def test_locked_out_client_is_rejected_before_password_hash_verification(client, monkeypatch):
    from dataclasses import replace

    import api_steward.main as main_module

    monkeypatch.setattr(
        main_module,
        "settings",
        replace(
            main_module.settings,
            operator_login_max_failures=2,
            operator_login_window_seconds=600,
        ),
    )
    original_verify = main_module.verify_password
    verification_calls = 0

    def counted_verify(password: str, encoded_hash: str) -> bool:
        nonlocal verification_calls
        verification_calls += 1
        return original_verify(password, encoded_hash)

    monkeypatch.setattr(main_module, "verify_password", counted_verify)
    client.cookies.clear()

    first = client.post(
        "/v1/auth/login",
        json={"username": "missing.account", "password": "not-the-correct-password"},
    )
    blocked = client.post(
        "/v1/auth/login",
        json={"username": "missing.account", "password": "not-the-correct-password"},
    )

    assert first.status_code == 401
    assert blocked.status_code == 429
    assert verification_calls == 1
