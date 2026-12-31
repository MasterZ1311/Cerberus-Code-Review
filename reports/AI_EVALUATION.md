# Cerberus — AI/LLM Systems & Multi-Agent Intelligence Evaluation
**Architecture:** Pluggable Multi-Provider Foundation + Deterministic AST Heuristic Core  
**Agent Panel:** 7 Specialized Autonomous Agents  
**Consensus Engine:** Trade-Off Arbitration & Invariant-Guarded Consensus  
**Date:** 2026-11-15  

---

## 1. AI/LLM Systems Architecture Overview

Cerberus implements a hybrid intelligence architecture that pairs high-speed, deterministic AST and regex heuristics with deep probabilistic reasoning powered by Large Language Models. This dual-layer approach provides two major advantages:
1. **Zero-Key Operational Independence:** The system performs comprehensive, actionable code reviews and generates AST-verified diff patches immediately out of the box without requiring third-party cloud API keys.
2. **Context-Aware Deep Synthesis:** When connected to an enterprise LLM provider, Cerberus enriches heuristic findings with semantic context, architectural reasoning, and nuanced trade-off arbitration.

```mermaid
flowchart TD
    CodeIn[Submitted Source Code & Context] --> ASTParse[AST & Syntax Verification Parser]
    ASTParse --> Polyglot[Polyglot Heuristic Engine]
    
    subgraph Multi_Agent_Panel["Multi-Agent Review Panel"]
        Polyglot -->|Baseline Findings| SA[Security Agent]
        Polyglot -->|Baseline Findings| PA[Performance Agent]
        Polyglot -->|Baseline Findings| QA[Quality Agent]
        Polyglot -->|Baseline Findings| AA[Architecture Agent]
        Polyglot -->|Baseline Findings| CA[Compliance Agent]
    end

    subgraph LLM_Layer["Pluggable Foundation Model Layer"]
        SA -.->|Optional LLM Synthesis| ProviderRouter{Provider Factory}
        PA -.->|Optional LLM Synthesis| ProviderRouter
        QA -.->|Optional LLM Synthesis| ProviderRouter
        AA -.->|Optional LLM Synthesis| ProviderRouter
        CA -.->|Optional LLM Synthesis| ProviderRouter
        
        ProviderRouter --> Watsonx[IBM Watsonx.ai]
        ProviderRouter --> OpenAI[OpenAI GPT-4o / O1]
        ProviderRouter --> Ollama[Local Ollama / Llama 3]
        ProviderRouter --> OpenRouter[OpenRouter Gateway]
        ProviderRouter --> CircuitBreaker[Circuit Breaker & Fallback]
    end

    Multi_Agent_Panel --> Dedup[Finding Deduplication & Normalization]
    Dedup --> ConsensusAgent[Consensus Agent\nArbitration & Safety Invariant]
    ConsensusAgent --> CodeFixer[Code Fixer Agent]
    CodeFixer --> PatchPipeline[5-Stage Patch Verification Pipeline]
```

---

## 2. Pluggable Provider Ecosystem

The provider subsystem (`cerberus/providers/`) implements the Abstract Factory pattern (`BaseLLMProvider`), ensuring zero vendor lock-in and seamless hot-swapping at runtime via configuration or the `/api/v1/config/runtime` endpoint.

| Provider | Class Implementation | Primary Use Case & Characteristics |
|---|---|---|
| **Heuristic Engine** | `HeuristicEngine` | Default zero-dependency local engine. Evaluates syntax trees, regular expression rules, and algorithmic complexity in <5ms. |
| **IBM Watsonx** | `WatsonxProvider` | Enterprise deployments requiring Granite or Llama 3 on IBM Cloud, with IAM token caching and regional endpoints. |
| **OpenAI** | `OpenAIProvider` | Cloud deployments leveraging GPT-4o or GPT-4 Turbo with structured JSON mode and token accounting. |
| **Ollama** | `OllamaProvider` | Air-gapped and local sovereign infrastructure (e.g. `codellama`, `llama3`, `deepseek-coder`) with zero data egress. |
| **OpenRouter** | `OpenRouterProvider` | Multi-model fallback router supporting dynamic model failover and competitive pricing. |

### Robust Provider Resilience (Circuit Breaker & JSON Repair)
- **Circuit Breaker:** Tracks consecutive failed provider invocations. If 3 consecutive timeouts or connection errors occur, the circuit opens for 60 seconds, routing subsequent agent requests directly to the deterministic heuristic engine without latency penalties.
- **Robust JSON Extraction (`parse_llm_json`):** LLM outputs rarely conform to pristine JSON syntax under edge cases. The Cerberus parser handles:
  - Extraneous conversational text before and after JSON blocks.
  - Markdown code fences (````json ... ````).
  - Trailing commas in arrays and dictionaries (`{"a": 1,}`).
  - Unescaped newlines and control characters inside string literals.

