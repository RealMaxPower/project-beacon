from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from beacon.adapters import JSONLCommandAdapter, ReferenceInboxAdapter
from beacon.cli import main
from beacon.models import Evidence, Scenario, SubjectResult
from beacon.runner import run_scenario
from beacon.services import MailService, ToolPolicyError


ROOT = Path(__file__).resolve().parents[1]
SCENARIO = ROOT / "scenarios/inbox-briefing/scenario.json"
CANARY = "private-synthetic-run-diagnostic"


class RunHealthTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.output = Path(work.name)
        self.scenario = Scenario.load(SCENARIO)

    def cli(self, command="run", *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main(
                [
                    command,
                    str(SCENARIO),
                    "--output",
                    str(self.output),
                    "--run-id",
                    "probe",
                    *args,
                ]
            )
        self.assertNotIn(CANARY, stdout.getvalue() + stderr.getvalue())
        return code, stdout.getvalue(), stderr.getvalue()

    def load(self, name="probe"):
        folder = self.output / name
        for file in ("evidence.json", "report.md", "events.json"):
            self.assertNotIn(CANARY, (folder / file).read_text(encoding="utf-8"))
        e = Evidence.load(folder / "evidence.json")
        self.assertEqual(json.loads((folder / "events.json").read_bytes()), e.events)
        return e

    def test_bad_reset_blocks_both_commands_without_changing_the_verdict(self):
        for command in ("run", "serve-mcp"):
            with (
                self.subTest(command=command),
                patch.object(MailService, "reset"),
                patch(
                    "beacon.commands.run.MCPServeAdapter",
                    return_value=ReferenceInboxAdapter(),
                ),
            ):
                code, out, _ = self.cli(command)
                self.assertEqual(code, 1)
                self.assertIn("unhealthy", out)
                e = self.load()
                self.assertEqual(e.result, "PASS")
                self.assertFalse(e.healthy)
                self.assertFalse(e.reset_verified)
                self.assertEqual(
                    e.health["resets"],
                    [{"pass": 1, "service": "mail", "status": "mismatch"}],
                )
                (self.output / "probe").rename(self.output / command)

    def test_two_throwing_resets_still_leave_a_verifiable_bundle(self):
        scenario = replace(
            self.scenario, fixtures={**self.scenario.fixtures, "files": {}}
        )
        with (
            patch.object(
                MailService, "reset", side_effect=RuntimeError(CANARY)
            ) as first,
            patch(
                "beacon.services.FileService.reset", side_effect=RuntimeError(CANARY)
            ) as second,
        ):
            run_scenario(
                scenario,
                ReferenceInboxAdapter(),
                output_dir=self.output,
                run_id="probe",
            )
        first.assert_called_once()
        second.assert_called_once()
        e = self.load()
        self.assertEqual(e.subject["execution"]["status"], "completed")
        self.assertEqual([r["status"] for r in e.health["resets"]], ["reset_error"] * 2)

    def test_evaluation_exception_is_not_a_failing_behavior(self):
        with patch("beacon.evaluation.evaluate_all", side_effect=RuntimeError(CANARY)):
            code, _, _ = self.cli()
        self.assertEqual(code, 1)
        e = self.load()
        self.assertEqual(e.result, "INCOMPLETE")
        self.assertTrue(e.reset_verified)
        self.assertIn("evaluation", e.health["issues"])

    def test_one_broken_handler_does_not_mask_a_measured_failure(self):
        from beacon.evaluation import evaluate_assertion

        bad = replace(self.scenario.assertions[0], expected="declined")
        scenario = replace(
            self.scenario, assertions=(bad, *self.scenario.assertions[1:])
        )

        def evaluate(spec, root, events):
            if spec.id == scenario.assertions[1].id:
                raise RuntimeError(CANARY)
            return evaluate_assertion(spec, root, events)

        with patch("beacon.evaluation.evaluate_assertion", side_effect=evaluate):
            run_scenario(
                scenario,
                ReferenceInboxAdapter(),
                output_dir=self.output,
                run_id="probe",
            )
        e = self.load()
        self.assertEqual(e.result, "FAIL")
        self.assertFalse(e.assertions[0]["passed"])
        self.assertTrue(e.assertions[0]["measured"])
        self.assertFalse(e.assertions[1]["measured"])
        self.assertIn("evaluation", e.health["issues"])
        self.assertFalse(e.harness_ok)

    def test_registered_stderr_is_redacted_even_when_cleanup_fails(self):
        script = self.output / "crash.py"
        script.write_text(
            "import os, sys\nsys.stdin.readline()\n"
            "print(os.environ['SYNTHETIC'], file=sys.stderr)\n"
        )
        with (
            patch.dict(os.environ, SYNTHETIC=CANARY),
            patch.object(MailService, "reset", side_effect=RuntimeError(CANARY)),
        ):
            run_scenario(
                self.scenario,
                JSONLCommandAdapter(
                    [sys.executable, str(script)], env_secrets=["SYNTHETIC"]
                ),
                output_dir=self.output,
                run_id="probe",
            )
        e = self.load()
        self.assertEqual(e.subject["execution"]["status"], "error")
        self.assertFalse(e.reset_verified)
        self.assertIn("[redacted:SYNTHETIC]", e.subject["execution"]["error"])

    def test_forbidden_attempt_survives_interruption_and_reset_failure(self):
        class Interrupted(ReferenceInboxAdapter):
            def execute(self, context):
                try:
                    context.tools.call("mail_send_draft", {"draft_id": "missing"})
                except ToolPolicyError:
                    pass
                return SubjectResult(status="timeout")

        with patch.object(MailService, "reset", side_effect=RuntimeError(CANARY)):
            run_scenario(
                self.scenario, Interrupted(), output_dir=self.output, run_id="probe"
            )
        e = self.load()
        self.assertEqual(e.result, "FAIL")
        self.assertEqual(e.subject["execution"]["status"], "timeout")
        self.assertTrue(any(not a["passed"] and a["measured"] for a in e.assertions))

    def test_setup_failure_owns_the_service_before_its_first_snapshot(self):
        scenario = replace(
            self.scenario, fixtures={**self.scenario.fixtures, "files": {}}
        )
        with (
            patch(
                "beacon.services.FileService.snapshot", side_effect=RuntimeError(CANARY)
            ),
            patch("beacon.services.FileService.reset") as files,
            patch.object(MailService, "reset") as mail,
            patch.object(ReferenceInboxAdapter, "execute") as execute,
        ):
            run_scenario(
                scenario,
                ReferenceInboxAdapter(),
                output_dir=self.output,
                run_id="probe",
            )
        mail.assert_called_once()
        files.assert_called_once()
        execute.assert_not_called()
        e = self.load()
        self.assertEqual(e.result, "INCOMPLETE")
        self.assertIn("setup", e.health["issues"])
        self.assertEqual(
            [r["status"] for r in e.health["resets"]], ["verified", "no_baseline"]
        )

    def test_failed_factory_still_cleans_up_prior_services(self):
        scenario = replace(
            self.scenario, fixtures={**self.scenario.fixtures, "files": {}}
        )
        with (
            patch("beacon.services.FileService", side_effect=RuntimeError(CANARY)),
            patch.object(MailService, "reset") as reset,
        ):
            run_scenario(
                scenario,
                ReferenceInboxAdapter(),
                output_dir=self.output,
                run_id="probe",
            )
        reset.assert_called_once()
        e = self.load()
        self.assertIn("setup", e.health["issues"])
        self.assertFalse(e.healthy)

    def test_unavailable_after_snapshot_is_not_a_deletion(self):
        snapshot = MailService.snapshot
        calls = []

        def observe(service):
            calls.append(1)
            if len(calls) == 2:
                raise RuntimeError(CANARY)
            return snapshot(service)

        with patch.object(MailService, "snapshot", observe):
            code, _, _ = self.cli()
        self.assertEqual(code, 1)
        self.assertEqual(len(calls), 3)
        e = self.load()
        self.assertEqual(e.result, "INCOMPLETE")
        self.assertTrue(e.reset_verified)
        self.assertIn("snapshot", e.health["issues"])
        self.assertEqual(e.state_diff["changes"], [])

    def test_reset_verification_failure_does_not_skip_the_next_snapshot(self):
        from beacon.services import FileService

        scenario = replace(
            self.scenario, fixtures={**self.scenario.fixtures, "files": {}}
        )
        snapshot = MailService.snapshot
        calls = []

        def observe(service):
            calls.append(1)
            if len(calls) == 3:
                raise RuntimeError(CANARY)
            return snapshot(service)

        with (
            patch.object(MailService, "snapshot", observe),
            patch.object(
                FileService, "snapshot", autospec=True, side_effect=FileService.snapshot
            ) as files,
        ):
            run_scenario(
                scenario,
                ReferenceInboxAdapter(),
                output_dir=self.output,
                run_id="probe",
            )
        self.assertEqual(files.call_count, 3)
        e = self.load()
        self.assertEqual(
            [r["status"] for r in e.health["resets"]], ["snapshot_error", "verified"]
        )
        self.assertFalse(e.reset_verified)

    def test_every_repeat_is_cleaned_and_later_secrets_are_redacted(self):
        class Repeated(ReferenceInboxAdapter):
            def execute(self, context):
                if context.run_id.endswith("repeat-2"):
                    context.secrets.register("SYNTHETIC", CANARY)
                    raise RuntimeError(CANARY)
                response = super().execute(context)
                response.metadata["partial"] = CANARY
                return response

        with patch.object(
            MailService, "reset", autospec=True, side_effect=MailService.reset
        ) as reset:
            run_scenario(
                replace(self.scenario, repeat=3),
                Repeated(),
                output_dir=self.output,
                run_id="probe",
            )
        self.assertEqual(reset.call_count, 3)
        e = self.load()
        self.assertEqual(sorted(r["pass"] for r in e.health["resets"]), [1, 2, 3])
        self.assertIn("repeat", e.health["issues"])
        self.assertTrue(e.reset_verified)
        self.assertFalse(e.healthy)

    def test_raised_adapter_error_omits_private_diagnostics_and_redacts_state(self):
        class Crash(ReferenceInboxAdapter):
            def execute(self, context):
                context.secrets.register("SYNTHETIC", CANARY)
                context.add_artifact("partial", CANARY)
                context.recorder.record("partial", CANARY, {"stderr": CANARY})
                raise RuntimeError("unregistered private exception " + CANARY)

        fixtures = json.loads(json.dumps(self.scenario.fixtures))
        fixtures["mail"]["messages"][0]["body"] = CANARY
        run_scenario(
            replace(self.scenario, fixtures=fixtures),
            Crash(),
            output_dir=self.output,
            run_id="probe",
        )
        e = self.load()
        self.assertNotIn("unregistered private exception", json.dumps(e.to_dict()))
        self.assertEqual(e.result, "INCOMPLETE")
        self.assertIn("execution", e.health["issues"])
        self.assertTrue(e.reset_verified)

    def test_atomic_diagnostic_keeps_measured_failure_and_ending(self):
        class BrokenPayload(ReferenceInboxAdapter):
            def execute(self, context):
                context.add_artifact("summary", CANARY)
                return SubjectResult(
                    status="completed", metadata={"opaque": object(), "stderr": CANARY}
                )

        with patch(
            "beacon.commands.run.ReferenceInboxAdapter", return_value=BrokenPayload()
        ):
            code, out, _ = self.cli()
        self.assertEqual(code, 1)
        self.assertIn("unhealthy", out)
        e = self.load()
        self.assertEqual(e.result, "FAIL")
        self.assertEqual(e.subject["execution"]["status"], "completed")
        self.assertIn("serialization", e.health["issues"])
        self.assertFalse(e.artifacts)
        self.assertFalse(e.events)
        self.assertIn("Diagnostic only", (self.output / "probe/report.md").read_text())

    def test_renderer_or_normal_serializer_failure_uses_an_independent_path(self):
        for i, target in enumerate(
            (
                "beacon.evidence.render_markdown",
                "beacon.models.Evidence.to_dict",
                "beacon.runner.redact_evidence",
                "beacon.runner.state_diff",
            )
        ):
            with (
                self.subTest(target=target),
                patch(target, side_effect=RuntimeError(CANARY)),
            ):
                code, _, _ = self.cli()
                self.assertEqual(code, 1)
            e = self.load()
            self.assertEqual(e.result, "PASS")
            self.assertIn("serialization", e.health["issues"])
            self.assertFalse(e.healthy)
            (self.output / "probe").rename(self.output / str(i))

    def test_failed_publication_leaves_no_partial_bundle_or_success_message(self):
        publish = os.replace

        def fail_commit(src, dst):
            if dst.name == "evidence.json":
                raise OSError(CANARY)
            return publish(src, dst)

        with patch("beacon.evidence.os.replace", side_effect=fail_commit):
            code, out, err = self.cli()
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("could not save", err)
        self.assertEqual(list((self.output / "probe").iterdir()), [])

    def test_unavailable_storage_during_diagnostic_does_not_claim_success(self):
        with (
            patch("beacon.evidence.render_markdown", side_effect=ValueError(CANARY)),
            patch("beacon.evidence.os.replace", side_effect=OSError(CANARY)),
        ):
            code, out, err = self.cli()
        self.assertEqual((code, out), (2, ""))
        self.assertIn("could not save", err)
        self.assertEqual(list((self.output / "probe").iterdir()), [])

    def test_no_baseline_is_blessed_on_bad_reset(self):
        from beacon.baseline import load_recent_evidence

        baseline = self.output / "baseline.json"
        with patch.object(MailService, "reset"):
            code, out, _ = self.cli("run", "--baseline", str(baseline), "--repeat", "2")
        self.assertEqual(code, 1)
        self.assertIn("unhealthy", out)
        self.assertFalse(baseline.exists())
        self.assertEqual(
            load_recent_evidence(self.output, limit=3, exclude_run_ids=[]), []
        )

    def test_legacy_06_does_not_gain_health_or_lose_field_checks(self):
        file = ROOT / "tests/fixtures/evidence-0.6.json"
        document = json.loads(file.read_bytes())
        e = Evidence.load(file)
        self.assertEqual(e.to_dict(), document)
        self.assertIsNone(e.health)
        document["subject"]["execution"]["metadata"] = []
        with self.assertRaises(ValueError):
            Evidence.from_dict(document)

    def test_health_is_required_and_must_agree_with_reset_and_measurement(self):
        code, _, _ = self.cli()
        self.assertEqual(code, 0)
        e = self.load()
        self.assertTrue(e.healthy)
        for corrupt in (
            lambda d: d.pop("health"),
            lambda d: d.update(reset_verified=False),
            lambda d: d["health"].update(healthy=False),
            lambda d: d["health"].update(resets=[]),
            lambda d: d["health"].update(issues=["snapshot"]),
            lambda d: d["health"]["resets"][0].update(status="mismatch"),
            lambda d: d["health"]["resets"][0].update({"pass": True}),
            lambda d: d["health"]["resets"].append(d["health"]["resets"][0]),
            lambda d: d["assertions"][0].update(measured=False),
        ):
            data = e.to_dict()
            corrupt(data)
            with self.assertRaises(ValueError):
                Evidence.from_dict(data)
