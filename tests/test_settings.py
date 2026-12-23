from __future__ import annotations

import math

import pytest

from api_steward.settings import Settings


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf, 0, -1])
def test_p95_latency_threshold_must_be_finite_and_positive(value):
    with pytest.raises(ValueError, match="finite positive"):
        Settings(p95_latency_threshold_ms=value)


def test_p95_latency_threshold_accepts_finite_positive_value():
    config = Settings(p95_latency_threshold_ms=1250.5)
    assert config.p95_latency_threshold_ms == 1250.5
