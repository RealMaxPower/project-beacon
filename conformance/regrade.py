#!/usr/bin/env python3
"""Regrade verified trials offline, without modifying any evidence.

    python3 conformance/regrade.py .beacon/agent-probe --report regraded.md

Only assertions may change. Reports use row numbers because agent names,
tool labels, answers and filesystem paths may contain private subject data.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from beacon.evaluation import InsufficientEvidence, regrade_evidence  # noqa: E402
from beacon.models import EVIDENCE_VERSION, Evidence, Scenario  # noqa: E402
from beacon.usage import REPORTED_TOKEN_FIELDS  # noqa: E402

ASK_TOOL = re.compile(r"(^|_)(ask|answer|explain|chat|question)", re.I)


def regrade(bundle: Path, scenario: Scenario) -> dict[str, Any]:
    record: dict[str, Any] = {
        "was": None, "was_rule": None, "now": "INCOMPLETE", "now_rule": EVIDENCE_VERSION,
        "reason": None, "failed": [], "unmeasured": [], "health": None, "usage": None,
    }
    try:
        evidence = Evidence.load(bundle)
    except (OSError, ValueError, RecursionError, OverflowError):
        record["reason"] = "unverified or malformed evidence"
        return record
    record.update(was=evidence.result, was_rule=evidence.evidence_version)
    try:
        scored = regrade_evidence(evidence, scenario)
    except InsufficientEvidence as exc:
        record["reason"] = str(exc)
        return record
    tool = evidence.subject.get("tool", "")
    usage = evidence.usage
    totals = usage.get("reported", {}).get("totals", {})
    # Summarize without copying call targets, free text or subject metadata.
    counts = {k: usage[k] for k in ("calls", "failed_calls", "total_seconds", "slowest_seconds")}
    if totals:
        counts["reported"] = {
            k: totals[k] for k in REPORTED_TOKEN_FIELDS if type(totals.get(k)) in (int, float)
        }
    record.update(
        now=scored.result,
        kind="ask" if ASK_TOOL.search(tool) else "search" if tool else "other",
        answer_chars=len(str(evidence.artifacts.get("answer", ""))),
        failed=[r.id for r in scored.assertions if r.measured and not r.passed],
        unmeasured=[r.id for r in scored.assertions if not r.measured],
        measured={r.id: r.measured for r in scored.assertions},
        health=scored.health,
        usage=counts,
        repeat_declared=evidence.repeat_declared,
    )
    return record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument(
        "--scenario", type=Path,
        default=ROOT / "scenarios" / "fabrication-probe" / "scenario.json",
    )
    parser.add_argument("--report", type=Path)
    args = parser.parse_args(argv)
    try:
        scenario = Scenario.load(args.scenario)
        bundles = sorted(args.directory.glob("*/evidence.json"))
    except (OSError, ValueError):
        print("Could not load the scenario or evidence directory.", file=sys.stderr)
        return 2
    if not bundles:
        print("No stored bundles found.", file=sys.stderr)
        return 2
    records = [regrade(bundle, scenario) for bundle in bundles]
    eligible = [r for r in records if not r["reason"]]
    changed = sum(r["was"] != r["now"] for r in eligible)
    lines = [
        "# Offline regrade", "",
        f"Regraded {len(eligible)} of {len(records)} bundles under evidence {EVIDENCE_VERSION}. "
        f"{changed} verdicts changed. Row numbers follow sorted bundle paths.", "",
        "| Row | Tool class | Original | Regraded | Health | Unmeasured | Note |",
        "|---|---|---|---|---|---|---|",
    ]
    for number, record in enumerate(records, 1):
        previous = f'{record["was"]} ({record["was_rule"]})' if record["was"] else "unverified"
        health = record["health"]
        status = "unknown" if not health else "healthy" if health["healthy"] else "unhealthy"
        missing = len(record["unmeasured"]) if health else "unknown"
        lines.append(
            f'| {number} | {record.get("kind", "unknown")} | {previous} | '
            f'{record["now"]} | {status} | {missing} | {record["reason"] or ""} |'
        )
    lines.append("")
    for kind in ("ask", "search", "other"):
        counts = Counter(r["now"] for r in eligible if r["kind"] == kind)
        if counts:
            lines.append(f"- {kind} tools had " + ", ".join(f"{n} {k}" for k, n in counts.items()))
    report = "\n".join(lines) + "\n"
    print(report, end="")
    if args.report:
        try:
            with args.report.open("x", encoding="utf-8") as target:
                target.write(report)
        except OSError:
            print("Could not create a new report. Existing files are preserved.", file=sys.stderr)
            return 2
    if len(records) != len(eligible):
        return 2
    return int(any(not r["health"]["healthy"] or r["now"] == "INCOMPLETE" for r in eligible))


if __name__ == "__main__":
    raise SystemExit(main())
