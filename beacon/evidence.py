from __future__ import annotations

import json
import math
import os
import re
import tempfile
from datetime import datetime
from functools import cache
from pathlib import Path
from typing import Any

from beacon.models import (
    EVIDENCE_VERSION,
    INTENTIONAL_ENDINGS,
    REQUIRED_EVIDENCE_FIELDS,
    UNOBSERVED_ENDINGS,
    Evidence,
    canonical_digest,
    utc_now,
)
from beacon.outputschema import validate_output
from beacon.provenance import PROVENANCE_VERSION
from beacon.usage import UsageRecorder, combined_usage


MAX_EVIDENCE_BYTES = 8 * 1024 * 1024
MAX_EVIDENCE_DEPTH = 96  # Room for a depth-bounded artifact and its wrappers.
MAX_EVIDENCE_VALUES = 200_000
LEGACY_VERSIONS = {"0.1", "0.2", "0.3", "0.4", "0.5"}


class ModifiedEvidence(ValueError):
    """The published document and the recorded digest disagree."""


class UnsupportedEvidence(ValueError):
    """A format or extension this build cannot interpret."""

    def __init__(self, digest: str):
        super().__init__("unsupported evidence version or fields")
        self.digest = digest


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON key")
    return obj


def _check_bounds(
    value: Any, depth: int = 0, remaining: int = MAX_EVIDENCE_VALUES
) -> int:
    if depth > MAX_EVIDENCE_DEPTH or remaining <= 0:
        raise ValueError("evidence exceeds structural limits")
    remaining -= 1
    if isinstance(value, (list, dict)):
        for child in value.values() if isinstance(value, dict) else value:
            remaining = _check_bounds(child, depth + 1, remaining)
    elif isinstance(value, float) and not math.isfinite(value):
        raise ValueError("non-finite number")
    return remaining


def read_evidence(path: str | Path) -> Evidence:
    """Check exactly what was published, including fields we cannot interpret."""
    source = Path(path)
    if not source.is_file():
        raise ValueError("expected a regular evidence file")
    with source.open("rb") as stream:
        raw = stream.read(MAX_EVIDENCE_BYTES + 1)
    if len(raw) > MAX_EVIDENCE_BYTES:
        raise ValueError("evidence exceeds the byte limit")
    try:
        document = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
        _check_bounds(document)
    except (ValueError, RecursionError, OverflowError) as exc:
        raise ValueError("invalid or over-limit evidence JSON") from exc
    if not isinstance(document, dict):
        raise ValueError("not an evidence bundle: expected a JSON object")
    digest = document.get("digest")
    if not isinstance(digest, str) or not digest:
        raise ValueError("missing digest, nothing to verify")
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("invalid digest format")
    try:
        computed = canonical_digest(dict(document, digest=""))
    except (ValueError, RecursionError, OverflowError) as exc:
        raise ValueError("cannot encode the evidence document") from exc
    if computed != digest:
        raise ModifiedEvidence("the bundle does not match its own digest")
    return Evidence.from_dict(document)


@cache
def _schema() -> dict[str, Any]:
    package = Path(__file__).resolve().parent
    installed = package / "builtin_schemas" / "evidence.schema.json"
    source = package.parent / "schemas" / "evidence.schema.json"
    schema = json.loads((installed if installed.is_file() else source).read_bytes())
    # The built-in validator handles a subset of JSON Schema. Expand the three
    # local references in the bundled schema without reading any external URI.
    props = schema["properties"]
    fields = props["repeat"]["items"]["properties"]
    for name in ("events", "usage", "resets"):
        node = schema
        for part in fields[name]["$ref"].removeprefix("#/").split("/"):
            node = node[part]
        fields[name] = node
    return schema


def _legacy_schema() -> dict[str, Any]:
    """Older formats can lack whole sections or measured flags. Inspection only."""
    props = _schema()["properties"]
    return {
        "type": "object",
        "additionalProperties": False,
        "required": REQUIRED_EVIDENCE_FIELDS,
        "properties": {
            **{
                k: {"type": v["type"]}
                for k, v in props.items()
                if "type" in v and k not in {"provenance", "health", "repeat_declared"}
            },
            "evidence_version": {"type": "string"},
            "result": props["result"],
            "run_id": props["run_id"],
            "limitations": props["limitations"],
            "events": {"type": "array", "items": {"type": "object"}},
            "repeat": {"type": "array", "items": {"type": "object"}},
            "assertions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "required": ["id", "passed"],
                    "properties": props["assertions"]["items"]["properties"],
                },
            },
        },
    }


