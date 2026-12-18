"""Offline checks of the developer guard. Never invoke an installed detector."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import io
import json
import os
import subprocess
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from tools import pr_guard as guard
from tools import pr_inputs as inputs


def archive(name: str, data: bytes) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(name, data)
    return buf.getvalue()


def synthetic_email() -> str:
    return "synthetic-review" + "@" + "example.invalid"


class GuardTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name).resolve()
        self.root = self.base / "candidate"
        self.root.mkdir()
        self.policy = self.base / "policy.json"
        self.program = self.base / "test-detector"
        self.program.write_bytes(b"test executable")
        self.program.chmod(0o700)
        tool = {
            "path": str(self.program),
            "sha256": hashlib.sha256(self.program.read_bytes()).hexdigest(),
        }
        self.config = {"entities": tool, "gitleaks": tool, "reviews": {}}
        self.policy.write_text(json.dumps(self.config))
        self.source = self.root / "new.txt"
        self.source.write_text("ordinary synthetic example\n")
        self.fake = patch.object(guard, "run_detector", side_effect=self.detector)
        self.mock = self.fake.start()
        self.addCleanup(self.fake.stop)

    def detector(self, program, args, cwd, payload=None):
        if args == ["version"]:
            return 0, b"8.30.0\n"
        if payload is not None:
            docs = json.loads(payload)
            return 0, json.dumps(
                [("Jane Smith" in doc or "Synthetic Reviewer" in doc) for doc in docs]
            ).encode()
        # Echo the detector's private input to prove no raw output is relayed.
        results = []
        for path in (cwd / "scan").iterdir():
            content = path.read_text()
            if "gh" + "p_" in content or "synthetic-credential" in content:
                results.append({"File": "scan/" + path.name, "Secret": content})
        return (23 if results else 0), json.dumps(results).encode()

    def run_guard(self, *args, policy=None):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            result = guard.main(
                ["--policy", str(policy or self.policy), *map(str, args)],
                root=self.root,
            )
        msg = output.getvalue()
        self.assertNotIn(synthetic_email(), msg)
        self.assertNotIn("synthetic-credential", msg)
        self.assertNotIn(str(self.base), msg)
        self.assertNotIn("Synthetic Reviewer", msg)
        return result, json.loads(msg)

    def test_explicit_file_does_not_sweep_unrelated_siblings(self):
        (self.root / "ignored").write_text(synthetic_email())
        code, doc = self.run_guard("files", "new.txt")
        self.assertEqual(code, 0)
        self.assertEqual(len(doc["inventory"]), 1)
        self.assertEqual(self.run_guard("exports", self.root)[0], 1)

    def test_names_hidden_files_and_local_detector_all_count(self):
        for name, data in [
            (synthetic_email(), "ok"),
            (".hidden", "Synthetic Reviewer"),
            ("trace.map", "synthetic-credential"),
            ("report.md", "data " + synthetic_email().replace("@", "%40")),
            ("errors.json", synthetic_email().replace("@", r"\u0040")),
            ("stderr.log", base64.b64encode(synthetic_email().encode()).decode()),
        ]:
            with self.subTest(name=name):
                (self.root / name).write_text(data)
                self.assertEqual(self.run_guard("files", name)[0], 1)

    def test_nested_archives_including_wheel_and_sdist(self):
        inner = archive("hidden.txt", synthetic_email().encode())
        with tarfile.open(self.root / "release.tar.gz", "w:gz") as tar:
            info = tarfile.TarInfo("demo.whl")
            info.size = len(inner)
            tar.addfile(info, io.BytesIO(inner))
        code, doc = self.run_guard("files", "release.tar.gz")
        self.assertEqual(code, 1)
        self.assertEqual(len(doc["inventory"]), 3)

    def test_exact_review_expires_and_does_not_travel_on_edit_or_rename(self):
        self.source.write_text(synthetic_email())
        code, doc = self.run_guard("files", self.source.name)
        self.assertEqual(code, 1)
        (finding,) = doc["findings"]
        review = {"reason": "synthetic", "reviewer": "r1", "expires": "2099-12-01"}
        self.config["reviews"] = {finding["id"]: review}
        self.policy.write_text(json.dumps(self.config))
        self.assertEqual(self.run_guard("files", self.source.name)[0], 0)
        self.source.rename(self.root / "renamed")
        self.assertEqual(self.run_guard("files", "renamed")[0], 1)
        self.source.write_text(synthetic_email() + " new material")
        self.assertEqual(self.run_guard("files", self.source.name)[0], 1)
        self.source.write_text(synthetic_email())
        review["expires"] = "2000-01-01"
        self.policy.write_text(json.dumps(self.config))
        self.assertNotEqual(self.run_guard("files", self.source.name)[0], 0)

    def test_rejects_malformed_archives_and_links_without_reading_targets(self):
        cases = {
            "bad.zip": b"invalid",
            "bad.tar.gz": b"invalid",
            "bad.whl": archive("../outside", b"x"),
            "nt.zip": archive("C:\\outside", b"x"),
            "empty.zip": b"PK\x05\x06" + bytes(18),
        }
        symlink = io.BytesIO()
        with zipfile.ZipFile(symlink, "w") as z:
            link = zipfile.ZipInfo("link")
            link.external_attr = 0o120777 << 16
            z.writestr(link, "../outside")
        cases["link.zip"] = symlink.getvalue()
        for name, value in cases.items():
            with self.subTest(name=name):
                (self.root / name).write_bytes(value)
                self.assertEqual(self.run_guard("files", name)[0], 2)
        self.mock.assert_not_called()

    def test_depth_and_shared_expansion_limits(self):
        data = b"document"
        for _ in range(inputs.MAX_DEPTH + 1):
            data = archive("nested.zip", data)
        (self.root / "deep.zip").write_bytes(data)
        self.assertEqual(self.run_guard("files", "deep.zip")[0], 2)
        with patch.object(inputs, "MAX_BYTES", 4):
            self.assertEqual(self.run_guard("files", self.source.name)[0], 2)
        with patch.object(inputs, "MAX_ITEMS", 1):
            self.assertEqual(self.run_guard("exports", self.root)[0], 2)

    def test_binary_requires_explicit_manual_review(self):
        self.source.write_bytes(b"\x89PNG\r\n\x1a\n\x00")
        code, doc = self.run_guard("files", self.source.name)
        self.assertEqual(code, 1)
        (finding,) = doc["findings"]
        self.assertEqual(finding["rule"], "binary-review")
        review = {"reason": "synthetic", "reviewer": "r1", "expires": "2099-01-01"}
        self.config["reviews"][finding["id"]] = review
        self.policy.write_text(json.dumps(self.config))
        self.assertEqual(self.run_guard("files", self.source.name)[0], 1)
        review["reason"] = "manual-binary"
        self.policy.write_text(json.dumps(self.config))
        self.assertEqual(self.run_guard("files", self.source.name)[0], 0)

    def test_empty_invalid_or_unreadable_inputs_fail_closed(self):
        for args in (
            (),
            ("files",),
            ("files", "../policy.json"),
            ("files", "absent"),
            ("exports", self.source),
            ("outgoing", "HEAD", "main"),
            ("files", synthetic_email()),
        ):
            with self.subTest(args=args):
                self.assertEqual(self.run_guard(*args)[0], 2)
        self.source.unlink()
        self.assertEqual(self.run_guard("exports", self.root)[0], 2)
        with patch.object(
            inputs, "_disk", side_effect=PermissionError(synthetic_email())
        ):
            self.assertEqual(self.run_guard("files", "report")[0], 2)
        self.mock.assert_not_called()

    @unittest.skipIf(
        os.name == "nt", "creating filesystem links requires Windows privileges"
    )
    def test_disk_links_cannot_escape(self):
        self.source.unlink()
        self.source.symlink_to(self.policy)
        self.assertEqual(self.run_guard("files", self.source.name)[0], 2)
        self.assertEqual(self.run_guard("exports", self.root)[0], 2)
        self.mock.assert_not_called()

    def test_policy_cannot_be_supplied_by_the_candidate(self):
        policy = self.root / "my-policy.json"
        policy.write_text(self.policy.read_text())
        self.assertEqual(self.run_guard("files", self.source.name, policy=policy)[0], 2)
        self.config["reviews"] = {"*": {}}
        self.policy.write_text(json.dumps(self.config))
        self.assertEqual(self.run_guard("files", self.source.name)[0], 2)
        self.mock.assert_not_called()

    def test_changed_or_missing_detectors_fail_before_invocation(self):
        self.program.write_bytes(b"different")
        self.assertEqual(self.run_guard("files", self.source.name)[0], 2)
        self.program.unlink()
        self.assertEqual(self.run_guard("files", self.source.name)[0], 2)
        self.mock.assert_not_called()

    def test_missing_controls_errors_and_malformed_reports_fail_closed(self):
        valid = self.detector
        for failing in ("version", "dir", "entities"):
            for result in ((0, b"[]"), (23, b"[]"), (1, b"synthetic-credential")):

                def failure(program, args, cwd, payload=None):
                    if (args[0] if args else "entities") == failing:
                        return result
                    return valid(program, args, cwd, payload)

                self.mock.side_effect = failure
                with self.subTest(stage=failing, code=result[0]):
                    self.assertEqual(self.run_guard("files", self.source.name)[0], 2)
        self.mock.side_effect = subprocess.TimeoutExpired(synthetic_email(), 1)
        self.assertEqual(self.run_guard("files", self.source.name)[0], 2)

    def test_git_range_includes_intermediate_blob_and_commit_metadata(self):
        base, middle, tip = "1" * 40, "2" * 40, "3" * 40
        blob, old = "4" * 40, "5" * 40
        current = f"100644 blob {blob}\tclean.txt\0".encode()
        past = (
            f"100644 blob {old}\tremoved.log\x00100644 blob {blob}\t{synthetic_email()}\0"
        ).encode()
        objects = {blob: b"ordinary example", old: b"synthetic-credential"}

        def fixture(root, *args, data=None):
            if args[0] == "rev-parse":
                return b"false\n"
            if args[0] == "merge-base":
                return b""
            if args[0] == "rev-list":
                return f"{tip}\n{middle}\n".encode()
            if args[0] == "ls-tree":
                return current if args[-1] == tip else past
            self.assertEqual(args[0], "cat-file")
            if args[1] == "-t":
                return b"commit\n"
            if args[1] == "-s":
                return b"100\n"
            if args[1] == "commit":
                return ("signed-off-by: " + synthetic_email()).encode()
            response = b""
            for oid in data.decode().splitlines():
                response += f"{oid} blob {len(objects[oid])}\n".encode()
                if args[1] == "--batch":
                    response += objects[oid] + b"\n"
            return response

        with patch.object(inputs, "_git", side_effect=fixture):
            code, doc = self.run_guard("outgoing", base, tip)
        self.assertEqual(code, 1)
        self.assertEqual(
            [item["scope"] for item in doc["inventory"]],
            ["commit", "tip", "commit", "history", "history"],
        )
        self.assertCountEqual(
            [f["rule"] for f in doc["findings"]],
            ["email", "email", "email", "gitleaks"],
        )

    def test_staged_reads_index_bytes_not_working_copy(self):
        token = synthetic_email().encode()
        oid = "f" * 40
        info = f"{oid} blob {len(token)}\n".encode()
        index = f"100644 {oid} 0\tnew.txt\0".encode()
        with patch.object(
            inputs, "_git", side_effect=[index, info, info + token + b"\n", index]
        ):
            code, data = self.run_guard("staged")
        self.assertEqual(code, 1)
        self.assertEqual(data["inventory"][0]["git_id"], oid)
        self.assertEqual(
            data["inventory"][0]["sha256"], hashlib.sha256(token).hexdigest()
        )
        with patch.object(
            inputs, "_git", side_effect=[index, info, info + token + b"\n", b""]
        ):
            self.assertEqual(self.run_guard("staged")[0], 2)

    def test_index_with_conflict_link_or_submodule_is_blocked(self):
        for mode, stage in [("100644", "2"), ("120000", "0"), ("160000", "0")]:
            index = f"{mode} {'a' * 40} {stage}\tf\0".encode()
            with patch.object(inputs, "_git", return_value=index):
                self.assertEqual(self.run_guard("staged")[0], 2)
        self.mock.assert_not_called()

    def test_archive_metadata_and_updated_container_require_review(self):
        def bundle(note):
            with zipfile.ZipFile(self.root / "notes.zip", "w") as z:
                z.comment = synthetic_email().encode()
                info = zipfile.ZipInfo("note")
                info.comment = synthetic_email().encode()
                z.writestr(info, "ok")
                z.writestr("revision", note)

        bundle("one")
        code, doc = self.run_guard("files", "notes.zip")
        self.assertEqual(code, 1)
        self.assertEqual([f["item"] for f in doc["findings"]], [0, 1])
        bundle("two")
        _, other = self.run_guard("files", "notes.zip")
        self.assertEqual(other["inventory"][1]["sha256"], doc["inventory"][1]["sha256"])
        self.assertNotEqual(other["findings"][1]["id"], doc["findings"][1]["id"])

    def test_batch_boundaries_keep_detector_indexes_and_no_skips(self):
        (self.root / "second").write_text("synthetic-credential")
        (self.root / "third").write_text("Synthetic Reviewer")
        with patch.object(guard, "BATCH_ITEMS", 1):
            code, doc = self.run_guard("exports", self.root)
        self.assertEqual(code, 1)
        self.assertEqual(doc["skipped"], 0)
        self.assertEqual(
            [(f["item"], f["rule"]) for f in doc["findings"]],
            [(1, "gitleaks"), (2, "person")],
        )
        self.assertEqual(self.mock.call_count, 9)
        self.assertEqual(
            set(doc),
            {
                "status",
                "policy_sha256",
                "manifest_sha256",
                "inventory",
                "findings",
                "unresolved",
                "skipped",
            },
        )
        for item in doc["inventory"]:
            self.assertEqual(
                set(item),
                {
                    "id",
                    "path_id",
                    "scope",
                    "mode",
                    "bytes",
                    "type",
                    "git_id",
                    "sha256",
                    "parent",
                },
            )
        for finding in doc["findings"]:
            self.assertEqual(set(finding), {"id", "item", "rule", "reviewed"})

    def test_local_patterns_and_decoding(self):
        samples = {
            "email": synthetic_email(),
            "id": "000-00-0000",
            "identity": '"tenant_id": "example"',
            "phone": "(555) 555-0100",
            "address": "123 Synthetic Street",
            "private-network": "example.internal",
            "machine": "C:" + r"\Users\synthetic",
            "credential-url": "https://example.invalid/?" + "api_key=synthetic",
            "credential": "gh" + "p_" + "x" * 36,
        }
        for rule, sample in samples.items():
            with self.subTest(rule=rule):
                self.source.write_bytes(sample.encode("utf-16"))
                code, doc = self.run_guard("files", self.source.name)
                self.assertEqual(code, 1)
                self.assertIn(rule, [f["rule"] for f in doc["findings"]])
        for transform in [
            lambda s: s.encode().hex(),
            lambda s: s.replace("@", "&#64;"),
            lambda s: base64.b64encode(("line\n" + s).encode()).decode(),
        ]:
            self.source.write_text(transform(synthetic_email()))
            self.assertEqual(self.run_guard("files", self.source.name)[0], 1)

    def test_repeat_paths_unresolved_pointers_and_shallow_history_block(self):
        self.assertEqual(self.run_guard("files", "new.txt", "./new.txt")[0], 2)
        self.source.write_text("version https://git-lfs.github.com/spec/v1\n")
        self.assertEqual(self.run_guard("files", "new.txt")[0], 2)
        with patch.object(inputs, "_git", return_value=b"true\n"):
            self.assertEqual(self.run_guard("outgoing", "a" * 40, "b" * 40)[0], 2)
        self.mock.assert_not_called()
