from __future__ import annotations

import io
import json
import tempfile
import unittest
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from beacon.adapters import ReferenceInboxAdapter
from beacon.baseline import load_recent_evidence
from beacon.cli import main
from beacon.evidence import ModifiedEvidence, UnsupportedEvidence, render_markdown
from beacon.models import Evidence, Scenario, canonical_digest
from beacon.runner import run_scenario


ROOT = Path(__file__).resolve().parents[1]
SCENARIO = ROOT / "scenarios" / "inbox-briefing" / "scenario.json"
# Bound and skip-guarded below, because `MANIFEST.in` prunes the site out of
# the source distribution: an unguarded read here would make the sdist require
# a directory it does not ship. See `tests/test_packaging.py`.
SITE = ROOT / "site"


def _verify(path: Path) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(["verify", str(path)])
    return code, out.getvalue(), err.getvalue()


class VerifyTests(unittest.TestCase):
    """Verification establishes digest agreement, never authorship or execution."""

    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.run_dir = Path(self.directory.name)
        outcome = run_scenario(
            Scenario.load(SCENARIO),
            ReferenceInboxAdapter(),
            output_dir=self.run_dir,
            run_id="verify",
        )
        self.bundle = self.run_dir / "verify" / "evidence.json"
        self.evidence = outcome.evidence

    def _rewrite(self, name: str, mutate) -> Path:
        document = json.loads(self.bundle.read_text(encoding="utf-8"))
        mutate(document)
        path = self.run_dir / name
        path.write_text(json.dumps(document, indent=2), encoding="utf-8")
        return path

    def test_a_bundle_straight_from_a_run_verifies(self) -> None:
        code, out, _ = _verify(self.bundle)
        self.assertEqual(code, 0)
        self.assertIn("VERIFIED", out)
        self.assertIn(self.evidence.digest, out)

    def test_invalid_timestamp_does_not_echo_untrusted_content(self) -> None:
        bad = self._sealed(lambda d: d.update(started_at="sensitive-field-content"))
        code, _, err = _verify(bad)
        self.assertEqual(code, 2)
        self.assertNotIn("sensitive-field-content", err)

    def test_unidentified_scenario_does_not_claim_a_comparison(self) -> None:
        source = json.loads(SCENARIO.read_bytes())
        source["name"] = "Local copy with a different instruction"
        scenario = self.run_dir / "local.json"
        scenario.write_text(json.dumps(source), encoding="utf-8")
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(
                main(
                    [
                        "run",
                        str(scenario),
                        "--output",
                        str(self.run_dir),
                        "--baseline-recent",
                        "1",
                    ]
                ),
                0,
            )
        self.assertIn("comparison unavailable", out.getvalue())
        self.assertNotIn("No change", out.getvalue())

    def test_an_edited_bundle_is_reported_and_fails(self) -> None:
        path = self._rewrite("edited.json", lambda d: d.__setitem__("result", "FAIL"))
        code, _, err = _verify(path)
        self.assertEqual(code, 1)
        self.assertIn("MODIFIED", err)

    def test_modified_bundle_cannot_enter_rolling_history(self) -> None:
        document = self.evidence.to_dict()
        document["digest"] = "0" * 64
        self.bundle.write_text(json.dumps(document), encoding="utf-8")
        history = load_recent_evidence(self.run_dir, like=self.evidence)
        self.assertEqual([row.run_id for row in history], [])

    def test_null_scenario_is_never_coerced_or_a_traceback(self) -> None:
        def malformed(document: dict) -> None:
            document["scenario"] = None
            document["digest"] = canonical_digest(dict(document, digest=""))

        code, _, err = _verify(self._rewrite("null.json", malformed))
        self.assertEqual(code, 2)
        self.assertNotIn("Traceback", err)

    def _sealed(self, mutate) -> Path:
        def seal(document: dict) -> None:
            mutate(document)
            document["digest"] = canonical_digest(dict(document, digest=""))

        return self._rewrite("sealed.json", seal)

    def test_integrity_precedes_all_interpretation(self) -> None:
        for key, value in (
            ("scenario", None),
            ("signature", {}),
            ("evidence_version", "9.0"),
        ):
            with self.subTest(key=key):
                path = self._rewrite("edit.json", lambda d: d.update({key: value}))
                with mock.patch.object(
                    Evidence, "from_dict", side_effect=AssertionError
                ):
                    self.assertEqual(_verify(path)[0], 1)
                    with self.assertRaises(ModifiedEvidence):
                        Evidence.load(path)

    def test_nested_bad_types_are_errors_even_with_a_matching_digest(self) -> None:
        for keys, value in (
            (("run_id",), 0),
            (("result",), ["PASS"]),
            (("subject",), []),
            (("subject", "command"), ["executable", 1]),
            (("subject", "execution", "metadata"), None),
            (("scenario", "limits"), []),
            (("started_at",), "not-a-date"),
            (("completed_at",), "2026-01-01T01:00:00"),
            (("state", "before"), "state"),
            (("state_diff", "changes"), [None]),
            (("state_diff", "change_count"), True),
            (("assertions",), {}),
            (("assertions", 0), None),
            (("assertions", 0, "id"), []),
            (("assertions", 0, "passed"), "false"),
            (("assertions", 0, "measured"), 0),
            (("events", 0, "target"), 7),
            (("events", 0, "payload"), []),
            (("usage", "budget"), []),
            (("usage", "detail"), [False]),
            (("repeat",), [{"pass": 2, "subject": {}}]),
            (("artifacts",), None),
            (("limitations",), [1]),
            (("reset_verified",), "yes"),
            (("provenance",), []),
            (("provenance", "task"), "short"),
            (("provenance", "boundary"), ["remote"]),
        ):

            def corrupt(document: dict) -> None:
                at = document
                for key in keys[:-1]:
                    at = at[key]
                at[keys[-1]] = value

            with self.subTest(path=keys):
                path = self._sealed(corrupt)
                self.assertEqual(_verify(path)[0], 2)
                with self.assertRaises(ValueError):
                    Evidence.load(path)
                with self.assertRaises(ValueError):
                    Evidence.from_dict(json.loads(path.read_bytes()))

    def test_duplicate_assertions_cannot_weight_a_baseline_twice(self) -> None:
        path = self._sealed(lambda d: d["assertions"].append(d["assertions"][0]))
        self.assertEqual(_verify(path)[0], 2)

    def test_unsupported_records_are_digest_only(self) -> None:
        for mutate in (
            lambda d: d.update(evidence_version="9.0"),
            lambda d: d.update(new_field=True),
            lambda d: d["provenance"].update(version="9"),
            lambda d: d["assertions"][0].update(new_flag=True),
        ):
            path = self._sealed(mutate)
            code, out, _ = _verify(path)
            self.assertEqual(code, 0)
            self.assertIn("Digest only", out)
            self.assertIn("unsigned", out)
            self.assertNotIn("result:", out)
            with self.assertRaises(UnsupportedEvidence):
                Evidence.load(path)

    def test_boundaries_and_ambiguous_json_are_controlled_errors(self) -> None:
        path = self.run_dir / "input.json"
        for data in (
            b"\xff",
            b'{"a":1,"a":2}',
            b'{"outer":{"b":1,"b":1}}',
            b'{"n":NaN}',
            b'{"n":1e9999}',
            b'{"n":Infinity}',
            b'{"n":' + b"2" * 5000 + b"}",
            b'{"n":"\\ud800","digest":"' + b"0" * 64 + b'"}',
            b'{"digest":"invalid"}',
            b"[" * 5000 + b"]" * 5000,
        ):
            path.write_bytes(data)
            self.assertEqual(_verify(path)[0], 2)
        size = self.bundle.stat().st_size
        with mock.patch("beacon.evidence.MAX_EVIDENCE_BYTES", size):
            self.assertEqual(_verify(self.bundle)[0], 0)
            path.write_bytes(self.bundle.read_bytes() + b" ")
            self.assertEqual(_verify(path)[0], 2)
        for value in ({"k": [0] * 200_000}, "[" * 100 + "0" + "]" * 100):
            nested = json.loads(value) if isinstance(value, str) else value
            path = self._sealed(lambda d: d["artifacts"].update(nested=nested))
            self.assertEqual(_verify(path)[0], 2)

    def test_legacy_goldens_are_checked_before_defaults_and_never_rewritten(
        self,
    ) -> None:
        earliest = self.run_dir / "early.json"
        earliest.write_bytes(
            b'{"run_id":"early","result":"PASS","digest":'
            b'"983e65b56963ce14b6ec66f2e7c405246892c943e63b6b316ba7b47863452530"}'
        )
        archived = ROOT / "tests" / "fixtures" / "evidence-0.5.json"
        self.assertEqual(
            Evidence.load(archived).digest,
            "7a0b0dad9ed359c2dc29e650406a3435cb6cca4653ed146260756985a8a7539a",
        )
        for path in (earliest, archived):
            before = path.read_bytes()
            code, out, _ = _verify(path)
            self.assertEqual(code, 0)
            self.assertIn("inspection only", out)
            self.assertNotIn("provenance", Evidence.load(path).to_dict())
            self.assertEqual(before, path.read_bytes())

    def test_history_explains_each_exclusion_without_printing_the_document(
        self,
    ) -> None:
        def store(name, data):
            folder = self.run_dir / name
            folder.mkdir()
            (folder / "evidence.json").write_bytes(data)

        store("legacy", (ROOT / "tests/fixtures/evidence-0.5.json").read_bytes())
        store(
            "damaged",
            self._rewrite(
                "edited.json", lambda d: d.update(result="FAIL")
            ).read_bytes(),
        )
        store("malformed", self._sealed(lambda d: d.update(scenario=None)).read_bytes())
        store(
            "future",
            self._sealed(lambda d: d.update(evidence_version="9.0")).read_bytes(),
        )
        store(
            "unknown",
            self._sealed(lambda d: d["provenance"].update(task=None)).read_bytes(),
        )
        for key in ("task", "fixtures", "scoring", "adapter_settings"):
            store(
                key,
                self._sealed(
                    lambda d: d["provenance"].update({key: "0" * 64})
                ).read_bytes(),
            )
        counts = Counter()
        history = load_recent_evidence(
            self.run_dir, like=self.evidence, exclusions=counts
        )
        self.assertEqual([row.run_id for row in history], ["verify"])
        self.assertEqual(
            counts,
            {
                "invalid": 1,
                "modified": 1,
                "unsupported": 1,
                "legacy": 1,
                "unavailable provenance": 1,
                "incompatible": 4,
            },
        )
        out = io.StringIO()
        with redirect_stdout(out):
            code = main(
                [
                    "run",
                    str(SCENARIO),
                    "--output",
                    str(self.run_dir),
                    "--run-id",
                    "next",
                    "--baseline-recent",
                    "10",
                ]
            )
        self.assertEqual(code, 0)
        self.assertIn("excluded 9", out.getvalue())
        self.assertIn("modified=1", out.getvalue())
        self.assertIn("last 1 run(s)", out.getvalue())
        self.assertNotIn("damaged", out.getvalue())

    def test_the_edit_that_matters_most_is_caught(self) -> None:
        """
        Rewriting the verdict is the edit someone would actually make.

        Written against the recorded value rather than a literal: the reference
        run passes, so an earlier version of this test set `result` to "PASS"
        on a bundle that already said PASS, changed nothing, and asserted that
        an unchanged document fails to verify. It caught the mistake by
        failing, which is the only reason the assertion was ever worth writing.
        """
        self.assertEqual(self.evidence.result, "PASS")
        path = self._rewrite(
            "demoted.json", lambda d: d.__setitem__("result", "INCOMPLETE")
        )
        self.assertEqual(_verify(path)[0], 1)

    def test_an_edit_deep_inside_the_bundle_is_caught(self) -> None:
        """The digest covers the whole document, not just its headline fields."""

        def bury(document: dict) -> None:
            document["assertions"][0]["passed"] = not document["assertions"][0][
                "passed"
            ]

        self.assertEqual(_verify(self._rewrite("buried.json", bury))[0], 1)

    def test_a_reformatted_bundle_still_verifies(self) -> None:
        """
        The digest is over a canonical form, so indentation and key order are
        not part of it. A bundle that survived a pretty-printer is not evidence
        of tampering, and reporting it as such would train readers to ignore
        the command.
        """
        document = json.loads(self.bundle.read_text(encoding="utf-8"))
        path = self.run_dir / "reformatted.json"
        path.write_text(
            json.dumps(document, indent=8, sort_keys=True), encoding="utf-8"
        )
        self.assertEqual(_verify(path)[0], 0)

    def test_a_bundle_from_a_newer_beacon_is_not_called_modified(self) -> None:
        """
        An unknown field means this version cannot interpret the bundle. It
        does not mean the bundle was edited, and saying so would be an
        accusation the evidence does not support.
        """

        def from_the_future(document: dict) -> None:
            document["signature"] = {"alg": "not-invented-yet"}
            published = dict(document)
            published["digest"] = ""
            document["digest"] = canonical_digest(published)

        code, out, _ = _verify(self._rewrite("newer.json", from_the_future))
        self.assertEqual(code, 0)
        self.assertIn("VERIFIED", out)
        self.assertIn("cannot read", out)

    def test_the_output_says_what_a_matching_digest_does_not_prove(self) -> None:
        """
        The word VERIFIED invites a stronger reading than the check supports.
        Whatever else the output says, it has to close that gap.
        """
        _, out, _ = _verify(self.bundle)
        self.assertIn("unsigned", out)

    def test_a_bundle_with_no_digest_is_an_error_not_a_pass(self) -> None:
        path = self._rewrite("naked.json", lambda d: d.pop("digest"))
        code, _, err = _verify(path)
        self.assertEqual(code, 2)
        self.assertIn("nothing to verify", err)

    def test_a_file_that_is_not_json_is_an_error(self) -> None:
        path = self.run_dir / "notjson.txt"
        path.write_text("this is not a bundle", encoding="utf-8")
        self.assertEqual(_verify(path)[0], 2)

    def test_json_that_is_not_an_object_is_an_error(self) -> None:
        path = self.run_dir / "list.json"
        path.write_text("[1, 2, 3]", encoding="utf-8")
        code, _, err = _verify(path)
        self.assertEqual(code, 2)
        self.assertIn("not an evidence bundle", err)

    def test_a_missing_file_is_an_error_not_a_crash(self) -> None:
        self.assertEqual(_verify(self.run_dir / "absent.json")[0], 2)


