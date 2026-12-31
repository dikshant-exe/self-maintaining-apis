# Database recovery rehearsal

This runbook defines a safe, non-destructive rehearsal for the current single-node SQLite deployment. It does **not** automate a production database swap. The restore command intentionally refuses to overwrite an existing destination.

## What this rehearsal proves

- A backup can be created from the live SQLite database using the online backup API.
- The backup and restored copy pass SQLite integrity checks.
- The restored copy retains the expected schema version and representative records.
- The operator can identify the active database path and preserve the original files before any separately approved cutover.

It does not prove host-level disaster recovery, off-host backup availability, application compatibility with every historical schema, recovery-time objectives, or a production stop/swap/rollback.

## Prerequisites

- A tested, version-controlled deployment configuration and the exact application version intended for recovery.
- A maintenance window and an operator authorized to stop the application.
- A backup destination on storage separate from the active database volume, with sufficient free space and restrictive permissions.
- A verified recent backup plus a second copy stored off-host.
- A documented way to restore the application configuration and secrets independently of the database.
- A record of the current database path, service name, schema version and deployment revision.

Do not put database backups, credentials or raw production telemetry in the Git repository or CI artifacts.

## Phase 1 — Capture a backup without stopping the service

Create the backup directory with owner-only access and confirm it is on separate storage. For example:

```bash
install -d -m 700 /mnt/backups/api-steward
python scripts/backup_sqlite.py /var/lib/api-steward/api-steward.sqlite3 /mnt/backups/api-steward --retention-days 30
```

Record the exact backup filename and command exit status. Confirm the resulting file is owned by the expected service/operator account and is not readable by other users. Copy it to the approved off-host backup location using the deployment's secure transfer process.

## Phase 2 — Restore to a separate candidate path

Choose a new, empty directory on a filesystem with sufficient space. Do not point the restore command at the active database path.

```bash
install -d -m 700 /var/lib/api-steward/recovery-candidate
python -m api_steward.backup --restore /mnt/backups/api-steward/REPLACE_WITH_BACKUP.sqlite3 /var/lib/api-steward/recovery-candidate/recovered.sqlite3
python -c "import sqlite3; c=sqlite3.connect('file:/var/lib/api-steward/recovery-candidate/recovered.sqlite3?mode=ro', uri=True); print(c.execute('PRAGMA integrity_check').fetchone()); print(c.execute('PRAGMA user_version').fetchone()); c.close()"
```

Replace the placeholder with the exact backup filename. Confirm integrity is `ok` and record the schema version. Use the application's supported migration and startup checks for the recovered copy in an isolated environment; do not point a second application instance at the live database.

Compare expected record counts and a small set of non-sensitive identifiers against the backup-time operational record. Avoid printing customer payloads or secrets.

## Phase 3 — Rehearse rollback planning (no live swap)

Before any real cutover, write down and peer-review:

1. The exact service stop command and how to verify all processes have closed the database.
2. The active database path and the associated `-wal` and `-shm` sidecars.
3. The filesystem-level snapshot or rename procedure that preserves the original database and sidecars together.
4. The candidate database path and ownership/permissions required by the service.
5. The exact application version and migration behavior expected against the candidate.
6. The health/readiness checks and telemetry checks required before declaring recovery complete.
7. The rollback procedure that restores the original database and sidecars as a consistent set, then restarts the prior application version.
8. The person authorized to abort and the maximum acceptable outage.

Do not copy only the main SQLite file while WAL mode is active. Never replace a database while the application or another process can still write to it. Do not delete the original database, sidecars or last known-good backup as part of the rehearsal.

## Phase 4 — Record evidence

Record the date, operator, application revision, schema version, backup filename, backup/restore exit statuses, integrity results, record-count comparison, elapsed time and any deviations. Keep logs free of credentials and sensitive event content.

A rehearsal is **not passed** if the backup cannot be restored, integrity is not `ok`, expected records are missing, permissions are unsafe, or the rollback plan has not been reviewed.

## Current automation boundary

CI currently tests a live WAL-mode backup and restore-to-new-path inside the Compose stack, including integrity, schema version and retained event checks. Unit tests cover backup/restore safety and timestamped retention pruning. The repository does not yet automate a host-volume stop/swap/rollback drill, off-host replication, backup monitoring or measured recovery-time objectives. Mark those release gates complete only after an operator has performed and recorded the deployment-specific rehearsal.
