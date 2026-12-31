# Cerberus — AI-DLC Evidence & Jury Acceptance Bundle

**Target Evaluation:** KAIROS 2027 Practice Technical Evaluation (27 Dec 2026, base commit `1952f57` on `MZ-Main`)
**Remediation Branch:** `fix/kairos-evaluation-findings`
**Date:** 2026-12-31

This document organizes factual, repository-linked evidence for the six jury acceptance checks and AI-DLC process gates. Missing historical records or live jury actions are called out explicitly rather than fabricated.

---

## 1. Acceptance Criteria & Verification Mapping

| Check | Requirement | Status | Reproducible Evidence / Command |
|---|---|:---:|---|
| **01** | Known-vulnerable snippet & clean equivalent from clean isolated environment | Verified locally | `tests/performance/benchmark_review.py` asserts `CWE-89` + `should_block=True` on SQLi snippet and `0` high/critical findings + `should_block=False` on clean equivalent. Full pinned corpus: `scripts/evaluate_accuracy.py`. |
| **02** | Multi-file project upload, review, negative-input handling, auth & export end-to-end | Verified in pytest | `tests/test_zip_review.py` (10 tests), `tests/test_privilege_escalation.py` (6), `tests/test_multi_tenant_isolation.py` (6), `tests/test_m1_security_challenge.py` (75), `tests/test_perfect_10_evaluation.py` (SARIF v2.1.0), `tests/test_perfect_10_capabilities_extension.py` (GitLab/GitHub exports). Live UI walkthrough still required for jury. |
| **03** | Apply suggested patch to disposable copy & run original behavioral regression tests | Verified locally | `PatchVerificationPipeline.verify_patch()` (`cerberus/core/patch_verifier.py`) stops at `STATIC_ANALYSIS_PASSED` (`semantic_safety_verified=False`) without behavioral tests, and executes tests in a disposable `tempfile.TemporaryDirectory` (`shell=False`, minimal env) before returning `REGRESSION_FREE`. Verified by `tests/test_master_hardening_suite.py`. |
| **04** | Exact `pip-audit` failure & green verification after remediation | Verified locally; CI re-run pending push | Baseline failure on `1952f57` (`orjson==3.13.0`: `PYSEC-2026-4403..4406`; `filelock==4.2.10`: 30 CVEs) and post-remediation clean runs recorded in [`reports/TEST_RESULTS.md`](TEST_RESULTS.md#2-supply-chain-remediation-pip-audit--before-vs-after). |
| **05** | Labeled dataset & raw metrics supporting recall/FPR | Verified locally (offline); live LLM pending | [`evaluation/security_corpus.json`](../evaluation/security_corpus.json) (30 labeled cases), [`scripts/evaluate_accuracy.py`](../scripts/evaluate_accuracy.py), and [`reports/evaluation_results.json`](evaluation_results.json). Live-provider metrics explicitly marked `not_measured`. |
| **06** | Team acceptance criteria, rejected design alternative, failure/fix/test record & individual contributions | Documented below (team confirmation recommended) | Derived strictly from committed ADRs, git history, CI run #66, and this remediation pass. |

---

## 2. Rejected Design Alternatives

1. **Retaining `langchain` / `langgraph` vs. Removing Unused Orchestration Dependencies:**
   - *Alternative rejected:* Keeping `langchain==1.3.17` and `langgraph==1.2.11` (and waiving `orjson==3.13.0` CVEs in `.trivyignore` or pinning an older `orjson` release).
   - *Evidence & decision:* Source search confirmed zero imports of `langchain`, `langgraph`, or `orjson` anywhere in `cerberus/`, `tests/`, `scripts/`, or `demo/`. All `orjson` releases `2.0.10–3.13.0` are affected by `PYSEC-2026-4403` with no upstream patch available. Removing the unused packages eliminated 26 transitive dependencies and all 4 advisories with zero functional regression.
2. **Cloud-Only LLM Engine vs. Offline Heuristic Default:**
   - Documented in [`docs/adr/0003-zero-config-heuristic-engine.md`](../docs/adr/0003-zero-config-heuristic-engine.md): requiring cloud API keys upfront was rejected due to onboarding friction, cost, and air-gapped privacy constraints.
3. **Additional Architecture Decisions:** See [`docs/adr/README.md`](../docs/adr/README.md) (`ADR-0001` through `ADR-0006`).

---

## 3. Concrete Failure / Fix / Test Records

### Record A — CI Run #66 `pip-audit` Failure (`orjson` + `filelock`)
- **Failure:** GitHub Actions CI run #66 (`51063185515`) on `1952f57` failed in job `Dependency Audit, Trivy, Secret Scan & SBOM` with exit code 1 (`orjson 3.13.0`: `PYSEC-2026-4403..4406`). Local audit also found 30 CVEs in `filelock 4.2.10` (`requirements-ci-tools-lock.txt`).
- **Fix:** Removed unused `langchain`/`langgraph` from `pyproject.toml` and `requirements.txt`; regenerated hashed lockfiles (`requirements-lock.txt` drops `orjson` + 25 unused packages; `requirements-ci-tools-lock.txt` bumps `filelock` to `4.7.0`).
- **Verification:** `pip-audit` passed with 0 vulnerabilities on both lockfiles; `scripts/check_lockfile_drift.py --check-regen` passed; full pytest suite passed (692 passed, 4 skipped).

### Record B — Duplicate `eval()` Concealment & Static-Only `REGRESSION_FREE`
- **Failure:** `PatchVerificationPipeline` compared findings solely by lowercased title sets and marked patches `REGRESSION_FREE` without running behavioral tests. Additionally, `HeuristicEngine.analyze_security` had an early `break` in its `eval()`/`exec()` loop (line 311), hiding a second `eval()` introduced on line 3.
- **Fix:** Switched to `Counter`-based `(rule_key, cwe_id, location, severity)` multiset diffing with severity escalation rejection and isolated disposable behavioral test execution in `cerberus/core/patch_verifier.py`; removed the early `break` in `cerberus/providers/heuristic_engine.py`.
- **Test:** `tests/test_master_hardening_suite.py::test_multi_stage_patch_verification_pipeline` and `test_patch_verifier_stable_identity_and_severity_escalation` failed before removing the `break` and now pass.

### Record C — Consensus LLM Downgrade Paths
- **Failure:** `ConsensusAgent.analyze()` only blocked LLM downgrades to `MERGE_READY` when `critical_count > 0 or high_count >= 2`, omitting `min_score < 50.0`, `BLOCKED_ON_ISSUES → NEEDS_REVISION`, and all `NEEDS_REVISION` deterministic floors (`high_count > 0`, `medium_count >= 1`, `min_score < 80.0`).
- **Fix:** Extracted `_determine_deterministic_action()` and enforced `_ACTION_RANK` floor unconditionally after LLM arbitration; suppressed contradictory LLM summary/verdict text when overridden.
- **Test:** `tests/test_consensus_override_invariants.py` (14 parametrized override paths, all passing).

---

## 4. Contributor Summary (from `git shortlog -sn MZ-Main`)

| Author | Commits on `MZ-Main` | Note |
|---|:---:|---|
| `Viswanathan` (`CodeSorcerer-007`) | 39 | Engineering hardening, CI, tests, documentation, branding cleanup |
| `MasterZ1311` | 35 | Core repo setup, docs deduplication/archival (`1952f57`), platform features |

*Note:* Commit counts do not replace individual team member defense during live judging; confirm exact ownership of original design brief and modules with both contributors before final presentation.

---

## 5. Remaining Items Requiring Human / External Action

1. **Push & Re-run External CI:** Push `fix/kairos-evaluation-findings` (or merge via PR into `MZ-Main`) so GitHub Actions executes Python 3.11/3.12/3.13 matrix, Trivy, TruffleHog, Docker Compose smoke test, and `benchmarks.yml` with raw JSON artifact upload.
2. **Witnessed Technical Demo:** Replace or supplement the silent clip (`assets/cerberus_demo.mp4`) with a live narrated walkthrough covering multi-file upload, negative inputs, auth/RBAC, SARIF export, patch application with behavioral tests, and Q&A defense.
3. **Original Brief & Contemporaneous Records:** Attach the team's original pre-build problem brief / user acceptance criteria if maintained outside git.
4. **Live-Provider Accuracy Run:** Run `python scripts/evaluate_accuracy.py --live-provider --output reports/evaluation_live_results.json` with API credentials to publish live-provider metrics separately from offline heuristic metrics.
