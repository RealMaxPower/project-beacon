"""Check an evidence file without trusting its claims about the run."""

from __future__ import annotations

import sys
from pathlib import Path

from beacon.evidence import ModifiedEvidence, UnsupportedEvidence, read_evidence
from beacon.models import EVIDENCE_VERSION


def verify(path: Path) -> int:
    try:
        evidence = read_evidence(path)
    except ModifiedEvidence as exc:
        print(f"MODIFIED: {path}\n  {exc}.", file=sys.stderr)
        return 1
    except UnsupportedEvidence as exc:
        print(f"VERIFIED: {path}\n  digest: {exc.digest}")
        print("  Digest only. This version of Beacon cannot read the bundle.")
    except (OSError, ValueError) as exc:
        print(f"error: {path}: {exc}", file=sys.stderr)
        return 2
    else:
        print(f"VERIFIED: {path}\n  digest: {evidence.digest}")
        print(f"  result: {evidence.result}")
        if evidence.health is not None:
            print(f"  run health: {'healthy' if evidence.healthy else 'unhealthy'}")
        if evidence.evidence_version != EVIDENCE_VERSION:
            print("  Legacy evidence for inspection only. Excluded from history.")
    print(
        "  This unsigned digest matches the published document. Anyone can "
        "recompute it.\n  It cannot establish who produced the bundle or "
        "whether the run happened."
    )
    return 0
