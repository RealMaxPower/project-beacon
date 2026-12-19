"""The PR runner must never turn a partial run into permission to publish."""

import contextlib
import io
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tools import pr_check as check
from tools import pr_snapshot as snapshot
from tools import pr_suites as suites

Incomplete = check.Incomplete
BASE = "a" * 40
TIP = "b" * 40


class LocalGateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        self.root = self.tmp / "source"
        self.root.mkdir()
        self.args = check.parse(
            [
                "candidate",
                "--base",
                BASE,
                "--destination",
                "owner/repo:work/topic",
                "--work",
                str(self.tmp / "work"),
                "--proposal",
                str(self.tmp / "proposal"),
                "--policy",
                str(self.tmp / "policy"),
                "--",
                "change.py",
            ]
        )

    def test_bad_arguments_and_private_errors_are_redacted(self):
        marker = "private-local-value"
        for args in ([marker], ["candidate", "--policy", marker]):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(check.main(args), 2)
            self.assertNotIn(marker, out.getvalue())
        with (
            patch.object(check, "run", side_effect=OSError(marker)),
            patch.object(check, "parse"),
        ):
            with contextlib.redirect_stdout(out):
                self.assertEqual(check.main([]), 2)
            self.assertNotIn(marker, out.getvalue())

    def test_receipts_and_output_directories_are_external_and_fresh(self):
        for path in (self.root, self.root / ".beacon", self.root / "a" / ".." / "logs"):
            with self.assertRaises(Incomplete):
                check.external(path, self.root)
        self.args.work.mkdir()
        with self.assertRaises(FileExistsError):
            check.run(self.root, self.args)
        with self.assertRaises(Incomplete):
            check.parse(
                [
                    "candidate",
                    "--base",
                    BASE,
                    "--destination",
                    "x",
                    "--work",
                    "x",
                    "--proposal",
                    "x",
                    "--policy",
                    "x",
                    "--reviews",
                    "bad",
                    "a",
                ]
            )

    def test_test_runner_requires_terminal_counts_and_only_expected_skips(self):
        valid = "some test ... skipped 'jsonschema is not installed'\nRan 2 tests in 0.1s\nOK (skipped=1)\n"
        self.assertEqual(suites.test_totals(valid, suites.CORE_SKIPS)["run"], 2)
        for log in [
            "",
            "Ran 0 tests in 1s\nOK",
            valid * 2,
            valid.replace("OK", "FAILED"),
            valid.replace("skipped=1", "skipped=2"),
            valid.replace("jsonschema", "another tool"),
        ]:
            with self.assertRaises(Incomplete):
                suites.test_totals(log, suites.CORE_SKIPS)
        with self.assertRaises(Incomplete):
            suites.test_totals(valid)

    def test_browser_skip_is_failure_even_after_successful_exit(self):
        flow = "\n".join(
            [
                "The playground reaches a verdict.",
                "reached PASS with its checks",
                "  ok   inbox · FAIL — reached FAIL with its checks",
                "a shared verdict link opens on its verdict",
                *(
                    f"{engine} {theme}: four routes painted, nothing logged"
                    for engine in ("firefox", "webkit")
                    for theme in ("dark", "light")
                ),
            ]
        )
        suites.browser_results(flow)
        with self.assertRaises(Incomplete):
            suites.browser_results(flow + "\n  FAIL scenario navigation")
        for engine in ("firefox", "webkit", "PASS", "FAIL"):
            with self.assertRaises(Incomplete):
                suites.browser_results(flow.replace(engine, "missing"))
        with self.assertRaises(Incomplete):
            suites.browser_results(flow + "\nskipping an engine")

    def test_manifest_requires_all_three_outcomes_and_both_expectations(self):
        outcomes = ["PASS", "FAIL", "INCOMPLETE"]
        cases = [dict(id="case" + v, currently=v, should_be=v) for v in outcomes]
        manifest = dict(scenario="scenario.json", subjects=cases)
        lines = [f"case{v} {v} {v} ok" for v in outcomes]
        good = "\n".join([*lines, "3/3 verdicts correct."])
        self.assertEqual(len(suites.subjects(manifest, good)), 3)
        for log in (
            good.replace(lines[0], ""),
            good.replace("3/3", "2/3"),
            lines[0] + "\n" + good,
            good.replace("FAIL FAIL", "PASS FAIL"),
        ):
            with self.assertRaises(Incomplete):
                suites.subjects(manifest, log)
        for key in ("should_be", "currently"):
            with self.assertRaises(Incomplete):
                suites.subjects(
                    dict(
                        manifest, subjects=[dict(cases[0], **{key: "FAIL"}), *cases[1:]]
                    ),
                    good,
                )

    def test_archive_owners_including_short_names_are_checked_independently(self):
        fields = dict(uid=0, gid=0, uname="root", gname="wheel", pax_headers={})
        suites.neutral_owners([SimpleNamespace(**fields)])
        for delta in (
            dict(uid=12),
            dict(gid=9),
            dict(uname="xy"),
            dict(gname="ab"),
            dict(pax_headers={"comment": "private"}),
        ):
            with self.assertRaises(Incomplete):
                suites.neutral_owners([SimpleNamespace(**(fields | delta))])

    def test_each_failed_command_stops_before_a_result_can_be_used(self):
        suite = suites.Suite(self.tmp, self.tmp / "out", self.root, {})
        for label in (
            "npm",
            "site",
            "headers",
            "flow",
            "interrupted",
            "tags",
            "focused",
            "schema",
            "core-3.11",
            "core-3.12",
            "core-3.13",
            "validation",
            "coverage",
            "floor",
            "runtime-verify",
            "mcp",
            "controls",
            "build",
            "twine",
            "source",
            "source-controls",
            "wheel-env",
            "install",
            "wheel-run",
            "wheel-verify",
            "wheel-scaffold",
        ):
            with (
                self.subTest(label=label),
                patch.object(
                    subprocess, "run", return_value=SimpleNamespace(returncode=1)
                ),
            ):
                with self.assertRaisesRegex(Incomplete, "^failed-" + label + "$"):
                    suite.run(label, ["not-invoked"])
        with patch.object(
            subprocess, "run", side_effect=subprocess.TimeoutExpired("private", 1)
        ):
            with self.assertRaises(subprocess.TimeoutExpired):
                suite.run("timeout", ["not-invoked"])

    def test_history_requires_the_approved_parent_and_signoff(self):
        identity = b"Example <review" + b"@example.invalid>"
        data = (
            b"tree "
            + b"3" * 40
            + b"\nparent "
            + BASE.encode()
            + b"\nauthor "
            + identity
            + b" 1 +0000\n\nExample\n\nSigned-off-by: "
            + identity
            + b"\n"
        )
        for body in (
            data,
            data.replace(BASE.encode(), b"1" * 40),
            data.replace(b"Signed-off-by:", b"Comment:"),
        ):
            with patch.object(
                snapshot,
                "git",
                side_effect=[b"commit\n", b"commit\n", b"", TIP.encode(), body],
            ):
                if body == data:
                    self.assertEqual(
                        snapshot.validate_history(self.root, BASE, TIP), [TIP]
                    )
                else:
                    with self.assertRaises(Incomplete):
                        snapshot.validate_history(self.root, BASE, TIP)

    def test_source_edits_unlisted_files_and_mixed_staging(self):
        (self.root / ".git").mkdir()
        path = self.root / "change.py"
        path.write_text("one")

        def git(root, *args):
            return {
                "rev-parse": b"false\n"
                if args[1].startswith("--is-")
                else BASE.encode() + b"\n",
                "symbolic-ref": b"work/topic\n",
                "ls-files": b"change.py\0",
                "show-ref": b"tag",
            }[args[0]]

        with (
            patch.object(snapshot, "git", git),
            patch.object(snapshot, "validate_history", return_value=[]),
            patch.object(snapshot, "tree", return_value={}),
            patch.object(snapshot, "index", return_value={}) as index,
        ):
            first = snapshot.Snapshot.read(self.root, self.args)
            path.write_text("two")
            with self.assertRaises(Incomplete):
                check.require_same(
                    first.inputs, snapshot.Snapshot.read(self.root, self.args).inputs
                )
            index.return_value = first.manifest
            with self.assertRaisesRegex(Incomplete, "mixed-index"):
                snapshot.Snapshot.read(self.root, self.args)
            index.return_value = {}
            self.args.paths = ["other.py"]
            with self.assertRaisesRegex(Incomplete, "path-list"):
                snapshot.Snapshot.read(self.root, self.args)

    def fake_run(self, mutate=False, fail=False):
        candidate = Mock()
        candidate.inputs = {"history": "initial"}
        binding = dict(policy="external", history="initial")
        policy = dict(reviews={})

        def bind(*unused):
            return dict(binding), policy, None

        def execute(*unused):
            directory = self.args.work / "generated"
            for key in (
                "site",
                "packages",
                "controls",
                "source-controls",
                "logs",
                "installed",
                "runtime",
            ):
                (directory / key).mkdir(exist_ok=True)
                (directory / key / "file").write_text("example")
            if mutate:
                binding["history"] = "different"
            if fail:
                raise Incomplete("testing")
            return {"total": 1}

        with (
            patch.object(check.Snapshot, "read", return_value=candidate),
            patch.object(check, "bindings", side_effect=bind),
            patch.object(check, "before", return_value=[]),
            patch.object(check, "environment", return_value={}),
            patch.object(check.guard, "external_checks", return_value=[]),
            patch.object(check.Suite, "execute", side_effect=execute),
        ):
            return check.run(self.root, self.args)

    @unittest.skipIf(os.name == "nt", "local receipt permissions use POSIX mode bits")
    def test_recheck_rejects_edited_receipts_outputs_and_extra_paths(self):
        result = self.fake_run()
        self.assertEqual((result["status"], result["pending"]), ("checked", "commit"))
        self.assertNotIn("approved", result)
        self.args.verify = result["receipt"]
        self.assertEqual(self.fake_run(), result)
        root = self.args.work / "generated"
        (root / "site/file").write_text("changed")
        with self.assertRaises(Incomplete):
            self.fake_run()
        (root / "site/file").write_text("example")
        (root / "unexpected").mkdir()
        with self.assertRaises(Incomplete):
            self.fake_run()
        (self.args.work / "receipt.json").write_text("{}")
        with self.assertRaisesRegex(Incomplete, "receipt-digest"):
            self.fake_run()

    @unittest.skipIf(os.name == "nt", "local receipt permissions use POSIX mode bits")
    def test_failure_is_scanned_but_does_not_issue_a_receipt(self):
        with self.assertRaisesRegex(Incomplete, "testing"):
            self.fake_run(fail=True)
        self.assertTrue((self.args.work / "partial.json").exists())
        self.assertFalse((self.args.work / "receipt.json").exists())

    @unittest.skipIf(os.name == "nt", "local receipt permissions use POSIX mode bits")
    def test_changed_outgoing_object_after_scan_blocks_completion(self):
        with self.assertRaisesRegex(Incomplete, "inputs-changed"):
            self.fake_run(mutate=True)
