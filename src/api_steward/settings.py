from __future__ import annotations

import math
import os
from dataclasses import dataclass
from pathlib import Path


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

    def ensure_data_directory(self) -> None:
        Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)


settings = Settings()
