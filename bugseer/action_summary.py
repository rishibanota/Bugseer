"""Render BugSeer scan reports as Markdown for GitHub Actions & PR comments."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

COMMENT_MARKER = "<!-- bugseer-action-report -->"
BAND_EMOJI = {"low": "🟢", "medium": "🟡", "high": "🔴", "critical": "🔥"}


def _bar(score: float, width: int = 10) -> str:
    filled = max(0, min(width, int(round(score / 100 * width))))
    return "█" * filled + "░" * (width - filled)


def _escape_cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ").strip()


def _top_reasons(file_data: dict[str, Any], limit: int = 3) -> str:
    hits = sorted(file_data.get("hits") or [], key=lambda h: h.get("score", 0), reverse=True)
    titles = [h.get("title", "") for h in hits[:limit] if h.get("title")]
    return _escape_cell(" · ".join(titles)) if titles else "—"


def _file_table(rows: list[dict[str, Any]]) -> list[str]:
    lines = [
        "| Risk | Score | Bar | File | Top reasons |",
        "| :---: | :---: | :--- | :--- | :--- |",
    ]
    for f in rows:
        band = str(f.get("band", "low"))
        emoji = BAND_EMOJI.get(band, "⚪")
        score = float(f.get("score", 0.0))
        path = _escape_cell(str(f.get("path", "")))
        reasons = _top_reasons(f)
        lines.append(f"| {emoji} | **{score:.0f}** | `{_bar(score)}` | `{path}` | {reasons} |")
    return lines


def compute_metrics(report: dict[str, Any], fail_over: float | None = None) -> dict[str, Any]:
    files = report.get("files") or []
    summary = report.get("summary") or {}
    bands = summary.get("bands") or {}
    max_score = max((float(f.get("score", 0.0)) for f in files), default=0.0)
    avg_score = float(summary.get("average_score", 0.0))
    over = (
        [f for f in files if float(f.get("score", 0.0)) > fail_over]
        if fail_over is not None
        else []
    )
    return {
        "files_scanned": int(summary.get("files_scanned", len(files))),
        "total_loc": int(summary.get("total_loc", 0)),
        "average_score": round(avg_score, 2),
        "max_score": round(max_score, 2),
        "critical_count": int(bands.get("critical", 0)),
        "high_count": int(bands.get("high", 0)),
        "medium_count": int(bands.get("medium", 0)),
        "low_count": int(bands.get("low", 0)),
        "over_threshold": over,
        "passed": len(over) == 0,
    }


def render_markdown(
    report: dict[str, Any],
    *,
    top: int = 10,
    fail_over: float | None = None,
    changed_files: list[str] | None = None,
    only_changed: bool = False,
) -> str:
    """Format a BugSeer JSON report dict into a GitHub-flavored Markdown report."""
    files = sorted(
        report.get("files") or [],
        key=lambda f: float(f.get("score", 0.0)),
        reverse=True,
    )
    summary = report.get("summary") or {}
    metrics = compute_metrics(report, fail_over=fail_over)

    lines: list[str] = [COMMENT_MARKER, ""]
    if fail_over is not None:
        if metrics["passed"]:
            status = f"✅ **PASS** — no file exceeds risk threshold `{fail_over:g}`"
        else:
            status = (
                f"❌ **FAIL** — {len(metrics['over_threshold'])} file(s) exceed "
                f"risk threshold `{fail_over:g}`"
            )
    else:
        status = f"📊 Avg risk **{metrics['average_score']:.1f}** · Max **{metrics['max_score']:.0f}**"

    lines.append("## 🔍 BugSeer Risk Report")
    lines.append("")
    lines.append(status)
    lines.append("")

    band_parts = []
    for b in ("critical", "high", "medium", "low"):
        count = metrics[f"{b}_count"]
        if count:
            band_parts.append(f"{BAND_EMOJI[b]} **{count}** {b}")
    band_line = " · ".join(band_parts) if band_parts else "No files scored"
    lines.append(
        f"**{metrics['files_scanned']}** files · **{metrics['total_loc']:,}** LOC · {band_line}"
    )

    git_info = summary.get("git") or {}
    if git_info.get("available"):
        lines.append(
            f"> Git history: {git_info.get('commits_analyzed', 0)} commits, "
            f"{git_info.get('bugfix_commits', 0)} bug fixes "
            f"({float(git_info.get('bugfix_ratio', 0.0)):.0%}), "
            f"{git_info.get('reverts', 0)} reverts"
        )
    elif git_info.get("reason"):
        lines.append(f"> Git history unavailable: {git_info['reason']} (static analysis only)")
    lines.append("")

    changed_set = {p.replace("\\", "/").lstrip("./") for p in (changed_files or []) if p.strip()}
    changed_rows = [
        f for f in files if str(f.get("path", "")).replace("\\", "/").lstrip("./") in changed_set
    ]

    if changed_set:
        lines.append("### Changed files in this PR")
        lines.append("")
        if changed_rows:
            lines.extend(_file_table(changed_rows[:top]))
        else:
            lines.append("_No scored source files changed in this PR._")
        lines.append("")

    if not (only_changed and changed_set):
        lines.append(f"### Top {min(top, len(files))} riskiest files")
        lines.append("")
        if files:
            lines.extend(_file_table(files[:top]))
        else:
            lines.append("_No files matched the scan criteria._")
        lines.append("")

    # Explain top flagged files (changed files first, then overall highest).
    detail_pool = changed_rows if changed_rows else files
    flagged = [f for f in detail_pool if float(f.get("score", 0.0)) >= 60][:5]
    if flagged:
        lines.append("<details>")
        lines.append(f"<summary>Why these {len(flagged)} file(s) scored high</summary>")
        lines.append("")
        for f in flagged:
            emoji = BAND_EMOJI.get(str(f.get("band", "low")), "⚪")
            lines.append(f"**{emoji} `{f.get('path')}` — {float(f.get('score', 0.0)):.0f}/100**")
            hits = sorted(f.get("hits") or [], key=lambda h: h.get("score", 0), reverse=True)
            for h in hits[:4]:
                lines.append(
                    f"- **+{float(h.get('score', 0.0)):.0f}** {h.get('title', '')} "
                    f"(`{h.get('rule_id', '')}`) — {h.get('detail', '')}"
                )
            lines.append("")
        lines.append("</details>")
        lines.append("")

    lines.append(
        "<sub>Generated offline by "
        "<a href=\"https://github.com/rishibanota/Bugseer\">BugSeer</a> "
        "— no cloud, no API keys, no source code uploaded.</sub>"
    )
    return "\n".join(lines) + "\n"


def _write_github_output(metrics: dict[str, Any], report_path: str) -> None:
    output_file = os.environ.get("GITHUB_OUTPUT")
    if not output_file:
        return
    with open(output_file, "a", encoding="utf-8") as fh:
        fh.write(f"average-score={metrics['average_score']}\n")
        fh.write(f"max-score={metrics['max_score']}\n")
        fh.write(f"critical-count={metrics['critical_count']}\n")
        fh.write(f"high-count={metrics['high_count']}\n")
        fh.write(f"passed={'true' if metrics['passed'] else 'false'}\n")
        fh.write(f"report-path={report_path}\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Format a BugSeer JSON report as Markdown.")
    parser.add_argument("report_json", help="Path to BugSeer JSON report.")
    parser.add_argument("--out", "-o", required=True, help="Output Markdown path.")
    parser.add_argument("--top", type=int, default=10, help="Max files per table.")
    parser.add_argument("--fail-over", type=float, default=None, help="Risk threshold.")
    parser.add_argument("--changed-files", default=None, help="File listing changed PR paths.")
    parser.add_argument("--only-changed", action="store_true", help="Omit full-repo table on PRs.")
    parser.add_argument(
        "--step-summary",
        action="store_true",
        help="Also append output to $GITHUB_STEP_SUMMARY if set.",
    )
    parser.add_argument(
        "--github-output",
        action="store_true",
        help="Also write outputs to $GITHUB_OUTPUT if set.",
    )
    args = parser.parse_args(argv)

    data = json.loads(Path(args.report_json).read_text(encoding="utf-8"))
    changed: list[str] = []
    if args.changed_files and Path(args.changed_files).is_file():
        changed = [
            line.strip()
            for line in Path(args.changed_files).read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    md = render_markdown(
        data,
        top=args.top,
        fail_over=args.fail_over,
        changed_files=changed,
        only_changed=args.only_changed,
    )
    Path(args.out).write_text(md, encoding="utf-8")

    if args.step_summary and os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(md)

    metrics = compute_metrics(data, fail_over=args.fail_over)
    if args.github_output:
        _write_github_output(metrics, args.report_json)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
