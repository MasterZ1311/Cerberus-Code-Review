"""
Multi-Stage Patch Verification Pipeline for Cerberus Code Fixer.
Validates generated patches across syntactic, differential, static-security, and optional
isolated behavioral regression test stages:
Stages: GENERATED -> SYNTAX_VALID -> APPLIED_CLEANLY -> STATIC_ANALYSIS_PASSED -> REGRESSION_FREE.

When no behavioral regression tests are provided, verification stops at
STATIC_ANALYSIS_PASSED (semantic_safety_verified=False) and does NOT claim REGRESSION_FREE.
No arbitrary code execution occurs unless behavioral test inputs are explicitly supplied,
in which case they execute in a disposable temporary workspace with a minimal environment.
"""

import difflib
import logging
import os
import re
import shutil

# subprocess is invoked only when callers supply explicit behavioral test inputs (shell=False, isolated tempdir, minimal env).
import subprocess  # nosec B404
import sys
import tempfile
from collections import Counter
from enum import Enum
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from pydantic import BaseModel, Field

from cerberus.core.syntax_verifier import SyntaxVerifier
from cerberus.models.schemas import Finding, SeverityEnum
from cerberus.providers.heuristic_engine import HeuristicEngine

logger = logging.getLogger("cerberus.patch_verifier")

_SEVERITY_RANK: Dict[SeverityEnum, int] = {
    SeverityEnum.INFO: 0,
    SeverityEnum.LOW: 1,
    SeverityEnum.MEDIUM: 2,
    SeverityEnum.HIGH: 3,
    SeverityEnum.CRITICAL: 4,
}


def _normalize_rule_key(finding: Finding) -> str:
    """Derive a stable rule identifier without trailing line-number suffixes."""
    if finding.id:
        base_id = re.sub(r"-\d+$", "", finding.id.strip().upper())
        if base_id:
            return base_id
    if finding.cwe_id:
        return f"{finding.category.strip().lower()}:{finding.cwe_id.strip().upper()}"
    return f"{finding.category.strip().lower()}:{finding.title.strip().lower()}"


def _finding_identity(finding: Finding, filename: str) -> Tuple[str, str, str, str]:
    """Return canonical (rule_key, cwe_id, location, severity) identity tuple."""
    rule_key = _normalize_rule_key(finding)
    cwe_id = (finding.cwe_id or "").strip().upper()
    location = f"{filename}:{finding.line}" if finding.line is not None else f"{filename}:global"
    severity = finding.severity.value
    return (rule_key, cwe_id, location, severity)


def _format_identity(identity: Tuple[str, str, str, str]) -> str:
    """Format a finding identity tuple into a deterministic human-readable identifier."""
    rule_key, cwe_id, location, severity = identity
    cwe_part = f"/{cwe_id}" if cwe_id else ""
    return f"{rule_key}{cwe_part}@{location}[{severity}]"


def _safe_rel_path(root: Path, rel_path: str) -> Path:
    """Resolve rel_path strictly under root, rejecting absolute paths and traversal."""
    candidate = Path(rel_path)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise ValueError(f"Unsafe path in isolated patch workspace: {rel_path}")
    resolved_root = root.resolve()
    resolved = (resolved_root / candidate).resolve()
    if resolved != resolved_root and resolved_root not in resolved.parents:
        raise ValueError(f"Path escapes isolated patch workspace: {rel_path}")
    return resolved


class PatchVerificationStage(str, Enum):
    GENERATED = "generated"
    SYNTAX_VALID = "syntax_valid"
    APPLIED_CLEANLY = "applied_cleanly"
    STATIC_ANALYSIS_PASSED = "static_analysis_passed"
    REGRESSION_FREE = "regression_free"
    REJECTED = "rejected"


class PatchVerificationResult(BaseModel):
    stage: PatchVerificationStage = PatchVerificationStage.GENERATED
    is_valid: bool = False
    semantic_safety_verified: bool = False
    behavioral_tests_status: str = "not_run"
    behavioral_tests_output: Optional[str] = None
    original_findings_count: int = 0
    remaining_findings_count: int = 0
    findings_resolved: List[str] = Field(default_factory=list)
    findings_remaining: List[str] = Field(default_factory=list)
    new_findings_introduced: List[str] = Field(default_factory=list)
    severity_escalations: List[str] = Field(default_factory=list)
    syntax_errors: List[str] = Field(default_factory=list)
    repaired_code: Optional[str] = None
    patch_diff: Optional[str] = None
    explanation: str = ""


