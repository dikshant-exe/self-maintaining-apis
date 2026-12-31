# SQLite backup operations

API Steward uses SQLite for its single-node/self-hosted prototype. The project now includes a verified online-backup helper:

```bash
python -m api_steward.backup ./data/api-steward.sqlite3 ./backups/api-steward-$(date +%Y%m%d-%H%M%S).sqlite3
```

The destination directory must already exist. The command:

- Uses SQLite's online backup API, so committed data in a live WAL database is included.
- Opens the source read-only.
- Writes a temporary backup in the destination directory, checks it with `PRAGMA integrity_check`, then publishes it atomically.
- Creates the backup with owner-only file permissions where the platform supports POSIX permissions.
- Refuses to replace an existing destination by default. Use `--overwrite` only when replacement is intentional.

Do not treat a successful backup as a completed disaster-recovery plan. Keep backups outside the database volume and test restore procedures for the actual deployment environment. API Steward provides a restore-to-new-path command, but it does not automatically replace the active database or schedule backups.

## Restore to a new database path

Restore a candidate backup to a separate path first:

```bash
python -m api_steward.backup --restore ./backups/api-steward-20261225.sqlite3 ./data/api-steward-restored.sqlite3
```

The restore command verifies the source backup, copies it through SQLite's backup API, checks the restored database with `PRAGMA integrity_check`, and refuses to overwrite an existing destination. It does not replace the active database.

For an operational cutover, validate the restored database and application configuration first. Then stop the application and every process that can open the database, preserve the active database and its `-wal`/`-shm` sidecars, and perform a deployment-specific swap with a rollback path. Never replace a live database or copy only the main database file while WAL mode is active.

Automated restore-to-new-path and round-trip integrity tests are covered in CI. A production-like stop/swap/rollback drill, backup scheduling, off-host retention and recovery-time measurement remain release gates. See [RECOVERY_DRILL.md](RECOVERY_DRILL.md) for a non-destructive rehearsal procedure and the evidence required before a deployment-specific cutover.


## Live database CI verification
The Compose CI job also backs up the running API Steward database, restores the backup to a separate path inside the container, and verifies integrity, schema version and retained event records. This exercises the online backup path against a live WAL-mode database. It deliberately does not swap the restored file into the active data path; a deployment-specific stop/swap/rollback drill remains necessary.

## Scheduled snapshots and bounded local retention

A host scheduler can run the included helper once per day. The backup directory must exist and should be on storage separate from the active database volume:

```bash
python scripts/backup_sqlite.py /var/lib/api-steward/api-steward.sqlite3 /mnt/backups/api-steward --retention-days 30
```

Example host crontab entry (adjust paths and service account for the deployment):

```cron
15 2 * * * cd /opt/api-steward && /opt/api-steward/.venv/bin/python scripts/backup_sqlite.py /var/lib/api-steward/api-steward.sqlite3 /mnt/backups/api-steward --retention-days 30 >> /var/log/api-steward-backup.log 2>&1
```

The helper creates a UTC timestamped snapshot, verifies it using the online backup routine, then prunes only expired regular files matching its exact prefix and timestamp format. It ignores symlinks, unrelated files and malformed names. Retention defaults to 30 days and is configurable. The scheduler itself is deliberately deployment-managed: configure monitoring for non-zero exit status, protect the backup destination, and copy snapshots off-host for disaster recovery. A local retention policy is not an off-site backup guarantee.