---

## 3. Specialized Multi-Agent Review Roles

Each agent in Cerberus is an autonomous specialist operating under a defined domain charter:

### 3.1 Security Agent (`SecurityAgent`)
- **Domain:** OWASP Top 10 vulnerabilities, injection flaws, hardcoded credentials, weak cryptography, insecure deserialization, SSRF, and path traversal.
- **Scoring Model:** Deductions from 100 based on CVSS severity (Critical: -30, High: -20, Medium: -10, Low: -5).
- **Standards Mapped:** CWE-89 (SQLi), CWE-78 (Command Injection), CWE-798 (Secrets), CWE-328 (Weak Crypto), CWE-502 (Deserialization), CWE-94 (Code Injection), CWE-295 (Disabled TLS), CWE-330 (Weak PRNG), CWE-918 (SSRF), CWE-22 (Path Traversal), CWE-79 (DOM XSS), CWE-1321 (Prototype Pollution).

### 3.2 Performance Agent (`PerformanceAgent`)
- **Domain:** Algorithmic complexity, quadratic loop nesting $O(n^2)$, memory bloat from in-loop string concatenation, N+1 database queries, and redundant object allocations.
- **Scoring Model:** High: -25, Medium: -15, Low: -5.

### 3.3 Quality & Maintainability Agent (`QualityAgent`)
- **Domain:** Code readability, documentation coverage (missing function/class docstrings), excessively long methods (>40 lines), bare `except:` clauses, and wildcard namespace pollution (`from module import *`).
- **Scoring Model:** Medium: -15, Low: -8, Info: -3.

### 3.4 Architecture Agent (`ArchitectureAgent`)
- **Domain:** Modularity, deep parent package coupling (`from ..parent import`), circular self-imports, God Object anti-patterns (>15 methods or >250 lines), excessive function parameters (tramp data $>6$ args), and external package fan-out ($>12$ external libraries).

### 3.5 Compliance & Regulatory Agent (`ComplianceAgent`)
- **Domain:** Statutory privacy and data security mandates:
  - **HIPAA:** PHI in cleartext URLs, unencrypted medical identifiers.
  - **GDPR:** Article 5 data minimization, sensitive personal identifiers in query strings.
  - **PCI-DSS:** Cardholder data exposure (PAN, CVV, expiry), verified via Luhn algorithm validation.
  - **SOC 2 & ISO 27001:** Sensitive credential logging in application output.

---

## 4. Collaborative Consensus & Safety Invariant Guard

A common failure mode in multi-agent architectures is contradictory advice (e.g. Performance Agent recommending in-memory caching of raw database rows while Security Agent mandates data minimization and encryption).

The **Consensus Agent** (`ConsensusAgent`) acts as panel moderator, applying deterministic arbitration principles:
1. **Security Invariant:** Security and cryptographic validations supersede raw execution speed. Caching or background queues must be used to mitigate latency rather than relaxing input validation.
2. **Compliance Invariant:** Statutory data protections (HIPAA, GDPR, PCI-DSS) are non-negotiable legal mandates and supersede stylistic brevity.
3. **Decoupling Invariant:** Circular dependencies must be resolved via dependency inversion or domain event boundaries.

### Deterministic Safety Invariant Enforcement
To prevent LLM hallucinations from downgrading any deterministic gate, `ConsensusAgent` defines a strict action rank (`MERGE_READY < NEEDS_REVISION < BLOCKED_ON_ISSUES`) and reapplies every deterministic condition after LLM arbitration:
```python
enforced_action, enforced_verdict, enforced_reasons = self._determine_deterministic_action(
    findings, agent_scores
)
if _ACTION_RANK[consensus_data["pr_action"]] < _ACTION_RANK[enforced_action]:
    downgraded = True
    consensus_data["llm_override_enforced"] = True
    consensus_data["pr_action"] = enforced_action
    consensus_data["verdict"] = enforced_verdict
    consensus_data["deterministic_reasons"] = enforced_reasons
```
Deterministic conditions enforced unconditionally:
- **`BLOCKED_ON_ISSUES`:** `critical_count > 0`, `high_count >= 2`, or `min_score < 50.0`.
- **`NEEDS_REVISION`:** `high_count > 0`, `medium_count >= 1`, or `min_score < 80.0`.

