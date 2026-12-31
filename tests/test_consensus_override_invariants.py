"""
Regression tests ensuring ConsensusAgent reapplies every deterministic blocking and
revision condition after LLM arbitration (F-04).
"""

import json

import pytest

from cerberus.agents.consensus_agent import ConsensusAgent
from cerberus.models.schemas import Finding, SeverityEnum
from cerberus.providers.base import BaseLLMProvider


class _StubLLMProvider(BaseLLMProvider):
    """Deterministic stub returning a controlled consensus JSON payload."""

    def __init__(self, pr_action: str, summary: str = "LGTM ship it!", verdict: str = "Ready to merge!"):
        self._payload = json.dumps(
            {
                "pr_action": pr_action,
                "consensus_summary": summary,
                "verdict": verdict,
                "priority_action_plan": ["Ship immediately"],
            }
        )

    async def is_available(self) -> bool:
        return True

    async def generate_response(self, system_prompt: str, user_prompt: str) -> str:
        return self._payload


def _finding(severity: SeverityEnum, idx: int = 1) -> Finding:
    return Finding(
        id=f"TEST-{idx}",
        severity=severity,
        category="security",
        title=f"{severity.value} issue {idx}",
        message=f"Test finding {idx}",
        line=idx,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "findings,scores,proposed,expected",
    [
        # Critical finding blocks against both MERGE_READY and NEEDS_REVISION
        ([_finding(SeverityEnum.CRITICAL)], {"security": 90.0}, "MERGE_READY", "BLOCKED_ON_ISSUES"),
        ([_finding(SeverityEnum.CRITICAL)], {"security": 90.0}, "NEEDS_REVISION", "BLOCKED_ON_ISSUES"),
        # Two high findings block against both MERGE_READY and NEEDS_REVISION
        ([_finding(SeverityEnum.HIGH, 1), _finding(SeverityEnum.HIGH, 2)], {"security": 90.0}, "MERGE_READY", "BLOCKED_ON_ISSUES"),
        ([_finding(SeverityEnum.HIGH, 1), _finding(SeverityEnum.HIGH, 2)], {"security": 90.0}, "NEEDS_REVISION", "BLOCKED_ON_ISSUES"),
        # Specialist score below 50 blocks even with zero critical/high findings
        ([], {"security": 42.0}, "MERGE_READY", "BLOCKED_ON_ISSUES"),
        ([], {"security": 42.0}, "NEEDS_REVISION", "BLOCKED_ON_ISSUES"),
        ([_finding(SeverityEnum.INFO)], {"performance": 49.9}, "MERGE_READY", "BLOCKED_ON_ISSUES"),
        ([_finding(SeverityEnum.INFO)], {"performance": 49.9}, "NEEDS_REVISION", "BLOCKED_ON_ISSUES"),
        # Single high finding cannot be downgraded to MERGE_READY
        ([_finding(SeverityEnum.HIGH)], {"security": 90.0}, "MERGE_READY", "NEEDS_REVISION"),
        # Single medium finding cannot be downgraded to MERGE_READY
        ([_finding(SeverityEnum.MEDIUM)], {"quality": 90.0}, "MERGE_READY", "NEEDS_REVISION"),
        # Specialist score below 80 cannot be downgraded to MERGE_READY
        ([_finding(SeverityEnum.LOW)], {"quality": 75.0}, "MERGE_READY", "NEEDS_REVISION"),
        ([], {"architecture": 60.0}, "MERGE_READY", "NEEDS_REVISION"),
        # Escalation by LLM IS permitted
        ([], {"security": 100.0}, "NEEDS_REVISION", "NEEDS_REVISION"),
        ([_finding(SeverityEnum.MEDIUM)], {"quality": 90.0}, "BLOCKED_ON_ISSUES", "BLOCKED_ON_ISSUES"),
    ],
)
async def test_consensus_override_paths(findings, scores, proposed, expected):
    agent = ConsensusAgent(provider=_StubLLMProvider(proposed))
    result = await agent.generate_consensus(
        code="x = 1\n",
        findings=findings,
        agent_scores=scores,
    )
    assert result["pr_action"] == expected

    # Verify analyze() produces matching finding title & does not leak contradictory LGTM summary on override
    agent_result = await agent.analyze(
        code="x = 1\n",
        context={"findings": findings, "agent_scores": scores},
    )
    assert expected.replace("_", " ") in agent_result.findings[0].title
    if result["llm_override_enforced"]:
        assert "LGTM ship it!" not in agent_result.findings[0].message
        assert "Ready to merge!" not in (agent_result.findings[0].explanation or "")
