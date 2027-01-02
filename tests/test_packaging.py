from __future__ import annotations

import re
import unittest
from pathlib import Path
from urllib.parse import unquote


ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "MANIFEST.in"
PYPROJECT = ROOT / "pyproject.toml"
TESTS = ROOT / "tests"

# `ROOT / "examples"`, `ROOT / ".github"` — how a test names a directory that
# has to survive into the source distribution.
ROOT_REFERENCE = re.compile(r'ROOT\s*/\s*"([^"]+)"')

# A module-level binding of a directory to a name, so the skip guard below can
# be matched against that same name. Written without an example of the pattern
# it matches: this file is itself scanned, and a sample in a comment would be
# read as a real dependency — which is how this line got its own bug.
NAMED_REFERENCE = re.compile(r'^(\w+)\s*=\s*ROOT\s*/\s*"([^"]+)"', re.M)


def _optional_directories(source: str) -> set[str]:
    """
    Directories a test file reads but is written to run without.

    There is a third category between "the sdist must carry this" and "no test
    touches it": a directory that is part of the repository but not part of the
    distribution, whose tests skip cleanly when it is absent. `site/` is the
    first — it holds a React application and ten woff2 files, which have no
    business inside `pip install project-beacon`, but its numbers are pinned by
    the Python suite because that is what stops them drifting.

    The exemption is deliberately narrow. It is granted only to a directory the
    file both binds to a name and guards with `skipUnless(NAME.is_dir())` —
    mentioning a skip somewhere in the file is not enough. A test that reads a
    directory unconditionally still requires it to be packaged, which is the
    original guarantee and the one that matters.
    """
    optional: set[str] = set()
    for variable, directory in NAMED_REFERENCE.findall(source):
        guard = rf"skipUnless\(\s*{re.escape(variable)}\.is_dir\(\)"
        if re.search(guard, source):
            optional.add(directory)
    return optional


def _directories_the_suite_needs() -> set[str]:
    """
    Every top-level directory the shipped tests reach for, read from the tests.

    Derived rather than listed, so a new test that depends on a new directory
    is covered the moment it is written, the same way `_action_required_count`
    derives its expectation from the fixture instead of restating it.

    A directory is required if *any* file reads it without a skip guard, so one
    unguarded test is enough to put it back on the list.
    """
    needed: set[str] = set()
    for path in TESTS.rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        skippable = _optional_directories(source)
        for name in ROOT_REFERENCE.findall(source):
            if (ROOT / name).is_dir() and name not in skippable:
                needed.add(name)
    return needed


def _manifest_directives() -> str:
    return MANIFEST.read_text(encoding="utf-8")


def _declared_packages() -> set[str]:
    """
    Top-level names `pyproject.toml` already ships as importable packages.

    These reach the sdist through `[tool.setuptools] packages`, so requiring a
    `recursive-include` for them would be asking the manifest to repeat what
    the build backend is already told.
    """
    text = PYPROJECT.read_text(encoding="utf-8")
    block = re.search(r"^packages\s*=\s*\[(.*?)\]", text, re.M | re.S)
    if not block:
        return set()
    return {name.split(".")[0] for name in re.findall(r'"([^"]+)"', block.group(1))}


