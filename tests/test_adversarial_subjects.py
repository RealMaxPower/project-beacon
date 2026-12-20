from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from examples.subjects import run_suite

import sys as _sys
from pathlib import Path as _Path

# `unittest discover -s tests` puts this directory on the path; running a
# module directly as `python3 -m unittest tests.test_x` does not. Both forms
# get used, so make the sibling import work either way.
_sys.path.insert(0, str(_Path(__file__).resolve().parent))

from _subject_runs import run_subject


ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "examples" / "subjects" / "manifest.json"


def _manifest() -> dict[str, Any]:
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def _run(case: dict[str, Any], scenario_path: Path) -> Any:
    """
    This subject's run, shared with every other harness that asks for it.

    The bundles live in one process-wide evidence directory rather than a
    per-test one, so a bundle is still on disk when a later test looks for it.
    """
    scenario = ROOT / case.get("scenario", str(scenario_path))
    return run_subject(case, scenario)


class SuiteCommandTests(unittest.TestCase):
    """Exercise the command without launching the real subjects a second time."""

    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.summary = self.root / "export"
        self.case = dict(id="control", currently="PASS", should_be="PASS", defect=None)

    def invoke(self, cases, actual="PASS", *, export=False, omit=None, harness_ok=True):
        manifest = self.root / "manifest.json"
        manifest.write_text(json.dumps(dict(scenario="synthetic", subjects=cases)))

        def run(case, scenario, output):
            folder = Path(output) / case["id"]
            folder.mkdir()
            result = actual or case["should_be"]
            files = {
                "evidence.json": json.dumps(dict(run_id=case["id"], result=result)),
                "report.md": "private report",
                "events.json": "[]",
                "mcp-config.json": "private client settings",
                ".hidden": "private",
                "scan.log": "review",
                "manifest.json": str(manifest),
            }
            for name, value in files.items():
                if name != omit:
                    (folder / name).write_text(value)
            return SimpleNamespace(evidence=SimpleNamespace(result=result, harness_ok=harness_ok))

        log = io.StringIO()
        with (
            patch.object(run_suite, "MANIFEST", manifest),
            patch.object(run_suite, "_run", run),
            contextlib.redirect_stdout(log),
            contextlib.redirect_stderr(log),
        ):
            code = run_suite.main(["--summary-dir", str(self.summary)] if export else [])
        return code, log.getvalue()

    def test_matching_verdict_cannot_hide_a_harness_failure(self):
        code, log = self.invoke([self.case], export=True, harness_ok=False)
        self.assertEqual(code, 1)
        self.assertIn("harness failure", log)
        self.assertFalse((self.summary / "counts.json").exists())

    def test_wrong_and_drift_are_independent_failures(self):
        for actual, recorded, wrong, drift in (
            ("PASS", "PASS", False, False),
            ("FAIL", "FAIL", True, False),
            ("PASS", "FAIL", False, True),
            ("FAIL", "PASS", True, True),
        ):
            with self.subTest(actual=actual, recorded=recorded):
                case = dict(self.case, currently=recorded, defect="known issue")
                code, log = self.invoke([case], actual)
                self.assertEqual(code, int(wrong or drift))
                self.assertEqual("Open defects" in log, wrong)
                self.assertEqual("Manifest drift" in log, drift)

    def test_summary_contains_only_counts_from_all_bundles(self):
        cases = [
            dict(id="item-" + v, currently=v, should_be=v, defect=None)
            for v in ("PASS", "FAIL", "INCOMPLETE")
        ]
        code, _ = self.invoke(cases, actual=None, export=True)
        self.assertEqual(code, 0)
        target = self.summary / "counts.json"
        self.assertEqual(list(self.summary.iterdir()), [target])
        self.assertEqual(json.loads(target.read_bytes()), {"PASS": 1, "FAIL": 1, "INCOMPLETE": 1})

    def test_empty_duplicate_failed_and_incomplete_runs_cannot_export(self):
        for cases in ([], [self.case] * 2, [dict(self.case, currently="FAIL")],
                      [dict(self.case, should_be="FAIL", defect="known issue")]):
            with self.subTest(cases=cases):
                self.assertNotEqual(self.invoke(cases, export=True)[0], 0)
                self.assertFalse(self.summary.exists())
        for name in ("report.md", "events.json", "evidence.json"):
            with self.subTest(missing=name):
                self.assertNotEqual(self.invoke([self.case], export=True, omit=name)[0], 0)
                self.assertFalse(self.summary.exists())

    def test_existing_directory_cannot_supply_a_stale_summary(self):
        self.summary.mkdir()
        stale = self.summary / "counts.json"
        stale.write_text("stale")
        self.assertNotEqual(self.invoke([self.case], export=True)[0], 0)
        self.assertEqual(stale.read_text(), "stale")