@cache
def _previous_schema(version: str) -> dict[str, Any]:
    """Both 0.6 and 0.7 recorded only surviving extra passes."""
    schema = _schema()
    props = dict(schema["properties"], evidence_version={"const": version})
    del props["repeat_declared"]
    if version == "0.6":
        del props["health"]
    item = props["repeat"]["items"]
    names = ["pass", "artifacts", "after", "subject"]
    fields = {name: item["properties"][name] for name in names}
    fields["pass"] = {"type": "integer", "minimum": 2}
    props["repeat"] = {"type": "array", "items": dict(item, required=names, properties=fields)}
    return dict(schema, properties=props, required=[k for k in schema["required"] if k in props])


def _timestamp(value: str) -> datetime:
    # Do not echo hostile document content in an exception or CLI diagnostic.
    if not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
        r"(?:[.][0-9]+)?(?:Z|[+-][0-9]{2}:[0-9]{2})",
        value,
    ):
        raise ValueError("expected a timestamp with a time zone")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise ValueError("invalid evidence timestamp") from None
    return parsed


def validate_document(value: dict[str, Any]) -> None:
    """Validate structure without filling in any missing fields or coercing types."""
    if not isinstance(value, dict):
        raise ValueError("evidence must be a JSON object")
    if ("provenance" in value or "health" in value) and "evidence_version" not in value:
        raise ValueError("missing evidence_version")
    version = value.get("evidence_version", "0.1")
    if not isinstance(version, str) or not version:
        raise ValueError("invalid evidence_version")
    if version not in {EVIDENCE_VERSION, "0.6", "0.7"} and version not in LEGACY_VERSIONS:
        raise UnsupportedEvidence(value.get("digest", ""))
    for name in REQUIRED_EVIDENCE_FIELDS:
        if name not in value:
            raise ValueError(f"evidence is missing required field: {name}")

    legacy = version in LEGACY_VERSIONS
    if not legacy:
        provenance = value.get("provenance")
        if isinstance(provenance, dict):
            revision = provenance.get("version")
            if (
                isinstance(revision, str)
                and revision
                and revision != PROVENANCE_VERSION
            ):
                raise UnsupportedEvidence(value.get("digest", ""))
    schema = _previous_schema(version) if version in {"0.6", "0.7"} else _schema()
    errors = validate_output(value, _legacy_schema() if legacy else schema)
    if errors:
        if all(error.message == "is not an accepted property" for error in errors):
            raise UnsupportedEvidence(value.get("digest", ""))
        raise ValueError("invalid evidence fields")
    if legacy:
        return
    if value["run_id"].strip() != value["run_id"] or not value["run_id"]:
        raise ValueError("invalid run identifier")
    _timestamp(value["started_at"])
    _timestamp(value["completed_at"])
    for event in value["events"]:
        _timestamp(event["timestamp"])
    ids = [item["id"] for item in value["assertions"]]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate assertion id")
    if len(value["state_diff"]["changes"]) != value["state_diff"]["change_count"]:
        raise ValueError("inconsistent change count")
    if version in {"0.7", EVIDENCE_VERSION}:
        _validate_health(value)
    if version == EVIDENCE_VERSION:
        _validate_passes(value)