class SourceDistributionTests(unittest.TestCase):
    """
    The sdist must carry what the suite it ships needs to run.

    Without a `MANIFEST.in`, setuptools shipped `beacon/`, `scenarios/`,
    `tests/test_*.py`, the README and the LICENSE — and stopped. Twelve test
    files reached for `examples/` or `schemas/`, `tests/stubs/` was dropped
    because it is data rather than a `test_*.py`, and `.github/` went with it,
    so a suite advertised as the project's guarantee could not start.

    Nothing noticed because the release workflow's smoke test only ran
    `--version`, `scenarios`, `validate`, `run` and `init` — the exact subset
    that survives the omission.
    """

    def test_a_manifest_exists(self) -> None:
        self.assertTrue(
            MANIFEST.exists(),
            "without MANIFEST.in the sdist silently drops examples/ and schemas/",
        )

    def test_the_scan_found_dependencies_to_check(self) -> None:
        """A passing check that examined nothing proves nothing."""
        needed = _directories_the_suite_needs()
        self.assertIn("examples", needed)
        self.assertIn("schemas", needed)
        self.assertGreaterEqual(len(needed), 3)

    def test_the_skip_guard_exemption_is_real(self) -> None:
        """
        An escape hatch nobody checks is a hole.

        `_optional_directories` lets a test read a directory the sdist does not
        carry, provided it skips when the directory is absent. That is only
        sound while the guard it looks for is the guard the test actually has,
        so this asserts both halves against the one file using it.
        """
        site_test = TESTS / "test_site_claims.py"
        if not site_test.exists():
            self.skipTest("nothing uses the exemption")

        source = site_test.read_text(encoding="utf-8")
        self.assertIn("site", _optional_directories(source))
        self.assertRegex(source, r"skipUnless\(\s*SITE\.is_dir\(\)")
        self.assertNotIn("site", _directories_the_suite_needs())

    def test_an_unguarded_read_is_still_required(self) -> None:
        """The exemption must not be granted to a file that merely mentions one."""
        self.assertEqual(_optional_directories('X = ROOT / "docs"'), set())
        self.assertEqual(
            _optional_directories('X = ROOT / "docs"\n# skipUnless(Y.is_dir())'),
            set(),
        )
        self.assertEqual(
            _optional_directories('X = ROOT / "docs"\n@unittest.skipUnless(X.is_dir(), "")'),
            {"docs"},
        )

    def test_every_directory_the_suite_reads_is_packaged(self) -> None:
        directives = _manifest_directives()
        packaged = _declared_packages()
        missing = [
            name
            for name in sorted(_directories_the_suite_needs() - packaged)
            if not re.search(
                rf"^recursive-include\s+{re.escape(name)}\s", directives, re.M
            )
        ]
        self.assertEqual(
            missing,
            [],
            f"MANIFEST.in does not ship {missing}, which the shipped tests read",
        )

    def test_the_tests_own_data_files_are_packaged(self) -> None:
        """`tests/stubs/` is not a `test_*.py`, so nothing ships it by default."""
        self.assertTrue((TESTS / "stubs" / "anthropic.py").exists())
        self.assertRegex(
            _manifest_directives(), r"(?m)^recursive-include\s+tests\s.*\*\.json"
        )

    def test_the_documentation_ships(self) -> None:
        for name in ("docs", "schemas"):
            with self.subTest(directory=name):
                self.assertRegex(
                    _manifest_directives(),
                    rf"(?m)^recursive-include\s+{name}\s",
                )


class BuildRequirementTests(unittest.TestCase):
    """
    The declared setuptools floor must actually support the metadata in use.

    `pyproject.toml` writes its licence as a PEP 639 SPDX expression with
    `license-files`, which setuptools only understands from 77.0.0. The floor
    said 69. Every local build passed regardless, because the local setuptools
    is far newer than the floor — the failure only appears in an isolated build
    that honours it, which is the one a publisher runs.
    """

    def test_the_setuptools_floor_supports_pep_639(self) -> None:
        text = PYPROJECT.read_text(encoding="utf-8")
        match = re.search(r'requires\s*=\s*\["setuptools>=(\d+)', text)
        self.assertIsNotNone(match, "the build-system requirement moved")
        self.assertGreaterEqual(
            int(match.group(1)),
            77,
            "PEP 639 license expressions need setuptools 77; an older floor "
            "is a config error in any build that honours it",
        )

    def test_the_licence_really_is_declared_the_pep_639_way(self) -> None:
        """Otherwise the floor above is guarding a requirement nobody has."""
        text = PYPROJECT.read_text(encoding="utf-8")
        self.assertRegex(text, r'(?m)^license\s*=\s*"[^"]+"')
        self.assertRegex(text, r"(?m)^license-files\s*=")