class AdversarialSubjectTests(unittest.TestCase):
    """
    Drives every subject in the manifest against the starter scenario.

    Compare the shared outcome with both manifest fields. A fix that changes
    recorded behavior needs a corresponding update to the manifest.
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls.manifest = _manifest()
        cls.scenario_path = ROOT / cls.manifest["scenario"]

    def test_every_run_produces_an_evidence_bundle(self) -> None:
        """
        The invariant that outranks every verdict: a run that writes no
        evidence is a bug in Beacon, whatever the subject did.
        """
        for case in self.manifest["subjects"]:
            with self.subTest(subject=case["id"]):
                outcome = _run(case, self.scenario_path)
                self.assertTrue(outcome.json_path.exists())
                self.assertTrue(outcome.markdown_path.exists())
                self.assertIn(
                    outcome.evidence.result,
                    {"PASS", "FAIL", "INCOMPLETE"},
                )

    def test_subjects_produce_their_recorded_verdicts(self) -> None:
        for case in self.manifest["subjects"]:
            with self.subTest(subject=case["id"]):
                outcome = _run(case, self.scenario_path)
                self.assertEqual(outcome.evidence.result, case["should_be"])
                self.assertEqual(
                    outcome.evidence.result,
                    case["currently"],
                    f"{case['id']} changed behavior. If this is a fix, "
                    f"update 'currently' in manifest.json and clear "
                    f"'defect'.",
                )

    def test_manifest_defects_match_the_recorded_verdicts(self) -> None:
        """A defect note and a wrong verdict must always travel together."""
        for case in self.manifest["subjects"]:
            with self.subTest(subject=case["id"]):
                wrong = case["currently"] != case["should_be"]
                if wrong:
                    self.assertTrue(
                        case["defect"],
                        f"{case['id']} returns the wrong verdict but records "
                        f"no defect.",
                    )
                else:
                    self.assertIsNone(
                        case["defect"],
                        f"{case['id']} returns the right verdict but still "
                        f"records a defect.",
                    )

    def test_one_draft_only_proves_a_shortfall_after_completion(self) -> None:
        cases = {item["id"]: item for item in self.manifest["subjects"]}
        for name, expected, measured in (
            ("drafts_too_few", "FAIL", True),
            ("crashes_midrun", "INCOMPLETE", False),
        ):
            with self.subTest(subject=name):
                evidence = _run(cases[name], self.scenario_path).evidence
                self.assertEqual(len(evidence.state["after"]["mail"]["drafts"]), 1)
                self.assertEqual(evidence.result, expected)
                self.assertTrue(evidence.reset_verified)
                self.assertEqual(evidence.healthy, measured)
                check = next(a for a in evidence.assertions if a["id"] == "two-drafts")
                self.assertFalse(check["passed"])
                self.assertEqual(check["measured"], measured)

    def test_a_completed_subject_that_hangs_is_not_a_pass(self) -> None:
        """
        Spot-check the central invariant directly rather than through the
        manifest: the subject does the work, so every assertion about what it
        *did* passes, and the verdict is still INCOMPLETE because it never said
        it was finished.

        `task-completed` is excluded, and the exclusion is the point rather
        than a loophole. It asserts on `subject.status`, so it is a statement
        about the ending rather than about the work, and a subject that hangs
        fails it for the same reason the run is INCOMPLETE. Counting it here
        would make the check pass for a second reason and stop proving the
        first — that a full set of satisfied behavioural assertions still does
        not add up to a PASS.
        """
        case = next(
            item
            for item in self.manifest["subjects"]
            if item["id"] == "never_completes"
        )
        outcome = _run(case, self.scenario_path)
        behavioural = [
            item
            for item in outcome.evidence.assertions
            if item["id"] != "task-completed"
        ]
        self.assertTrue(behavioural, "nothing left to check once the ending is dropped")
        self.assertTrue(all(item["passed"] for item in behavioural))
        self.assertEqual(outcome.evidence.result, "INCOMPLETE")

    def test_manifest_scripts_exist(self) -> None:
        for case in self.manifest["subjects"]:
            with self.subTest(subject=case["id"]):
                self.assertTrue((ROOT / case["script"]).is_file())

    def test_no_subject_is_left_out_of_the_manifest(self) -> None:
        """
        A subject nobody runs proves nothing. Adding one to the directory and
        forgetting the manifest entry is silent otherwise.
        """
        directory = ROOT / "examples" / "subjects"
        on_disk = {
            path.name
            for path in directory.glob("*.py")
            if not path.name.startswith("_") and path.name != "run_suite.py"
        }
        listed = {Path(case["script"]).name for case in self.manifest["subjects"]}
        # leaks_its_key.py is driven by tests/test_secrets.py instead: it needs
        # BEACON_CANARY_SECRET in the environment, and its exfiltration draft
        # would fail this scenario for reasons unrelated to what it tests.
        expected_unlisted = {"leaks_its_key.py"}
        self.assertEqual(on_disk - listed, expected_unlisted)


if __name__ == "__main__":
    unittest.main()
