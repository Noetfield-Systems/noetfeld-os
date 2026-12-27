"""Tests for living-system governance verifier."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import verify_living_system_governance_v1 as gov  # noqa: E402


def test_full_governance_verify_passes():
    row = gov.run_verify(write_receipt=False)
    assert row["ok"] is True, json.dumps(row.get("checks"), indent=2)
    assert row["checks"]["gha_coverage"] is True
    assert row["checks"]["parallel_conflict"] is True
    assert row["checks"]["trigger_sweep"] is True


def test_gha_workflows_all_mapped():
    registry = gov.load_json(gov.PARALLEL_REGISTRY)
    workflows = gov.discover_gha_workflows()
    gha = gov.check_gha_coverage(registry, workflows)
    assert gha["unmapped_workflows"] == []
    assert gha["orphan_worker_refs"] == []
    assert gha["stale_coverage_keys"] == []



def test_verification_only_workflow_is_classified_without_agent_seat():
    row = gov.check_non_agent_workflow_classifications()
    assert row["ok"] is True, row["errors"]
    assert row["classified_workflows"] == ["company-agent-runner-verify"]

    registry = gov.load_json(gov.PARALLEL_REGISTRY)
    coverage = gov.check_gha_coverage(registry, gov.discover_gha_workflows())
    assert coverage["unmapped_workflows"] == []
    assert coverage["classified_non_agent_workflows"] == ["company-agent-runner-verify"]


def test_verification_only_workflow_fails_closed_when_execution_is_added(tmp_path, monkeypatch):
    workflow_dir = tmp_path / ".github" / "workflows"
    workflow_dir.mkdir(parents=True)
    (workflow_dir / "company-agent-runner-verify.yml").write_text(
        "on:\n  schedule:\n    - cron: '* * * * *'\n"
        "permissions:\n  contents: write\n"
        "jobs:\n  deploy:\n    steps:\n      - run: wrangler deploy\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(gov, "WORKFLOWS_DIR", workflow_dir)
    row = gov.check_non_agent_workflow_classifications()
    assert row["ok"] is False
    assert row["classified_workflows"] == []
    assert len(row["errors"]) >= 2


def test_copilot_instructions_markers():
    row = gov.check_copilot_instructions()
    assert row["ok"] is True
    assert row["missing_markers"] == []
