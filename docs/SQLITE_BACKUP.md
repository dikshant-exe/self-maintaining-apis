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

Do not treat a successful backup as a completed disaster-recovery plan. Keep backups outside the database volume and test restore procedures for the actual deployment environment. API Steward does not yet ship an automated restore command or a scheduled backup service.

## Restore status

A restore drill is still a release gate. Before restoring any copy, stop the application and all processes that can open the database, preserve the current database and its sidecar files, and validate the candidate backup. Do not replace a live database or copy only the main database file while WAL mode is active. Document and rehearse the exact restore sequence for the target deployment before relying on it operationally.
