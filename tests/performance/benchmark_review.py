"""
Benchmark script for measuring review performance and enforcing SLO thresholds.
Verifies response correctness (status, cache hits, expected findings), writes raw
latency samples to JSON, and exits non-zero if any SLO or correctness check fails.
"""

import argparse
import asyncio
import json
import platform
import statistics
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Dict, List, Tuple

from cerberus.agents.orchestrator import orchestrator
from cerberus.models.schemas import CodeReviewRequest, SeverityEnum

VULNERABLE_SAMPLE = (
    "def login(user, db):\n"
    "    query = f\"SELECT * FROM users WHERE name = '{user}'\"\n"
    "    return db.execute(query)\n"
)
CLEAN_SAMPLE = 'def greet(name: str) -> str:\n    """Return a greeting message."""\n    return f"hello {name}"\n'


async def verify_correctness() -> Dict[str, Any]:
    """Assert expected findings and result statuses on known-vulnerable and clean snippets."""
    vuln_req = CodeReviewRequest(
        code=VULNERABLE_SAMPLE,
        language="python",
        filename="bench_vuln.py",
        agents=["security"],
        config={"blocking_mode": True},
        context={"benchmark": f"correctness_vuln_{time.monotonic_ns()}"},
    )
    vuln_resp = await orchestrator.execute_review(vuln_req)
    assert vuln_resp.status == "completed", f"Expected completed status for vulnerable snippet, got {vuln_resp.status}"
    vuln_cwes = {f.cwe_id for f in vuln_resp.critical_issues if f.cwe_id}
    assert "CWE-89" in vuln_cwes, f"Expected CWE-89 SQL injection finding, got CWEs={vuln_cwes}"
    assert vuln_resp.should_block is True, "Expected blocking_mode=True to block vulnerable SQLi snippet"

    clean_req = CodeReviewRequest(
        code=CLEAN_SAMPLE,
        language="python",
        filename="bench_clean.py",
        agents=["security"],
        config={"blocking_mode": True},
        context={"benchmark": f"correctness_clean_{time.monotonic_ns()}"},
    )
    clean_resp = await orchestrator.execute_review(clean_req)
    assert clean_resp.status == "completed", f"Expected completed status for clean snippet, got {clean_resp.status}"
    clean_high_or_crit = [
        f
        for f in (clean_resp.critical_issues + clean_resp.warnings)
        if f.severity in (SeverityEnum.CRITICAL, SeverityEnum.HIGH)
    ]
    assert not clean_high_or_crit, f"Unexpected high/critical findings on clean snippet: {clean_high_or_crit}"
    assert clean_resp.should_block is False, "Clean snippet must not trigger blocking gate"

    return {
        "vulnerable_status": vuln_resp.status,
        "vulnerable_cwes": sorted(vuln_cwes),
        "vulnerable_blocked": vuln_resp.should_block,
        "clean_status": clean_resp.status,
        "clean_high_or_critical_count": len(clean_high_or_crit),
        "clean_blocked": clean_resp.should_block,
        "passed": True,
    }


def _percentile(values: List[float], pct: float) -> float:
    """Compute percentile linearly from non-empty sorted list."""
    sorted_vals = sorted(values)
    idx = min(len(sorted_vals) - 1, max(0, int(round((pct / 100.0) * (len(sorted_vals) - 1)))))
    return sorted_vals[idx]


async def benchmark_review_latency(samples: int = 100) -> Dict[str, Any]:
    """
    Benchmark review latency with and without caching, verifying every response status
    and cache-hit flag and returning raw per-iteration samples.
    """
    print(f"Running performance benchmarks ({samples} samples)...\n")
    run_nonce = time.monotonic_ns()

    test_cases = {
        "tiny": 'def hello(): return "world"',
        "small": "\n".join([f"def func_{i}(): pass" for i in range(10)]),
        "medium": "\n".join([f"def func_{i}():\n    # TODO\n    pass\n" for i in range(50)]),
        "large": "\n".join([f"class Class_{i}:\n    def method(self): pass\n" for i in range(100)]),
    }

    results: Dict[str, Any] = {}

    for size_name, code in test_cases.items():
        print(f"Benchmarking {size_name} snippet ({len(code)} bytes)...")

        # Cold cache measurements (unique context guarantees cache miss)
        cold_latencies: List[float] = []
        for idx in range(min(10, samples)):
            request = CodeReviewRequest(
                code=code,
                language="python",
                filename=f"bench_{size_name}.py",
                context={"benchmark": f"cold_{run_nonce}_{size_name}_{idx}"},
            )
            start = time.perf_counter()
            resp = await orchestrator.execute_review(request)
            duration = (time.perf_counter() - start) * 1000.0
            assert resp.status == "completed", f"Cold {size_name} run {idx} returned status={resp.status}"
            assert resp.cache_hit is False, f"Cold {size_name} run {idx} unexpectedly hit cache"
            cold_latencies.append(round(duration, 4))

        # Warm cache measurements (prime once, then measure cache hits)
        warm_request = CodeReviewRequest(
            code=code,
            language="python",
            filename=f"bench_{size_name}.py",
            context={"benchmark": f"warm_{run_nonce}_{size_name}"},
        )
        prime_resp = await orchestrator.execute_review(warm_request)
        assert prime_resp.status == "completed", f"Warm prime {size_name} returned status={prime_resp.status}"

        warm_latencies: List[float] = []
        for idx in range(samples):
            start = time.perf_counter()
            resp = await orchestrator.execute_review(warm_request)
            duration = (time.perf_counter() - start) * 1000.0
            assert resp.status == "completed", f"Warm {size_name} run {idx} returned status={resp.status}"
            assert resp.cache_hit is True, f"Warm {size_name} run {idx} unexpectedly missed cache"
            warm_latencies.append(round(duration, 4))

        cold_p50 = statistics.median(cold_latencies)
        warm_p50 = statistics.median(warm_latencies)
        speedup = cold_p50 / max(warm_p50, 1e-6)

        results[size_name] = {
            "size_bytes": len(code),
            "cold_p50": cold_p50,
            "cold_p95": _percentile(cold_latencies, 95),
            "cold_p99": _percentile(cold_latencies, 99),
            "warm_p50": warm_p50,
            "warm_p95": _percentile(warm_latencies, 95),
            "warm_p99": _percentile(warm_latencies, 99),
            "speedup": speedup,
            "raw_cold_ms": cold_latencies,
            "raw_warm_ms": warm_latencies,
        }

    return results