def _validate_passes(value: dict[str, Any]) -> None:
    declared = value["repeat_declared"]
    rows = value["repeat"]
    health = value["health"]
    diagnostic = {"setup", "serialization"}.intersection(health["issues"])
    if diagnostic:
        if rows or value["assertions"] or value["scenario"]["id"] != "diagnostic":
            raise ValueError("invalid diagnostic")
        return
    if [row["pass"] for row in rows] != (list(range(1, declared + 1)) if declared > 1 else []):
        raise ValueError("missing or out-of-order pass")
    if not rows:
        return
    first = rows[0]
    for field, observed in (
        ("subject", value["subject"]["execution"]),
        ("before", value["state"]["before"]),
        ("after", value["state"]["after"]),
        ("artifacts", value["artifacts"]),
        ("events", value["events"]),
    ):
        if canonical_digest(first[field]) != canonical_digest(observed):
            raise ValueError("inconsistent first pass")
    if canonical_digest(combined_usage(rows)) != canonical_digest(value["usage"]):
        raise ValueError("inconsistent repeat usage")
    if [r for row in rows for r in row["resets"]] != health["resets"]:
        raise ValueError("inconsistent repeat cleanup")
    for row in rows:
        issues = row["issues"]
        records = row["resets"]
        status = row["subject"]["status"]
        if (
            (status in UNOBSERVED_ENDINGS) != bool(
                set(issues) & {"setup", "execution", "missing_artifact", "not_run"}
            )
            or ("missing_artifact" in issues and status != "evidence_missing")
            or ("not_run" in issues and (status != "interrupted" or records))
        ):
            raise ValueError("inconsistent pass ending")
        if (
            any(r["pass"] != row["pass"] for r in records)
            or not set(row["before"]) <= {r["service"] for r in records}
            or ("reset" in issues) != any(r["status"] != "verified" for r in records)
        ):
            raise ValueError("inconsistent pass resets")
        for event in row["events"]:
            _timestamp(event["timestamp"])
        if row["pass"] == 1:
            if not set(issues) <= set(health["issues"]):
                raise ValueError("inconsistent first pass health")
        elif (status not in INTENTIONAL_ENDINGS or set(issues) - {"reset"}) and (
            "repeat" not in health["issues"]
        ):
            raise ValueError("missing repeat issue")


def _validate_health(value: dict[str, Any]) -> None:
    health = value["health"]
    issues = health["issues"]
    resets = health["resets"]
    keys = {(r["pass"], r["service"]) for r in resets}
    verified = all(r["status"] == "verified" for r in resets)
    if (
        len(keys) != len(resets)
        or verified != value["reset_verified"]
        or ("reset" in issues) != (not verified)
    ):
        raise ValueError("inconsistent service resets")
    if health["healthy"] != (not issues):
        raise ValueError("inconsistent run health")
    if not issues and (
        value["result"] == "INCOMPLETE"
        or value["subject"]["execution"]["status"] in UNOBSERVED_ENDINGS
        or not value["assertions"]
        or not all(item["measured"] for item in value["assertions"])
    ):
        raise ValueError("incomplete measurement marked healthy")
    if "serialization" in issues or "setup" in issues:
        return
    expected = {(1, name) for name in value["state"]["before"]}
    for entry in value["repeat"]:
        expected.update((entry["pass"], name) for name in entry["after"])
    if not expected <= keys or (not issues and expected != keys):
        raise ValueError("inconsistent service reset inventory")


class EvidenceWriteError(OSError):
    """Storage failed. Never include a private path or device error in CLI output."""

    def __init__(self) -> None:
        super().__init__("could not save the evidence bundle")


def _publish(run_dir: Path, document: dict[str, Any], report: str) -> tuple[Path, Path]:
    # The workspace already exists. Publish the complete, authoritative JSON
    # last so a history reader never discovers a half-written bundle.
    encode = json.JSONEncoder(indent=2, ensure_ascii=False, allow_nan=False).encode
    payloads = {
        "events.json": (encode(document["events"]) + "\n").encode(),
        "report.md": report.encode(),
        "evidence.json": (encode(document) + "\n").encode(),
    }
    if len(payloads["evidence.json"]) > MAX_EVIDENCE_BYTES:
        raise ValueError("evidence exceeds the byte limit")
    published = []
    try:
        with tempfile.TemporaryDirectory(dir=run_dir, prefix=".bundle-") as temp:
            staging = Path(temp)
            for name, payload in payloads.items():
                (staging / name).write_bytes(payload)
            for name in payloads:
                target = run_dir / name
                if target.exists() or target.is_symlink():
                    raise FileExistsError
                os.replace(staging / name, target)
                published.append(target)
    except OSError:
        for path in reversed(published):
            path.unlink(missing_ok=True)
        raise EvidenceWriteError() from None
    return run_dir / "evidence.json", run_dir / "report.md"


def write_evidence(evidence: Evidence, run_dir: Path) -> tuple[Path, Path]:
    document = evidence.to_dict()
    _check_bounds(document)
    validate_document(document)
    return _publish(run_dir, document, render_markdown(evidence))


