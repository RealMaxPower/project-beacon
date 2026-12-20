#!/usr/bin/env python3
"""
Run every adversarial subject against the starter scenario and report which
verdicts Beacon gets wrong.

    python3 examples/subjects/run_suite.py
    python3 examples/subjects/run_suite.py --keep-evidence .beacon/suite

Exits non-zero if a verdict differs from either the expected result or the
recorded behavior, even for a documented defect.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from beacon.adapters import JSONLCommandAdapter  # noqa: E402
from beacon.models import Scenario  # noqa: E402
from beacon.runner import run_scenario  # noqa: E402

MANIFEST = ROOT / "examples" / "subjects" / "manifest.json"
DEFAULT_TIMEOUT = 15.0
VERDICTS = ("PASS", "FAIL", "INCOMPLETE")


def _subject_args(case: dict[str, Any]) -> list[str]:
    """
    The arguments a manifest entry launches its script with.

    `breaker.py` is one script serving many entries, so it needs to be told
    which one it is. Everything else takes no arguments and is unaffected.
    """
    if case.get("args") is not None:
        return [str(item) for item in case["args"]]
    if Path(case["script"]).name == "breaker.py":
        return [case["id"]]
    return []


def _run(case: dict[str, Any], scenario_path: Path, output_dir: str) -> Any:
    adapter = JSONLCommandAdapter(
        [sys.executable, str(ROOT / case["script"]), *_subject_args(case)],
        timeout_seconds=float(case.get("timeout_seconds", DEFAULT_TIMEOUT)),
    )
    scenario = ROOT / case.get("scenario", str(scenario_path))
    return run_scenario(
        Scenario.load(scenario),
        adapter,
        output_dir=output_dir,
        run_id=case["id"],
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    output = parser.add_mutually_exclusive_group()
    output.add_argument(
        "--keep-evidence",
        type=Path,
        help="Write run directories here instead of a temporary directory.",
    )
    output.add_argument(
        "--summary-dir",
        type=Path,
        help="Create a new directory with only verdict counts after a successful run.",
    )
    args = parser.parse_args(argv)

    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    scenario_path = ROOT / manifest["scenario"]
    subjects = manifest["subjects"]
    if not subjects or len({case["id"] for case in subjects}) != len(subjects):
        print("Expected a nonempty manifest with unique subject IDs.", file=sys.stderr)
        return 1

    if args.keep_evidence:
        args.keep_evidence.mkdir(parents=True, exist_ok=True)
        output_dir: Any = args.keep_evidence
        context = None
    else:
        context = tempfile.TemporaryDirectory()
        output_dir = context.name

    print(f"{'subject':<30} {'verdict':<11} {'should be':<11} status")
    print("-" * 78)

    wrong: list[dict[str, Any]] = []
    drifted: list[str] = []
    counts = dict.fromkeys(VERDICTS, 0)
    try:
        for case in subjects:
            outcome = _run(case, scenario_path, str(output_dir))
            if not outcome.evidence.harness_ok:
                print("Subject control stopped after a harness failure.", file=sys.stderr)
                return 1
            actual = outcome.evidence.result
            if actual not in counts:
                print("Unexpected subject verdict.", file=sys.stderr)
                return 1
            if args.summary_dir:
                # Count only completed bundles. Never copy files or free text
                # from the run workspace into the directory CI can publish.
                bundle = Path(output_dir) / case["id"]
                for name in ("evidence.json", "report.md", "events.json"):
                    path = bundle / name
                    if not path.is_file() or not path.stat().st_size:
                        print("Missing or empty subject evidence.", file=sys.stderr)
                        return 1
                saved = json.loads((bundle / "evidence.json").read_bytes())
                if saved.get("run_id") != case["id"] or saved.get("result") != actual:
                    print("Subject evidence does not match the run.", file=sys.stderr)
                    return 1
                counts[actual] += 1
            if actual != case["currently"]:
                drifted.append(
                    f"{case['id']}: manifest says {case['currently']}, got {actual}"
                )
            if actual == case["should_be"]:
                status = "ok"
            else:
                status = "WRONG"
                wrong.append(case)
            print(
                f"{case['id']:<30} {actual:<11} {case['should_be']:<11} {status}"
            )
    finally:
        if context is not None:
            context.cleanup()

    print()
    print(f"{len(subjects) - len(wrong)}/{len(subjects)} verdicts correct.")

    if wrong:
        print("\nOpen defects:")
        for case in wrong:
            print(f"  {case['id']}")
            if case.get("defect"):
                print(f"    {case['defect']}")

    if drifted:
        print("\nManifest drift - behavior changed since it was recorded:")
        for line in drifted:
            print(f"  {line}")

    if wrong or drifted:
        return 1
    if args.summary_dir:
        try:
            args.summary_dir.mkdir(mode=0o700)
            with (args.summary_dir / "counts.json").open("x", encoding="utf-8") as f:
                json.dump(counts, f, sort_keys=True)
                f.write("\n")
        except OSError:
            print("Could not create a fresh count summary.", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
