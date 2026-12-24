from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

HttpMethod = Literal["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE"]


class RequestEvent(BaseModel):
    """Normalized request metadata. Bodies, credentials and arbitrary attributes are excluded."""

    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(min_length=1, max_length=256)
    service: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.-]+$")
    route: str = Field(min_length=1, max_length=256)
    method: HttpMethod
    status_code: int = Field(ge=100, le=599)
    latency_ms: float = Field(ge=0, le=600_000, allow_inf_nan=False)
    observed_at: datetime

    @field_validator("route")
    @classmethod
    def require_normalized_route(cls, value: str) -> str:
        if not value.startswith("/"):
            raise ValueError("route must be a normalized path template beginning with '/'")
        if "?" in value or "#" in value or "\\" in value:
            raise ValueError("route must not contain a query, fragment or backslash")
        if any(ord(character) < 32 or ord(character) == 127 for character in value):
            raise ValueError("route contains a control character")
        return value

    @field_validator("observed_at")
    @classmethod
    def require_plausible_timezone_aware_timestamp(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("observed_at must include a timezone")
        normalized = value.astimezone(timezone.utc)
        now = datetime.now(timezone.utc)
        if normalized > now + timedelta(minutes=2):
            raise ValueError("observed_at is too far in the future")
        if normalized < now - timedelta(days=30):
            raise ValueError("observed_at is older than the accepted ingestion window")
        return normalized


class EventBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    events: list[RequestEvent] = Field(min_length=1, max_length=500)


class EventAccepted(BaseModel):
    accepted: bool
    duplicate: bool
    event_id: str
    active_incidents: int


class EventBatchAccepted(BaseModel):
    accepted: int
    duplicates: int
    rejected: int = 0
    active_incidents: int


class ServiceStatus(BaseModel):
    service: str
    health: Literal["healthy", "degraded", "insufficient_data"]
    sample_count: int
    error_rate_5xx: float | None
    p95_latency_ms: float | None
    active_incidents: int


class IncidentOut(BaseModel):
    id: int
    service: str
    kind: str
    severity: str
    status: str
    title: str
    details: dict[str, Any]
    opened_at: datetime
    last_seen_at: datetime
    resolved_at: datetime | None


class RecommendationOut(BaseModel):
    incident_id: int
    mode: Literal["recommendation_only"] = "recommendation_only"
    recommendation: str
    prohibited_automatic_actions: list[str]



class DependencySpan(BaseModel):
    """Redacted outbound dependency evidence extracted from an OTLP CLIENT span."""

    model_config = ConfigDict(extra="forbid")

    trace_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    span_id: str = Field(pattern=r"^[0-9a-f]{16}$")
    parent_span_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{16}$")
    source_service: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.-]+$")
    dependency: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$")
    dependency_type: Literal["http", "database", "rpc", "messaging", "service"]
    operation: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    status_code: int | None = Field(default=None, ge=100, le=599)
    is_error: bool
    latency_ms: float = Field(ge=0, le=600_000, allow_inf_nan=False)
    observed_at: datetime

    @field_validator("observed_at")
    @classmethod
    def require_timezone_aware_observation(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("observed_at must include a timezone")
        normalized = value.astimezone(timezone.utc)
        if normalized > datetime.now(timezone.utc) + timedelta(minutes=2):
            raise ValueError("observed_at is too far in the future")
        return normalized



class OperatorLogin(BaseModel):
    """Legacy shared secret or account credentials for an HttpOnly browser session."""

    model_config = ConfigDict(extra="forbid")

    access_token: str | None = Field(default=None, min_length=32, max_length=1024)
    username: str | None = Field(default=None, min_length=3, max_length=64)
    password: str | None = Field(default=None, min_length=12, max_length=1024)

    @model_validator(mode="after")
    def require_one_credential_mode(self) -> OperatorLogin:
        legacy = self.access_token is not None
        account = self.username is not None and self.password is not None
        if legacy == account or (self.username is None) != (self.password is None):
            raise ValueError("provide either access_token or both username and password")
        return self


class OperatorUserCreate(BaseModel):
    """Administrator-created account; plaintext password is never persisted."""

    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = Field(min_length=12, max_length=1024)
    role: Literal["admin", "operator", "viewer"] = "operator"


class OperatorUserUpdate(BaseModel):
    """Partial administrator update to an existing account."""

    model_config = ConfigDict(extra="forbid")

    role: Literal["admin", "operator", "viewer"] | None = None
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=12, max_length=1024)

    @model_validator(mode="after")
    def require_at_least_one_change(self) -> OperatorUserUpdate:
        if self.role is None and self.is_active is None and self.password is None:
            raise ValueError("at least one account field must be supplied")
        return self
