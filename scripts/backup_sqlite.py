#!/usr/bin/env python3
"""Create timestamped SQLite backups and prune only this tool's expired snapshots."""

from __future__ import annotations

import argparse
import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from api_steward.backup import BackupError, backup_database


def prune_backups(directory: Path, prefix: str, retention_days: int, *, now: datetime) -> list[Path]:
    """Delete expired regular snapshots matching this exact prefix and filename pattern."""
    if retention_days < 1:
        raise ValueError("retention_days must be at least 1")
    if not directory.is_dir():
        raise ValueError("backup directory must already exist")
    pattern = re.compile(rf"^{re.escape(prefix)}-\d{{8}}T\d{{6}}Z\.sqlite3$")
    cutoff = now - timedelta(days=retention_days)
    removed: list[Path] = []
    for candidate in directory.iterdir():
        if candidate.is_symlink() or not candidate.is_file() or not pattern.fullmatch(candidate.name):
            continue
        timestamp_text = candidate.name[len(prefix) + 1 : -len(".sqlite3")]
        try:
            created = datetime.strptime(timestamp_text, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        except ValueError:
            continue
        if created < cutoff:
            candidate.unlink()
            removed.append(candidate)
    return removed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Live SQLite database path")
    parser.add_argument("backup_directory", type=Path, help="Existing directory outside the DB volume")
    parser.add_argument("--prefix", default="api-steward", help="Snapshot filename prefix")
    parser.add_argument("--retention-days", type=int, default=30)
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", args.prefix):
        parser.error("--prefix may contain only letters, numbers, dot, underscore and hyphen")
    if args.retention_days < 1 or args.retention_days > 3650:
        parser.error("--retention-days must be between 1 and 3650")
    if not args.backup_directory.is_dir():
        parser.error("backup directory must already exist")

    now = datetime.now(UTC)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    destination = args.backup_directory / f"{args.prefix}-{stamp}.sqlite3"
    try:
        backup_database(args.source, destination)
        removed = prune_backups(args.backup_directory, args.prefix, args.retention_days, now=now)
    except (BackupError, OSError, ValueError) as exc:
        print(f"Backup/retention failed: {exc}", file=sys.stderr)
        return 1
    print(f"Verified backup: {destination}")
    print(f"Expired snapshots removed: {len(removed)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
