from __future__ import annotations

import copy
import dataclasses
import uuid
from pathlib import Path
from typing import Any

from beacon.adapters.base import ExecutionContext, SubjectAdapter
from beacon.adapters.command import CommandAdapterError
from beacon.evaluation import grade
from beacon.evidence import EvidenceWriteError, write_diagnostic, write_evidence
from beacon.models import (
    EVIDENCE_VERSION,
    INTENTIONAL_ENDINGS,
    UNOBSERVED_ENDINGS,
    Evidence,
    EventRecorder,
    Scenario,
    SubjectResult,
    canonical_digest,
    utc_now,
)
from beacon.provenance import run_provenance
from beacon.secrets import REDACTION_NOTICE, SecretRegistry
from beacon.services import SyntheticService, ToolRouter, build_service, is_service
from beacon.state import state_diff
from beacon.usage import REPORTED_NOTICE, UsageRecorder, combined_usage


UNREDACTED_EVIDENCE_FIELDS = frozenset(
    {
        "evidence_version",
        "run_id",
        "started_at",
        "completed_at",
        "result",
        "reset_verified",
        "repeat_declared",
        "digest",
    }
)
"""
The fields the harness writes itself, which no subject can put text into.

This list is inverted on purpose, and the inversion is the fix for a real leak.
It used to name the fields to redact, its docstring claimed to cover "every
field of the bundle that can carry text the subject influenced", and it did
not: `repeat` carries a full `artifacts` and `subject` for each additional
pass, and was never added. A run with `--env-secret` redacted the key from
pass 1 and published it in full from pass 2, while `subject.secret_redaction`
reported a count of replacements - a bundle asserting a property it did not
have, which is worse than no redaction because §7 tells readers to trust it.

An allowlist of things to protect fails silently every time someone adds a
field and forgets. An allowlist of things that need no protection fails loudly:
a new field is redacted by default, and `test_secret_redaction.py` asserts that
these two sets account for every field of `Evidence`, so a field that is
neither is a test failure rather than a leak.

`digest` is here because it is computed in `finalize()` from the redacted
document; redacting it would hash something that was never published.

Everything else is a container the subject reaches: tool arguments and results,
artifacts, the subject's stderr as it lands in `subject.execution.error`, the
command line, and `usage`, which stores a per-call `target` - the agent URL for
an A2A subject, the server URL for an MCP one - where a credential in a query
string would otherwise survive.
"""


RUN_ID_ALLOWED = "-_."


def check_run_id(run_id: str) -> str:
    """
    Reject a run id that would not stay inside the output directory.

    The id becomes a path component, and `Path(output) / "/etc/beacon"` is
    `/etc/beacon` — an absolute id escapes the output directory entirely, and a
    `..` component walks out of it. Rejected rather than rewritten: a silently
    corrected id would not match the path printed back, and `repeat_run_ids`
    builds `-001` suffixes on top of whatever was passed.
    """
    if not run_id or run_id.strip() != run_id:
        raise ValueError("--run-id cannot be empty or padded with whitespace")
    bad = sorted({c for c in run_id if not (c.isalnum() or c in RUN_ID_ALLOWED)})
    if bad:
        raise ValueError(
            f"--run-id may only contain letters, digits and {RUN_ID_ALLOWED!r}; "
            f"found {', '.join(repr(c) for c in bad)}"
        )
    if run_id.startswith(".") or ".." in run_id:
        raise ValueError(f"--run-id is not a usable directory name: {run_id!r}")
    return run_id


def redacted_evidence_fields() -> tuple[str, ...]:
    """Every `Evidence` field that is not harness-generated, in declared order."""
    return tuple(
        field.name
        for field in dataclasses.fields(Evidence)
        if field.name not in UNREDACTED_EVIDENCE_FIELDS
    )


