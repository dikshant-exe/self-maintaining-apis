from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from api_steward.auth_security import hash_password, verify_password
from api_steward.detector import Detector
from api_steward.models import (
    DependencySpan,
    EventAccepted,
    EventBatch,
    EventBatchAccepted,
    IncidentOut,
    OperatorLogin,
    OperatorUserCreate,
    OperatorUserUpdate,
    RecommendationOut,
    RequestEvent,
    ServiceStatus,
)
from api_steward.otlp import parse_otlp_traces
from api_steward.policy import ALLOWED_SIMULATIONS, PolicyDenied, evaluate_simulation
from api_steward.settings import settings
from api_steward.store import (
    IdempotencyConflict,
    IncidentNotOpen,
    RouteCardinalityExceeded,
    Store,
)

settings.ensure_data_directory()
store = Store(settings.database_path)
if settings.bootstrap_admin_username and settings.bootstrap_admin_password:
    store.ensure_bootstrap_admin(
        settings.bootstrap_admin_username,
        hash_password(settings.bootstrap_admin_password),
        datetime.now(timezone.utc),
    )
detector = Detector(store, settings)
logger = logging.getLogger("api_steward.retention")


async def _run_retention_cleanup() -> dict[str, int | str]:
    return await asyncio.to_thread(
        store.cleanup_retention,
        now=datetime.now(timezone.utc),
        event_retention_days=settings.event_retention_days,
        resolved_incident_retention_days=settings.resolved_incident_retention_days,
        dry_run_retention_days=settings.dry_run_retention_days,
    )


async def _retention_loop() -> None:
    while True:
        await asyncio.sleep(settings.retention_cleanup_interval_seconds)
        try:
            counts = await _run_retention_cleanup()
            if any(value for value in counts.values()):
                logger.info("Retention cleanup removed expired records: %s", counts)
        except Exception:
            logger.exception("Retention cleanup failed; the next scheduled attempt will retry")


@asynccontextmanager
async def app_lifespan(_: FastAPI) -> AsyncIterator[None]:
    try:
        counts = await _run_retention_cleanup()
        if any(value for value in counts.values()):
            logger.info("Startup retention cleanup removed expired records: %s", counts)
    except Exception:
        logger.exception("Startup retention cleanup failed; background cleanup will retry")

    cleanup_task = asyncio.create_task(_retention_loop(), name="api-steward-retention")
    try:
        yield
    finally:
        cleanup_task.cancel()
        try:
            await cleanup_task
        except asyncio.CancelledError:
            pass


app = FastAPI(
    title="API Steward",
    summary="A policy-governed API reliability engine",
    version="0.7.0",
    lifespan=app_lifespan,
    description=(
        "OpenTelemetry-compatible trace ingestion, deterministic service signals, "
        "SLO burn calculations, incident evidence and simulated actions. "
        "Live infrastructure changes are not enabled."
    ),
)

allowed_origins = [
    origin.strip()
    for origin in os.getenv("API_STEWARD_CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-CSRF-Token", "Idempotency-Key"],
)

@app.middleware("http")
async def add_security_headers(request: Request, call_next: Any) -> Response:
    """Apply conservative browser protections to API and dashboard responses."""
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if request.url.path.startswith("/v1/") or request.url.path == "/metrics":
        response.headers["Cache-Control"] = "no-store"
    if settings.operator_cookie_secure or request.url.scheme == "https":
        response.headers.setdefault(
            "Strict-Transport-Security",
            "max-age=31536000; includeSubDomains",
        )
    return response