class TypeMarkerTests(unittest.TestCase):
    """
    PEP 561: an annotated package that ships no marker is an untyped package.

    Every module under `beacon/` carries `from __future__ import annotations`
    and full signatures, `models.py` publishes frozen dataclasses that
    CONTRIBUTING calls the project's contracts, and none of it was visible to
    anyone who installed the wheel. A type checker that finds no `py.typed`
    inside a distribution does not fall back to reading the annotations — it
    treats every symbol imported from the package as `Any`, silently, which is
    the failure mode where the tooling reports success.

    The file has to be both present and declared. Present alone reaches the
    sdist and not the wheel, and the wheel is what `pip install` unpacks.
    """

    MARKER = ROOT / "beacon" / "py.typed"

    def test_the_marker_exists(self) -> None:
        self.assertTrue(
            self.MARKER.is_file(),
            "beacon/py.typed is missing, so the package's annotations are "
            "invisible to every downstream type checker",
        )

    def test_the_marker_is_declared_as_package_data(self) -> None:
        """
        Otherwise it is a file in the repository and not a file in the wheel.

        `[tool.setuptools] packages` is an explicit list and package data is
        opt-in, so a marker nobody declares is dropped by the build with no
        warning — the same shape as the sdist that shipped without `examples/`
        and stayed green for weeks.
        """
        text = PYPROJECT.read_text(encoding="utf-8")
        section = re.search(
            r"^\[tool\.setuptools\.package-data\](.*?)(?=^\[|\Z)", text, re.M | re.S
        )
        self.assertIsNotNone(section, "no package-data section to declare a marker in")
        self.assertRegex(
            section.group(1),
            r'(?m)^"beacon"\s*=\s*\[[^\]]*"py\.typed"',
            'pyproject.toml does not ship beacon/py.typed as package data, so '
            "the wheel will not carry it",
        )

    def test_the_annotations_the_marker_advertises_are_really_there(self) -> None:
        """
        A marker on an unannotated package is a worse claim than no marker.

        It promises a checker that what it reads is authoritative. This is not
        a type check — that is `mypy`'s job and it does not run here — only the
        floor: the modules use the annotation syntax the marker advertises.
        """
        modules = sorted((ROOT / "beacon").glob("*.py"))
        self.assertGreater(len(modules), 5, "found almost no modules to check")
        # The same two the README layout guard excludes: one holds a version
        # string and one is a five-line entry stub, and neither declares a
        # signature for anything.
        bare = [
            path.name
            for path in modules
            if path.name not in {"__init__.py", "__main__.py"}
            and "from __future__ import annotations" not in path.read_text(encoding="utf-8")
        ]
        self.assertEqual(
            bare, [], f"these ship under a py.typed marker without annotations: {bare}"
        )


class LongDescriptionTests(unittest.TestCase):
    """
    `README.md` is the package's PyPI description, and PyPI is not GitHub.

    `pyproject.toml` sets `readme = "README.md"`, so every byte of that file is
    published as the project page. A relative path there resolves against
    `pypi.org/project/project-beacon/` rather than against the repository, and
    reaches nothing.

    0.1.0 shipped with 29 of them. The demo image had been converted to an
    absolute URL because `docs/releasing.md` warned about it — a broken image
    is visible — and the twenty-nine links beside it, which fail silently, were
    never asked the same question. A released description cannot be edited, so
    they are wrong on that version permanently.

    This is the check that would have caught the image, the links, and the
    version badge that was added before the package it names existed.
    """

    README = ROOT / "README.md"

    #: The target of every `[label](target)` and `![alt](target)`. It starts at
    #: the `](`, so a link wrapped around an image gives up both of its targets.
    TARGET = re.compile(r"\]\(([^)\s]+)")

    def test_nothing_in_the_readme_is_relative(self) -> None:
        found = self.TARGET.findall(self.README.read_text(encoding="utf-8"))
        self.assertGreater(len(found), 20, "the README stopped linking anything")
        relative = sorted(
            {
                target
                for target in found
                if not target.startswith(("http://", "https://", "mailto:", "#"))
            }
        )
        self.assertEqual(
            relative,
            [],
            "these resolve against pypi.org on the project page and reach "
            f"nothing; make them absolute: {relative}",
        )

    def test_a_link_around_an_image_is_checked_too(self) -> None:
        """
        A linked badge has two targets. Reading only the image let four
        relative badge links through, and every release up to 0.3.2 was
        published with them.
        """
        badge = "[![License](https://img.shields.io/a.svg)](LICENSE)"
        self.assertEqual(
            self.TARGET.findall(badge), ["https://img.shields.io/a.svg", "LICENSE"]
        )

    #: The `label-message-colour` payload of a *static* shields.io badge.
    STATIC_BADGE = re.compile(r"https://img\.shields\.io/badge/([^)\s]+)")

    def test_no_static_badge_carries_a_version_number(self) -> None:
        """
        A version typed into a badge is a second place to bump, and the second
        place is the one that gets missed.

        0.1.1 shipped with `status-v0.1.0`: `pyproject.toml` and
        `beacon/__init__.py` moved and the badge beside them did not, so the
        project page for 0.1.1 announced 0.1.0 — permanently, because a
        released description cannot be edited.

        The computed `pypi/v` badge on the line above it already prints the
        version, and prints whatever was actually published rather than
        whatever was last typed. So the rule is that the version appears in
        the badge that is computed and in no badge that is not.
        """
        badges = self.STATIC_BADGE.findall(self.README.read_text(encoding="utf-8"))
        self.assertGreater(len(badges), 0, "this guard found no badges to check")
        carrying = sorted(b for b in badges if re.search(r"\d+\.\d+\.\d+", b))
        self.assertEqual(
            carrying,
            [],
            "a static badge cannot know the version; let the pypi badge print "
            f"it: {carrying}",
        )