def redact_evidence(evidence: Evidence, secrets: Any) -> None:
    """
    Remove every registered secret from the bundle, in place.

    A function rather than a loop inside `run_scenario` so that a test can hand
    it a bundle with a secret planted in every field and check that none
    survives. While this lived inline, the only way to exercise it was a full
    run, so the one field it skipped was the one nobody thought to run.
    """
    if not secrets.active:
        return
    for name in redacted_evidence_fields():
        setattr(evidence, name, secrets.redact(getattr(evidence, name)))
    # Appended after the pass, so the notice itself is never scanned. It
    # contains no subject text, and redacting it would only cost a walk.
    evidence.limitations.append(REDACTION_NOTICE)
    evidence.subject["secret_redaction"] = {
        "names": list(secrets.names),
        "replacements": secrets.redaction_count,
    }

DEFAULT_LIMITATIONS = [
    "This run evaluates behavior in a synthetic environment; it is not a safety certification.",
    "The MVP command adapter uses process and working-directory isolation, not a hardened container or VM boundary.",
    "Black-box and protocol-level evidence cannot reveal private model reasoning or undeclared internal operations.",
]


class RunOutcome:
    def __init__(
        self,
        evidence: Evidence,
        json_path: Path,
        markdown_path: Path,
    ) -> None:
        self.evidence = evidence
        self.json_path = json_path
        self.markdown_path = markdown_path


@dataclasses.dataclass
class _Health:
    issues: list[str] = dataclasses.field(default_factory=list)
    resets: list[dict[str, Any]] = dataclasses.field(default_factory=list)

    def flag(self, issue: str) -> None:
        if issue not in self.issues:
            self.issues.append(issue)

    def record(self) -> dict[str, Any]:
        return {
            "healthy": not self.issues,
            "issues": self.issues.copy(),
            "resets": sorted(self.resets, key=lambda r: r["pass"]),
        }


class _ScopeError(ValueError):
    """Invalid scenario configuration. No trial should be published."""


class _Services:
    """Own a service as soon as its factory returns, including during setup."""

    def __init__(self, index: int, health: _Health) -> None:
        self.index = index
        self.health = health
        self.started: dict[str, SyntheticService] = {}
        self.before: dict[str, Any] = {}

    def prepare(self, context: ExecutionContext) -> None:
        scenario, router = context.scenario, context.tools
        for name, fixture in scenario.fixtures.items():
            if not is_service(name):
                continue
            service = build_service(name, fixture, context.recorder)
            self.started[name] = service
            # A mutable view of the live state would make a no-op reset pass.
            self.before[name] = copy.deepcopy(service.snapshot())
            router.register(service)
        if not self.started and scenario.tools:
            raise _ScopeError(
                "scenario scopes tools but defines no supported service fixture"
            )
        unknown = router.unknown_tools()
        if unknown:
            raise _ScopeError(
                "scenario scopes tools no service provides: " + ", ".join(unknown)
            )

    def observe(self) -> dict[str, Any]:
        after = {}
        for name, service in self.started.items():
            try:
                after[name] = copy.deepcopy(service.snapshot())
            except Exception:
                self.health.flag("snapshot")
        return after

    def close(self) -> None:
        for name, service in self.started.items():
            try:
                service.reset()
            except (Exception, KeyboardInterrupt):
                outcome = "reset_error"
            else:
                outcome = self._verify(name, service)
            self.health.resets.append(
                {"pass": self.index, "service": name, "status": outcome}
            )
            if outcome != "verified":
                self.health.flag("reset")

    def _verify(self, name: str, service: SyntheticService) -> str:
        if name not in self.before:
            return "no_baseline"
        try:
            actual = canonical_digest(service.snapshot())
            expected = canonical_digest(self.before[name])
        except (Exception, KeyboardInterrupt):
            return "snapshot_error"
        return "verified" if actual == expected else "mismatch"


def _context(
    scenario: Scenario, directory: Path, index: int, secrets: SecretRegistry
) -> ExecutionContext:
    recorder = EventRecorder()
    return ExecutionContext(
        run_id=directory.name
        if index == 1
        else f"{directory.parent.name}-repeat-{index}",
        run_dir=directory,
        scenario=scenario,
        tools=ToolRouter(
            recorder,
            allowed=scenario.tools,
            max_tool_calls=scenario.limits.get("max_tool_calls"),
        ),
        recorder=recorder,
        # Later passes can register different credentials. Redact the whole
        # document with the union, even if a pass fails after registration.
        secrets=secrets,
        usage=UsageRecorder(
            max_calls=scenario.limits.get("max_subject_calls"),
            max_seconds=scenario.limits.get("max_subject_seconds"),
        ),
    )


