"""Reconcile local test bundles with the declared scenarios in a fresh process."""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path


def reconcile(folder: Path, expected: dict[str, tuple[str, str]]) -> dict:
    from beacon.evaluation import regrade_evidence, resolve_result
    from beacon.models import EVIDENCE_VERSION, Evidence, Scenario, canonical_digest

    files = set(folder.rglob("evidence.json"))
    if not expected or files != {folder / name / "evidence.json" for name in expected}:
        raise ValueError("bundle inventory")
    verdicts, statuses, flags = Counter(), Counter(), Counter()
    for name, (path, verdict) in expected.items():
        evidence = Evidence.load(folder / name / "evidence.json")
        data = evidence.to_dict()
        scenario = Scenario.load(Path(path))
        state = data["state"]
        if (
            data["evidence_version"] != EVIDENCE_VERSION
            or data["run_id"] != name
            or data["scenario"]["id"] != scenario.id
            or data["result"] != verdict
            or data["reset_verified"] is not True
            or canonical_digest(dict(data, digest="")) != data["digest"]
            or any(
                canonical_digest(state[k]) != state[k + "_digest"]
                for k in ("before", "after")
            )
            or json.loads((folder / name / "events.json").read_bytes())
            != data["events"]
        ):
            raise ValueError("bundle mismatch")
        execution = data["subject"]["execution"]
        scored = regrade_evidence(evidence, scenario)
        checks = scored.assertions
        if scored.result != verdict or scored.health != data["health"]:
            raise ValueError("replay drift")
        if resolve_result(execution["status"], checks) != verdict or not checks:
            raise ValueError("regrade")
        for actual, stored in zip(checks, data["assertions"], strict=True):
            if (
                actual.id != stored["id"]
                or actual.passed is not stored["passed"]
                or actual.measured is not stored["measured"]
            ):
                raise ValueError("assertion drift")
            flags["measured" if actual.measured else "unmeasured"] += 1
        verdicts[verdict] += 1
        statuses[execution["status"]] += 1
    return dict(
        verified=len(files), verdicts=verdicts, statuses=statuses, assertions=flags
    )


if __name__ == "__main__":
    sys.path.insert(0, str(Path.cwd()))
    print(json.dumps(reconcile(Path(sys.argv[1]), json.load(sys.stdin))))
