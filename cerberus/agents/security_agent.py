"""
Security Agent: Specializes in Threat Modeling, Vulnerability Detection, and OWASP Compliance.
Combines deterministic AST / regex heuristics with configurable LLM provider reasoning.
"""

import logging
import time
from typing import Any, Dict, List, Optional

from cerberus.agents.ai_helper import (
    build_findings_from_llm,
    compute_composite_score,
    merge_findings,
    parse_llm_json,
    split_code_into_chunks,
)
from cerberus.agents.base import BaseAgent
from cerberus.models.schemas import AgentResult, Finding
from cerberus.providers import get_llm_provider
from cerberus.providers.base import BaseLLMProvider
from cerberus.providers.heuristic_engine import HeuristicEngine

logger = logging.getLogger("cerberus.agents.security")


class SecurityAgent(BaseAgent):
    name = "security"
    version = "1.4.0"
    purpose = "Identify security vulnerabilities, secrets leakage, injection flaws, and CVSS risks"

    def __init__(self, provider: Optional[BaseLLMProvider] = None):
        self.provider = provider

    def get_capabilities(self) -> List[str]:
        return [
            "SQL Injection Detection (CWE-89)",
            "Command Injection (CWE-78)",
            "Hardcoded Credentials & API Secrets (CWE-798)",
            "Weak Cryptographic Algorithms (CWE-328)",
            "Insecure Object Deserialization (CWE-502)",
            "CVSS 3.1 Severity Scoring",
            "OWASP Top 10 Threat Analysis",
            "Exploitability Probability Estimation",
        ]

    async def analyze(
        self,
        code: str,
        language: str = "python",
        context: Optional[Dict[str, Any]] = None,
    ) -> AgentResult:
        start_time = time.perf_counter()

        # 1. Always execute baseline deterministic heuristic & AST rules across full source (no truncation)
        filename = (context or {}).get("filename")
        h_findings, h_score = HeuristicEngine.analyze_multi_language_security(
            code, language=language, filename=filename
        )

        final_findings = h_findings
        final_score = h_score
        total_chars = len(code)
        coverage_metadata: Dict[str, Any] = {
            "heuristic_total_chars": total_chars,
            "heuristic_truncated": False,
            "llm_used": False,
            "llm_chunks_analyzed": 0,
            "llm_truncated": False,
            "llm_omitted_chars": 0,
        }

        # 2. Check if LLM foundation model provider is configured & available
        provider = self.provider or get_llm_provider(agent_name=self.name)
        if provider and await provider.is_available():
            try:
                chunks, was_truncated, omitted_chars = split_code_into_chunks(code, max_chars=12000)
                if was_truncated:
                    logger.warning(
                        "SecurityAgent LLM analysis capped at %d chunk(s); %d character(s) omitted from LLM pass "
                        "(full file was scanned by deterministic heuristics).",
                        len(chunks),
                        omitted_chars,
                    )

                system_prompt = (
                    "[ROLE]: Enterprise Application Security Specialist and vulnerability analyst.\n"
                    "[TASK]: Deeply analyze the provided source code for security vulnerabilities: injection flaws "
                    "(SQLi, Command Injection, XSS, Path Traversal), hardcoded credentials/secrets/API keys, weak "
                    "cryptography/hashing, insecure deserialization, broken authentication/authorization, and OWASP Top 10.\n"
                    "[CONSTRAINTS]: Return strictly a valid JSON object matching the requested schema. No conversational filler.\n"
                    "[FORMAT]:\n"
                    "{\n"
                    '  "score": 85.0,\n'
                    '  "findings": [\n'
                    "    {\n"
                    '      "severity": "critical|high|medium|low|info",\n'
                    '      "category": "injection|secrets|cryptography|auth|deserialization",\n'
                    '      "title": "Short title",\n'
                    '      "message": "Detailed description of vulnerability",\n'
                    '      "line": 1,\n'
                    '      "code_snippet": "offending line",\n'
                    '      "explanation": "Why this vulnerability matters",\n'
                    '      "recommendation": "How to fix it securely",\n'
                    '      "suggestion": "Safe replacement code",\n'
                    '      "cwe_id": "CWE-89",\n'
                    '      "cvss_score": 9.8\n'
                    "    }\n"
                    "  ]\n"
                    "}"
                )

                ai_findings: List[Finding] = []
                llm_scores: List[float] = []
                seen_llm_sigs = set()
                chunk_count = len(chunks)

                for chunk_idx, (chunk_text, start_line) in enumerate(chunks, 1):
                    window_note = (
                        f" (chunk {chunk_idx}/{chunk_count}, starting at line {start_line})" if chunk_count > 1 else ""
                    )
                    user_prompt = (
                        f"Review this {language} code{window_note} for security flaws and vulnerabilities:\n"
                        f"```{language}\n"
                        f"{chunk_text}\n"
                        f"```"
                    )

                    raw_response = await provider.generate_response(system_prompt, user_prompt)
                    llm_data = parse_llm_json(raw_response)

                    if llm_data and isinstance(llm_data, dict):
                        raw_findings = llm_data.get("findings", [])
                        chunk_findings = build_findings_from_llm(raw_findings, self.name, chunk_text)
                        for cf in chunk_findings:
                            if cf.line is not None and start_line > 1:
                                cf.line = cf.line + start_line - 1
                            sig = (cf.line, cf.category.lower(), (cf.cwe_id or "").upper(), cf.title.lower().strip())
                            if sig not in seen_llm_sigs:
                                seen_llm_sigs.add(sig)
                                ai_findings.append(cf)
                        if isinstance(llm_data.get("score"), (int, float)):
                            llm_scores.append(float(llm_data["score"]))

                coverage_metadata.update(
                    {
                        "llm_used": True,
                        "llm_chunks_analyzed": chunk_count,
                        "llm_truncated": was_truncated,
                        "llm_omitted_chars": omitted_chars,
                    }
                )
                if ai_findings or llm_scores:
                    final_findings = merge_findings(h_findings, ai_findings)
                    final_score = compute_composite_score(
                        final_findings,
                        llm_score=min(llm_scores) if llm_scores else None,
                        heuristic_score=h_score,
                    )
            except Exception as e:
                logger.warning("SecurityAgent LLM analysis failed; falling back to heuristic engine: %s", e)
                final_findings = h_findings
                final_score = h_score

        elapsed_ms = int((time.perf_counter() - start_time) * 1000)
        return AgentResult(
            name=self.name,
            status="completed",
            score=round(final_score, 1),
            execution_time_ms=elapsed_ms,
            findings=final_findings,
            metadata=coverage_metadata,
        )