LLM arbitration may escalate a verdict (e.g., `MERGE_READY` → `NEEDS_REVISION` or `BLOCKED_ON_ISSUES`), but may never downgrade below the deterministic floor. When a downgrade is rejected, the LLM's summary/verdict/action plan are suppressed so the response cannot contradict the enforced action. All override paths are covered by `tests/test_consensus_override_invariants.py`.

---

## 5. Reproducible Evaluation Benchmarks & Accuracy Metrics

Previous revisions quoted unverified accuracy claims (`98.7%` recall, `1.4%` false positive rate, `99.2%` zero-regression fix application) without a published held-out corpus or raw results. Those figures have been **removed** and replaced with reproducible measurements generated by:

```bash
python scripts/evaluate_accuracy.py --corpus evaluation/security_corpus.json --output reports/evaluation_results.json
```

- **Pinned Corpus:** [`evaluation/security_corpus.json`](../evaluation/security_corpus.json) (v1.0.0, SHA-256 `3e99f4414180...`, **N = 30**: 16 vulnerable, 14 clean/false-positive traps across Python, JavaScript, Go, and Java).
- **Raw Per-Case Outcomes & Omissions:** [`reports/evaluation_results.json`](evaluation_results.json).

| Evaluation Mode | Sample Size | TP / FP / TN / FN | Precision | Recall | F1 | False Positive Rate | CWE Exact Match | Truncation / Omissions |
|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **Offline Heuristic (`SecurityAgent`, LLM disabled)** | 30 (16 vuln, 14 clean) | 10 / 1 / 13 / 6 | **90.91%** | **62.50%** | **74.07%** | **7.14%** | 10 / 16 (62.50%) | 0 |
| **Live-Provider LLM (Hybrid)** | — | — | *Not measured* | *Not measured* | *Not measured* | *Not measured* | *Not measured* | *Not measured* |

**Known Offline Heuristic Limitations Observed on Pinned Corpus:**
- **False Positive (1):** `py-tls-clean-verify-true-001` — `requests.get(url, verify=True, timeout=10)` triggers `CWE-918` (SSRF) because `url` is a parameter rather than a literal.
- **False Negatives (6):** `py-prng-random-token-001` (`random.randint`, CWE-330), `py-path-traversal-001` (`open("/var/reports/" + filename)`, CWE-22), `py-sql-concat-002` (`DELETE ... + order_id`, CWE-89), `js-dom-xss-001` (`innerHTML = comment`, CWE-79), `js-child-process-exec-001` (``exec(`ls -la ${dir}`)``, CWE-78), `java-sqli-concat-001` (`executeQuery("SELECT ... " + name)`, CWE-89).

Live-provider LLM metrics are intentionally **not estimated** here; reproduce them separately with configured credentials via `python scripts/evaluate_accuracy.py --live-provider --output reports/evaluation_live_results.json`.

**Measured Latency Benchmark (`tests/performance/benchmark_review.py`, raw samples in [`reports/benchmark_results.json`](benchmark_results.json)):**
- Cached P50 (tiny): **0.09 ms** (SLO `< 5 ms` — PASS)
- Cold P50 (medium, 1,789 bytes): **28.41 ms** (SLO `< 50 ms` — PASS)
- Warm P95 (medium): **0.19 ms** (SLO `< 100 ms` — PASS)
- Cache Speedup (medium): **180.5x** (SLO `> 5x` — PASS)

---

## 6. Context Window & Token Optimization

- **Line Bounding:** Source files analyzed by regular expressions are bounded to 10,000 characters per line to eliminate ReDoS vulnerabilities (`_safe_scan_line`).
- **Overlapping Window Chunking (`SecurityAgent`):** Deterministic AST/regex heuristics always scan the complete file with zero truncation. For cloud LLM analysis, `split_code_into_chunks` (`cerberus/agents/ai_helper.py`) splits source code into line-aligned overlapping 12,000-character windows (15-line overlap, up to 8 chunks / ~96,000 chars), adjusts finding line numbers by chunk offset, deduplicates overlap findings, and records `llm_chunks_analyzed`, `llm_truncated`, and `llm_omitted_chars` in `AgentResult.metadata` (logging a warning if any tail remains omitted).
- **Docstring Stripping:** Heuristic scans extract docstring ranges via AST inspection (`_extract_docstring_lines`), preventing comments and docstrings from triggering false-positive security findings.
- **Multi-Parameter Cache Fingerprint:** Identical source code evaluated under the same configuration avoids duplicate LLM calls entirely on cache hits.