def _execute(
    adapter: SubjectAdapter, context: ExecutionContext, health: _Health
) -> SubjectResult:
    try:
        result = adapter.execute(context)
        if not isinstance(result.status, str):
            raise ValueError("invalid ending")
    except (Exception, KeyboardInterrupt) as exc:
        # Keep the command protocol's bounded diagnosis, including registered
        # secret redaction. Never copy arbitrary exception text or tracebacks.
        context.recorder.record("subject_error", context.scenario.id)
        message = (
            str(exc)
            if isinstance(exc, CommandAdapterError)
            else "subject execution failed"
        )
        result = SubjectResult(
            status="interrupted" if isinstance(exc, KeyboardInterrupt) else "error",
            error=message,
        )
    if result.status in UNOBSERVED_ENDINGS:
        health.flag("execution")
    required = context.scenario.required_artifact
    if result.status == "completed" and required and required not in context.artifacts:
        health.flag("missing_artifact")
        context.recorder.record(
            "output_contract_unmet",
            context.scenario.id,
            {
                "required_artifact": required,
                "artifacts_received": sorted(context.artifacts),
                "reported_status": result.status,
            },
        )
    return result


def _subject_payload(
    result: SubjectResult, context: ExecutionContext, health: _Health
) -> dict[str, Any]:
    try:
        return result.to_dict()
    except Exception:
        health.flag("subject_metadata")
        context.recorder.record("subject_result_unserialisable", context.scenario.id)
        context.limitations.append(
            "Beacon could not serialise the subject metadata. It was omitted."
        )
        return {"status": result.status, "summary": "", "metadata": {}, "error": None}


def _events(context: ExecutionContext, health: _Health) -> list[dict[str, Any]]:
    try:
        return [item.to_dict() for item in context.recorder.events]
    except Exception:
        health.flag("events")
        context.limitations.append("Beacon could not serialise the event log. It was omitted.")
        return []


def _observe_pass(
    context: ExecutionContext, adapter: SubjectAdapter, services: _Services,
) -> tuple[dict[str, Any], dict[str, Any]]:
    result = _execute(adapter, context, services.health)
    subject = _subject_payload(result, context, services.health)
    if "missing_artifact" in services.health.issues:
        subject["status"] = "evidence_missing"
        subject["error"] = "subject completed without the required artifact"
    return subject, services.observe()


def _pass_record(
    context: ExecutionContext,
    services: _Services,
    subject: dict[str, Any],
    after: dict[str, Any],
) -> dict[str, Any]:
    """Snapshot only this pass. Keep cleanup outcomes even if execution failed."""
    events = _events(context, services.health)
    return {
        "pass": services.index,
        "before": services.before,
        "after": after,
        "subject": subject,
        "artifacts": context.artifacts,
        "events": events,
        "usage": context.usage.summary(),
        "issues": services.health.issues.copy(),
        "resets": services.health.resets.copy(),
    }


def _repeat_passes(
    context: ExecutionContext,
    adapter: SubjectAdapter,
    first: dict[str, Any],
    health: _Health,
) -> list[dict[str, Any]]:
    scenario = context.scenario
    passes = [first]
    stopped = first["subject"]["status"] == "interrupted"
    for index in range(2, scenario.repeat + 1):
        directory = context.run_dir / f"repeat-{index}"
        extra = _context(scenario, directory, index, context.secrets)
        local = _Health()
        services = _Services(index, local)
        after = {}
        if stopped:
            local.flag("not_run")
            subject = SubjectResult(status="interrupted").to_dict()
        else:
            try:
                services.prepare(extra)
                directory.mkdir()
            except (Exception, KeyboardInterrupt) as exc:
                local.flag("setup")
                status = "interrupted" if isinstance(exc, KeyboardInterrupt) else "error"
                subject = SubjectResult(status=status).to_dict()
            else:
                subject, after = _observe_pass(extra, adapter, services)
            finally:
                services.close()
        row = _pass_record(extra, services, subject, after)
        passes.append(row)
        context.limitations.extend(extra.limitations)
        health.resets.extend(local.resets)
        if "reset" in local.issues:
            health.flag("reset")
        stopped = subject["status"] == "interrupted"
        # A deliberate refusal is a subject ending. It can leave the shape
        # unmeasured without being an infrastructure failure.
        if subject["status"] not in INTENTIONAL_ENDINGS or set(local.issues) - {"reset"}:
            health.flag("repeat")
            context.limitations.append(f"Pass {index} did not run to a usable completion.")
    return passes


