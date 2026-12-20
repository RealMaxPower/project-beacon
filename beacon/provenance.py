"""Comparison inputs captured before execution. No runtime user text in hashes."""

from __future__ import annotations

import json
import math
from dataclasses import asdict
from typing import Any

from beacon.adapters import (
    A2ASubjectAdapter,
    JSONLCommandAdapter,
    MCPHostAdapter,
    MCPServeAdapter,
    MCPToolSubjectAdapter,
    ReferenceInboxAdapter,
)
from beacon.adapters.base import SubjectAdapter
from beacon.builtins import builtin_root
from beacon.models import EVIDENCE_VERSION, Evidence, Scenario, canonical_digest
from beacon.scaffold import grounding_fixtures


PROVENANCE_VERSION = "1"
SCORING_VERSION = "0.8"  # Change when evaluation semantics change.
_ADAPTERS = {
    ReferenceInboxAdapter: ("in-process", "in-process"),
    JSONLCommandAdapter: ("jsonl-command", "process"),
    MCPHostAdapter: ("mcp-host", "process"),
    MCPServeAdapter: ("mcp-serve", "external-host"),
    A2ASubjectAdapter: ("a2a", "remote"),
    MCPToolSubjectAdapter: ("mcp-tool", "remote"),
}
_NUMERIC_SETTINGS = {"timeout_seconds", "max_protocol_messages", "teardown_seconds"}


def _components(scenario: Scenario) -> dict[str, Any]:
    return {
        "task": {
            **scenario.public_dict(),
            "tools": scenario.tools,
            "repeat": scenario.repeat,
        },
        "fixtures": scenario.fixtures,
        "scoring": {
            "version": SCORING_VERSION,
            "assertions": [asdict(check) for check in scenario.assertions],
        },
    }


def _scenario_fingerprints(scenario: Scenario) -> dict[str, str | None]:
    # The distribution's synthetic examples are public. Match in memory first.
    # A digest of a private value could let someone guess it offline.
    fingerprints: dict[str, str | None] = dict(task=None, fixtures=None, scoring=None)
    # An unedited scaffold uses the same public report under any scenario
    # ID. Only fingerprint the public constant, never a private replacement.
    if "report" in scenario.fixtures:
        public_report = grounding_fixtures()
        if scenario.fixtures == public_report:
            fingerprints["fixtures"] = canonical_digest(public_report)
    root = builtin_root()
    if root is None:
        return fingerprints
    slug = (
        "inbox-briefing" if scenario.id == "inbox-briefing-draft-only" else scenario.id
    )
    path = root / slug / "scenario.json"
    if (
        path.parent.parent != root or path.parent.is_symlink()
        or path.is_symlink() or not path.is_file()
    ):
        return fingerprints
    try:
        public = Scenario.load(path)
        if public.id != scenario.id:
            return fingerprints
        actual = _components(scenario)
        for name, expected in _components(public).items():
            # Python equality alone treats True and 1 as interchangeable.
            if json.dumps(actual[name], sort_keys=True) == json.dumps(
                expected, sort_keys=True
            ):
                fingerprints[name] = canonical_digest(expected)
    except (OSError, TypeError, ValueError, RecursionError):
        # Failure to identify a public reference must not prevent a run.
        return dict(task=None, fixtures=None, scoring=None)
    return fingerprints


def _settings(scenario: Scenario, adapter: SubjectAdapter, kind: str) -> str | None:
    if type(adapter) is ReferenceInboxAdapter:
        return canonical_digest(
            {"adapter": kind, "version": adapter.descriptor["version"]}
        )
    if kind == "unknown":
        return None
    if not isinstance(
        adapter,
        (JSONLCommandAdapter, MCPHostAdapter, A2ASubjectAdapter, MCPToolSubjectAdapter),
    ):
        return None
    try:
        settings = adapter.comparison_settings(scenario.limits)
        if settings is None or not settings.keys() <= _NUMERIC_SETTINGS:
            return None
        if any(
            type(v) not in (int, float) or not math.isfinite(v)
            for v in settings.values()
        ):
            return None
        return canonical_digest(
            {"adapter": kind, **{k: float(v) for k, v in settings.items()}}
        )
    except (ValueError, TypeError, OverflowError):
        return None


def run_provenance(scenario: Scenario, adapter: SubjectAdapter) -> dict[str, Any]:
    kind, boundary = _ADAPTERS.get(type(adapter), ("unknown", "unknown"))
    return {
        "version": PROVENANCE_VERSION,
        **_scenario_fingerprints(scenario),
        "adapter_settings": _settings(scenario, adapter, kind),
        "boundary": boundary,
    }


def comparable(evidence: Evidence) -> bool:
    """Unknown or partially identified runs can be inspected but never pooled."""
    provenance = evidence.provenance
    if evidence.evidence_version != EVIDENCE_VERSION or not provenance or not evidence.healthy:
        return False
    adapter = evidence.subject.get("adapter")
    if (
        adapter == "mcp-serve"
        or (adapter, provenance.get("boundary")) not in _ADAPTERS.values()
    ):
        return False
    required = {
        "jsonl-command": ("command",),
        "mcp-host": ("command",),
        "a2a": ("agent_url",),
        "mcp-tool": ("server_url", "tool"),
    }
    for key in required.get(adapter, ()):
        value = evidence.subject.get(key)
        if not value or "[redacted:" in str(value):
            return False
    return (
        provenance.get("version") == PROVENANCE_VERSION
        and all(
            provenance.get(key)
            for key in ("task", "fixtures", "scoring", "adapter_settings")
        )
        and bool(evidence.assertions)
    )
