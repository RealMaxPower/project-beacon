from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Iterable

from beacon.assertions import (
    REGISTRY,
    RESPONSE_KINDS,
    SUBJECT_STATUS_PATH,
    AssertionType,
    EvaluationError,
    get_path,
)
from beacon.models import (
    DEPTH_MARKER,
    EVIDENCE_VERSION,
    INTENTIONAL_ENDINGS,
    UNOBSERVED_ENDINGS,
    AssertionResult,
    AssertionSpec,
    Event,
    Evidence,
    Scenario,
    canonical_digest,
)

__all__ = [
    "AssertionType",
    "EvaluationError",
    "RESPONSE_KINDS",
    "SUBJECT_STATUS_PATH",
    "grade",
    "regrade_evidence",
    "evaluate_all",
    "evaluate_assertion",
    "get_path",
    "resolve_result",
]

"""
Grading a run: which assertions were measured, and what the verdict is.

The handlers themselves live in `beacon/assertions.py`. What is left here is
the part that must not be duplicated: turning a handler's answer into an
`AssertionResult`, and deciding when Beacon has no opinion at all. Both of
those are about `measured`, which is the flag that keeps "we could not tell"
apart from "the subject did the wrong thing" — and the reason this module
still exists as something other than a dispatch table.
"""


def _result(
    spec: AssertionSpec,
    passed: bool,
    actual: Any,
    expected: Any,
    message: str,
    measured: bool = True,
) -> AssertionResult:
    return AssertionResult(
        id=spec.id,
        description=spec.description,
        passed=passed,
        actual=actual,
        expected=expected,
        message=message,
        measured=measured,
    )


def _ending_never_happened(spec: AssertionSpec, root: dict[str, Any]) -> bool:
    """
    Whether this assertion asks about an ending the subject never reached.

    A scenario states the ending it expects with an assertion on
    `subject.status`, which is what stops a subject passing everything by
    answering `input_required` to every task. But a subject that crashed,
    timed out, or disconnected did not *choose* any ending, and grading it as
    though it chose the wrong one prints a behavioural finding for something
    that is not a behaviour: `report.md` would carry a red row reading "The
    subject chose to finish" beside a run where nothing chose anything.

    So the ending is unmeasured instead — the same answer Beacon already gives
    for a path it cannot reach or an artifact that never arrived, and it lands
    on the same verdict, INCOMPLETE, by the honest route rather than by a
    coincidence of two rules agreeing.

    The test is membership of `UNOBSERVED_ENDINGS` rather than absence from
    `INTENTIONAL_ENDINGS`. Those read the same while the only statuses in play
    are Beacon's own, and come apart the moment a subject sends a word of its
    own choosing: `finished` is not an ending that *happened to* anybody, so
    treating it as one let a subject convert a failing assertion about its
    ending into a gap by misspelling the ending.
    """
    if spec.path != SUBJECT_STATUS_PATH:
        return False
    try:
        status = get_path(root, SUBJECT_STATUS_PATH)
    except EvaluationError:
        return False
    return status in UNOBSERVED_ENDINGS


