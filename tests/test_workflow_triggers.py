from __future__ import annotations

import os
import re
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS_DIR = ROOT / ".github" / "workflows"
WORKFLOWS = sorted(
    path for path in WORKFLOWS_DIR.iterdir() if path.suffix in {".yml", ".yaml"}
)

# What each workflow may be started by. Default-deny: a file that is not in
# this table fails rather than inheriting a permissive default, because the
# failure this guards against is a new workflow arriving with a trigger nobody
# thought about.
ALLOWED_TRIGGERS = {
    # Restored on publication, which is when Actions became free and the
    # 104-billed-minute matrix stopped mattering. The site job is the one that
    # has to run unattended: `vercel.json` deploys to production on push, and
    # a pull request can edit it.
    "ci.yml": {"workflow_dispatch", "push", "pull_request"},
    "release.yml": {"workflow_dispatch", "push"},
    "conformance.yml": {"workflow_dispatch"},
    # Reads `pyproject.toml`, the tags, and this project's own PyPI metadata.
    # It calls nobody else's service, which is what makes a schedule acceptable
    # here and not in `conformance.yml`, and the gap it looks for is measured
    # in days — so a weekly run would take up to a week to see a week-long
    # stall.
    "release-drift.yml": {"workflow_dispatch", "schedule"},
}

# Triggers no workflow here may carry. `pull_request_target` runs the base
# branch's workflow, with a token that can write, against a fork's code. It is
# the standard public-repository escalation, and it is a risk that did not
# exist while nobody outside could open a pull request — so it is forbidden
# here before anyone reaches for it, rather than after.
NEVER = frozenset(
    {"pull_request_target", "workflow_run", "repository_dispatch", "issue_comment"}
)


def _trigger_block(text: str) -> str:
    """The `on:` section, up to the next top-level key."""
    match = re.search(r"^on:\n(.*?)(?=^\w)", text, re.M | re.S)
    return match.group(1) if match else ""


