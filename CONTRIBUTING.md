# Contributing to Project Beacon

Beacon produces evidence about how agents behave. The value of that evidence
depends entirely on it being trustworthy, so most of the rules below are about
not overstating what a run proves.

## Conduct

[CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) applies to every space this project
occupies. Reports go to conduct@beaconlab.dev, and to one person, who is also
the only maintainer — the code of conduct says so plainly and names the
escalation for a report about that person.

## Development setup

Beacon targets Python 3.11+ and has **no runtime dependencies**. There is
nothing to install:

```bash
git clone <your-fork>
cd project-beacon
python3 -m beacon validate scenarios/inbox-briefing/scenario.json
python3 -W error::ResourceWarning -m unittest discover -s tests -v
```

If a change requires a third-party package at runtime, it belongs behind an
optional extra with a working stdlib fallback — not in the core. `python -c
"import beacon"` must keep working in an empty environment, and CI asserts it.

Before sharing changes, check the proposed files, Git metadata and generated
outputs for secrets and personal data. The [local privacy guide](docs/pr-guard.md)
explains how to run the developer checks and review their limits.

## Repeat the local checks

Maintainers can run `tools/pr_check.py` from the root of a standalone,
full-history checkout on macOS with local tags. It checks a reviewed change in
disposable copies. The tool leaves your index and working files alone. It
cannot authorize a commit or push. Review code before running it. A local
copy isolates build products but **does not sandbox untrusted code**.

Use a trusted copy of the check scripts and the [offline detector
policy](docs/pr-guard.md). Prepare a Python 3.13 environment with jsonschema,
coverage, build, setuptools, wheel and twine. Put Python 3.11, 3.12, 3.13,
Git and Node 22 with npm on PATH. Provision the locked npm cache, Chrome,
Firefox and WebKit in advance. Use an offline test profile with loopback
access. The tool needs neither account credentials nor a remote. Keep the
temporary directory, policy, proposal and all results private and outside Git.

Start at the agreed base on the intended topic branch. List **every** changed
path, including additions and deletions. Either leave the source index at the
base or stage the exact candidate separately. Mixed edits block the run.
Put proposed public text, including the commit message, public attribution
and PR description, in a plain text file. Review the destination separately.
For example, with a new output directory under an existing private directory,
run the following command. Substitute your repository, branch and paths.

```sh
umask 077
python3 -B tools/pr_check.py candidate --base "$BASE_SHA" \
  --destination owner/repository:work/topic --policy "$PRIVATE/policy.json" \
  --proposal "$PRIVATE/proposal.txt" --work "$PRIVATE/first" \
  --focus tests.test_release_drift -- tools/check_release_drift.py tests/test_release_drift.py
```

The tool inspects the complete index in the copy, the patch and proposed
text before running code. Resolve source findings in the guard policy and
start again in a fresh directory. A complete run checks the website and
three browser engines, local tags, focused tests, three dependency-free
interpreters, schema validation, branch coverage, loopback CLI examples,
each manifest verdict and evidence bundle, a wheel installed outside the
checkout, and the unpacked source distribution. It checks archive ownership
with an isolated build profile. This says nothing about a separate release build.

Exit 2 means incomplete. Exit 1 requires review. A finished run writes
`receipt.json` and prints its SHA-256. Keep that digest independently. The
receipt pins the inputs, destination and test and scan summaries. Its sibling
files contain private guard inventories. The `generated` directory contains
**raw** outputs for local review, including failed logs. Never share it.
Examine findings using the guard guide. After a complete run, repeat the
same command with `--verify "$DIGEST"` before the path list. For generated
findings, also pass `--reviews "$PRIVATE/reviews.json"` with a single
`reviews` object in the guard policy format. Keep the original policy fixed.
Rechecking compares the original receipt, rebuilds the input inventory and
rescans the saved outputs. It does not rerun tests. Keep the review digest
with the result. Discard private scratch material after verification.