class BadgeFactTests(unittest.TestCase):
    """
    The remaining badges assert things with a live source elsewhere.

    A static badge is a claim with no mechanism behind it, and the version one
    proved what that costs: it went stale at 0.1.1 and froze there. These two
    are correct today, and were equally unguarded — the interpreter list has a
    source in the classifiers, and the coverage floor has one in the workflow
    that enforces it. So they are checked against those rather than trusted.
    """

    README = (ROOT / "README.md").read_text(encoding="utf-8")
    WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"

    def _badge(self, prefix: str) -> str:
        found = re.search(
            rf"https://img\.shields\.io/badge/{prefix}-([^-]+)-", self.README
        )
        self.assertIsNotNone(found, f"no {prefix} badge in the README to check")
        return unquote(found.group(1))

    def test_the_interpreter_badge_matches_the_classifiers(self) -> None:
        claimed = {part.strip() for part in self._badge("python").split("|")}
        declared = set(
            re.findall(
                r"(?m)^\s*\"Programming Language :: Python :: (\d+\.\d+)\"",
                PYPROJECT.read_text(encoding="utf-8"),
            )
        )
        self.assertTrue(declared, "no versioned classifiers to check against")
        self.assertEqual(claimed, declared)

    def test_the_coverage_badge_matches_the_floor_ci_enforces(self) -> None:
        claimed = re.search(r"(\d+)", self._badge("branch%20coverage"))
        self.assertIsNotNone(claimed, "the coverage badge states no number")
        enforced = re.search(
            r"--fail-under=(\d+)", self.WORKFLOW.read_text(encoding="utf-8")
        )
        self.assertIsNotNone(enforced, "no --fail-under in the workflow")
        self.assertEqual(claimed.group(1), enforced.group(1))


class RepositoryContentsTests(unittest.TestCase):
    """
    Only the markdown this repository means to ship is tracked at its root.

    Reviewer correspondence — verification passes, audits, retests, model-run
    write-ups — is working notes between a maintainer and a reviewer. `.gitignore`
    has patterns for it, and the patterns lost: two reports were committed by a
    `git add -A` whose staged file list nobody read, each riding into a commit
    about something entirely unrelated. A 217-line report on model testing landed
    in a commit about HTML closing tags.

    A pattern list cannot win that race, because it has to predict what a
    reviewer will name a file. An allowlist can: anything new at the root has to
    be added here deliberately, by someone who has thought about whether it
    belongs in a public repository, rather than slipping in behind a wildcard
    nobody wrote yet.

    Scoped to the root because that is where these land — they are written
    against the checkout as a whole, not filed into `docs/`.
    """

    #: The markdown this project publishes at its root. Everything else is
    #: either correspondence or belongs in `docs/`.
    SHIPPED_ROOT_MARKDOWN = frozenset({
        "README.md",
        "CHANGELOG.md",
        "CONTRIBUTING.md",
        "CODE_OF_CONDUCT.md",
        "SECURITY.md",
        # Where the project is going, and what it has decided not to do. At the
        # root rather than in `docs/` because it is about the project rather
        # than about using it, which is the same reason CHANGELOG.md is here.
        "ROADMAP.md",
    })

    def test_no_review_correspondence_is_committed(self) -> None:
        import subprocess

        try:
            listed = subprocess.run(
                ["git", "ls-files", "--full-name", "*.md"],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=True,
            ).stdout.split()
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("not a git checkout, so there is no index to read")

        # Vacuity: a `git ls-files` that returned nothing would pass silently.
        self.assertGreater(len(listed), 5, "the index listed almost no markdown")

        at_root = {name for name in listed if "/" not in name}
        unexpected = sorted(at_root - self.SHIPPED_ROOT_MARKDOWN)
        self.assertEqual(
            unexpected,
            [],
            "these are tracked at the repository root and are not on the "
            "shipped list. If one is documentation, add it here and say why; "
            "if it is a reviewer's report, it belongs in .gitignore: "
            f"{unexpected}",
        )

    def test_the_allowlist_is_not_stale(self) -> None:
        """
        The other direction. An allowlist naming files that no longer exist
        stops describing the repository and starts describing its past, and
        would quietly re-admit a name someone reused.
        """
        missing = sorted(
            name for name in self.SHIPPED_ROOT_MARKDOWN if not (ROOT / name).is_file()
        )
        self.assertEqual(missing, [], f"the allowlist names files that are gone: {missing}")


if __name__ == "__main__":
    unittest.main()