class PatchVerificationPipeline:
    """
    Validates patches across syntactic, differential, static security, and optional
    isolated behavioral regression test stages.
    """

    @staticmethod
    def _run_static_analysis(code: str, language: str, filename: str) -> List[Finding]:
        """Run deterministic multi-language static analysis across security, perf, and quality."""
        sec_findings, _ = HeuristicEngine.analyze_multi_language_security(code, language=language, filename=filename)
        perf_findings, _ = HeuristicEngine.analyze_performance(code, language=language, filename=filename)
        qual_findings, _ = HeuristicEngine.analyze_quality(code, language=language, filename=filename)
        return sec_findings + perf_findings + qual_findings

    @staticmethod
    def _run_isolated_behavioral_tests(
        repaired_code: str,
        filename: str,
        test_code: Optional[str] = None,
        test_files: Optional[Dict[str, str]] = None,
        behavioral_test_cmd: Optional[List[str]] = None,
        project_dir: Optional[str] = None,
        test_timeout_seconds: int = 30,
    ) -> Tuple[str, str]:
        """
        Apply repaired_code to a disposable copy of the workspace and run behavioral tests.
        Returns (status, output_tail) where status is 'passed', 'failed', or 'timeout'.
        """
        with tempfile.TemporaryDirectory(prefix="cerberus_patch_verify_") as tmp_str:
            workspace = Path(tmp_str)

            if project_dir:
                src_dir = Path(project_dir).resolve()
                if not src_dir.is_dir():
                    return "failed", f"Project directory does not exist: {project_dir}"
                shutil.copytree(src_dir, workspace, dirs_exist_ok=True)

            target_file = _safe_rel_path(workspace, filename)
            target_file.parent.mkdir(parents=True, exist_ok=True)
            target_file.write_text(repaired_code, encoding="utf-8")

            for rel_path, content in (test_files or {}).items():
                dest = _safe_rel_path(workspace, rel_path)
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(content, encoding="utf-8")

            if test_code is not None:
                test_file = workspace / "test_patch_behavior.py"
                test_file.write_text(test_code, encoding="utf-8")

            cmd = list(behavioral_test_cmd) if behavioral_test_cmd else [sys.executable, "-m", "pytest", "-q"]
            minimal_env = {
                "PATH": os.environ.get("PATH", ""),
                "HOME": str(workspace),
                "TMPDIR": str(workspace),
                "TEMP": str(workspace),
                "TMP": str(workspace),
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONNOUSERSITE": "1",
                "PYTHONPATH": str(workspace),
            }
            for var in ("SYSTEMROOT", "WINDIR", "SystemDrive", "LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"):
                if var in os.environ:
                    minimal_env[var] = os.environ[var]

            try:
                # Explicit shell=False inside disposable tempdir with sanitized env.
                proc = subprocess.run(  # nosec B603
                    cmd,
                    cwd=str(workspace),
                    env=minimal_env,
                    capture_output=True,
                    text=True,
                    timeout=max(1, int(test_timeout_seconds)),
                    shell=False,
                )
            except subprocess.TimeoutExpired as exc:
                tail = ((exc.stdout or "") if isinstance(exc.stdout, str) else "")[-1000:]
                return "timeout", f"Behavioral tests timed out after {test_timeout_seconds}s.\n{tail}".strip()
            except OSError as exc:
                return "failed", f"Failed to execute behavioral test command: {exc}"

            combined = (proc.stdout + "\n" + proc.stderr).strip()[-2000:]
            if proc.returncode == 0:
                return "passed", combined
            return "failed", combined

    @classmethod
    def verify_patch(
        cls,
        original_code: str,
        repaired_code: str,
        language: str = "python",
        filename: str = "snippet.py",
        original_findings: Optional[List[Finding]] = None,
        test_code: Optional[str] = None,
        test_files: Optional[Dict[str, str]] = None,
        behavioral_test_cmd: Optional[List[str]] = None,
        project_dir: Optional[str] = None,
        test_timeout_seconds: int = 30,
    ) -> PatchVerificationResult:
        # Run baseline static analysis on original_code when caller did not supply original findings
        orig_findings = (
            list(original_findings)
            if original_findings is not None
            else cls._run_static_analysis(original_code, language=language, filename=filename)
        )
        result = PatchVerificationResult(original_findings_count=len(orig_findings), repaired_code=repaired_code)

        # 1. Stage: GENERATED
        if not repaired_code or not repaired_code.strip():
            result.stage = PatchVerificationStage.REJECTED
            result.explanation = "Repaired code is empty."
            return result

        result.stage = PatchVerificationStage.GENERATED

        # 2. Stage: SYNTAX_VALID
        is_syntax_valid, syntax_err = SyntaxVerifier.verify(repaired_code, language=language)
        if not is_syntax_valid:
            result.stage = PatchVerificationStage.REJECTED
            result.syntax_errors.append(syntax_err or "Syntax parsing failed")
            result.explanation = f"Repaired code contains syntax errors: {syntax_err}"
            return result

        result.stage = PatchVerificationStage.SYNTAX_VALID

        # 3. Stage: APPLIED_CLEANLY (In-Memory Unified Diff Verification)
        orig_lines = original_code.splitlines(keepends=False)
        rep_lines = repaired_code.splitlines(keepends=False)
        diff = list(
            difflib.unified_diff(orig_lines, rep_lines, fromfile=f"a/{filename}", tofile=f"b/{filename}", lineterm="")
        )
        result.patch_diff = "\n".join(diff) + "\n" if diff else ""

        if not diff and original_code == repaired_code:
            result.stage = PatchVerificationStage.SYNTAX_VALID
            result.is_valid = True
            result.explanation = "No modifications required; code is unchanged."
            return result

        result.stage = PatchVerificationStage.APPLIED_CLEANLY

        # 4. Stage: STATIC_ANALYSIS_PASSED (stable rule + CWE + location + severity multiset diff)
        new_all_findings = cls._run_static_analysis(repaired_code, language=language, filename=filename)
        result.remaining_findings_count = len(new_all_findings)

        orig_counter: Counter[Tuple[str, str, str, str]] = Counter(
            _finding_identity(f, filename) for f in orig_findings
        )
        new_counter: Counter[Tuple[str, str, str, str]] = Counter(
            _finding_identity(f, filename) for f in new_all_findings
        )

        resolved_counter = orig_counter - new_counter
        remaining_counter = orig_counter & new_counter
        introduced_counter = new_counter - orig_counter

        resolved = [_format_identity(ident) for ident in sorted(resolved_counter.elements())]
        remaining = [_format_identity(ident) for ident in sorted(remaining_counter.elements())]
        introduced_items = list(sorted(introduced_counter.elements()))
        introduced = [_format_identity(ident) for ident in introduced_items]

        # Detect severity escalations at the same (rule_key, cwe_id, location)
        orig_max_sev: Dict[Tuple[str, str, str], int] = {}
        for f in orig_findings:
            rule_key, cwe_id, location, _ = _finding_identity(f, filename)
            key = (rule_key, cwe_id, location)
            orig_max_sev[key] = max(orig_max_sev.get(key, -1), _SEVERITY_RANK[f.severity])

        escalations: List[str] = []
        for f in new_all_findings:
            rule_key, cwe_id, location, sev_val = _finding_identity(f, filename)
            key = (rule_key, cwe_id, location)
            new_rank = _SEVERITY_RANK[f.severity]
            if key in orig_max_sev and new_rank > orig_max_sev[key]:
                escalations.append(f"{rule_key}@{location} escalated to {sev_val}")

        result.findings_resolved = resolved
        result.findings_remaining = remaining
        result.new_findings_introduced = introduced
        result.severity_escalations = sorted(set(escalations))

        introduced_critical = any(
            ident[3] in (SeverityEnum.CRITICAL.value, SeverityEnum.HIGH.value) for ident in introduced_items
        )

        if introduced_critical or result.severity_escalations:
            result.stage = PatchVerificationStage.REJECTED
            result.is_valid = False
            reasons: List[str] = []
            if introduced_critical:
                reasons.append(f"new critical/high security issues: {', '.join(introduced)}")
            if result.severity_escalations:
                reasons.append(f"severity escalations: {', '.join(result.severity_escalations)}")
            result.explanation = f"Patch rejected due to {'; '.join(reasons)}"
            return result

        result.stage = PatchVerificationStage.STATIC_ANALYSIS_PASSED

        # 5. Stage: REGRESSION_FREE (requires isolated behavioral regression tests)
        has_behavioral_tests = any(x is not None for x in (test_code, test_files, behavioral_test_cmd, project_dir))
        if not has_behavioral_tests:
            result.is_valid = True
            result.semantic_safety_verified = False
            result.behavioral_tests_status = "not_run"
            result.explanation = (
                f"Static verification passed (resolved {len(resolved)}, remaining {len(remaining)}, "
                f"introduced {len(introduced)} non-blocking). Semantic safety is NOT verified because "
                f"no isolated behavioral regression tests were executed."
            )
            return result

        try:
            test_status, test_output = cls._run_isolated_behavioral_tests(
                repaired_code=repaired_code,
                filename=filename,
                test_code=test_code,
                test_files=test_files,
                behavioral_test_cmd=behavioral_test_cmd,
                project_dir=project_dir,
                test_timeout_seconds=test_timeout_seconds,
            )
        except ValueError as exc:
            test_status, test_output = "failed", str(exc)

        result.behavioral_tests_status = test_status
        result.behavioral_tests_output = test_output

        if test_status != "passed":
            result.stage = PatchVerificationStage.REJECTED
            result.is_valid = False
            result.semantic_safety_verified = False
            result.explanation = (
                f"Patch passed static analysis but failed isolated behavioral regression tests (status: {test_status})."
            )
            return result

        result.stage = PatchVerificationStage.REGRESSION_FREE
        result.is_valid = True
        result.semantic_safety_verified = True
        result.explanation = (
            f"Patch verified with isolated behavioral regression tests. Resolved {len(resolved)} finding(s), "
            f"{len(remaining)} remaining, 0 critical/high regressions, and all behavioral tests passed."
        )
        return result
