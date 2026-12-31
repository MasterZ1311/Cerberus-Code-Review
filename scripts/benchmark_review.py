#!/usr/bin/env python3
"""
Repeatable Performance & Latency Benchmark Script for Cerberus Code Review Service.
Measures cold execution latency, warm (cached) latency, and throughput percentiles (p50, p95, p99).
Produces verifiable, reproducible empirical benchmarks.
"""

import argparse
import asyncio
import json
import statistics
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

from cerberus.agents.orchestrator import ReviewOrchestrator
from cerberus.core.cache import cache_manager
from cerberus.models.schemas import CodeReviewRequest

SAMPLE_CODE = """
def authenticate_user(username, password, db):
    query = f"SELECT * FROM users WHERE username = '{username}' AND password = '{password}'"
    result = db.execute(query)
    if result:
        return True
    return False

def process_payment(amount, token):
    if amount <= 0:
        raise ValueError("Invalid amount")
    return {"status": "success", "amount": amount}
"""


async def run_benchmark(iterations: int = 50, max_cold_ms: float = 100.0, max_warm_p95_ms: float = 20.0) -> Dict[str, Any]:
    print(f"=== Cerberus Review Benchmark (Iterations: {iterations}) ===")
    orchestrator = ReviewOrchestrator()
    selected_agents = ["security", "quality", "performance"]

    # Flush cache to ensure true cold measurement
    req_cold = CodeReviewRequest(
        code=SAMPLE_CODE,
        language="python",
        filename="auth_service.py",
        agents=selected_agents,
    )
    cold_key = cache_manager.compute_cache_key(
        code=req_cold.code,
        language=req_cold.language or "python",
        agents=selected_agents,
        filename=req_cold.filename,
        context=req_cold.context,
        config=req_cold.config,
    )
    await cache_manager.delete(cold_key)

    # 1. Measure Cold Latency (first evaluation) and verify expected findings
    t0 = time.perf_counter()
    cold_resp = await orchestrator.execute_review(req_cold)
    cold_duration_ms = (time.perf_counter() - t0) * 1000.0
    print(f"Cold Run Latency: {cold_duration_ms:.2f} ms (Cache Miss: {not cold_resp.cache_hit})")
    assert cold_resp.status == "completed", f"Cold run returned status={cold_resp.status}"
    assert cold_resp.cache_hit is False, "Cold run unexpectedly hit cache"
    detected_cwes = {f.cwe_id for f in cold_resp.critical_issues if f.cwe_id}
    assert "CWE-89" in detected_cwes, f"Expected CWE-89 finding on SAMPLE_CODE, got {detected_cwes}"

    # 2. Measure Warm (Cached) Latencies
    warm_latencies: List[float] = []
    for idx in range(iterations):
        t_start = time.perf_counter()
        warm_resp = await orchestrator.execute_review(req_cold)
        duration_ms = (time.perf_counter() - t_start) * 1000.0
        warm_latencies.append(round(duration_ms, 4))
        assert warm_resp.status == "completed", f"Warm run {idx} returned status={warm_resp.status}"
        assert warm_resp.cache_hit is True, f"Warm run {idx} missed cache"

    # 3. Calculate Percentiles
    sorted_latencies = sorted(warm_latencies)
    p50 = statistics.median(sorted_latencies)
    p95 = sorted_latencies[min(len(sorted_latencies) - 1, int(len(sorted_latencies) * 0.95))]
    p99 = sorted_latencies[min(len(sorted_latencies) - 1, int(len(sorted_latencies) * 0.99))]
    avg_latency = statistics.mean(sorted_latencies)

    print("\n--- Warm Cache Latency Results ---")
    print(f"Average: {avg_latency:.2f} ms")
    print(f"P50:     {p50:.2f} ms")
    print(f"P95:     {p95:.2f} ms")
    print(f"P99:     {p99:.2f} ms")
    print(f"Min:     {min(sorted_latencies):.2f} ms")
    print(f"Max:     {max(sorted_latencies):.2f} ms")

    cold_ok = cold_duration_ms < max_cold_ms
    warm_ok = p95 < max_warm_p95_ms

    summary = {
        "cold_ms": round(cold_duration_ms, 4),
        "warm_avg_ms": round(avg_latency, 4),
        "warm_p50_ms": round(p50, 4),
        "warm_p95_ms": round(p95, 4),
        "warm_p99_ms": round(p99, 4),
        "iterations": iterations,
        "detected_cwes": sorted(detected_cwes),
        "raw_warm_ms": warm_latencies,
        "slo_thresholds": {"max_cold_ms": max_cold_ms, "max_warm_p95_ms": max_warm_p95_ms},
        "all_slos_passed": cold_ok and warm_ok,
    }
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Cerberus single-sample latency benchmark.")
    parser.add_argument("--iterations", type=int, default=30)
    parser.add_argument("--max-cold-ms", type=float, default=100.0)
    parser.add_argument("--max-warm-p95-ms", type=float, default=20.0)
    parser.add_argument("--output-json", default=None)
    args = parser.parse_args()
    try:
        summary = asyncio.run(
            run_benchmark(
                iterations=args.iterations,
                max_cold_ms=args.max_cold_ms,
                max_warm_p95_ms=args.max_warm_p95_ms,
            )
        )
        if args.output_json:
            out_path = Path(args.output_json)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        if not summary["all_slos_passed"]:
            print(
                f"SLO violation: cold={summary['cold_ms']:.2f}ms (max {args.max_cold_ms}ms), "
                f"warm_p95={summary['warm_p95_ms']:.2f}ms (max {args.max_warm_p95_ms}ms)",
                file=sys.stderr,
            )
            return 1
        print(f"\nBenchmark passed SLOs across {summary['iterations']} warm iterations.")
        return 0
    except Exception as e:
        print(f"Benchmark failed: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
