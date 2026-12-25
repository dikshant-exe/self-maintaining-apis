#!/usr/bin/env python3
"""Exercise the online SQLite backup and restore against the live Compose database."""

from __future__ import annotations  # noqa: I001

import subprocess


BACKUP_PATH = "/tmp/api-steward-ci-backup.sqlite3"
RESTORE_PATH = "/tmp/api-steward-ci-restored.sqlite3"


def run(*command: str) -> None:
    subprocess.run(command, check=True, timeout=60)


def main() -> int:
    run(
        "docker", "compose", "exec", "-T", "api-steward",
        "python", "-m", "api_steward.backup",
        "/data/api-steward.sqlite3", BACKUP_PATH,
    )
    run(
        "docker", "compose", "exec", "-T", "api-steward",
        "python", "-m", "api_steward.backup",
        "--restore", BACKUP_PATH, RESTORE_PATH,
    )
    verification = (
        "import sqlite3; "
        f"db=sqlite3.connect('file:{RESTORE_PATH}?mode=ro', uri=True); "
        "integrity=db.execute('PRAGMA integrity_check').fetchone()[0]; "
        "version=db.execute('PRAGMA user_version').fetchone()[0]; "
        "events=db.execute('SELECT COUNT(*) FROM events').fetchone()[0]; "
        "assert integrity == 'ok', integrity; "
        "assert version == 7, version; "
        "assert events >= 10, events; "
        "print(f'Live database backup/restore verified: schema v{version}, {events} events, integrity={integrity}')"
    )
    run("docker", "compose", "exec", "-T", "api-steward", "python", "-c", verification)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