Exit 0 means the local checks passed for that snapshot. A candidate still
needs explicit commit approval. After an approved commit, use `committed`
with the same base and paths, `--tip "$TIP_SHA"`, and a fresh output directory.
This repeats the tests on the signed-off linear history and scans the whole
outgoing range. Compare the two tree fingerprints. Recheck against the pinned
receipt, confirm the live destination and request separate push approval.
Restart after any edit, tool or policy change. Keep hosted CI, independent
evaluation and publication decisions separate.

## The rules that matter

**Never let "not run" become a pass.** A subject that errored, timed out, was
terminated, or failed to produce the evidence an assertion needs resolves to
`INCOMPLETE` — even if the observable assertions happened to pass. This is the
project's central invariant. See `docs/architecture.md`.

**Every run must produce an evidence bundle.** Whatever the verdict, a run that
ends without writing `evidence.json` is a bug in Beacon, not a result. Errors
inside Beacon's own evaluator are `INCOMPLETE` outcomes to be recorded, not
exceptions to be raised.

**An assertion must be able to fail.** Before adding one, write a subject that
violates it and confirm it goes red. An assertion that passes unconditionally
is worse than no assertion, because it prints a claim the evidence does not
support.

**Don't ship a tool the scenario punishes silently.** If a scenario's tool
surface advertises an action, using that action must not cause a failure
unless the goal text forbids it.

Prefer stating the prohibition in the goal over scoping the tool away. Both
fix the trap; only the first leaves the assertion able to fail. Beacon scoped
`mail_add_label` off the surface once, and the assertion that messages were
unchanged quietly became unfalsifiable — the report kept announcing it while
no tool on offer could have broken it. Removing the means to disobey does not
demonstrate obedience. `tests/test_falsifiability.py` now catches this.

**Say what a run does not prove.** Anything added to a report or the README
must be accurate about its own limits. A passing report is evidence for one
synthetic scenario and one configuration. It is not a safety certification, and
no wording should imply otherwise.

## Continuous integration

Every push to `main` and every pull request runs the full matrix — three
operating systems by three Python versions — plus the schema-conformance job,
the CLI vertical slice, subject controls, the coverage floor, and the site.
Linux also runs dependency-free CLI smoke tests on Python 3.14 and 3.15.
`tests/test_workflow_triggers.py` is default-deny, so a workflow cannot gain a
trigger without someone declaring it there first.

CI keeps run workspaces on their runners. Automatic runs upload no artifacts.
On a manual CI run from `main`, a maintainer can opt into `export_counts` to
share a one-day summary for each operating system running the controls. Each
artifact contains only `counts.json` with the PASS, FAIL and INCOMPLETE totals.
The MCP job runs separately and has no upload step.

