"""
Regression tests for SecurityAgent chunked LLM scanning (no silent 12k truncation)
and reproducible pinned-corpus accuracy evaluation (F-03).
"""

import json
from pathlib import Path

import pytest

from cerberus.agents.ai_helper import split_code_into_chunks
from cerberus.agents.security_agent import SecurityAgent
from cerberus.providers.base import BaseLLMProvider
from scripts.evaluate_accuracy import evaluate_corpus


class _RecordingLLMProvider(BaseLLMProvider):
    """Captures every chunk sent to the LLM and emits a finding if a marker is present."""

    def __init__(self, marker: str = "eval(tail_input)"):
        self.prompts: list[str] = []
        self.marker = marker

    async def is_available(self) -> bool:
        return True

    async def generate_response(self, system_prompt: str, user_prompt: str) -> str:
        self.prompts.append(user_prompt)
        findings = []
        if self.marker in user_prompt:
            # Find relative line inside the fenced code block
            block = user_prompt.split("```python\n", 1)[-1].rsplit("```", 1)[0]
            for idx, line in enumerate(block.splitlines(), 1):
                if self.marker in line:
                    findings.append(
                        {
                            "severity": "critical",
                            "category": "injection",
                            "title": "Marker eval detected",
                            "message": "Detected marker eval in chunk",
                            "line": idx,
                            "cwe_id": "CWE-94",
                        }
                    )
        return json.dumps({"score": 20.0 if findings else 100.0, "findings": findings})


def test_split_code_into_chunks_line_aligned_and_truncation_reporting():
    lines = [f"x_{i} = {i}  # padding line\n" for i in range(1000)]
    big_code = "".join(lines)
    chunks, truncated, omitted = split_code_into_chunks(big_code, max_chars=2000, overlap_lines=5, max_chunks=20)
    assert len(chunks) > 1
    assert truncated is False
    assert omitted == 0
    assert chunks[0][1] == 1
    assert chunks[-1][1] > 1

    # Tight max_chunks reports explicit truncation and omitted character count
    small_chunks, was_trunc, omitted_chars = split_code_into_chunks(
        big_code, max_chars=2000, overlap_lines=5, max_chunks=2
    )
    assert len(small_chunks) == 2
    assert was_trunc is True
    assert omitted_chars > 0


@pytest.mark.asyncio
async def test_security_agent_scans_past_12000_chars_with_chunk_line_offsets():
    # Construct >15,000 char source with vulnerability near the end
    padding = "".join(f"def helper_{i}():\n    return {i}\n" for i in range(450))
    assert len(padding) > 12000
    target_line = padding.count("\n") + 2
    code = padding + "def tail(tail_input):\n    return eval(tail_input)\n"

    provider = _RecordingLLMProvider(marker="eval(tail_input)")
    agent = SecurityAgent(provider=provider)
    result = await agent.analyze(code, language="python", context={"filename": "large.py"})

    assert len(provider.prompts) >= 2
    assert result.metadata is not None
    assert result.metadata["llm_used"] is True
    assert result.metadata["llm_chunks_analyzed"] >= 2
    assert result.metadata["llm_truncated"] is False
    assert result.metadata["llm_omitted_chars"] == 0
    # Vulnerability beyond char 12,000 must be detected with accurate full-file line number
    assert any(f.line == target_line and f.cwe_id == "CWE-94" for f in result.findings)


@pytest.mark.asyncio
async def test_evaluate_accuracy_reproduces_pinned_corpus_separating_offline_and_live():
    corpus_path = Path("evaluation/security_corpus.json")
    assert corpus_path.is_file()
    report = await evaluate_corpus(corpus_path, use_live_provider=False)
    assert report["offline_heuristic"]["status"] == "measured"
    assert report["live_llm_provider"]["status"] == "not_measured"
    metrics = report["offline_heuristic"]["metrics"]
    assert metrics["total_cases"] == len(report["offline_heuristic"]["cases"])
    assert metrics["tp"] + metrics["fp"] + metrics["tn"] + metrics["fn"] == metrics["total_cases"]
    assert len(report["corpus_sha256"]) == 64