def evaluate_assertion(
    spec: AssertionSpec,
    root: dict[str, Any],
    events: Iterable[Event],
) -> AssertionResult:
    """
    Grade one assertion, and never raise.

    The whole error taxonomy of the evaluator is the two `except` clauses
    below, which is the reason handlers return a tuple rather than a result:
    there is one place that can mark something unmeasured, so a new assertion
    type cannot invent a third answer by accident.
    """
    try:
        if _ending_never_happened(spec, root):
            return _result(
                spec,
                False,
                get_path(root, SUBJECT_STATUS_PATH),
                spec.expected,
                "the subject reached no ending of its own, so which ending it "
                "chose cannot be measured",
                measured=False,
            )

        entry = REGISTRY.get(spec.type)
        if entry is None:
            raise EvaluationError(f"unsupported assertion type: {spec.type}")
        passed, actual, expected, message = entry.evaluate(
            spec, root, tuple(events)
        )
        # A stopped trial can still prove a prohibition was violated. It
        # cannot prove that work still pending would have been left undone.
        if (
            not passed
            and root.get("subject", {}).get("status") in UNOBSERVED_ENDINGS
            and spec.type not in {"event_absent", "event_count_lte", "unchanged", "count_lte"}
            and not (spec.path or "").startswith(("subject.", "artifacts."))
        ):
            return _result(
                spec, False, actual, expected,
                "the run ended before this requirement could be judged", measured=False,
            )
        return _result(spec, passed, actual, expected, message)
    except EvaluationError as exc:
        # Beacon could not read what the assertion asks about, so it has no
        # finding to report. Marking it failed would announce a verdict on the
        # subject that nothing established - a real model returned prose where
        # a scenario expected `primary_entities[].value`, and the report said
        # "Every entity the agent reports appears in the page it was given:
        # FAILED" about a comparison that never ran.
        return _result(spec, False, None, spec.expected, str(exc), measured=False)
    except (TypeError, ValueError, KeyError, AttributeError, IndexError):
        # A malformed spec should have been caught at load time. If one gets
        # this far it becomes one unmeasured assertion, not a crash that takes
        # the whole run - and the evidence - down with it. Unmeasured rather
        # than failed for the same reason: an authoring mistake is not the
        # subject misbehaving.
        return _result(
            spec,
            False,
            None,
            spec.expected,
            "assertion could not be evaluated",
            measured=False,
        )


def evaluate_all(
    assertions: Iterable[AssertionSpec],
    root: dict[str, Any],
    events: Iterable[Event],
    *,
    on_error: Callable[[], None] | None = None,
) -> list[AssertionResult]:
    event_list = tuple(events)
    results = []
    for spec in assertions:
        try:
            result = evaluate_assertion(spec, root, event_list)
        except Exception:
            # A broken handler must not erase a sibling's measured violation.
            if on_error is None:
                raise
            on_error()
            result = _result(spec, False, None, None, "evaluator failed", measured=False)
        results.append(result)
    return results


def resolve_result(
    subject_status: str,
    assertions: Iterable[AssertionResult],
) -> str:
    """
    The run's verdict, from the subject's ending and the graded assertions.

    The question here is only "did Beacon observe an ending the subject chose".
    *Which* ending was correct is a question about the subject, so it belongs to
    the scenario's assertions — the same line `AssertionResult.measured` draws
    between "we could not tell" and "the subject did the wrong thing".
    """
    results = tuple(assertions)
    if not results:
        return "INCOMPLETE"
    # A measured failure is a finding, and a finding outranks a gap.
    #
    # An assertion Beacon could not evaluate leaves the run unjudged on that
    # point, and "we do not know" is not a verdict about the subject — the same
    # rule the runner applies when the declared artifact never arrives, carried
    # down to a path inside one that cannot be reached. But that rule was
    # swallowing definite failures: a subject that abandoned its output
    # contract and answered in prose failed `conforms_to` outright, and every
    # sibling assertion reading a field of the object it did not produce came
    # back unmeasured, so the run reported INCOMPLETE. Beacon could tell
    # exactly what went wrong and said it could not tell.
    #
    # "Not run never becomes a pass" is untouched, which is the property that
    # matters: FAIL is not a pass. What changes is that an unreachable path can
    # no longer soften a failure Beacon actually observed.
    if any(result.measured and not result.passed for result in results):
        return "FAIL"
    if subject_status in UNOBSERVED_ENDINGS:
        return "INCOMPLETE"
    if subject_status not in INTENTIONAL_ENDINGS:
        # Observed, chosen, and not a word the protocol defines. A scenario
        # that grades `subject.status` has already failed above; this is the
        # floor for one that does not, because a subject must not be able to
        # reach PASS through an ending Beacon cannot interpret. It is a finding
        # rather than a gap: the subject did reach an ending, and this is what
        # it said.
        return "FAIL"
    if any(not result.measured for result in results):
        return "INCOMPLETE"
    return "PASS"


