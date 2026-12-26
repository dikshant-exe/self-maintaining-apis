from __future__ import annotations

import json

import pytest

from scripts.rotate_ingest_token import ENV_KEY, rotate_token


def _write_env(path, mapping):
    path.write_text(
        f"KEEP_ME=value\n{ENV_KEY}='{json.dumps(mapping)}'\n",
        encoding="utf-8",
    )


def test_rotation_replaces_only_requested_service_and_preserves_other_tokens(tmp_path):
    env = tmp_path / ".env"
    _write_env(env, {"payments-api": "old-payments", "catalog-api": "keep-catalog"})

    token = rotate_token(env, "payments-api")

    text = env.read_text(encoding="utf-8")
    mapping_line = next(line for line in text.splitlines() if line.startswith(f"{ENV_KEY}="))
    mapping = json.loads(mapping_line.split("=", 1)[1].strip("'"))
    assert mapping == {"payments-api": token, "catalog-api": "keep-catalog"}
    assert len(token) >= 40
    assert "KEEP_ME=value" in text
    assert env.stat().st_mode & 0o777 == 0o600


def test_rotation_adds_service_when_mapping_is_absent(tmp_path):
    env = tmp_path / ".env"
    env.write_text("OTHER=value\n", encoding="utf-8")

    token = rotate_token(env, "new-api")

    mapping_line = next(line for line in env.read_text().splitlines() if line.startswith(f"{ENV_KEY}="))
    assert json.loads(mapping_line.split("=", 1)[1].strip("'")) == {"new-api": token}


@pytest.mark.parametrize("service", ["", "../api", "contains space", "x" * 129])
def test_rotation_rejects_unsafe_service_names(tmp_path, service):
    env = tmp_path / ".env"
    env.write_text("OTHER=value\n", encoding="utf-8")

    with pytest.raises(ValueError, match="service name"):
        rotate_token(env, service)


def test_rotation_rejects_duplicate_service_keys(tmp_path):
    env = tmp_path / ".env"
    env.write_text(
        f"{ENV_KEY}='{{\"payments-api\":\"one\",\"payments-api\":\"two\"}}'\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="duplicate service key"):
        rotate_token(env, "payments-api")


def test_rotation_rejects_duplicate_env_entries(tmp_path):
    env = tmp_path / ".env"
    env.write_text(f"{ENV_KEY}='{{}}'\n{ENV_KEY}='{{}}'\n", encoding="utf-8")

    with pytest.raises(ValueError, match="multiple"):
        rotate_token(env, "payments-api")


def test_rotation_refuses_symlink(tmp_path):
    env = tmp_path / ".env"
    target = tmp_path / "actual.env"
    target.write_text("OTHER=value\n", encoding="utf-8")
    env.symlink_to(target)

    with pytest.raises(ValueError, match="symlink"):
        rotate_token(env, "payments-api")
