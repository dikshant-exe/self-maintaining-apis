#!/usr/bin/env python3
"""Rotate one service-ingestion token in a local dotenv file.

The updated dotenv file is written atomically with owner-only permissions.
The new token is printed once so it can be installed in the corresponding
OpenTelemetry Collector secret/configuration before the service is restarted.
"""
from __future__ import annotations  # noqa: I001

import argparse
import json
import os
import re
import secrets
import tempfile
from pathlib import Path
from typing import Any


ENV_KEY = "API_STEWARD_SERVICE_INGEST_TOKENS"
SERVICE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate service key in {ENV_KEY}: {key}")
        result[key] = value
    return result


def rotate_token(env_file: str | Path, service: str) -> str:
    if not SERVICE_PATTERN.fullmatch(service):
        raise ValueError("service name must use 1-128 letters, digits, dots, underscores or hyphens")

    path = Path(env_file).expanduser()
    if path.is_symlink() or not path.is_file():
        raise ValueError("dotenv path must be an existing regular file, not a symlink")

    original = path.read_text(encoding="utf-8")
    lines = original.splitlines()
    matches = [i for i, line in enumerate(lines) if line.startswith(f"{ENV_KEY}=")]
    if len(matches) > 1:
        raise ValueError(f"dotenv file contains multiple {ENV_KEY} entries")

    mapping: dict[str, Any] = {}
    index = matches[0] if matches else len(lines)
    if matches:
        raw = lines[index].split("=", 1)[1].strip()
        if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in {"'", '"'}:
            raw = raw[1:-1]
        try:
            parsed = json.loads(raw, object_pairs_hook=_reject_duplicate_keys)
        except (json.JSONDecodeError, ValueError) as exc:
            raise ValueError(f"{ENV_KEY} must contain a valid JSON object: {exc}") from exc
        if not isinstance(parsed, dict) or any(
            not isinstance(key, str) or not isinstance(value, str) or not value
            for key, value in parsed.items()
        ):
            raise ValueError(f"{ENV_KEY} must map service names to non-empty token strings")
        mapping = parsed

    token = secrets.token_urlsafe(32)
    mapping[service] = token
    serialized = f"{ENV_KEY}='{json.dumps(mapping, separators=(',', ':'), sort_keys=True)}'"
    if matches:
        lines[index] = serialized
    else:
        lines.append(serialized)
    updated = "\n".join(lines) + ("\n" if original.endswith("\n") or not original else "")

    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temporary = Path(temporary_name)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(updated)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        return token
    finally:
        temporary.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("service", help="Exact service.name credential to rotate")
    parser.add_argument("--env-file", default=".env", help="Local dotenv file (default: .env)")
    args = parser.parse_args()
    try:
        token = rotate_token(args.env_file, args.service)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(f"New token for {args.service}: {token}")
    print("Install this token in that service's Collector secret/config, then restart the API and Collector.")
    print("The old token remains valid until the API process reloads the updated token map.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
