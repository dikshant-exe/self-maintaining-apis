from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import sqlite3

from scripts.backup_sqlite import prune_backups


def test_prune_removes_only_expired_matching_regular_snapshots(tmp_path: Path):
    old = tmp_path / "api-steward-20260101T000000Z.sqlite3"
    recent = tmp_path / "api-steward-20261220T000000Z.sqlite3"
    unrelated = tmp_path / "other-20260101T000000Z.sqlite3"
    malformed = tmp_path / "api-steward-not-a-date.sqlite3"
    for path in (old, recent, unrelated, malformed):
        path.write_text("snapshot", encoding="utf-8")
    link = tmp_path / "api-steward-20260101T000001Z.sqlite3"
    try:
        link.symlink_to(old)
    except (OSError, NotImplementedError):
        link = None

    removed = prune_backups(
        tmp_path,
        "api-steward",
        30,
        now=datetime(2026, 12, 25, tzinfo=UTC),
    )

    assert removed == [old]
    assert not old.exists()
    assert recent.exists()
    assert unrelated.exists()
    assert malformed.exists()
    if link is not None:
        assert link.is_symlink()


def test_prune_requires_existing_directory_and_positive_retention(tmp_path: Path):
    import pytest

    from scripts.backup_sqlite import prune_backups

    with pytest.raises(ValueError, match="at least 1"):
        prune_backups(tmp_path, "api-steward", 0, now=datetime.now(UTC))
    with pytest.raises(ValueError, match="already exist"):
        prune_backups(tmp_path / "missing", "api-steward", 30, now=datetime.now(UTC))