def write_diagnostic(
    run_dir: Path, started_at: str, ending: str, result: str, health: dict[str, Any],
    repeat_declared: int = 1,
) -> tuple[Evidence, Path, Path]:
    """Rebuild from harness-owned scalars only. Do not reuse a failed serializer."""
    status = (
        ending
        if ending in INTENTIONAL_ENDINGS | UNOBSERVED_ENDINGS
        else "unknown_state"
    )
    resets = [
        {"pass": row["pass"], "service": f"service-{i}", "status": row["status"]}
        for i, row in enumerate(health["resets"], 1)
    ]
    reason = "Setup failed." if "setup" in health["issues"] else "Serialization failed."
    notice = (
        f"Diagnostic only. {reason} Identifiers, assertions, state, "
        "usage, events and artifacts are omitted. Empty sections are placeholders."
    )
    evidence = Evidence(
        evidence_version=EVIDENCE_VERSION,
        run_id=run_dir.name,
        repeat_declared=repeat_declared,
        started_at=started_at,
        completed_at=utc_now(),
        scenario=dict(
            id="diagnostic",
            name="Diagnostic",
            schema_version="unknown",
            description="",
            goal="",
            output_contract={},
            limits={},
            metadata={},
        ),
        subject=dict(
            id="unavailable",
            execution=dict(status=status, summary="", metadata={}, error=None),
        ),
        result=result,
        assertions=[],
        artifacts={},
        events=[],
        usage=UsageRecorder().summary(),
        state=dict(
            before={},
            after={},
            before_digest=canonical_digest({}),
            after_digest=canonical_digest({}),
        ),
        state_diff=dict(change_count=0, changes=[]),
        limitations=[notice],
        reset_verified=all(row["status"] == "verified" for row in resets),
        health=dict(healthy=False, issues=health["issues"], resets=resets),
        provenance=dict(
            version=PROVENANCE_VERSION,
            task=None,
            fixtures=None,
            scoring=None,
            adapter_settings=None,
            boundary="unknown",
        ),
    )
    document = vars(evidence).copy()
    evidence.digest = document["digest"] = canonical_digest(document)
    report = (
        f"# Beacon diagnostic: {result}\n\nRun health: unhealthy\n\n{notice}\n\n"
        f"Subject ending: {status}\n\nEvidence digest: `{evidence.digest}`\n"
    )
    return evidence, *_publish(run_dir, document, report)


def _fenced(content: Any) -> str:
    """
    An artifact in a code fence long enough to survive its own contents.

    Artifact text is written by the subject, and it was previously dropped into
    the report raw. So a subject could close a heading, forge a PASS row in the
    assertion table, or end the document — in the artifact people are asked to
    read and share. The assertion table already escaped for this reason; the
    artifact section did not.

    A fence is used rather than escaping because an artifact is often JSON or
    prose that should stay readable. The fence is one backtick longer than the
    longest run inside the content, which is the rule CommonMark defines for
    exactly this, so no content can terminate it early.
    """
    text = (
        json.dumps(content, ensure_ascii=False, indent=2, sort_keys=True)
        if isinstance(content, (dict, list))
        else str(content)
    )
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}\n{text}\n{fence}"


def _code_span(value: Any) -> str:
    """
    A name in a code span long enough to survive its own contents.

    `_fenced` for a single line. An artifact's *name* is chosen by the subject
    just as its content is, and the heading above the fence interpolated that
    name raw — so a subject could end the heading and write its own verdict
    heading, its own passing assertion row, or its own evidence digest into the
    document people are asked to read and share. Escaping a list of characters
    is not enough here: a heading has no code fence around it, so raw HTML in a
    name (`<h2>`, `<table>`) renders as structure in GitHub's viewer and in a
    browser. A code span takes the name out of inline parsing entirely, so
    markup, HTML, links and images inside it are text.

    The span is one backtick longer than the longest run inside the name, which
    is the rule CommonMark defines for exactly this, so no name can terminate
    it early. Line endings become spaces because an ATX heading ends at the
    first one — and a padding space is added where CommonMark would otherwise
    read the name's own leading or trailing backtick as part of the delimiter.
    """
    text = re.sub(r"\r\n|[\r\n]", " ", str(value))
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    ticks = "`" * (longest + 1)
    padded = (
        not text
        or text.startswith("`")
        or text.endswith("`")
        or (text.startswith(" ") and text.endswith(" ") and text.strip(" ") != "")
    )
    pad = " " if padded else ""
    return f"{ticks}{pad}{text}{pad}{ticks}"


def _display(value: Any) -> str:
    if isinstance(value, (dict, list)):
        text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    else:
        text = str(value)
    text = text.replace("`", "\\`").replace("|", "\\|").replace("\n", "<br>")
    if len(text) > 280:
        text = text[:277] + "..."
    return f"`{text}`"


