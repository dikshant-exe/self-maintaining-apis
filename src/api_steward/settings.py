from __future__ import annotations

import json
import math
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


def _environment_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be a boolean value")


def _load_service_ingest_tokens() -> dict[str, str]:
    raw = os.getenv("API_STEWARD_SERVICE_INGEST_TOKENS", "{}")
    try:
        parsed: Any = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("API_STEWARD_SERVICE_INGEST_TOKENS must be a JSON object") from exc
    if not isinstance(parsed, dict):
        raise ValueError("API_STEWARD_SERVICE_INGEST_TOKENS must be a JSON object")

    tokens: dict[str, str] = {}
    for service, token in parsed.items():
        if not isinstance(service, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", service):
            raise ValueError("ingest token service names must be valid service identifiers")
        if not isinstance(token, str) or len(token) < 32 or not token.isascii():
            raise ValueError("each ingest token must contain at least 32 ASCII characters")
        tokens[service] = token

    if len(set(tokens.values())) != len(tokens):
        raise ValueError("each service must use a unique ingest token")
    return tokens


@dataclass(frozen=True)
class Settings:
    database_path: str = os.getenv("API_STEWARD_DB", ".data/api-steward.sqlite3")
    detection_window_seconds: int = int(os.getenv("DETECTION_WINDOW_SECONDS", "300"))
    minimum_samples: int = int(os.getenv("MINIMUM_SAMPLES", "10"))
    error_rate_threshold: float = float(os.getenv("ERROR_RATE_THRESHOLD", "0.20"))
    p95_latency_threshold_ms: float = float(os.getenv("P95_LATENCY_THRESHOLD_MS", "1000"))
    availability_slo: float = float(os.getenv("AVAILABILITY_SLO", "0.999"))
    slo_window_days: int = int(os.getenv("SLO_WINDOW_DAYS", "30"))
    max_otlp_body_bytes: int = int(os.getenv("MAX_OTLP_BODY_BYTES", "2097152"))
    ingest_auth_required: bool = field(
        default_factory=lambda: _environment_bool("API_STEWARD_INGEST_AUTH_REQUIRED", True)
    )
    service_ingest_tokens: dict[str, str] = field(default_factory=_load_service_ingest_tokens)
    operator_access_token: str = field(
        default_factory=lambda: os.getenv("API_STEWARD_OPERATOR_ACCESS_TOKEN", "").strip()
    )
    bootstrap_admin_username: str = field(
        default_factory=lambda: os.getenv("API_STEWARD_BOOTSTRAP_ADMIN_USERNAME", "").strip()
    )
    bootstrap_admin_password: str = field(
        default_factory=lambda: os.getenv("API_STEWARD_BOOTSTRAP_ADMIN_PASSWORD", "")
    )
    operator_cookie_secure: bool = field(
        default_factory=lambda: _environment_bool("API_STEWARD_COOKIE_SECURE", False)
    )
    operator_session_ttl_seconds: int = int(
        os.getenv("API_STEWARD_OPERATOR_SESSION_TTL_SECONDS", "28800")
    )
    operator_login_max_failures: int = int(
        os.getenv("API_STEWARD_OPERATOR_LOGIN_MAX_FAILURES", "8")
    )
    operator_login_window_seconds: int = int(
        os.getenv("API_STEWARD_OPERATOR_LOGIN_WINDOW_SECONDS", "900")
    )
    max_ingest_requests_per_minute: int = int(os.getenv("API_STEWARD_MAX_INGEST_REQUESTS_PER_MINUTE", "120"))
    max_ingest_events_per_minute: int = int(os.getenv("API_STEWARD_MAX_INGEST_EVENTS_PER_MINUTE", "6000"))
    max_routes_per_service: int = int(os.getenv("API_STEWARD_MAX_ROUTES_PER_SERVICE", "500"))
    event_retention_days: int = int(os.getenv("API_STEWARD_EVENT_RETENTION_DAYS", "30"))
    resolved_incident_retention_days: int = int(
        os.getenv("API_STEWARD_RESOLVED_INCIDENT_RETENTION_DAYS", "90")
    )
    dry_run_retention_days: int = int(os.getenv("API_STEWARD_DRY_RUN_RETENTION_DAYS", "180"))
    retention_cleanup_interval_seconds: int = int(
        os.getenv("API_STEWARD_RETENTION_CLEANUP_INTERVAL_SECONDS", "3600")
    )

    def __post_init__(self) -> None:
        if self.detection_window_seconds < 1:
            raise ValueError("DETECTION_WINDOW_SECONDS must be at least 1")
        if self.minimum_samples < 1:
            raise ValueError("MINIMUM_SAMPLES must be at least 1")
        if not 0 < self.error_rate_threshold <= 1:
            raise ValueError("ERROR_RATE_THRESHOLD must be greater than 0 and at most 1")
        if not math.isfinite(self.p95_latency_threshold_ms) or self.p95_latency_threshold_ms <= 0:
            raise ValueError("P95_LATENCY_THRESHOLD_MS must be a finite positive number")
        if not 0 < self.availability_slo < 1:
            raise ValueError("AVAILABILITY_SLO must be between 0 and 1, exclusive")
        if not 1 <= self.slo_window_days <= 90:
            raise ValueError("SLO_WINDOW_DAYS must be between 1 and 90")
        if not 1024 <= self.max_otlp_body_bytes <= 50 * 1024 * 1024:
            raise ValueError("MAX_OTLP_BODY_BYTES must be between 1 KiB and 50 MiB")
        if self.operator_access_token and (
            len(self.operator_access_token) < 32 or not self.operator_access_token.isascii()
        ):
            raise ValueError(
                "API_STEWARD_OPERATOR_ACCESS_TOKEN must contain at least 32 ASCII characters"
            )
        if bool(self.bootstrap_admin_username) != bool(self.bootstrap_admin_password):
            raise ValueError(
                "API_STEWARD_BOOTSTRAP_ADMIN_USERNAME and API_STEWARD_BOOTSTRAP_ADMIN_PASSWORD must be set together"
            )
        if self.bootstrap_admin_username and not re.fullmatch(
            r"[A-Za-z0-9_.-]{3,64}", self.bootstrap_admin_username
        ):
            raise ValueError("API_STEWARD_BOOTSTRAP_ADMIN_USERNAME must be 3-64 valid identifier characters")
        if self.bootstrap_admin_password and (
            not 12 <= len(self.bootstrap_admin_password) <= 1024
        ):
            raise ValueError("API_STEWARD_BOOTSTRAP_ADMIN_PASSWORD must be 12-1024 characters")
        if not 300 <= self.operator_session_ttl_seconds <= 86400:
            raise ValueError("API_STEWARD_OPERATOR_SESSION_TTL_SECONDS must be between 300 and 86400")
        if not 1 <= self.operator_login_max_failures <= 100:
            raise ValueError("API_STEWARD_OPERATOR_LOGIN_MAX_FAILURES must be between 1 and 100")
        if not 60 <= self.operator_login_window_seconds <= 86400:
            raise ValueError("API_STEWARD_OPERATOR_LOGIN_WINDOW_SECONDS must be between 60 and 86400")
        if not 1 <= self.max_ingest_requests_per_minute <= 100_000:
            raise ValueError("API_STEWARD_MAX_INGEST_REQUESTS_PER_MINUTE must be between 1 and 100000")
        if not 1 <= self.max_ingest_events_per_minute <= 1_000_000:
            raise ValueError("API_STEWARD_MAX_INGEST_EVENTS_PER_MINUTE must be between 1 and 1000000")
        if not 1 <= self.max_routes_per_service <= 50_000:
            raise ValueError("API_STEWARD_MAX_ROUTES_PER_SERVICE must be between 1 and 50000")
        if not 1 <= self.event_retention_days <= 3650:
            raise ValueError("API_STEWARD_EVENT_RETENTION_DAYS must be between 1 and 3650")
        if self.event_retention_days < self.slo_window_days:
            raise ValueError("API_STEWARD_EVENT_RETENTION_DAYS must be at least SLO_WINDOW_DAYS")
        if not 1 <= self.resolved_incident_retention_days <= 3650:
            raise ValueError("API_STEWARD_RESOLVED_INCIDENT_RETENTION_DAYS must be between 1 and 3650")
        if not 1 <= self.dry_run_retention_days <= 3650:
            raise ValueError("API_STEWARD_DRY_RUN_RETENTION_DAYS must be between 1 and 3650")
        if not 60 <= self.retention_cleanup_interval_seconds <= 86400:
            raise ValueError("API_STEWARD_RETENTION_CLEANUP_INTERVAL_SECONDS must be between 60 and 86400")
        for service, token in self.service_ingest_tokens.items():
            if not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", service):
                raise ValueError("ingest token service names must be valid service identifiers")
            if len(token) < 32 or not token.isascii():
                raise ValueError("each ingest token must contain at least 32 ASCII characters")
        if len(set(self.service_ingest_tokens.values())) != len(self.service_ingest_tokens):
            raise ValueError("each service must use a unique ingest token")
        if self.operator_access_token and self.operator_access_token in self.service_ingest_tokens.values():
            raise ValueError("operator access token must be distinct from all service-ingestion tokens")

    def ensure_data_directory(self) -> None:
        Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)


settings = Settings()
