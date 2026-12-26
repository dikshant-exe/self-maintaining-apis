from __future__ import annotations

import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path


class BackupError(RuntimeError):
    """Raised when a SQLite database backup cannot be completed safely."""


def backup_database(
    source_path: str | Path,
    destination_path: str | Path,
    *,
    overwrite: bool = False,
) -> Path:
    """Create a consistent, integrity-checked SQLite backup.

    The SQLite backup API is used so committed WAL data is included. The
    completed temporary file is published atomically in the destination
    directory. Existing destinations are never replaced unless overwrite=True.
    """
    source = Path(source_path).expanduser()
    destination = Path(destination_path).expanduser()

    if source.is_symlink() or not source.is_file():
        raise BackupError("source must be an existing regular database file")
    if destination.is_symlink():
        raise BackupError("destination must not be a symbolic link")
    if source.resolve() == destination.resolve(strict=False):
        raise BackupError("source and destination must be different files")
    if not destination.parent.is_dir():
        raise BackupError("destination directory must already exist")
    if destination.exists() and not overwrite:
        raise FileExistsError(destination)

    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.",
        suffix=".tmp",
        dir=destination.parent,
    )
    os.close(descriptor)
    temporary = Path(temporary_name)

    try:
        os.chmod(temporary, 0o600)
        source_uri = source.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(source_uri, uri=True, timeout=10)) as source_db:
            with closing(sqlite3.connect(temporary, timeout=10)) as backup_db:
                source_db.backup(backup_db, pages=256, sleep=0.05)

        with closing(sqlite3.connect(temporary.resolve().as_uri() + "?mode=ro", uri=True)) as check_db:
            result = check_db.execute("PRAGMA integrity_check").fetchone()
        if result is None or result[0] != "ok":
            raise BackupError(f"backup integrity check failed: {result[0] if result else 'no result'}")

        if overwrite:
            os.replace(temporary, destination)
        else:
            # link() is atomic and fails if another process created the target
            # after the initial existence check; unlike replace(), it cannot
            # silently overwrite that file.
            os.link(temporary, destination)
            temporary.unlink()
        return destination
    except FileExistsError:
        raise
    except (OSError, sqlite3.Error) as exc:
        raise BackupError(f"SQLite backup failed: {exc}") from exc
    finally:
        temporary.unlink(missing_ok=True)
        Path(f"{temporary}-journal").unlink(missing_ok=True)
        Path(f"{temporary}-wal").unlink(missing_ok=True)
        Path(f"{temporary}-shm").unlink(missing_ok=True)


def restore_database(
    backup_path: str | Path,
    destination_path: str | Path,
) -> Path:
    """Restore a verified backup to a new path without replacing a live database.

    The destination must not exist. Operators can validate the restored file,
    stop the application, and perform a separately controlled database swap.
    """
    source = Path(backup_path).expanduser()
    destination = Path(destination_path).expanduser()

    if source.is_symlink() or not source.is_file():
        raise BackupError("backup must be an existing regular file")
    if destination.is_symlink():
        raise BackupError("restore destination must not be a symbolic link")
    if source.resolve() == destination.resolve(strict=False):
        raise BackupError("backup and restore destination must be different files")
    if not destination.parent.is_dir():
        raise BackupError("restore destination directory must already exist")
    if destination.exists():
        raise FileExistsError(destination)

    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.",
        suffix=".restore",
        dir=destination.parent,
    )
    os.close(descriptor)
    temporary = Path(temporary_name)

    try:
        os.chmod(temporary, 0o600)
        source_uri = source.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(source_uri, uri=True, timeout=10)) as source_db:
            integrity = source_db.execute("PRAGMA integrity_check").fetchone()
            if integrity is None or integrity[0] != "ok":
                raise BackupError(
                    f"source backup integrity check failed: "
                    f"{integrity[0] if integrity else 'no result'}"
                )
            with closing(sqlite3.connect(temporary, timeout=10)) as restored_db:
                source_db.backup(restored_db, pages=256, sleep=0.05)

        with closing(
            sqlite3.connect(temporary.resolve().as_uri() + "?mode=ro", uri=True)
        ) as check_db:
            result = check_db.execute("PRAGMA integrity_check").fetchone()
        if result is None or result[0] != "ok":
            raise BackupError(
                f"restored database integrity check failed: "
                f"{result[0] if result else 'no result'}"
            )

        # Atomic and no-clobber: a concurrent destination creation fails.
        os.link(temporary, destination)
        temporary.unlink()
        return destination
    except FileExistsError:
        raise
    except (OSError, sqlite3.Error) as exc:
        raise BackupError(f"SQLite restore failed: {exc}") from exc
    finally:
        temporary.unlink(missing_ok=True)
        Path(f"{temporary}-journal").unlink(missing_ok=True)
        Path(f"{temporary}-wal").unlink(missing_ok=True)
        Path(f"{temporary}-shm").unlink(missing_ok=True)


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Create a verified SQLite online backup.")
    parser.add_argument("source", help="Path to the live SQLite database")
    parser.add_argument("destination", help="New backup file path")
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Replace an existing regular backup file",
    )
    parser.add_argument(
        "--restore",
        action="store_true",
        help="Restore a backup to a new database path",
    )
    arguments = parser.parse_args()
    try:
        if arguments.restore and arguments.overwrite:
            parser.error("--restore cannot be combined with --overwrite")
        if arguments.restore:
            created = restore_database(arguments.source, arguments.destination)
        else:
            created = backup_database(
                arguments.source,
                arguments.destination,
                overwrite=arguments.overwrite,
            )
    except (BackupError, FileExistsError) as exc:
        parser.error(str(exc))
    operation = "Restored database" if arguments.restore else "Verified SQLite backup created"
    print(f"{operation}: {created}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
