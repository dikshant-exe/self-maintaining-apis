from __future__ import annotations

from pathlib import Path
import subprocess
import sys

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "soak_demo_api.py"


@pytest.mark.parametrize(
    ("argument", "value", "message"),
    [
        ("--duration-seconds", "9", "between 10 and 300"),
        ("--duration-seconds", "301", "between 10 and 300"),
        ("--concurrency", "17", "between 1 and 16"),
        ("--timeout", "11", "no more than 10 seconds"),
        ("--timeout", "0", "greater than 0"),
    ],
)
def test_soak_probe_rejects_unbounded_arguments(
    argument: str, value: str, message: str
) -> None:
    result = subprocess.run(
        [sys.executable, str(SCRIPT), argument, value],
        check=False,
        capture_output=True,
        text=True,
        timeout=5,
    )

    assert result.returncode == 2
    assert message in result.stderr