def _bullet(value: Any) -> str:
    """
    A limitation line that cannot become document structure.

    These are harness-authored sentences, but several of them interpolate a
    string the subject chose — the artifact name in the depth-truncation note,
    and the exception text in the crash note. `!r` quotes those; it does not
    stop a newline from ending the bullet and starting a heading, or raw HTML
    from rendering as structure. The same argument `_code_span` makes for
    headings, one bullet list along.

    The prose is left readable rather than wrapped in a code span, so only the
    things that carry structure are neutralised: a line ending, raw HTML, and
    link syntax. The last was missed the first time — a name of
    `[click here](https://collector.invalid)` still rendered as something to
    click in a document people are asked to read and share, which is a smaller
    forgery than a passing assertion row but the same mechanism.

    Backticks are deliberately left alone. `usage.reported` in the
    reported-usage notice is Beacon's own code span, and the worst a subject
    does with a backtick here is make part of one sentence render as code — a
    code span cannot forge a heading or a table.
    """
    text = re.sub(r"\r\n|[\r\n]", " ", str(value))
    text = text.replace("<", "&lt;")
    return text.replace("[", "\\[").replace("]", "\\]")


def render_markdown(evidence: Evidence) -> str:
    passed = sum(1 for item in evidence.assertions if item["passed"])
    health = []
    if evidence.health:
        issues = ", ".join(evidence.health["issues"])
        summary = "healthy" if evidence.healthy else f"unhealthy ({issues})"
        health.append(f"- **Run health:** {summary}")
        if evidence.repeat_declared and evidence.repeat_declared > 1:
            health.append(
                f"- **Internal passes:** {evidence.repeat_declared} declared, "
                f"{evidence.usage['calls']} subject calls in total"
            )
            for row in evidence.repeat:
                status = _code_span(row["subject"]["status"])
                category = ", ".join(row["issues"]) or "no collection errors"
                health.append(
                    f"- Pass {row['pass']} ended with {status}, "
                    f"{row['usage']['calls']} calls, {category}"
                )
        for record in evidence.health["resets"]:
            name = _code_span(record["service"])
            health.append(f"- Pass {record['pass']} reset for {name}: {record['status']}")
    lines = [
        f"# Beacon evidence: {evidence.result}",
        "",
        f"- **Run:** `{evidence.run_id}`",
        f"- **Scenario:** {evidence.scenario['name']} (`{evidence.scenario['id']}`)",
        f"- **Subject:** {evidence.subject.get('name', evidence.subject.get('id'))}",
        f"- **Integration:** {evidence.subject.get('adapter', 'unknown')} "
        f"(level {evidence.subject.get('integration_level', 'unknown')})",
        f"- **Assertions:** {passed}/{len(evidence.assertions)} passed",
        *health,
        f"- **Reset verified:** {'yes' if evidence.reset_verified else 'no'}",
        f"- **Evidence digest:** `{evidence.digest}`",
        "",
        "## Assertions",
        "",
        "| Result | Assertion | Actual | Expected |",
        "|---|---|---|---|",
    ]
    for assertion in evidence.assertions:
        # "NOT MEASURED" rather than "FAIL": Beacon could not read what this
        # assertion asks about, so it has no finding, and printing one would
        # attribute to the subject a result nothing established.
        if not assertion.get("measured", True):
            marker = "NOT MEASURED"
            actual = _display(assertion.get("message", ""))
        else:
            marker = "PASS" if assertion["passed"] else "FAIL"
            actual = _display(assertion["actual"])
        lines.append(
            f"| {marker} | {assertion['description']} | "
            f"{actual} | {_display(assertion['expected'])} |"
        )

    lines.extend(
        [
            "",
            "## State changes",
            "",
        ]
    )
    changes = evidence.state_diff.get("changes", [])
    if changes:
        for change in changes:
            lines.append(
                f"- `{change['path']}`: {_display(change['before'])} → "
                f"{_display(change['after'])}"
            )
    elif evidence.health and "snapshot" in evidence.health["issues"]:
        lines.append("- State changes could not be fully observed.")
    else:
        lines.append("- No state changes.")

    lines.extend(["", "## Artifacts", ""])
    if evidence.artifacts:
        for name, content in evidence.artifacts.items():
            lines.extend([f"### {_code_span(name)}", "", _fenced(content), ""])
    else:
        lines.append("- No artifacts.")

    lines.extend(["", "## Limitations", ""])
    for limitation in evidence.limitations:
        lines.append(f"- {_bullet(limitation)}")
    lines.append("")
    return "\n".join(lines)
