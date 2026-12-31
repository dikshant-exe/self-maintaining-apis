from __future__ import annotations

import sqlite3

import pytest

from api_steward.backup import BackupError, backup_database, restore_database


def _database(path):
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE records (id INTEGER PRIMARY KEY, value TEXT NOT NULL)")
        db.execute("INSERT INTO records(value) VALUES ('initial')")


def test_backup_includes_committed_wal_data_and_passes_integrity_check(tmp_path):
    source = tmp_path / "live.sqlite3"
    destination = tmp_path / "backups" / "snapshot.sqlite3"
    destination.parent.mkdir()
    _database(source)

    live = sqlite3.connect(source)
    try:
        live.execute("PRAGMA journal_mode = WAL")
        live.execute("INSERT INTO records(value) VALUES ('committed-in-wal')")
        live.commit()
        assert (tmp_path / "live.sqlite3-wal").exists()

        result = backup_database(source, destination)
        assert result == destination
        with sqlite3.connect(destination) as backup:
            values = [row[0] for row in backup.execute("SELECT value FROM records ORDER BY id")]
            assert backup.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        live.close()

    assert values == ["initial", "committed-in-wal"]


def test_backup_refuses_to_overwrite_existing_destination(tmp_path):
    source = tmp_path / "source.sqlite3"
    destination = tmp_path / "backup.sqlite3"
    _database(source)
    destination.write_text("keep this file", encoding="utf-8")

    with pytest.raises(FileExistsError):
        backup_database(source, destination)

    assert destination.read_text(encoding="utf-8") == "keep this file"


def test_backup_overwrite_requires_explicit_opt_in(tmp_path):
    source = tmp_path / "source.sqlite3"
    destination = tmp_path / "backup.sqlite3"
    _database(source)
    destination.write_text("old backup", encoding="utf-8")

    backup_database(source, destination, overwrite=True)

    with sqlite3.connect(destination) as db:
        assert db.execute("SELECT value FROM records").fetchone()[0] == "initial"


def test_backup_rejects_missing_or_non_database_source(tmp_path):
    with pytest.raises(BackupError, match="regular database file"):
        backup_database(tmp_path / "missing.sqlite3", tmp_path / "backup.sqlite3")

    source = tmp_path / "not-a-db.sqlite3"
    source.write_text("not sqlite", encoding="utf-8")
    with pytest.raises(BackupError):
        backup_database(source, tmp_path / "backup.sqlite3")


def test_backup_rejects_same_source_and_destination(tmp_path):
    source = tmp_path / "source.sqlite3"
    _database(source)

    with pytest.raises(BackupError, match="different files"):
        backup_database(source, source)


def test_backup_file_permissions_are_restricted(tmp_path):
    source = tmp_path / "source.sqlite3"
    destination = tmp_path / "backup.sqlite3"
    _database(source)

    backup_database(source, destination)

    assert destination.stat().st_mode & 0o777 == 0o600



def test_restore_drill_restores_verified_backup_to_new_path(tmp_path):
    source = tmp_path / "source.sqlite3"
    backup = tmp_path / "backup.sqlite3"
    restored = tmp_path / "restored.sqlite3"
    _database(source)
    with sqlite3.connect(source) as db:
        db.execute("INSERT INTO records(value) VALUES ('second-record')")

    backup_database(source, backup)
    result = restore_database(backup, restored)

    assert result == restored
    with sqlite3.connect(restored) as db:
        assert db.execute(
            "SELECT value FROM records ORDER BY id"
        ).fetchall() == [("initial",), ("second-record",)]
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_restore_refuses_existing_destination_without_changing_it(tmp_path):
    source = tmp_path / "source.sqlite3"
    destination = tmp_path / "restored.sqlite3"
    _database(source)
    backup = tmp_path / "backup.sqlite3"
    backup_database(source, backup)
    destination.write_text("preserve existing file", encoding="utf-8")

    with pytest.raises(FileExistsError):
        restore_database(backup, destination)

    assert destination.read_text(encoding="utf-8") == "preserve existing file"


def test_restore_rejects_corrupt_backup(tmp_path):
    backup = tmp_path / "corrupt.sqlite3"
    backup.write_bytes(b"not a SQLite database")

    with pytest.raises(BackupError):
        restore_database(backup, tmp_path / "restored.sqlite3")