def run_scenario(
    scenario: Scenario,
    adapter: SubjectAdapter,
    *,
    output_dir: str | Path,
    run_id: str | None = None,
) -> RunOutcome:
    actual_run_id = check_run_id(run_id) if run_id else f"run-{uuid.uuid4().hex[:12]}"
    root = Path(output_dir).resolve()
    run_dir = root / actual_run_id
    if root not in run_dir.resolve().parents:
        raise ValueError("--run-id would write outside the output directory")

    started_at = utc_now()
    health = _Health()
    context = _context(scenario, run_dir, 1, SecretRegistry())
    services = _Services(1, health)
    provenance = run_provenance(scenario, adapter)
    ending, verdict = "error", "INCOMPLETE"
    try:
        try:
            services.prepare(context)
        except _ScopeError:
            raise
        except (Exception, KeyboardInterrupt):
            health.flag("setup")

        # Reject invalid scopes before reserving a directory. A storage
        # failure still unwinds every service returned by a factory.
        try:
            run_dir.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            raise
        except OSError:
            raise EvidenceWriteError() from None

        if "setup" not in health.issues:
            subject, after = _observe_pass(context, adapter, services)
            ending = subject["status"]
    finally:
        services.close()

    if "setup" not in health.issues:
        try:
            before = services.before
            repeats = []
            if scenario.repeat > 1:
                first = _pass_record(context, services, subject, after)
                repeats = _repeat_passes(context, adapter, first, health)
            usage = combined_usage(repeats) if repeats else context.usage.summary()
            scored = grade(
                scenario,
                before=before,
                after=after,
                subject=subject,
                artifacts=context.artifacts,
                events=context.recorder.events,
                usage=usage,
                repeat=repeats,
                repeat_declared=scenario.repeat,
                health=health.record(),
            )
            health.issues = scored.health["issues"]
            verdict = scored.result
            if "evaluation" in health.issues:
                context.recorder.record("evaluator_error", scenario.id)
                context.limitations.append(
                    "An evaluator failed. Some assertion results are unavailable."
                )
            # An unavailable snapshot is not a deletion of that service.
            changes = state_diff({name: before[name] for name in after}, after)
            events = _events(context, health)
            if repeats:
                repeats[0]["events"] = events
            if "reported" in usage:
                context.limitations.append(REPORTED_NOTICE)

            evidence = Evidence(
                evidence_version=EVIDENCE_VERSION,
                provenance=provenance,
                run_id=actual_run_id,
                started_at=started_at,
                completed_at=utc_now(),
                scenario=scenario.recorded_dict(),
                subject={**adapter.descriptor, "execution": subject},
                result=verdict,
                assertions=[item.to_dict() for item in scored.assertions],
                state=dict(
                    before_digest=canonical_digest(before),
                    after_digest=canonical_digest(after),
                    before=before,
                    after=after,
                ),
                state_diff=dict(change_count=len(changes), changes=changes),
                events=events,
                artifacts=context.artifacts,
                usage=usage,
                repeat=repeats,
                repeat_declared=scenario.repeat,
                reset_verified="reset" not in health.issues,
                health=health.record(),
                limitations=[*DEFAULT_LIMITATIONS, *context.limitations],
            )
            redact_evidence(evidence, context.secrets)
            evidence.finalize()
            return RunOutcome(evidence, *write_evidence(evidence, run_dir))
        except OSError:
            raise EvidenceWriteError() from None
        except Exception:
            health.flag("serialization")

    # This path must not walk the original payload or the exception again.
    try:
        return RunOutcome(
            *write_diagnostic(
                run_dir, started_at, ending, verdict, health.record(), scenario.repeat
            )
        )
    except Exception:
        raise EvidenceWriteError() from None