def evaluate_slos(results: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], bool]:
    """Evaluate SLO thresholds and return (slo_records, all_passed)."""
    tiny_warm = results["tiny"]["warm_p50"]
    medium_cold = results["medium"]["cold_p50"]
    medium_warm = results["medium"]["warm_p95"]
    medium_speedup = results["medium"]["speedup"]

    checks = [
        ("P50 Review Latency (cached)", "< 5ms", tiny_warm, 5.0, tiny_warm < 5.0, "ms"),
        ("P50 Review Latency (cold)", "< 50ms", medium_cold, 50.0, medium_cold < 50.0, "ms"),
        ("P95 Review Latency (warm)", "< 100ms", medium_warm, 100.0, medium_warm < 100.0, "ms"),
        ("Cache Speedup", "> 5x", medium_speedup, 5.0, medium_speedup > 5.0, "x"),
    ]

    records = [
        {
            "metric": name,
            "target": target,
            "measured": round(measured, 4),
            "threshold": threshold,
            "unit": unit,
            "passed": bool(passed),
        }
        for name, target, measured, threshold, passed, unit in checks
    ]
    return records, all(r["passed"] for r in records)


def print_slo_report(results: Dict[str, Any]) -> bool:
    """Print SLO compliance report and return True iff every SLO passed."""
    slo_records, all_passed = evaluate_slos(results)

    print("\n" + "=" * 80)
    print("PERFORMANCE SERVICE LEVEL OBJECTIVES (SLO) REPORT")
    print("=" * 80)
    print()
    print("| Metric                          | Target    | Measured  | Status |")
    print("|--------------------------------|-----------|-----------|--------|")

    for rec in slo_records:
        fmt = f"{rec['measured']:.1f}x" if rec["unit"] == "x" else f"{rec['measured']:.2f}ms"
        status = "PASS" if rec["passed"] else "FAIL"
        print(f"| {rec['metric']:<30} | {rec['target']:<9} | {fmt:<9} | {status:<6} |")

    print()
    print("Detailed Breakdown by Code Size:")
    print()
    print("| Size   | Bytes | Cold P50 | Cold P99 | Warm P50 | Warm P99 | Speedup |")
    print("|--------|-------|----------|----------|----------|----------|---------|")

    for size_name, metrics in results.items():
        print(
            f"| {size_name:<6} | {metrics['size_bytes']:<5} | "
            f"{metrics['cold_p50']:>7.2f}ms | {metrics['cold_p99']:>7.2f}ms | "
            f"{metrics['warm_p50']:>7.2f}ms | {metrics['warm_p99']:>7.2f}ms | "
            f"{metrics['speedup']:>6.1f}x |"
        )

    print("\n" + "=" * 80)
    return all_passed


async def run_all(samples: int = 100, output_json: str | None = None) -> int:
    """Run correctness checks, latency benchmarks, SLO enforcement, and optional JSON export."""
    correctness = await verify_correctness()
    results = await benchmark_review_latency(samples=samples)
    slo_records, all_passed = evaluate_slos(results)
    print_slo_report(results)

    payload = {
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "samples_per_size": samples,
        "correctness": correctness,
        "slos": slo_records,
        "all_slos_passed": all_passed,
        "sizes": results,
    }
    if output_json:
        out_path = Path(output_json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(f"Raw benchmark samples written to {out_path}")

    if not all_passed:
        failed = [r["metric"] for r in slo_records if not r["passed"]]
        print(f"SLO THRESHOLD VIOLATION: {', '.join(failed)}", file=sys.stderr)
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Cerberus latency benchmarks with SLO enforcement.")
    parser.add_argument("--samples", type=int, default=100, help="Warm cache iterations per snippet size")
    parser.add_argument("--output-json", default=None, help="Path to write raw latency samples JSON")
    args = parser.parse_args()
    return asyncio.run(run_all(samples=args.samples, output_json=args.output_json))


if __name__ == "__main__":
    sys.exit(main())

