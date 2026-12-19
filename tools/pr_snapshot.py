"""Read the proposed tree without touching the source index or running filters."""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from pathlib import Path

if __package__:
    from . import pr_guard as guard
else:
    import pr_guard as guard

inputs = guard.inputs
git = inputs._git
Incomplete = inputs.Incomplete


def require(condition, code: str) -> None:
    if not condition:
        raise Incomplete(code)


def index(root: Path) -> dict:
    raw = git(root, "ls-files", "--stage", "-z")
    return {name: (mode, oid) for _, name, mode, oid in inputs._entries(raw, "index")}


def tree(root: Path, sha: str) -> dict:
    raw = git(root, "ls-tree", "-rz", "--full-tree", sha)
    return {name: (mode, oid) for _, name, mode, oid in inputs._entries(raw, "tip")}


def clean_name(name: str) -> None:
    path = Path(name)
    require(
        name
        and not path.anchor
        and ".." not in path.parts
        and name == path.as_posix()
        and "\\" not in name
        and all(p.lower() != ".git" for p in path.parts),
        "invalid-path",
    )


def validate_history(root, base, tip):
    for sha in (base, tip):
        require(
            re.fullmatch("[a-f0-9]{40}", sha)
            and git(root, "cat-file", "-t", sha) == b"commit\n",
            "full-commit-required",
        )
    if base == tip:
        return []
    git(root, "merge-base", "--is-ancestor", base, tip)
    commits = git(root, "rev-list", "--reverse", f"{base}..{tip}").decode().splitlines()
    parent = base
    for commit in commits:
        raw = git(root, "cat-file", "commit", commit)
        header, _, message = raw.partition(b"\n\n")
        require(
            re.findall(rb"^parent (.+)$", header, re.M) == [parent.encode()],
            "unexpected-parent",
        )
        author = re.search(rb"^author (.+ <[^>]+>) ", header, re.M)
        require(
            author and b"Signed-off-by: " + author[1] in message.splitlines(),
            "missing-signoff",
        )
        parent = commit
    require(parent == tip, "range")
    return commits


