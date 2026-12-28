"""Plain Markdown and JSON reports."""

from __future__ import annotations

import json
from dataclasses import asdict

from .checks import FAIL, OK, SKIPPED, WARN, Finding, worst

ICON = {OK: "✅ ok", WARN: "⚠️ warn", FAIL: "❌ fail", SKIPPED: "➖ skipped"}
TITLE = {
    "small_files": "Small files",
    "snapshot_retention": "Snapshot retention",
    "orphan_files": "Orphan files",
    "partition_skew": "Partition skew",
    "manifest_count": "Manifest count",
}


def to_markdown(results: dict[str, list[Finding]]) -> str:
    overall = worst([f for findings in results.values() for f in findings])
    lines = ["<!-- iceberg-table-doctor -->", f"## Iceberg table doctor: {ICON[overall]}", ""]
    for table, findings in results.items():
        lines += [f"### `{table}`", "", "| Check | Result | What was found |", "|---|---|---|"]
        for f in findings:
            lines.append(f"| {TITLE.get(f.check, f.check)} | {ICON[f.status]} | {f.summary} |")
        advice = [f for f in findings if f.status in (WARN, FAIL) and f.advice]
        if advice:
            lines += ["", "**What to do**", ""]
            lines += [f"- **{TITLE.get(f.check, f.check)}.** {f.advice}" for f in advice]
        lines.append("")
    lines.append("The doctor only reads table metadata and lists storage. It changes nothing.")
    return "\n".join(lines) + "\n"


def to_json(results: dict[str, list[Finding]]) -> str:
    overall = worst([f for findings in results.values() for f in findings])
    payload = {"status": overall, "tables": {name: [asdict(f) for f in fs] for name, fs in results.items()}}
    return json.dumps(payload, indent=2, default=str) + "\n"