def _authenticated_service(authorization: str | None) -> str | None:
    """Resolve a bearer token to its one configured service identity.

    Token matching uses hmac.compare_digest. No token is stored in the database
    or returned by any configuration endpoint.
    """
    if not settings.ingest_auth_required:
        return None
    if not settings.service_ingest_tokens:
        raise HTTPException(
            status_code=503,
            detail="Ingestion authentication is required but no service tokens are configured",
        )
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=401,
            detail="A valid bearer credential is required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    candidate = authorization[7:].strip()
    if not candidate:
        raise HTTPException(
            status_code=401,
            detail="A valid bearer credential is required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    matched_service: str | None = None
    for service_name, expected_token in settings.service_ingest_tokens.items():
        if hmac.compare_digest(candidate, expected_token):
            matched_service = service_name
    if matched_service is None:
        raise HTTPException(
            status_code=401,
            detail="Invalid ingestion credential",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return matched_service


def _authorize_service(service: str, authenticated_service: str | None) -> None:
    if authenticated_service is not None and authenticated_service != service:
        raise HTTPException(
            status_code=403,
            detail="Credential is not authorized for this service",
        )


OPERATOR_SESSION_COOKIE = "api_steward_session"
ACCOUNT_SESSION_FINGERPRINT = hashlib.sha256(b"api-steward-account-session-v1").hexdigest()
ACCOUNT_LOGIN_RATE_LIMIT_KEY = secrets.token_hex(32)
DUMMY_OPERATOR_PASSWORD_HASH = hash_password("api-steward-invalid-login-dummy-password")


def _operator_session_hash(request: Request) -> str | None:
    session_token = request.cookies.get(OPERATOR_SESSION_COOKIE)
    if not session_token or len(session_token) > 256:
        return None
    return hashlib.sha256(session_token.encode("utf-8")).hexdigest()


def _csrf_token_for_session(session_token: str) -> str:
    csrf_secret = (
        settings.operator_access_token
        or settings.bootstrap_admin_password
        or next(iter(settings.service_ingest_tokens.values()), ACCOUNT_LOGIN_RATE_LIMIT_KEY)
    )
    return hmac.new(
        csrf_secret.encode("utf-8"),
        session_token.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _operator_csrf_token(request: Request) -> str | None:
    session_token = request.cookies.get(OPERATOR_SESSION_COOKIE)
    if not session_token:
        return None
    return _csrf_token_for_session(session_token)


def _active_operator_session(request: Request) -> Any | None:
    session_hash = _operator_session_hash(request)
    if session_hash is None:
        return None
    now = datetime.now(timezone.utc)
    account_session = store.get_operator_session(
        session_hash,
        ACCOUNT_SESSION_FINGERPRINT,
        now,
    )
    if account_session is not None:
        user = store.get_operator_user_by_id(int(account_session["user_id"])) if account_session["user_id"] else None
        if user is None or not bool(user["is_active"]):
            store.revoke_operator_session(session_hash)
            return None
        return {
            "expires_at": account_session["expires_at"],
            "user_id": int(user["id"]),
            "username": user["username"],
            "role": user["role"],
        }
    if not settings.operator_access_token:
        return None
    legacy_fingerprint = hashlib.sha256(settings.operator_access_token.encode("ascii")).hexdigest()
    legacy_session = store.get_operator_session(session_hash, legacy_fingerprint, now)
    if legacy_session is None:
        return None
    return {"expires_at": legacy_session["expires_at"], "user_id": None, "role": "admin", "username": "legacy"}


def require_operator_session(request: Request) -> None:
    """Fail closed for every operator read or control-plane action."""
    if not settings.operator_access_token and not store.list_operator_users(limit=1):
        raise HTTPException(
            status_code=503,
            detail="Operator authentication is not configured; set bootstrap administrator credentials",
        )
    if _active_operator_session(request) is None:
        raise HTTPException(
            status_code=401,
            detail="A valid operator session is required",
            headers={"WWW-Authenticate": "Session"},
        )
    session = _active_operator_session(request)
    if (
        request.method not in {"GET", "HEAD", "OPTIONS"}
        and request.url.path != "/v1/auth/logout"
        and session is not None
        and session["role"] == "viewer"
    ):
        raise HTTPException(status_code=403, detail="Viewer accounts cannot perform control-plane changes")
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        expected_csrf = _operator_csrf_token(request)
        provided_csrf = request.headers.get("x-csrf-token", "")
        if not expected_csrf or not hmac.compare_digest(provided_csrf, expected_csrf):
            raise HTTPException(status_code=403, detail="A valid session-bound CSRF token is required")


def require_admin_session(request: Request) -> None:
    """Restrict account administration to active administrators."""
    require_operator_session(request)
    session = _active_operator_session(request)
    if session is None or session["role"] != "admin":
        raise HTTPException(status_code=403, detail="Administrator role is required")


def _public_operator_user(user: Any) -> dict[str, Any]:
    return {
        "id": int(user["id"]),
        "username": user["username"],
        "role": user["role"],
        "is_active": bool(user["is_active"]),
        "created_at": user["created_at"],
        "updated_at": user["updated_at"],
    }


@app.get("/v1/admin/users", dependencies=[Depends(require_admin_session)])
def list_operator_users() -> list[dict[str, Any]]:
    return [_public_operator_user(user) for user in store.list_operator_users()]


@app.post(
    "/v1/admin/users",
    status_code=201,
    dependencies=[Depends(require_admin_session)],
)
def create_operator_user(payload: OperatorUserCreate) -> dict[str, Any]:
    try:
        user_id = store.create_operator_user(
            payload.username,
            hash_password(payload.password),
            payload.role,
            datetime.now(timezone.utc),
        )
    except Exception as exc:
        # Keep uniqueness and storage errors from exposing SQL details.
        if "UNIQUE constraint failed" in str(exc):
            raise HTTPException(status_code=409, detail="Username is already in use") from exc
        raise
    user = store.get_operator_user_by_id(user_id)
    if user is None:
        raise HTTPException(status_code=500, detail="Created account could not be retrieved")
    return _public_operator_user(user)


@app.patch(
    "/v1/admin/users/{user_id}",
    dependencies=[Depends(require_admin_session)],
)
def update_operator_user(user_id: int, payload: OperatorUserUpdate) -> dict[str, Any]:
    password_hash = hash_password(payload.password) if payload.password is not None else None
    try:
        updated = store.update_operator_user(
            user_id,
            role=payload.role,
            is_active=payload.is_active,
            password_hash=password_hash,
            now=datetime.now(timezone.utc),
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not updated:
        raise HTTPException(status_code=404, detail="Operator account not found")
    user = store.get_operator_user_by_id(user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="Operator account not found")
    return _public_operator_user(user)


@app.post("/v1/auth/login")
def operator_login(
    payload: OperatorLogin,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    """Exchange account credentials (or the temporary shared secret) for a browser session."""
    user_id: int | None = None
    account_user = None
    account_password_hash: str | None = None
    if payload.username is not None and payload.password is not None:
        account_user = store.get_operator_user(payload.username)
        account_password_hash = (
            account_user["password_hash"] if account_user is not None else DUMMY_OPERATOR_PASSWORD_HASH
        )
        session_fingerprint = ACCOUNT_SESSION_FINGERPRINT
        rate_limit_key = (
            settings.operator_access_token
            or settings.bootstrap_admin_password
            or next(iter(settings.service_ingest_tokens.values()), ACCOUNT_LOGIN_RATE_LIMIT_KEY)
        )
    else:
        expected = settings.operator_access_token
        if not expected:
            raise HTTPException(status_code=503, detail="Legacy operator login is not configured")
        session_fingerprint = hashlib.sha256(expected.encode("ascii")).hexdigest()
        rate_limit_key = expected

    client_address = request.client.host if request.client is not None else "unknown"
    client_fingerprint = hmac.new(
        rate_limit_key.encode("utf-8"),
        client_address.encode("utf-8", errors="replace"),
        hashlib.sha256,
    ).hexdigest()

    # Reserve/check the caller's attempt before running PBKDF2. Locked-out
    # clients are rejected without paying the password-hash CPU cost.
    retry_after, attempt_tracked = store.reserve_operator_login_attempt(
        client_fingerprint,
        int(time.time()),
        settings.operator_login_max_failures,
        settings.operator_login_window_seconds,
    )
    if retry_after:
        raise HTTPException(
            status_code=429,
            detail="Too many failed operator logins; retry after the cooldown",
            headers={"Retry-After": str(retry_after)},
        )

    if account_password_hash is not None and payload.password is not None:
        password_valid = verify_password(payload.password, account_password_hash)
        credential_valid = bool(
            account_user is not None and bool(account_user["is_active"]) and password_valid
        )
        user_id = int(account_user["id"]) if credential_valid and account_user is not None else None
    else:
        credential_valid = bool(
            payload.access_token is not None
            and hmac.compare_digest(payload.access_token, settings.operator_access_token)
        )

    if not credential_valid:
        if not attempt_tracked:
            # The fingerprint table is full. Reject unknown failed clients
            # without allocating more rows, while still allowing valid users.
            retry_after = store.consume_operator_login_attempt(
                client_fingerprint,
                int(time.time()),
                settings.operator_login_max_failures,
                settings.operator_login_window_seconds,
                authenticated=False,
            )
            if retry_after:
                raise HTTPException(
                    status_code=429,
                    detail="Too many failed operator logins; retry after the cooldown",
                    headers={"Retry-After": str(retry_after)},
                )
        raise HTTPException(status_code=401, detail="Invalid username or password")

    # A successful login clears any earlier failures for this client.
    store.consume_operator_login_attempt(
        client_fingerprint,
        int(time.time()),
        settings.operator_login_max_failures,
        settings.operator_login_window_seconds,
        authenticated=True,
    )

    now = datetime.now(timezone.utc)
    session_token = secrets.token_urlsafe(32)
    session_hash = hashlib.sha256(session_token.encode("utf-8")).hexdigest()
    expires_at = now + timedelta(seconds=settings.operator_session_ttl_seconds)
    store.create_operator_session(
        session_hash,
        session_fingerprint,
        now,
        expires_at,
        user_id=user_id,
    )
    response.set_cookie(
        key=OPERATOR_SESSION_COOKIE,
        value=session_token,
        max_age=settings.operator_session_ttl_seconds,
        httponly=True,
        secure=settings.operator_cookie_secure or request.url.scheme == "https",
        samesite="strict",
        path="/",
    )
    response.headers["Cache-Control"] = "no-store"
    return {
        "authenticated": True,
        "expires_at": expires_at.isoformat(),
        "session_ttl_seconds": settings.operator_session_ttl_seconds,
        "csrf_token": _csrf_token_for_session(session_token),
    }


@app.get("/v1/auth/session")
def operator_session_status(request: Request, response: Response) -> dict[str, Any]:
    """Return only whether this browser has an active operator session."""
    session = _active_operator_session(request)
    response.headers["Cache-Control"] = "no-store"
    return {
        "authenticated": session is not None,
        "expires_at": session["expires_at"] if session is not None else None,
        "csrf_token": _operator_csrf_token(request) if session is not None else None,
        "user": (
            {"id": session["user_id"], "username": session["username"], "role": session["role"]}
            if session is not None
            else None
        ),
    }


@app.post(
    "/v1/auth/logout",
    status_code=204,
    dependencies=[Depends(require_operator_session)],
)
def operator_logout(request: Request, response: Response) -> Response:
    session_hash = _operator_session_hash(request)
    if session_hash is not None:
        store.revoke_operator_session(session_hash)
    response.delete_cookie(
        key=OPERATOR_SESSION_COOKIE,
        path="/",
        httponly=True,
        secure=settings.operator_cookie_secure or request.url.scheme == "https",
        samesite="strict",
    )
    response.headers["Cache-Control"] = "no-store"
    response.status_code = 204
    return response


def _enforce_ingest_quota(service: str, event_cost: int) -> None:
    allowed = store.consume_ingest_quota(
        service=service,
        event_cost=event_cost,
        now_epoch=int(time.time()),
        max_requests_per_minute=settings.max_ingest_requests_per_minute,
        max_events_per_minute=settings.max_ingest_events_per_minute,
    )
    if not allowed:
        seconds_until_reset = 60 - (int(time.time()) % 60)
        raise HTTPException(
            status_code=429,
            detail="Service ingestion quota exceeded; retry after the current minute window",
            headers={"Retry-After": str(seconds_until_reset)},
        )


def _insert_ingest_events(events: list[RequestEvent]) -> int:
    """Persist validated events while enforcing age and route-cardinality policies."""
    earliest_accepted = datetime.now(timezone.utc) - timedelta(days=settings.event_retention_days)
    if any(event.observed_at < earliest_accepted for event in events):
        raise HTTPException(
            status_code=422,
            detail="Event timestamp is older than the configured event-retention window",
        )
    try:
        return store.insert_events(
            events,
            max_routes_per_service=settings.max_routes_per_service,
            route_window_days=settings.event_retention_days,
        )
    except RouteCardinalityExceeded as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness: process is responding. Does not imply the database is ready."""
    return {"status": "ok", "service": "api-steward"}


@app.get("/ready")
def readiness() -> dict[str, str]:
    """Readiness: the API can open its configured database."""
    try:
        with store.connect() as db:
            db.execute("SELECT 1").fetchone()
    except Exception as exc:  # pragma: no cover - exercised when the DB is unavailable
        raise HTTPException(status_code=503, detail="Database is not ready") from exc
    return {"status": "ready", "database": "available"}


def _insert_otel_telemetry(
    events: list[RequestEvent],
    dependencies: list[DependencySpan],
) -> tuple[int, int]:
    """Persist server events and client dependency evidence atomically."""
    earliest_accepted = datetime.now(timezone.utc) - timedelta(days=settings.event_retention_days)
    if any(event.observed_at < earliest_accepted for event in events) or any(
        span.observed_at < earliest_accepted for span in dependencies
    ):
        raise HTTPException(
            status_code=422,
            detail="OTLP event is older than the configured event-retention window",
        )
    try:
        return store.insert_telemetry(
            events,
            dependencies,
            max_routes_per_service=settings.max_routes_per_service,
            route_window_days=settings.event_retention_days,
        )
    except RouteCardinalityExceeded as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def _evaluate_services(service_names: set[str]) -> int:
    now = datetime.now(timezone.utc)
    for service_name in service_names:
        detector.evaluate(service_name, now=now)
    return sum(store.active_incident_count(service_name) for service_name in service_names)


@app.post(
    "/v1/demo/seed",
    status_code=202,
    dependencies=[Depends(require_operator_session)],
)
def seed_demo_telemetry() -> dict[str, int]:
    """Generate a fixed, local-only demonstration dataset without exposing service tokens."""
    now = datetime.now(timezone.utc)
    run_id = secrets.token_hex(8)
    specifications = [
        {
            "service": "payments-api",
            "route": "/v1/payments/charge",
            "method": "POST",
            "failed": 5,
            "slow": 0,
            "base": 260,
        },
        {"service": "catalog-api", "route": "/v1/catalog/items", "method": "GET", "failed": 1, "slow": 5, "base": 240},
        {"service": "identity-api", "route": "/v1/sessions", "method": "POST", "failed": 0, "slow": 0, "base": 115},
        {
            "service": "webhook-api",
            "route": "/v1/webhooks/deliver",
            "method": "POST",
            "failed": 0,
            "slow": 0,
            "base": 185,
        },
    ]
    events: list[RequestEvent] = []
    for specification in specifications:
        for index in range(15):
            failed = index < specification["failed"]
            slow = 8 <= index < 8 + specification["slow"]
            latency_ms = (
                1450 + index * 19
                if slow
                else specification["base"] + ((index * 23) % 150)
            )
            events.append(
                RequestEvent(
                    event_id=f"demo-{run_id}-{specification['service']}-{index}",
                    service=specification["service"],
                    route=specification["route"],
                    method=specification["method"],
                    status_code=503 if failed else 200,
                    latency_ms=latency_ms,
                    observed_at=now - timedelta(seconds=14 - index),
                )
            )
    accepted = _insert_ingest_events(events)
    services = {event.service for event in events}
    active_incidents = _evaluate_services(services)
    return {
        "accepted": accepted,
        "duplicates": len(events) - accepted,
        "active_incidents": active_incidents,
    }


@app.post("/v1/events", response_model=EventAccepted, status_code=202)
def ingest_event(
    event: RequestEvent,
    authorization: str | None = Header(default=None),
) -> EventAccepted:
    authenticated_service = _authenticated_service(authorization)
    _authorize_service(event.service, authenticated_service)
    _enforce_ingest_quota(event.service, event_cost=1)
    inserted = _insert_ingest_events([event]) == 1
    evaluation = detector.evaluate(event.service, now=datetime.now(timezone.utc))
    return EventAccepted(
        accepted=True,
        duplicate=not inserted,
        event_id=event.event_id,
        active_incidents=int(evaluation["active_incidents"]),
    )


@app.post("/v1/events/batch", response_model=EventBatchAccepted, status_code=202)
def ingest_event_batch(
    batch: EventBatch,
    authorization: str | None = Header(default=None),
) -> EventBatchAccepted:
    services = {event.service for event in batch.events}
    if len(services) != 1:
        raise HTTPException(
            status_code=400,
            detail="A batch may contain events for exactly one service",
        )
    service = next(iter(services))
    authenticated_service = _authenticated_service(authorization)
    _authorize_service(service, authenticated_service)
    _enforce_ingest_quota(service, event_cost=len(batch.events))
    inserted = _insert_ingest_events(batch.events)
    active_incidents = _evaluate_services(services)
    return EventBatchAccepted(
        accepted=inserted,
        duplicates=len(batch.events) - inserted,
        active_incidents=active_incidents,
    )


@app.post("/v1/otlp/v1/traces", status_code=200)
async def ingest_otlp_traces(
    request: Request,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    """Accept one service's OTLP/HTTP JSON trace export from an OpenTelemetry Collector.

    SERVER spans become normalized request events; CLIENT spans become redacted
    dependency evidence. Configure the Collector exporter with JSON encoding and
    a service-scoped bearer token. One resource service per export keeps
    authorization unambiguous.
    """
    authenticated_service = _authenticated_service(authorization)
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            declared_length = int(content_length)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid Content-Length header") from exc
        if declared_length < 0 or declared_length > settings.max_otlp_body_bytes:
            raise HTTPException(status_code=413, detail="OTLP request exceeds the configured size limit")

    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > settings.max_otlp_body_bytes:
            raise HTTPException(status_code=413, detail="OTLP request exceeds the configured size limit")
        body.extend(chunk)
    try:
        payload = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail="Expected a valid OTLP JSON request") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="OTLP request must be a JSON object")
    if "resourceSpans" in payload and not isinstance(payload["resourceSpans"], list):
        raise HTTPException(status_code=400, detail="OTLP resourceSpans must be an array")

    parsed = parse_otlp_traces(payload)
    services = parsed.service_names | {event.service for event in parsed.events}
    if len(services) > 1:
        raise HTTPException(
            status_code=400,
            detail="An OTLP export may contain spans for exactly one service",
        )
    service = next(iter(services), authenticated_service)
    if parsed.received_spans and service is None:
        raise HTTPException(
            status_code=400,
            detail="OTLP resource is missing a valid service.name attribute",
        )
    if service is not None:
        _authorize_service(service, authenticated_service)
        _enforce_ingest_quota(service, event_cost=max(1, parsed.received_spans))
    _insert_otel_telemetry(parsed.events, parsed.dependencies)
    services_to_evaluate = {event.service for event in parsed.events} | {
        span.source_service for span in parsed.dependencies
    }
    _evaluate_services(services_to_evaluate)
    # Keep the response compatible with the OTLP ExportTraceServiceResponse schema.
    # Client spans are stored as separate dependency evidence and do not affect
    # inbound request SLIs or server request volume.
    if parsed.rejected_spans:
        return {
            "partialSuccess": {
                "rejectedSpans": str(parsed.rejected_spans),
                "errorMessage": "Some spans could not be mapped to normalized request or dependency evidence.",
            }
        }
    return {}


@app.get(
    "/v1/services/{service}/status",
    response_model=ServiceStatus,
    dependencies=[Depends(require_operator_session)],
)
def service_status(service: str) -> ServiceStatus:
    result = detector.evaluate(service)
    if result["sample_count"] < settings.minimum_samples:
        health_state = "insufficient_data"
    elif result["active_incidents"]:
        health_state = "degraded"
    else:
        health_state = "healthy"
    return ServiceStatus(
        service=service,
        health=health_state,
        sample_count=int(result["sample_count"]),
        error_rate_5xx=result["error_rate_5xx"],
        p95_latency_ms=result["p95_latency_ms"],
        active_incidents=int(result["active_incidents"]),
    )


def slo_summary(service: str, now: datetime | None = None) -> dict[str, Any]:
    current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    since = current - timedelta(days=settings.slo_window_days)
    summary = store.summary_since(since, service=service, until=current)
    request_count = summary["request_count"]
    errors = summary["errors_5xx"]
    error_rate = errors / request_count if request_count else None
    allowed_error_rate = 1 - settings.availability_slo
    burn_rate = error_rate / allowed_error_rate if error_rate is not None and allowed_error_rate > 0 else None
    budget_remaining = (
        max(0.0, 1.0 - (error_rate / allowed_error_rate)) * 100
        if error_rate is not None and allowed_error_rate > 0
        else None
    )
    return {
        "service": service,
        "availability_target": settings.availability_slo,
        "window_days": settings.slo_window_days,
        "request_count": request_count,
        "errors_5xx": errors,
        "observed_availability": 1 - error_rate if error_rate is not None else None,
        "error_rate_5xx": error_rate,
        "error_budget_remaining_percent": round(budget_remaining, 2) if budget_remaining is not None else None,
        "burn_rate": round(burn_rate, 2) if burn_rate is not None else None,
        "calculated_at": current.isoformat(),
    }


@app.get("/v1/services/{service}/slo", dependencies=[Depends(require_operator_session)])
def service_slo(service: str) -> dict[str, Any]:
    return slo_summary(service)


@app.get("/v1/services/{service}/routes", dependencies=[Depends(require_operator_session)])
def service_routes(
    service: str,
    window_hours: int = Query(default=24, ge=1, le=168),
) -> list[dict[str, Any]]:
    now = datetime.now(timezone.utc)
    since = now - timedelta(hours=window_hours)
    return store.route_summaries_since(service, since, until=now)


@app.get("/v1/dependencies", dependencies=[Depends(require_operator_session)])
def list_dependencies(
    window_hours: int = Query(default=24, ge=1, le=168),
    service: str | None = Query(default=None, max_length=128),
    limit: int = Query(default=200, ge=1, le=500),
) -> list[dict[str, Any]]:
    now = datetime.now(timezone.utc)
    since = now - timedelta(hours=window_hours)
    return store.dependency_summaries_since(
        since,
        until=now,
        service=service,
        limit=limit,
    )


@app.get("/v1/services/{service}/dependencies", dependencies=[Depends(require_operator_session)])
def service_dependencies(
    service: str,
    window_hours: int = Query(default=24, ge=1, le=168),
) -> list[dict[str, Any]]:
    now = datetime.now(timezone.utc)
    since = now - timedelta(hours=window_hours)
    return store.dependency_summaries_since(
        since,
        until=now,
        service=service,
        limit=200,
    )


def incident_to_model(row: Any) -> IncidentOut:
    try:
        details = json.loads(row["details"])
    except (TypeError, json.JSONDecodeError):
        details = {"raw": str(row["details"])}
    return IncidentOut(
        id=int(row["id"]),
        service=row["service"],
        kind=row["kind"],
        severity=row["severity"],
        status=row["status"],
        title=row["title"],
        details=details if isinstance(details, dict) else {"value": details},
        opened_at=datetime.fromisoformat(row["opened_at"]),
        last_seen_at=datetime.fromisoformat(row["last_seen_at"]),
        resolved_at=datetime.fromisoformat(row["resolved_at"]) if row["resolved_at"] else None,
    )


@app.get("/v1/incidents", response_model=list[IncidentOut], dependencies=[Depends(require_operator_session)])
def list_incidents(service: str | None = Query(default=None, max_length=128)) -> list[IncidentOut]:
    return [incident_to_model(row) for row in store.list_incidents(service)]


@app.get("/v1/incidents/{incident_id}", response_model=IncidentOut, dependencies=[Depends(require_operator_session)])
def get_incident(incident_id: int) -> IncidentOut:
    row = store.get_incident(incident_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Incident not found")
    return incident_to_model(row)


@app.get(
    "/v1/incidents/{incident_id}/recommendation",
    response_model=RecommendationOut,
    dependencies=[Depends(require_operator_session)],
)
def get_recommendation(incident_id: int) -> RecommendationOut:
    row = store.get_incident(incident_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Incident not found")

    details = json.loads(row["details"])
    if row["kind"] == "high_5xx_rate":
        observed = details.get("error_rate_5xx")
        threshold = details.get("threshold")
        recommendation = (
            f"The service recorded a {float(observed) * 100:.1f}% 5xx rate against a "
            f"{float(threshold) * 100:.1f}% detector threshold. Compare the incident start "
            "with recent releases, then inspect dependency failures, timeouts and structured "
            "logs. Use the service owner's tested rollback procedure only after confirming "
            "a causal release change."
        )
    else:
        observed = details.get("p95_latency_ms")
        threshold = details.get("threshold_ms")
        recommendation = (
            f"The observed p95 latency is {float(observed):.0f} ms against a "
            f"{float(threshold):.0f} ms threshold. Compare route-level latency and dependency "
            "spans; inspect database pool wait, queue age and downstream timeouts before "
            "selecting a mitigation."
        )

    return RecommendationOut(
        incident_id=incident_id,
        recommendation=recommendation,
        prohibited_automatic_actions=[
            "restart or scale production services without an explicitly configured adapter and approval",
            "modify customer data or database schemas",
            "change authentication, authorization, firewall or network policies",
            "deploy or roll back code automatically",
        ],
    )


@app.post(
    "/v1/incidents/{incident_id}/actions/dry-run",
    status_code=202,
    dependencies=[Depends(require_operator_session)],
)
def dry_run_action(
    incident_id: int,
    request: Request,
    action_name: str = Query(default="notify_owner", max_length=64),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    row = store.get_incident(incident_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Incident not found")
    if action_name not in ALLOWED_SIMULATIONS:
        raise HTTPException(status_code=400, detail="Only the notify_owner simulation is available")
    key = idempotency_key or secrets.token_urlsafe(24)
    if not 8 <= len(key) <= 128 or not re.fullmatch(r"[A-Za-z0-9._:-]+", key):
        raise HTTPException(
            status_code=400,
            detail="Idempotency-Key must be 8-128 safe ASCII characters",
        )
    existing = store.get_dry_run_by_idempotency_key(key)
    if existing is not None:
        if (
            int(existing["incident_id"]) != incident_id
            or existing["action_name"] != action_name
        ):
            raise HTTPException(
                status_code=409,
                detail="Idempotency-Key was already used for a different action",
            )
        return {
            "action_id": int(existing["id"]),
            "incident_id": incident_id,
            "action_name": action_name,
            "idempotency_key": key,
            "duplicate": True,
            "status": existing["status"],
            "decision": "simulate_only",
            "policy_version": existing["policy_version"],
            "reason": "Returned the previously recorded simulation for this idempotency key.",
            "preconditions": existing["preconditions"],
            "postconditions": existing["postconditions"],
            "approval_required": False,
            "live_execution_enabled": False,
            "executed": False,
            "message": "Existing simulation returned. No external notification or production change occurred.",
        }

    try:
        decision = evaluate_simulation(row, action_name)
    except PolicyDenied as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    session = _active_operator_session(request)
    try:
        action_id, duplicate = store.create_dry_run(
            incident_id,
            action_name,
            key,
            decision.policy_version,
            decision.preconditions,
            decision.postconditions,
            int(session["user_id"]) if session is not None and session["user_id"] is not None else None,
        )
    except IdempotencyConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except IncidentNotOpen as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {
        "action_id": action_id,
        "incident_id": incident_id,
        "action_name": action_name,
        "idempotency_key": key,
        "duplicate": duplicate,
        "status": "simulated",
        "decision": decision.decision,
        "policy_version": decision.policy_version,
        "reason": decision.reason,
        "preconditions": list(decision.preconditions),
        "postconditions": list(decision.postconditions),
        "approval_required": decision.approval_required,
        "live_execution_enabled": decision.live_execution_enabled,
        "executed": False,
        "message": "Simulation recorded. No external notification or production change occurred.",
    }


@app.get("/v1/actions", dependencies=[Depends(require_operator_session)])
def list_actions() -> list[dict[str, Any]]:
    return [dict(row) for row in store.list_dry_runs()]


@app.get("/v1/overview", dependencies=[Depends(require_operator_session)])
def dashboard_overview(
    window_hours: int = Query(default=24, ge=1, le=168),
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    since = now - timedelta(hours=window_hours)
    summary = store.summary_since(since, until=now)
    services = []
    for item in store.service_summaries_since(since, until=now):
        evaluated = detector.evaluate(item["service"], now=now)
        if int(evaluated["sample_count"]) < settings.minimum_samples:
            health_state = "insufficient_data"
        elif int(evaluated["active_incidents"]):
            health_state = "degraded"
        else:
            health_state = "healthy"
        services.append({
            **item,
            "health": health_state,
            "sample_count": int(evaluated["sample_count"]),
            "error_rate_5xx": evaluated["error_rate_5xx"],
            "p95_latency_ms": evaluated["p95_latency_ms"],
            "active_incidents": int(evaluated["active_incidents"]),
            "slo": slo_summary(item["service"], now),
        })

    active_incidents = [
        incident_to_model(row).model_dump(mode="json")
        for row in store.list_incidents()
        if row["status"] == "open"
    ]
    total = summary["request_count"]
    errors = summary["errors_5xx"]
    return {
        "generated_at": now.isoformat(),
        "window_hours": window_hours,
        "summary": {
            **summary,
            "error_rate_5xx": round(errors / total, 4) if total else None,
            "service_count": len(services),
            "healthy_services": sum(1 for item in services if item["health"] == "healthy"),
            "degraded_services": sum(1 for item in services if item["health"] == "degraded"),
            "active_incidents": len(active_incidents),
        },
        "timeline": store.timeline_since(since, bucket_count=24),
        "services": services,
        "dependencies": store.dependency_summaries_since(since, until=now, limit=20),
        "incidents": active_incidents[:8],
        "actions": [dict(row) for row in store.list_dry_runs()[:8]],
    }


@app.get("/v1/services", dependencies=[Depends(require_operator_session)])
def list_services(window_hours: int = Query(default=24, ge=1, le=168)) -> list[dict[str, Any]]:
    now = datetime.now(timezone.utc)
    since = now - timedelta(hours=window_hours)
    result = []
    for item in store.service_summaries_since(since, until=now):
        evaluated = detector.evaluate(item["service"], now=now)
        if int(evaluated["sample_count"]) < settings.minimum_samples:
            health_state = "insufficient_data"
        elif int(evaluated["active_incidents"]):
            health_state = "degraded"
        else:
            health_state = "healthy"
        result.append({
            **item,
            "health": health_state,
            "sample_count": int(evaluated["sample_count"]),
            "error_rate_5xx": evaluated["error_rate_5xx"],
            "p95_latency_ms": evaluated["p95_latency_ms"],
            "active_incidents": int(evaluated["active_incidents"]),
            "slo": slo_summary(item["service"], now),
        })
    return result


@app.get("/v1/events", dependencies=[Depends(require_operator_session)])
def list_events(
    service: str | None = Query(default=None, max_length=128),
    limit: int = Query(default=100, ge=1, le=500),
) -> list[dict[str, Any]]:
    return [
        {
            "event_id": row["event_id"],
            "service": row["service"],
            "route": row["route"],
            "method": row["method"],
            "status_code": int(row["status_code"]),
            "latency_ms": float(row["latency_ms"]),
            "observed_at": row["observed_at"],
        }
        for row in store.list_recent_events(
            limit=limit, service=service, until=datetime.now(timezone.utc)
        )
    ]


@app.get("/v1/events/{event_id}/dependencies", dependencies=[Depends(require_operator_session)])
def event_dependencies(event_id: str) -> dict[str, Any]:
    """Return redacted CLIENT spans parented to one stored SERVER event."""
    event = store.get_event(event_id)
    if event is None:
        raise HTTPException(status_code=404, detail="Event not found")

    match = re.fullmatch(
        r"otlp-([0-9a-f]{32})-([0-9a-f]{16})",
        event_id,
        re.IGNORECASE,
    )
    dependencies = (
        store.dependencies_for_server_span(
            trace_id=match.group(1).lower(),
            span_id=match.group(2).lower(),
            source_service=event["service"],
            limit=100,
        )
        if match
        else []
    )
    return {
        "event": {
            "event_id": event["event_id"],
            "service": event["service"],
            "route": event["route"],
            "method": event["method"],
            "status_code": int(event["status_code"]),
            "latency_ms": float(event["latency_ms"]),
            "observed_at": event["observed_at"],
        },
        "dependencies": dependencies,
    }


@app.get("/v1/config", dependencies=[Depends(require_operator_session)])
def read_configuration() -> dict[str, Any]:
    """Expose non-secret runtime policy values for the local dashboard."""
    return {
        "version": app.version,
        "detection_window_seconds": settings.detection_window_seconds,
        "minimum_samples": settings.minimum_samples,
        "error_rate_threshold": settings.error_rate_threshold,
        "p95_latency_threshold_ms": settings.p95_latency_threshold_ms,
        "availability_slo": settings.availability_slo,
        "slo_window_days": settings.slo_window_days,
        "max_otlp_body_bytes": settings.max_otlp_body_bytes,
        "ingest_authentication_required": settings.ingest_auth_required,
        "configured_service_credentials": len(settings.service_ingest_tokens),
        "operator_authentication_configured": bool(
            settings.operator_access_token or store.list_operator_users(limit=1)
        ),
        "operator_session_ttl_seconds": settings.operator_session_ttl_seconds,
        "operator_login_max_failures": settings.operator_login_max_failures,
        "operator_login_window_seconds": settings.operator_login_window_seconds,
        "max_ingest_requests_per_minute": settings.max_ingest_requests_per_minute,
        "max_ingest_events_per_minute": settings.max_ingest_events_per_minute,
        "max_routes_per_service": settings.max_routes_per_service,
        "event_retention_days": settings.event_retention_days,
        "resolved_incident_retention_days": settings.resolved_incident_retention_days,
        "dry_run_retention_days": settings.dry_run_retention_days,
        "retention_cleanup_interval_seconds": settings.retention_cleanup_interval_seconds,
        "database_schema_version": store.schema_version(),
        "live_actions_enabled": False,
    }


@app.get("/metrics", include_in_schema=False, dependencies=[Depends(require_operator_session)])
def prometheus_metrics() -> Response:
    """Expose bounded-window gauges for scraping by Prometheus or an OTel Collector."""
    now = datetime.now(timezone.utc)
    since = now - timedelta(seconds=settings.detection_window_seconds)
    services = store.service_summaries_since(since, until=now)
    lines = [
        "# HELP api_steward_window_requests Requests observed in the detector window.",
        "# TYPE api_steward_window_requests gauge",
        "# HELP api_steward_window_5xx_ratio 5xx ratio in the detector window.",
        "# TYPE api_steward_window_5xx_ratio gauge",
        "# HELP api_steward_window_average_latency_ms Mean request latency in milliseconds.",
        "# TYPE api_steward_window_average_latency_ms gauge",
        "# HELP api_steward_active_incidents Number of currently open incidents for a service.",
        "# TYPE api_steward_active_incidents gauge",
    ]
    for item in services:
        service_name = item["service"]  # validated to a Prometheus-safe service identifier
        count = item["request_count"]
        error_ratio = item["errors_5xx"] / count if count else 0
        lines.extend([
            f'api_steward_window_requests{{service="{service_name}"}} {count}',
            f'api_steward_window_5xx_ratio{{service="{service_name}"}} {error_ratio:.6f}',
            f'api_steward_window_average_latency_ms{{service="{service_name}"}} {item["average_latency_ms"]:.3f}',
            f'api_steward_active_incidents{{service="{service_name}"}} {store.active_incident_count(service_name)}',
        ])
    return Response("\n".join(lines) + "\n", media_type="text/plain; version=0.0.4; charset=utf-8")


frontend_dir = Path(__file__).resolve().parents[2] / "frontend"
if (frontend_dir / "index.html").is_file():
    app.mount("/static", StaticFiles(directory=frontend_dir), name="static")
    documentation_dir = frontend_dir.parent / "docs"
    if documentation_dir.is_dir():
        app.mount("/project-docs", StaticFiles(directory=documentation_dir), name="project-docs")

    @app.get("/", include_in_schema=False)
    def dashboard() -> FileResponse:
        return FileResponse(frontend_dir / "index.html")