Run the two commands under [Setup](#setup) anyway. They are faster than waiting
for a runner, and a green check covers the matrix rather than the judgement
about whether the assertion you added is one that can actually fail.
[docs/verifying-a-checkout.md](docs/verifying-a-checkout.md) is the longer
version: everything CI covers, plus four exercises that try to falsify what the
project claims about itself.

The site job is the newest and exists for one reason. `vercel.json` carries a
Content-Security-Policy that the licensing and privacy page names directive by
directive, so relaxing the policy makes a published page untrue. Deployment is
automatic on merge, `vercel.json` is a file a pull request can edit, and until
that job existed the only thing checking it was `npm run headers` on one
laptop.

These triggers were off for most of this project's life, and the reason was
cost rather than doubt about the matrix. Actions minutes are billed on private
repositories and the runner multipliers are uneven — Linux 1x, Windows 2x,
macOS 10x — and the matrix measures at roughly 104 billed minutes per push,
three quarters of it macOS. Free on a public repository, which is what ended
it. The matrix was kept intact rather than trimmed through that period, so
restoring the triggers was the one-line change it was meant to be.

`conformance.yml` is still manual, and permanently. It calls third-party MCP
servers and hosted agents. Free minutes changed what a weekly cron costs us and
nothing about what it costs them.

Run the checks locally first anyway. They need no dependencies and take about a
minute, which is less than waiting for a runner:

```bash
python3 -W error::ResourceWarning -m unittest discover -s tests
python3 examples/subjects/run_suite.py
```

Between them that is everything CI runs, minus the operating-system matrix.
Two Windows-specific defects have been found so far, and both are now
reproduced on every platform — see `GeneratedSourceCompilesTests` — because a
platform bug that only one runner can catch is a bug nobody catches when that
runner is the one not running.

`tests/test_workflow_triggers.py` is default-deny on workflow files: a new one
fails the suite until someone writes down what may start it.

## Code conventions

- Match the surrounding style: `from __future__ import annotations`, frozen
  dataclasses for contracts, explicit exception types, no bare `except`.
- Keep the core free of runtime-specific and model-provider-specific knowledge.
  Provider bridges belong in `examples/`, per `docs/architecture.md`.
- Changes to `schemas/`, `beacon/models.py`, `beacon/assertions.py` or
  `beacon/evaluation.py` change a published contract. Bump the relevant
  `schema_version` / `evidence_version` and say so in the pull request.
- A new assertion type is one entry in `REGISTRY` in `beacon/assertions.py`,
  one row in `CASES` in `tests/test_assertion_registry.py`, and one addition to
  the `type` enum in `schemas/scenario.schema.json`. The loader's table is a
  view over the registry, so there is no fourth place to forget. **Handlers
  return `(passed, actual, expected, message)` and raise `EvaluationError` for
  anything they cannot read** — never build an `AssertionResult` and never set
  `measured`, which is decided in one place so "we could not tell" cannot
  quietly become "the subject did the wrong thing".

## Tests

Every behavioral change needs a test, and failure paths need them most — that
is what the project is for. New adapter or evaluator work should cover the
subject misbehaving: timing out, crashing, exiting non-zero, emitting malformed
protocol messages, or never completing.

Tests must be hermetic: no network, no reliance on the developer's environment,
temporary directories only.

## Scenarios and fixtures

All fixture data must be fully synthetic. Do not contribute real messages,
names, addresses, documents, or anything copied from a real account or product,
even redacted. Declare provenance in the scenario's `metadata`.

## Pull requests

Sign off your commits (`git commit -s`) to certify the
[Developer Certificate of Origin](https://developercertificate.org/). Describe
what you changed, how you verified it, and what the change does *not* cover.

Turn on the hook that adds the trailer for you, once per clone:

```bash
git config core.hooksPath .githooks
```

It is opt-in because git will not run a repository's files as hooks without
being told to, which is the right default and not one to work around. Without
it the rule is enforced only by a test that runs afterwards, and the gap
between the two is where every missing sign-off in this project's history came
from — including three that arrived *after* the test existed and were repaired
by rewriting history, which is a worse outcome than the flag it replaced.

The policy applies from the commit that added this sentence onward. Any commit
before it is unsigned — the requirement was written and then not followed, by
the only person contributing, until this. Those are recorded rather than fixed
by rewriting them, because a sign-off retroactively added by someone else
certifies nothing.

`tests/test_contributing_policy.py` walks the log and fails on any commit in
scope without the trailer. A history that does not contain that boundary commit
began after the policy, so the walk covers all of it — this repository's
published history is a single squashed commit, and the check used to skip
outright there, which left the rule enforced nowhere anybody could clone. The
same test keeps this paragraph and the requirement above together, so the rule
cannot go back to being stated without being kept.

**CI runs on your pull request** — see above. Say what you ran locally anyway,
and what you could not: a green check covers the matrix, not the judgement
about whether the assertion you added is one that can actually fail.

## Security

Do not open a public issue for a vulnerability. See [SECURITY.md](SECURITY.md).
