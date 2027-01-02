"""Phase 11 load / stress test suite.

Runs concurrent HTTP requests against the JARVIS API to measure
throughput and latency against the SLO targets in blueprint §22:

- Core API p95 latency, excluding model inference: ≤ 300 ms
- Core API availability: 99.9%

Uses only httpx (already a project dependency) so no extra
load-testing tooling is required.

These tests are designed to run against a locally running JARVIS API.
They are skipped when the API is unreachable (no external service
dependency in CI).
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

from scripts.load_test import Aggregate, run_load_test

HEALTH_URL = "http://127.0.0.1:8000/health"
READY_URL = "http://127.0.0.1:8000/ready"
METRICS_URL = "http://127.0.0.1:8000/metrics"


def _api_reachable(url: str = HEALTH_URL, timeout: float = 2.0) -> bool:
    """Return True if the JARVIS API responds to a health check."""
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.get(url)
            return resp.status_code < 500
    except Exception:  # noqa: BLE001 - API simply isn't running
        return False


pytestmark = pytest.mark.skipif(
    not _api_reachable(),
    reason="JARVIS API not running at http://127.0.0.1:8000 (start it to run load tests)",
)


class TestLoadStress:
    """Load and stress tests against the running JARVIS API."""

    def test_health_endpoint_under_load(self) -> None:
        """Health endpoint must stay available and fast under concurrent load."""
        agg = asyncio.run(
            run_load_test(HEALTH_URL, duration=10.0, concurrency=20, method="GET")
        )

        # Availability: no connection errors, all responses are HTTP
        assert agg.failed == 0, f"{agg.failed} requests failed: {agg.errors}"
        # p95 latency ≤ 300 ms (blueprint §22 SLO)
        assert agg.p95 <= 0.3, f"p95 latency {agg.p95 * 1000:.0f}ms exceeds 300ms SLO"
        # All responses successful
        assert agg.ok == agg.total, f"{agg.total - agg.ok} non-2xx responses"

    def test_readiness_endpoint_under_load(self) -> None:
        """Readiness endpoint must respond promptly under load."""
        agg = asyncio.run(
            run_load_test(READY_URL, duration=10.0, concurrency=20, method="GET")
        )
        assert agg.failed == 0, f"{agg.failed} readiness requests failed"
        assert agg.p95 <= 0.3, f"p95 latency {agg.p95 * 1000:.0f}ms exceeds 300ms SLO"

    def test_metrics_endpoint_under_load(self) -> None:
        """Metrics endpoint must respond under concurrent scrape load."""
        agg = asyncio.run(
            run_load_test(METRICS_URL, duration=10.0, concurrency=10, method="GET")
        )
        assert agg.failed == 0, f"{agg.failed} metrics requests failed"
        assert agg.ok == agg.total, f"{agg.total - agg.ok} non-2xx responses"

    def test_concurrent_load_no_errors(self) -> None:
        """Sustained concurrent load must not produce server errors."""
        agg = asyncio.run(
            run_load_test(HEALTH_URL, duration=15.0, concurrency=50, method="GET")
        )
        error_count = agg.status_counts.get(500, 0) + agg.status_counts.get(0, 0)
        assert error_count == 0, f"{error_count} server/connection errors under load"

    def test_load_test_report_structure(self) -> None:
        """The Aggregate dataclass produces all required SLO metrics."""
        agg = Aggregate()
        assert agg.total == 0
        assert agg.rps == 0.0
        assert agg.p95 == 0.0
        assert agg.avg_latency == 0.0

        # Simulate a few results to verify metric computation
        agg.add(
            __import__("scripts.load_test", fromlist=["Result"]).Result(
                status_code=200, duration=0.05
            )
        )
        agg.add(
            __import__("scripts.load_test", fromlist=["Result"]).Result(
                status_code=200, duration=0.15
            )
        )
        agg.add(
            __import__("scripts.load_test", fromlist=["Result"]).Result(
                status_code=200, duration=0.25
            )
        )
        assert agg.total == 3
        assert agg.ok == 3
        assert agg.failed == 0
        assert agg.p95 > 0.0
        agg.elapsed_seconds = 0.25
        assert agg.rps == 12.0