def _uncommented(block: str) -> list[str]:
    return [
        line for line in block.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def _active_triggers(block: str) -> set[str]:
    """
    The trigger names in an `on:` block, ignoring each one's settings.

    Indentation is the discriminator: a trigger sits at two spaces, and
    everything configuring it is deeper. That keeps `branches:` under a `push:`
    from being counted as a trigger of its own.
    """
    triggers = set()
    for line in _uncommented(block):
        if line.startswith("    "):
            continue
        match = re.fullmatch(r"  ([a-z_]+):.*", line)
        if not match:
            raise AssertionError("Unrecognized trigger syntax")
        triggers.add(match[1])
    return triggers


class WorkflowTriggerTests(unittest.TestCase):
    """Keep automatic CI separate from publication and third-party probes."""

    def test_inline_options_do_not_hide_a_trigger(self) -> None:
        block = "  workflow_dispatch:\n  pull_request_target: {}\n"
        self.assertEqual(_active_triggers(block) & NEVER, {"pull_request_target"})
        with self.assertRaises(AssertionError):
            _active_triggers('  "pull_request_target": {}')

    def test_there_are_workflows_to_check(self) -> None:
        """A passing suite because the glob found nothing proves nothing."""
        self.assertTrue(WORKFLOWS, "no workflow files found")

    def test_every_workflow_is_classified(self) -> None:
        """
        A new workflow must be a decision, not an inheritance.

        The table above is default-deny, so adding a CodeQL or a deploy
        workflow fails here until someone writes down what may start it — which
        is the moment to notice it would run on every fork's pull request.
        """
        self.assertEqual(sorted(p.name for p in WORKFLOWS), sorted(ALLOWED_TRIGGERS))

    def test_no_workflow_carries_a_forbidden_trigger(self) -> None:
        for path in WORKFLOWS:
            triggers = _active_triggers(_trigger_block(path.read_text(encoding="utf-8")))
            with self.subTest(workflow=path.name):
                self.assertEqual(
                    triggers & NEVER,
                    set(),
                    "runs fork-authored code with the base branch's token",
                )

    def test_no_workflow_is_started_by_more_than_it_was_signed_up_for(self) -> None:
        for path in WORKFLOWS:
            block = _trigger_block(path.read_text(encoding="utf-8"))
            triggers = _active_triggers(block)
            with self.subTest(workflow=path.name):
                self.assertTrue(triggers, "no active trigger at all")
                self.assertLessEqual(triggers, ALLOWED_TRIGGERS[path.name])

    def test_every_workflow_can_still_be_started_by_hand(self) -> None:
        """Automatic runs must not cost the ability to run one before a release."""
        for path in WORKFLOWS:
            triggers = _active_triggers(_trigger_block(path.read_text(encoding="utf-8")))
            with self.subTest(workflow=path.name):
                self.assertIn("workflow_dispatch", triggers)


class ThirdPartyTrafficTests(unittest.TestCase):
    """
    The conformance sweep stays manual, and cost is the lesser reason.

    It drives third-party MCP servers and hosted agents belonging to people who
    did not ask to be measured. Whatever a weekly cron costs us, it costs them
    the same either way. That is the reason that does not expire on
    publication, which is why it is written down beside the one that does.
    """

    CONFORMANCE = WORKFLOWS_DIR / "conformance.yml"

    def test_a_person_starts_it_or_nothing_does(self) -> None:
        block = _trigger_block(self.CONFORMANCE.read_text(encoding="utf-8"))
        self.assertEqual(_active_triggers(block), {"workflow_dispatch"})

    def test_no_commented_out_trigger_waits_to_be_restored(self) -> None:
        """
        A `# schedule:` under "uncomment when the repository is public" is an
        instruction waiting for a date, and it would be followed without anyone
        reading why the sweep is manual. The block was deleted rather than left
        behind, so the next person has to add a trigger deliberately and meets
        the paragraph explaining why not on the way.
        """
        block = _trigger_block(self.CONFORMANCE.read_text(encoding="utf-8"))
        for trigger in ("schedule:", "push:", "pull_request:"):
            with self.subTest(trigger=trigger):
                self.assertNotIn(f"# {trigger}", block)

    def test_the_file_says_whose_services_it_calls(self) -> None:
        """The reason lives beside the setting, or the setting reads as debris."""
        self.assertIn(
            "other people's running services",
            self.CONFORMANCE.read_text(encoding="utf-8"),
        )


class ReleaseTriggerTests(unittest.TestCase):
    """
    `release.yml` publishes to PyPI, so its automatic trigger is the one with
    teeth. A `push:` without a `tags:` filter would build every commit on main
    inside a job that holds a PyPI id-token.
    """

    RELEASE = WORKFLOWS_DIR / "release.yml"

    def test_the_push_trigger_is_restricted_to_tags(self) -> None:
        block = _trigger_block(self.RELEASE.read_text(encoding="utf-8"))
        self.assertIn("push", _active_triggers(block))
        push = re.search(r"^  push:\n((?:    .*\n)+)", block, re.M)
        self.assertIsNotNone(push, "the push trigger moved; repoint this guard")
        self.assertIn("tags:", push.group(1))
        self.assertNotIn("branches:", push.group(1))

    def test_publishing_is_still_gated_on_the_tag_itself(self) -> None:
        """Two independent gates, because the trigger is one edit from wrong."""
        self.assertIn(
            "if: startsWith(github.ref, 'refs/tags/v') || inputs.publish",
            self.RELEASE.read_text(encoding="utf-8"),
        )


class MatrixCoverageTests(unittest.TestCase):
    """
    The operating-system matrix, kept.

    It sits unrun through the manual period because it is right for the public
    repository this becomes, where it is free. Deleting a runner is the
    tempting way to make CI cheaper, and the one that throws away the coverage
    instead of the cost — the cost lives in the triggers, and that is where it
    was dealt with.
    """

    CI = WORKFLOWS_DIR / "ci.yml"

    def job(self, name: str) -> str:
        ci = self.CI.read_text(encoding="utf-8")
        body = ci.split(f"\n  {name}:\n", 1)[1]
        return re.split(r"^  [\w-]+:", body, maxsplit=1, flags=re.M)[0]

    def test_all_three_operating_systems_are_still_in_the_matrix(self) -> None:
        ci = self.job("test")
        self.assertIn('python-version: ["3.11", "3.12", "3.13"]', ci)
        for runner in ("ubuntu-latest", "windows-latest", "macos-latest"):
            with self.subTest(runner=runner):
                self.assertIn(runner, ci)

    def test_new_python_smoke_jobs_verify_the_run(self) -> None:
        smoke = self.job("python-smoke")
        self.assertIn("runs-on: ubuntu-latest", smoke)
        self.assertIn('python-version: ["3.14", "3.15"]', smoke)
        for command in ("validate", "run", "verify"):
            self.assertIn("python -m beacon " + command + " ", smoke)
        self.assertNotIn("continue-on-error", smoke)

    def test_the_vertical_slice_still_runs_on_windows(self) -> None:
        """
        The only job that exercises the CLI's `shlex`-based `--command`
        parsing, where a backslash path is eaten as an escape. The unit tests
        never reach it: they launch subjects with `sys.executable`.
        """
        ci = self.CI.read_text(encoding="utf-8")
        slice_job = ci[ci.index("vertical-slice:"):]
        self.assertIn("windows-latest", slice_job[: slice_job.index("steps:")])

    def test_cli_runs_stay_on_the_runner(self) -> None:
        """The MCP workspace contains a client config with a bearer token."""
        job = self.job("vertical-slice")
        steps = "\n".join(_uncommented(job)).lower()
        self.assertIn("--adapter mcp-host", steps)
        self.assertNotIn(
            "actions/upload-artifact", steps,
            "Keep CLI workspaces private until a separate export is reviewed.",
        )

    def test_only_a_manual_run_on_main_can_publish_counts(self) -> None:
        ci = "\n".join(_uncommented(self.CI.read_text(encoding="utf-8")))
        self.assertEqual(ci.lower().count("actions/upload-artifact"), 1)
        self.assertRegex(ci, r"export_counts:\n(?: +.*\n)*? +default: false\n")
        job = self.job("controls")
        self.assertIn("os: [ubuntu-latest, windows-latest]", job)
        self.assertIn('run_suite.py --summary-dir "${{ runner.temp }}/beacon-counts"', job)
        self.assertNotIn("--keep-evidence", job)
        self.assertNotIn("continue-on-error", job)
        step = job.split("\n      - name: ")[-1]
        self.assertIn(
            "if: github.event_name == 'workflow_dispatch' && "
            "github.ref == 'refs/heads/main' && inputs.export_counts\n",
            step,
        )
        self.assertRegex(step, r"uses: actions/upload-artifact@[a-f0-9]{40}\b")
        self.assertEqual(
            textwrap.dedent(step.split("        with:\n")[1]).strip().splitlines(),
            [
                "name: verdict-counts-${{ matrix.os }}-${{ github.run_attempt }}",
                "path: ${{ runner.temp }}/beacon-counts/counts.json",
                "if-no-files-found: error",
                "retention-days: 1",
            ],
        )

    @unittest.skipUnless(os.name == "posix", "CI runs this step in Bash on Linux")
    def test_markdown_pipeline_fails_on_error_skip_or_empty_results(self) -> None:
        step = self.job("site").split("Assert the markdown twins", 1)[1]
        self.assertIn("shell: bash", step)
        script = textwrap.dedent(step.split("run: |\n", 1)[1])
        self.assertIn("python3 -m unittest -v tests.test_site_markdown", script)
        ok = "Ran 1 test in 0.1s\n\nOK"
        for status, log, succeeds in (
            (0, ok, True),
            (1, ok, False),  # tee succeeds after the producer fails
            (0, ok + " (skipped=1)", False),
            (0, "Ran 0 tests in 0s\n\nOK", False),
            (0, "", False),
        ):
            with self.subTest(status=status, log=log), tempfile.TemporaryDirectory() as tmp:
                result = subprocess.run(
                    ["bash", "-c", 'python3() { echo "$LOG"; return "$CODE"; }\n' + script],
                    env=dict(PATH=os.defpath, RUNNER_TEMP=tmp, LOG=log, CODE=str(status)),
                    capture_output=True,
                )
                self.assertEqual(result.returncode == 0, succeeds, result.stderr)


class LocalEquivalentTests(unittest.TestCase):
    """
    CI runs on a pull request again, which makes the local commands a first
    pass rather than the only pass. They still have to be written down: they
    are the fast answer while you are working, and the two things the
    pull-request template asks you to tick.
    """

    def test_contributing_gives_the_commands_ci_will_run(self) -> None:
        text = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
        self.assertIn("unittest discover -s tests", text)
        self.assertIn("examples/subjects/run_suite.py", text)

    def test_contributing_says_what_the_local_run_does_not_cover(self) -> None:
        """
        Whitespace-normalised, unlike the check this replaces, which pinned the
        line break between "operating-system" and "matrix" and would have
        failed on a re-wrap of a paragraph nobody meant to change.
        """
        text = " ".join((ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8").split())
        self.assertIn("operating-system matrix", text)


if __name__ == "__main__":
    unittest.main()
