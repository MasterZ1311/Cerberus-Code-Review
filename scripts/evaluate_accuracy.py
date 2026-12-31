#!/usr/bin/env python3
"""
Reproducible Security Accuracy Evaluator for Cerberus.
Runs SecurityAgent against a pinned labeled corpus (evaluation/security_corpus.json),
reports per-case outcomes, omissions, truncation stats, and aggregate precision/recall/FPR,
and keeps offline heuristic metrics strictly separate from live-provider LLM metrics.
"""

import argparse
import asyncio
import hashlib
import json
import platform
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Dict, List

from cerberus.agents.security_agent import SecurityAgent
from cerberus.models.schemas import SeverityEnum
from cerberus.providers.base import BaseLLMProvider


class _DisabledProvider(BaseLLMProvider):
    """Explicit offline stub guaranteeing zero network/LLM calls during heuristic evaluation."""

    async def is_available(self) -> bool:
        return False

    async def generate_response(self, system_prompt: str, user_prompt: str) -> str:
        raise RuntimeError("Offline heuristic evaluation forbids LLM invocations")


def _compute_metrics(outcomes: List[Dict[str, Any]]) -> Dict[str, Any]:
    tp = sum(1 for o in outcomes if o["classification"] == "TP")
    fp = sum(1 for o in outcomes if o["classification"] == "FP")
    tn = sum(1 for o in outcomes if o["classification"] == "TN")
    fn = sum(1 for o in outcomes if o["classification"] == "FN")

    vuln_total = tp + fn
    clean_total = tn + fp
    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / vuln_total if vuln_total > 0 else 0.0
    fpr = fp / clean_total if clean_total > 0 else 0.0
    f1 = (2 * precision * recall) / (precision + recall) if (precision + recall) > 0 else 0.0
    accuracy = (tp + tn) / len(outcomes) if outcomes else 0.0

    cwe_expected_cases = [o for o in outcomes if o["expected_cwes"]]
    cwe_matched_cases = sum(
        1 for o in cwe_expected_cases if set(o["expected_cwes"]).issubset(set(o["detected_cwes"]))
    )
    cwe_exact_recall = cwe_matched_cases / len(cwe_expected_cases) if cwe_expected_cases else 0.0

    return {
        "total_cases": len(outcomes),
        "vulnerable_cases": vuln_total,
        "clean_cases": clean_total,
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn,
        "precision_pct": round(precision * 100.0, 2),
        "recall_pct": round(recall * 100.0, 2),
        "f1_pct": round(f1 * 100.0, 2),
        "false_positive_rate_pct": round(fpr * 100.0, 2),
        "accuracy_pct": round(accuracy * 100.0, 2),
        "cwe_exact_match_cases": cwe_matched_cases,
        "cwe_exact_recall_pct": round(cwe_exact_recall * 100.0, 2),
    }


async def evaluate_corpus(corpus_path: Path, use_live_provider: bool = False) -> Dict[str, Any]:
    raw_bytes = corpus_path.read_bytes()
    corpus_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    corpus = json.loads(raw_bytes.decode("utf-8"))
    cases = corpus["cases"]

    agent = SecurityAgent(provider=None if use_live_provider else _DisabledProvider())
    outcomes: List[Dict[str, Any]] = []
    omissions: List[Dict[str, Any]] = []

    for case in cases:
        result = await agent.analyze(
            code=case["code"],
            language=case["language"],
            context={"filename": case["filename"]},
        )
        detected_findings = [
            f
            for f in result.findings
            if f.severity in (SeverityEnum.CRITICAL, SeverityEnum.HIGH, SeverityEnum.MEDIUM)
        ]
        detected_cwes = sorted({f.cwe_id for f in detected_findings if f.cwe_id})
        predicted_vulnerable = len(detected_findings) > 0
        expected_vulnerable = bool(case["expected_vulnerable"])

        if expected_vulnerable and predicted_vulnerable:
            classification = "TP"
        elif not expected_vulnerable and predicted_vulnerable:
            classification = "FP"
        elif not expected_vulnerable and not predicted_vulnerable:
            classification = "TN"
        else:
            classification = "FN"

        meta = result.metadata or {}
        if meta.get("llm_truncated") or meta.get("heuristic_truncated"):
            omissions.append(
                {
                    "id": case["id"],
                    "llm_truncated": bool(meta.get("llm_truncated")),
                    "llm_omitted_chars": int(meta.get("llm_omitted_chars", 0)),
                    "heuristic_truncated": bool(meta.get("heuristic_truncated")),
                }
            )

        outcomes.append(
            {
                "id": case["id"],
                "language": case["language"],
                "category": case["category"],
                "expected_vulnerable": expected_vulnerable,
                "predicted_vulnerable": predicted_vulnerable,
                "classification": classification,
                "expected_cwes": case["expected_cwes"],
                "detected_cwes": detected_cwes,
                "score": result.score,
                "finding_count": len(detected_findings),
                "finding_titles": [f.title for f in detected_findings],
                "chars": len(case["code"]),
                "llm_used": bool(meta.get("llm_used")),
                "llm_chunks_analyzed": int(meta.get("llm_chunks_analyzed", 0)),
                "llm_truncated": bool(meta.get("llm_truncated")),
            }
        )

    metrics = _compute_metrics(outcomes)
    mode_key = "live_llm_provider" if use_live_provider else "offline_heuristic"
    other_key = "offline_heuristic" if use_live_provider else "live_llm_provider"

    return {
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "corpus_path": str(corpus_path),
        "corpus_version": corpus.get("corpus_version", "unknown"),
        "corpus_sha256": corpus_sha256,
        mode_key: {
            "status": "measured",
            "metrics": metrics,
            "omissions": omissions,
            "cases": outcomes,
        },
        other_key: {
            "status": "not_measured",
            "reason": (
                "Offline evaluation mode run with LLM provider disabled."
                if not use_live_provider
                else "Live-provider run executed; run without --live-provider for offline heuristic metrics."
            ),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate Cerberus SecurityAgent on pinned labeled corpus.")
    parser.add_argument("--corpus", default="evaluation/security_corpus.json", help="Path to labeled JSON corpus")
    parser.add_argument("--output", default=None, help="Path to write JSON evaluation results")
    parser.add_argument("--live-provider", action="store_true", help="Run with configured live LLM provider")
    args = parser.parse_args()

    corpus_path = Path(args.corpus)
    if not corpus_path.is_file():
        print(f"Corpus file not found: {corpus_path}", file=sys.stderr)
        return 1

    report = asyncio.run(evaluate_corpus(corpus_path, use_live_provider=args.live_provider))
    mode_key = "live_llm_provider" if args.live_provider else "offline_heuristic"
    m = report[mode_key]["metrics"]
    print(
        f"Mode: {mode_key} | Corpus v{report['corpus_version']} (sha256:{report['corpus_sha256'][:12]}) | "
        f"N={m['total_cases']} (vuln={m['vulnerable_cases']}, clean={m['clean_cases']})\n"
        f"TP={m['tp']} FP={m['fp']} TN={m['tn']} FN={m['fn']}\n"
        f"Precision={m['precision_pct']:.2f}% Recall={m['recall_pct']:.2f}% F1={m['f1_pct']:.2f}% "
        f"FPR={m['false_positive_rate_pct']:.2f}% CWE-Match={m['cwe_exact_match_cases']}/{m['vulnerable_cases']} "
        f"({m['cwe_exact_recall_pct']:.2f}%)\n"
        f"Omissions/Truncated={len(report[mode_key]['omissions'])}"
    )

    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"Saved raw per-case evaluation output to {out_path}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