@dataclass
class Snapshot:
    base: str
    head: str
    manifest: dict
    changes: dict
    inputs: dict

    @classmethod
    def read(cls, root, args):
        require(
            (root / ".git").is_dir() and not (root / ".git").is_symlink(),
            "standalone-checkout-required",
        )
        require(
            not any(
                os.environ.get(k)
                for k in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE")
            ),
            "git-override",
        )
        for name in (
            "MERGE_HEAD",
            "CHERRY_PICK_HEAD",
            "REVERT_HEAD",
            "rebase-merge",
            "rebase-apply",
            "sequencer",
            "index.lock",
            "info/grafts",
            "objects/info/alternates",
        ):
            require(
                not (root / ".git" / name).exists(), "unfinished-or-dependent-checkout"
            )
        require(
            git(root, "rev-parse", "--is-shallow-repository") == b"false\n",
            "shallow-history",
        )
        branch = git(root, "symbolic-ref", "--short", "HEAD").decode().strip()
        require(
            re.fullmatch(r"[\w.-]+/[\w.-]+:[\w./-]+", args.destination)
            and args.destination.split(":")[1] == branch,
            "destination",
        )
        head = git(root, "rev-parse", "HEAD").decode().strip()
        committed = args.mode == "committed"
        require(
            (committed and head == args.tip != args.base)
            or (not committed and head == args.base and args.tip is None),
            "wrong-head",
        )
        commits = validate_history(root, args.base, head)
        base = tree(root, args.base)
        current = tree(root, head) if committed else base
        staged = index(root)
        extras = git(root, "ls-files", "--others", "--exclude-standard", "-z")
        names = (
            set(staged)
            | set(current)
            | {os.fsdecode(x) for x in extras.split(b"\0") if x}
        )
        actual, changes = {}, {}
        # Compare bytes even for assume-unchanged files. Missing tracked files
        # represent deletions. No checkout filters or Git stat cache are trusted.
        for name in sorted(names):
            clean_name(name)
            path = root / name
            inputs._no_links(path)
            if not path.exists():
                continue
            (item,) = inputs.files(root, [name])
            mode = 0o100755 if item.mode & 0o111 else 0o100644
            oid = hashlib.sha1(
                b"blob %d\0" % len(item.data) + item.data, usedforsecurity=False
            ).hexdigest()
            actual[name] = mode, oid
            if actual[name] != current.get(name):
                changes[name] = item.data
        require(staged == actual or (not committed and staged == base), "mixed-index")
        require(not committed or actual == current, "dirty-tip")
        changed = {p for p in set(base) | set(actual) if base.get(p) != actual.get(p)}
        require(
            changed and len(args.paths) == len(changed) and set(args.paths) == changed,
            "path-list",
        )
        # Include intermediate changes even when they disappear in the net diff.
        objects = b""
        if committed:
            for commit in commits:
                touched = git(
                    root,
                    "diff-tree",
                    "--no-commit-id",
                    "--no-renames",
                    "-r",
                    "-z",
                    "--name-only",
                    commit,
                )
                require(
                    {os.fsdecode(p) for p in touched.split(b"\0") if p} <= changed,
                    "unlisted-history",
                )
            objects = git(
                root,
                "rev-list",
                "--objects",
                "--no-object-names",
                f"{args.base}..{head}",
            )
            git(
                root,
                "diff",
                "--no-ext-diff",
                "--no-textconv",
                "--check",
                args.base,
                head,
            )
        tags = git(root, "show-ref", "--tags", "--dereference")
        identity = dict(
            mode=args.mode,
            base=args.base,
            head=head,
            tree=guard.fingerprint(sorted(actual.items())),
            index=guard.fingerprint(sorted(staged.items())),
            tags=guard.digest(tags),
            destination=guard.fingerprint(args.destination),
            paths=guard.fingerprint(sorted(changed)),
            file_count=len(actual),
            changed_count=len(changed),
            history=guard.digest(objects),
            objects=len(objects.splitlines()),
            commits=commits,
        )
        return cls(args.base, head, actual, changes, identity)

    def materialize(self, root: Path, copy: Path):
        # Transfer local history, including tags, into an independent object
        # store. No shared hardlinks, remotes, Git hooks or checkout filters.
        copy.mkdir()
        git(copy, "init", "--quiet", "--template=")
        git(
            copy,
            "-c",
            "protocol.allow=never",
            "-c",
            "protocol.file.allow=always",
            "fetch",
            "--quiet",
            "--no-recurse-submodules",
            "--no-tags",
            "--",
            str(root),
            self.head,
            "refs/tags/*:refs/tags/*",
        )
        git(copy, "update-ref", "HEAD", self.head)
        require(
            guard.digest(git(copy, "show-ref", "--tags", "--dereference"))
            == self.inputs["tags"],
            "tag-copy",
        )
        for name, data in self.changes.items():
            require(
                git(copy, "hash-object", "-w", "--stdin", data=data).decode().strip()
                == self.manifest[name][1],
                "blob-copy",
            )
        listing = b"".join(
            f"{mode:o} {oid}\t{name}\0".encode()
            for name, (mode, oid) in self.manifest.items()
        )
        git(copy, "update-index", "-z", "--index-info", data=listing)
        require(index(copy) == self.manifest, "index-copy")
        for item in inputs.staged(copy):
            path = copy / item.names[0]
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as out:
                out.write(item.data)
            path.chmod(item.mode & 0o777)
        git(
            copy,
            "diff",
            "--cached",
            "--no-ext-diff",
            "--no-textconv",
            "--check",
            self.base,
        )

    def check_copy(self, copy):
        require(
            index(copy) == self.manifest
            and git(copy, "rev-parse", "HEAD").strip().decode() == self.head,
            "copy-changed",
        )
        require(
            not git(copy, "ls-files", "--others", "--exclude-standard", "-z"),
            "unexpected-output",
        )
        for item in inputs.staged(copy):
            (disk,) = inputs.files(copy, list(item.names))
            require(disk.data == item.data and disk.mode == item.mode, "copy-changed")
