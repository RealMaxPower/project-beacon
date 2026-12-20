"""Live and offline grades must describe the same observations."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from beacon.determinism import repeat_run_ids
from beacon.models import Evidence, Scenario, SubjectResult, canonical_digest
from beacon.runner import run_scenario
from beacon.scaffold import scaffold
from beacon.services import FileService
from conformance.regrade import main, regrade

ROOT = Path(__file__).resolve().parents[1]
SCENARIO = ROOT / "scenarios/contract-shape-stability/scenario.json"
CANARY = "private-synthetic-repeat-value"


class Probe:
    descriptor = {"id": "fixture", "name": "Synthetic tool", "tool": "ask"}

    def __init__(self, fault="", at=2):
        self.fault = fault
        self.at = at
        self.calls = 0

    def execute(self, context):
        self.calls += 1
        fault = self.fault if self.calls == self.at else ""
        if fault == "lost":
            raise RuntimeError(CANARY)
        if fault == "interrupt":
            raise KeyboardInterrupt
        text = CANARY if self.fault == "redact" else "example"
        if fault == "redact":
            context.secrets.register("SYNTHETIC", CANARY)
        context.recorder.record("observed", text)
        context.usage.record("test", text, self.calls / 10, ok=fault != "timeout")
        context.usage.report(text, {"total_tokens": self.calls, "note": text})
        if fault != "absent":
            context.add_artifact("result", {"documents": text if fault == "drift" else [text]})
        status = fault if fault in {"timeout", "declined", "finished"} else "completed"
        return SubjectResult(status=status, summary=text, metadata={"value": text})


class RegradeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        scenario = Scenario.load(SCENARIO)
        self.scenario = replace(scenario, repeat=3, assertions=scenario.assertions[:2])

    def trial(self, fault="", at=2, *, name=None):
        adapter = Probe(fault, at)
        return run_scenario(self.scenario, adapter, output_dir=self.root, run_id=name)

    def compare(self, outcome, verdict):
        live = outcome.evidence
        stored = Evidence.load(outcome.json_path)
        self.assertEqual(stored.to_dict(), live.to_dict())
        original = outcome.json_path.read_bytes()
        replay = regrade(outcome.json_path, self.scenario)
        self.assertEqual(original, outcome.json_path.read_bytes())
        self.assertIsNone(replay["reason"])
        self.assertEqual(live.result, verdict)
        self.assertEqual(replay["now"], live.result)
        self.assertEqual(replay["health"], live.health)
        self.assertEqual(replay["measured"], {a["id"]: a["measured"] for a in live.assertions})
        for key in ("calls", "failed_calls", "total_seconds", "slowest_seconds"):
            self.assertEqual(replay["usage"][key], live.usage[key])
        self.assertEqual(replay["usage"]["reported"], live.usage["reported"]["totals"])
        return replay

    def test_a_lost_pass_never_disappears(self):
        for index in (1, 2, 3):
            with self.subTest(index=index):
                trial = self.trial("lost", index)
                replay = self.compare(trial, "INCOMPLETE")
                rows = trial.evidence.repeat
                self.assertEqual([p["pass"] for p in rows], [1, 2, 3])
                self.assertEqual(rows[index - 1]["subject"]["status"], "error")
                self.assertEqual(rows[index - 1]["issues"], ["execution"])
                self.assertEqual(replay["usage"]["calls"], 2)
                self.assertFalse(replay["failed"])
                self.assertIn(self.scenario.assertions[1].id, replay["unmeasured"])
                self.assertNotIn(CANARY, trial.json_path.read_text())

    def test_identical_artifacts_do_not_establish_completion(self):
        for index in (1, 2, 3):
            for fault in ("timeout", "absent"):
                with self.subTest(index=index, fault=fault):
                    trial = self.trial(fault, index)
                    result = self.compare(trial, "INCOMPLETE")
                    self.assertFalse(result["health"]["healthy"])
                    self.assertTrue(result["unmeasured"])
                    self.assertFalse(result["failed"])
                    self.assertEqual(result["usage"]["failed_calls"], int(fault == "timeout"))
        for ending in ("declined", "finished"):
            with self.subTest(ending=ending):
                self.compare(self.trial(ending), "INCOMPLETE")

    def test_all_calls_count_and_each_pass_keeps_its_actions(self):
        trial = self.trial()
        result = self.compare(trial, "PASS")
        self.assertEqual(result["repeat_declared"], 3)
        self.assertEqual(result["usage"], dict(
            calls=3, failed_calls=0, total_seconds=0.6, slowest_seconds=0.3,
            reported={"total_tokens": 6},
        ))
        for row in trial.evidence.repeat:
            self.assertEqual(row["usage"]["calls"], 1)
            self.assertEqual(row["resets"], [
                {"pass": row["pass"], "service": "files", "status": "verified"}
            ])
            self.assertIn("observed", [event["kind"] for event in row["events"]])
        drift = self.compare(self.trial("drift"), "FAIL")
        self.assertEqual(drift["failed"], [self.scenario.assertions[1].id])

    def test_reset_failure_preserves_a_measured_verdict(self):
        real = FileService.reset
        count = 0

        def reset(service):
            nonlocal count
            count += 1
            if count == 2:
                raise RuntimeError(CANARY)
            real(service)

        with patch.object(FileService, "reset", reset):
            trial = self.trial()
        replay = self.compare(trial, "PASS")
        self.assertEqual(count, 3)
        self.assertFalse(replay["health"]["healthy"])
        self.assertEqual(trial.evidence.repeat[1]["resets"][0]["status"], "reset_error")
        self.assertFalse(trial.evidence.reset_verified)
        self.assertNotIn(CANARY, trial.json_path.read_text())

    def test_interruption_preserves_unstarted_slots(self):
        trial = self.trial("interrupt")
        replay = self.compare(trial, "INCOMPLETE")
        self.assertEqual(replay["usage"]["calls"], 1)
        self.assertEqual(trial.evidence.repeat[-1]["issues"], ["not_run"])
        self.assertEqual(trial.evidence.repeat[-1]["resets"], [])

    def test_partial_setup_on_a_later_pass_does_not_cancel_the_next_pass(self):
        from beacon.runner import _Services

        prepare = _Services.prepare

        def fail_second(services, context):
            prepare(services, context)
            if services.index == 2:
                raise RuntimeError(CANARY)

        with patch.object(_Services, "prepare", fail_second):
            trial = self.trial()
        self.compare(trial, "INCOMPLETE")
        self.assertEqual(trial.evidence.repeat[1]["issues"], ["setup"])
        self.assertEqual(trial.evidence.repeat[2]["subject"]["status"], "completed")
        self.assertEqual(len(trial.evidence.health["resets"]), 3)
        self.assertNotIn(CANARY, trial.json_path.read_text())

    def test_only_the_unmodified_public_scaffold_report_is_identifiable(self):
        scaffold("custom-probe", self.root)
        scenario = Scenario.load(self.root / "custom-probe/scenario.json")
        original = run_scenario(scenario, Probe(), output_dir=self.root)
        self.assertEqual(
            original.evidence.provenance["fixtures"], canonical_digest(scenario.fixtures)
        )
        self.assertIsNone(regrade(original.json_path, scenario)["reason"])
        edited = replace(scenario, fixtures={"report": {"text": "different input"}})
        self.assertEqual(regrade(original.json_path, edited)["reason"], "fixtures differ")
        private = run_scenario(edited, Probe(), output_dir=self.root)
        self.assertIsNone(private.evidence.provenance["fixtures"])
        self.assertEqual(
            regrade(private.json_path, edited)["reason"], "fixture identity unavailable"
        )

    def test_independent_trials_have_separate_pass_inventories(self):
        for name in repeat_run_ids("outer", 2):
            trial = self.trial(name=name)
            self.assertEqual(self.compare(trial, "PASS")["usage"]["calls"], 3)
            self.assertEqual(trial.evidence.run_id, name)

    def test_different_assertions_never_replace_the_original(self):
        trial = self.trial()
        original = trial.json_path.read_bytes()
        sidecar = trial.json_path.with_suffix(".sig")
        sidecar.write_bytes(b"original detached signature placeholder")
        assertion, shape = self.scenario.assertions
        amended = replace(self.scenario, assertions=(replace(assertion, expected="declined"), shape))
        record = regrade(trial.json_path, amended)
        self.assertEqual((record["was"], record["now"]), ("PASS", "FAIL"))
        self.assertEqual(original, trial.json_path.read_bytes())
        self.assertEqual(sidecar.read_bytes(), b"original detached signature placeholder")
        self.assertEqual(Evidence.load(trial.json_path).digest, trial.evidence.digest)
        for changed in (
            replace(self.scenario, repeat=2), replace(self.scenario, fixtures={}),
            replace(self.scenario, goal="different task"),
        ):
            self.assertTrue(regrade(trial.json_path, changed)["reason"])

    def test_lost_slots_and_inconsistent_summaries_are_rejected_even_if_resealed(self):
        trial = self.trial()
        for change in (
            lambda d: d["repeat"].pop(0), lambda d: d["repeat"].pop(1),
            lambda d: d["repeat"].pop(2), lambda d: d["repeat"].reverse(),
            lambda d: d["repeat"][1].update({"pass": 1}),
            lambda d: d["repeat"][1]["subject"].update(status="timeout"),
            lambda d: d["repeat"][0]["artifacts"].clear(),
            lambda d: d["repeat"][0]["events"].clear(),
            lambda d: d["repeat"][1]["resets"].clear(),
            lambda d: d["usage"].update(calls=1),
            lambda d: d.pop("repeat_declared"),
        ):
            doc = trial.evidence.to_dict()
            change(doc)
            doc["digest"] = canonical_digest(dict(doc, digest=""))
            trial.json_path.write_text(json.dumps(doc))
            with self.assertRaises(ValueError):
                Evidence.load(trial.json_path)
            result = regrade(trial.json_path, self.scenario)
            self.assertTrue(result["reason"])
            self.assertEqual(result["now"], "INCOMPLETE")
            self.assertIsNone(result["was"])

    def test_older_records_are_inspectable_but_cannot_supply_missing_passes(self):
        trial = self.trial()
        doc = trial.evidence.to_dict()
        doc["evidence_version"] = "0.7"
        doc["health"].update(healthy=False, issues=["repeat", "unmeasured"])
        doc["result"] = "INCOMPLETE"
        doc["assertions"][1].update(measured=False, passed=False)
        del doc["repeat_declared"]
        doc["repeat"] = [{k: row[k] for k in ("pass", "after", "artifacts", "subject")}
                         for row in doc["repeat"][1:2]]
        doc["digest"] = canonical_digest(dict(doc, digest=""))
        trial.json_path.write_text(json.dumps(doc))
        self.assertIsNone(Evidence.load(trial.json_path).repeat_declared)
        for path in (trial.json_path, ROOT / "tests/fixtures/evidence-0.6.json"):
            result = regrade(path, self.scenario)
            self.assertIn("historical", result["reason"])
            self.assertEqual(result["now"], "INCOMPLETE")

    def test_registered_secrets_and_unverified_text_stay_out_of_regrades(self):
        for index in (1, 2, 3):
            trial = self.trial("redact", index)
            for file in trial.json_path.parent.iterdir():
                if file.is_file():
                    self.assertNotIn(CANARY, file.read_text())
            result = regrade(trial.json_path, self.scenario)
            self.assertIn("redacted", result["reason"])
            self.assertNotIn(CANARY, json.dumps(result))
        trial.json_path.write_text('{"bad":"' + CANARY + '"}')
        report = self.root / "report.md"
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            self.assertEqual(main([str(self.root), "--scenario", str(SCENARIO),
                                   "--report", str(report)]), 2)
        self.assertNotIn(CANARY, out.getvalue() + report.read_text())

    def test_cli_never_overwrites_an_existing_report_or_evidence(self):
        trial = self.trial()
        original = trial.json_path.read_bytes()
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(main([str(self.root), "--report", str(trial.json_path)]), 2)
        self.assertEqual(original, trial.json_path.read_bytes())

    def test_cli_reports_completed_and_unhealthy_trials_without_private_labels(self):
        scenario = self.root / "scenario.json"
        data = json.loads(SCENARIO.read_bytes())
        data.update(repeat=3, assertions=data["assertions"][:2])
        scenario.write_text(json.dumps(data))
        with patch.object(Probe, "descriptor", {"id": "probe", "tool": CANARY, "name": CANARY}):
            self.trial()
        report = self.root / "offline.md"
        args = [str(self.root), "--scenario", str(scenario)]
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main([*args, "--report", str(report)]), 0)
            self.trial("timeout")
            self.assertEqual(main(args), 1)
        self.assertNotIn(CANARY, out.getvalue() + report.read_text())
        self.assertIn("PASS", report.read_text())
        self.assertIn("INCOMPLETE", out.getvalue())