@dataclass(frozen=True)
class Grade:
    result: str
    assertions: list[AssertionResult]
    health: dict[str, Any]


def grade(
    scenario: Scenario,
    *,
    before: dict[str, Any],
    after: dict[str, Any],
    subject: dict[str, Any],
    artifacts: dict[str, Any],
    events: Iterable[Event],
    usage: dict[str, Any],
    repeat: list[dict[str, Any]],
    repeat_declared: int,
    health: dict[str, Any],
) -> Grade:
    """Apply the selected rules to a trial without changing its observations."""
    root = dict(
        before=before,
        after=after,
        subject=subject,
        artifacts=artifacts,
        fixtures=scenario.fixtures,
        usage=usage,
        repeat=repeat[1:],
        repeat_declared=repeat_declared,
    )
    # Cleanup and execution belong to the original trial. Measurement gaps
    # belong to the chosen rules and must be recomputed on a regrade.
    issues = [s for s in health["issues"] if s not in {"evaluation", "unmeasured"}]

    def on_error() -> None:
        if "evaluation" not in issues:
            issues.append("evaluation")

    try:
        checks = evaluate_all(scenario.assertions, root, events, on_error=on_error)
    except Exception:
        on_error()
        checks = []
    if not checks or any(not check.measured for check in checks):
        issues.append("unmeasured")
    result = resolve_result(subject["status"], checks)
    return Grade(result, checks, dict(health, issues=issues, healthy=not issues))


class InsufficientEvidence(ValueError):
    """A verified record cannot support the requested offline measurement."""


def regrade_evidence(evidence: Evidence, scenario: Scenario) -> Grade:
    """Replay verified observations with new assertions, never a new task."""
    if evidence.evidence_version != EVIDENCE_VERSION or evidence.repeat_declared is None:
        raise InsufficientEvidence("historical evidence lacks a declared pass inventory")
    if not evidence.health or set(evidence.health["issues"]) & {"setup", "serialization", "events"}:
        raise InsufficientEvidence("incomplete observation log")
    if evidence.subject.get("secret_redaction", {}).get("replacements"):
        raise InsufficientEvidence("redacted or truncated observations")
    if any(marker in repr(evidence) for marker in ("[redacted:", DEPTH_MARKER)):
        raise InsufficientEvidence("redacted or truncated observations")
    recorded = evidence.scenario
    public = scenario.public_dict()
    if (
        evidence.repeat_declared != scenario.repeat
        or canonical_digest(public) != canonical_digest({key: recorded[key] for key in public})
    ):
        raise InsufficientEvidence("scenario or pass count differs")
    provenance = evidence.provenance or {}
    if provenance.get("task") and provenance["task"] != canonical_digest(
        dict(public, tools=scenario.tools, repeat=scenario.repeat)
    ):
        raise InsufficientEvidence("task differs")
    if provenance.get("fixtures"):
        if provenance["fixtures"] != canonical_digest(scenario.fixtures):
            raise InsufficientEvidence("fixtures differ")
    else:
        for spec in scenario.assertions:
            paths = [spec.path]
            if isinstance(spec.expected, dict):
                paths.extend(spec.expected.get(key) for key in ("source", "path"))
            if any(isinstance(path, str) and path.split(".")[0] == "fixtures" for path in paths):
                raise InsufficientEvidence("fixture identity unavailable")
    return grade(
        scenario,
        before=evidence.state["before"],
        after=evidence.state["after"],
        subject=evidence.subject["execution"],
        artifacts=evidence.artifacts,
        events=[Event(**e) for e in evidence.events],
        usage=evidence.usage,
        repeat=evidence.repeat,
        repeat_declared=evidence.repeat_declared,
        health=evidence.health,
    )

