"""
Regression tests ensuring benchmark scripts assert correctness, emit raw samples,
and fail closed with non-zero exit status on SLO violations (F-05).
"""

import json
import sys
from pathlib import Path

import pytest

# tests/performance is excluded from default pytest discovery, so import by path
PERF_DIR = Path(__file__).resolve().parent / "performance"
if str(PERF_DIR) not in sys.path:
    sys.path.insert(0, str(PERF_DIR))

import benchmark_review as ci_bench  # noqa: E402


def test_evaluate_slos_detects_threshold_violation():
    failing_results = {
        "tiny": {"size_bytes": 27, "cold_p50": 1.0, "cold_p99": 2.0, "warm_p50": 12.0, "warm_p99": 15.0, "speedup": 0.1},
        "small": {"size_bytes": 189, "cold_p50": 3.0, "cold_p99": 4.0, "warm_p50": 0.5, "warm_p99": 1.0, "speedup": 6.0},
        "medium": {
            "size_bytes": 1789,
            "cold_p50": 80.0,
            "cold_p99": 95.0,
            "warm_p50": 25.0,
            "warm_p95": 150.0,
            "warm_p99": 160.0,
            "speedup": 3.2,
        },
        "large": {"size_bytes": 4389, "cold_p50": 200.0, "cold_p99": 210.0, "warm_p50": 0.5, "warm_p99": 1.0, "speedup": 400.0},
    }
    records, all_passed = ci_bench.evaluate_slos(failing_results)
    assert all_passed is False
    assert all(r["passed"] is False for r in records)
    assert ci_bench.print_slo_report(failing_results) is False


@pytest.mark.asyncio
async def test_verify_correctness_and_raw_json_export(tmp_path: Path):
    out_file = tmp_path / "bench.json"
    exit_code = await ci_bench.run_all(samples=5, output_json=str(out_file))
    assert exit_code in (0, 1)
    assert out_file.is_file()
    payload = json.loads(out_file.read_text(encoding="utf-8"))
    assert payload["correctness"]["passed"] is True
    assert "CWE-89" in payload["correctness"]["vulnerable_cwes"]
    assert payload["correctness"]["clean_high_or_critical_count"] == 0
    assert len(payload["sizes"]["medium"]["raw_warm_ms"]) == 5
    assert len(payload["sizes"]["medium"]["raw_cold_ms"]) == 5
    assert exit_code == (0 if payload["all_slos_passed"] else 1)


@pytest.mark.asyncio
async def test_run_all_returns_nonzero_when_slo_fails(monkeypatch, tmp_path: Path):
    async def fake_bench(samples: int = 5):
        return {
            "tiny": {"size_bytes": 27, "cold_p50": 1.0, "cold_p99": 2.0, "warm_p50": 9.0, "warm_p99": 10.0, "speedup": 0.1, "raw_cold_ms": [1.0], "raw_warm_ms": [9.0]},
            "medium": {"size_bytes": 100, "cold_p50": 99.0, "cold_p99": 99.0, "warm_p50": 1.0, "warm_p95": 1.0, "warm_p99": 1.0, "speedup": 1.0, "raw_cold_ms": [99.0], "raw_warm_ms": [1.0]},
        }

    monkeypatch.setattr(ci_bench, "benchmark_review_latency", fake_bench)
    out_file = tmp_path / "fail_bench.json"
    exit_code = await ci_bench.run_all(samples=1, output_json=str(out_file))
    assert exit_code == 1
    payload = json.loads(out_file.read_text(encoding="utf-8"))
    assert payload["all_slos_passed"] is False