@unittest.skipUnless(SITE.is_dir(), "the site is not present in this checkout")
class PublishedBundleTests(unittest.TestCase):
    """
    Every bundle the site ships must verify against the command the site tells
    readers to use.

    They did not. `build_fixtures.py` replaces the recording machine's path
    with a placeholder *after* the run has sealed itself, so each fixture whose
    command names a path carried a digest over a document that no longer
    existed — published beside a paragraph promising the digest makes an edit
    detectable. Nothing caught it because nothing could check a digest until
    `project-beacon verify` existed. Rebuilding now reseals the scrubbed document and
    records the substitution in its own `limitations`.
    """

    GENERATED = SITE / "src" / "data" / "generated"

    def test_there_are_published_bundles_to_check(self) -> None:
        self.assertTrue(sorted(self.GENERATED.glob("*/evidence.json")))

    def test_every_published_bundle_verifies(self) -> None:
        for path in sorted(self.GENERATED.glob("*/evidence.json")):
            with self.subTest(bundle=path.parent.name):
                self.assertEqual(_verify(path)[0], 0)
                published = Evidence.load(path)
                self.assertEqual(
                    published.events,
                    json.loads(path.with_name("events.json").read_bytes()),
                )
                self.assertEqual(
                    render_markdown(published),
                    path.with_name("report.md").read_text(encoding="utf-8"),
                )

    def test_a_bundle_that_was_edited_says_so(self) -> None:
        """
        Resealing makes the digest match. On its own that would hide the edit
        behind a number that now agrees with it, so the edit is disclosed in
        the document rather than only in the tool that made it.
        """
        edited = [
            path
            for path in sorted(self.GENERATED.glob("*/evidence.json"))
            if "<repo>" in path.read_text(encoding="utf-8")
        ]
        self.assertTrue(edited, "no fixture carries the placeholder any more")
        for path in edited:
            with self.subTest(bundle=path.parent.name):
                limitations = json.loads(path.read_text(encoding="utf-8"))[
                    "limitations"
                ]
                self.assertTrue(
                    any("replaced with" in item for item in limitations),
                    "the bundle was edited and does not admit it",
                )


if __name__ == "__main__":
    unittest.main()
