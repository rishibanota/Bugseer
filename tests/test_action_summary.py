"""Tests for the GitHub Action Markdown summary formatter."""

from __future__ import annotations

import json
from pathlib import Path

from bugseer.action_summary import (
    COMMENT_MARKER,
    compute_metrics,
    main as summary_main,
    render_markdown,
)


def _sample_report() -> dict:
    return {
        "summary": {
            "files_scanned": 3,
            "total_loc": 420,
            "average_score": 48.0,
            "bands": {"critical": 1, "high": 0, "medium": 1, "low": 1},
            "git": {
                "available": True,
                "commits_analyzed": 120,
                "bugfix_commits": 18,
                "bugfix_ratio": 0.15,
                "reverts": 2,
            },
        },
        "files": [
            {
                "path": "src/payments.py",
                "score": 88.0,
                "band": "critical",
                "hits": [
                    {
                        "rule_id": "no-error-handling",
                        "title": "No error handling",
                        "score": 20.0,
                        "detail": "4 risky calls, no try block",
                    }
                ],
            },
            {
                "path": "src/api.py",
                "score": 44.0,
                "band": "medium",
                "hits": [
                    {
                        "rule_id": "change-frequency",
                        "title": "Frequently modified",
                        "score": 15.0,
                        "detail": "25 commits",
                    }
                ],
            },
            {"path": "src/utils.py", "score": 12.0, "band": "low", "hits": []},
        ],
    }


def test_render_markdown_includes_marker_and_tables():
    md = render_markdown(_sample_report(), top=5, fail_over=85)
    assert COMMENT_MARKER in md
    assert "❌ **FAIL**" in md
    assert "src/payments.py" in md
    assert "no-error-handling" in md
    assert "120 commits" in md


def test_render_markdown_changed_files_and_pass():
    md = render_markdown(
        _sample_report(),
        top=5,
        fail_over=95,
        changed_files=["src/api.py"],
        only_changed=True,
    )
    assert "✅ **PASS**" in md
    assert "### Changed files in this PR" in md
    assert "`src/api.py`" in md
    assert "### Top " not in md


def test_cli_writes_markdown_summary_and_outputs(tmp_path: Path, monkeypatch):
    report_path = tmp_path / "report.json"
    out_md = tmp_path / "summary.md"
    step_sum = tmp_path / "step.md"
    gh_out = tmp_path / "gh_out.txt"

    report_path.write_text(json.dumps(_sample_report()), encoding="utf-8")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(step_sum))
    monkeypatch.setenv("GITHUB_OUTPUT", str(gh_out))

    rc = summary_main([
        str(report_path),
        "--out", str(out_md),
        "--fail-over", "90",
        "--step-summary",
        "--github-output",
    ])
    assert rc == 0
    assert out_md.read_text(encoding="utf-8").startswith(COMMENT_MARKER)
    assert step_sum.is_file()
    outputs = gh_out.read_text(encoding="utf-8")
    assert "passed=true" in outputs
    assert "max-score=88.0" in outputs
    assert "critical-count=1" in outputs


def test_compute_metrics_empty_report():
    m = compute_metrics({"summary": {}, "files": []}, fail_over=85)
    assert m["files_scanned"] == 0
    assert m["max_score"] == 0.0
    assert m["passed"] is True
