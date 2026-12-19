"""Bounded inputs for pr_guard. Never check out a blob or extract an archive."""

from __future__ import annotations

import gzip
import hashlib
import io
import os
import re
import stat
import subprocess
import tarfile
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path, PureWindowsPath

MAX_FILE = 8 * 1024**2
MAX_BYTES = 192 * 1024**2
MAX_ITEMS = 20_000
MAX_DEPTH = 3
MAX_TAR = 32 * 1024**2


class Incomplete(Exception):
    """A fixed diagnostic code. Never pass through an exception or input text."""


@dataclass(frozen=True)
class Item:
    scope: str
    names: tuple[str, ...]
    mode: int
    data: bytes
    oid: str = ""
    parent: str = ""
    metadata: str = ""


def _disk(path: Path, name: str, scope: str) -> Item:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or not info.st_mode & 0o444:
        raise Incomplete("unreadable-or-special-file")
    with path.open("rb") as f:
        if not os.path.samestat(info, os.fstat(f.fileno())):
            raise Incomplete("changed-input")
        data = f.read(MAX_FILE + 1)
    if len(data) > MAX_FILE or len(data) != info.st_size:
        raise Incomplete("file-limit-or-changed-input")
    return Item(scope, (name,), info.st_mode, data)


def _no_links(path: Path) -> None:
    for part in (*reversed(path.parents), path):
        if part.is_symlink() or part.name.lower() == ".git":
            raise Incomplete("link-or-git-directory")


def files(root: Path, names: list[str]) -> Iterator[Item]:
    for name in names:
        p = Path(name)
        if p.anchor or ".." in p.parts:
            raise Incomplete("unsafe-path")
        _no_links(root / p)
        yield _disk(root / p, p.as_posix(), "file")


def exports(folder: Path, prefix: str = "") -> Iterator[Item]:
    _no_links(folder)
    for path in sorted(folder.iterdir()):
        name = prefix + path.name
        if path.is_symlink() or path.name.lower() == ".git":
            raise Incomplete("link-or-git-directory")
        if path.is_dir():
            yield from exports(path, name + "/")
        else:
            yield _disk(path, name, "export")


def _git(root: Path, *args: str, data: bytes = b"") -> bytes:
    # No checkout, filters, replacement objects, optional index lock or lazy fetch.
    env = {k: os.environ[k] for k in ("PATH", "SystemRoot") if k in os.environ}
    env.update(
        GIT_OPTIONAL_LOCKS="0",
        GIT_NO_REPLACE_OBJECTS="1",
        GIT_NO_LAZY_FETCH="1",
        GIT_TERMINAL_PROMPT="0",
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
    )
    p = subprocess.run(
        ["git", "-c", "core.fsmonitor=false", *args],
        cwd=root,
        env=env,
        input=data,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=90,
    )
    if p.returncode:
        raise Incomplete("git-read-failed")
    return p.stdout


def _blobs(root: Path, records: list[tuple[str, str, int, str]]) -> Iterator[Item]:
    # One size-checked batch per group. Object names come from Git's plumbing.
    wanted = b"".join(oid.encode("ascii") + b"\n" for _, _, _, oid in records)
    headers = _git(root, "cat-file", "--batch-check", data=wanted).splitlines()
    sizes = []
    for header, (_, _, _, oid) in zip(headers, records, strict=True):
        actual, kind, size = header.split()
        if actual.decode() != oid or kind != b"blob" or not 0 <= int(size) <= MAX_FILE:
            raise Incomplete("invalid-or-large-blob")
        sizes.append(int(size))
    if sum(sizes) > MAX_BYTES:
        raise Incomplete("size-limit")
    stream = io.BytesIO(_git(root, "cat-file", "--batch", data=wanted))
    for record, size, header in zip(records, sizes, headers, strict=True):
        scope, name, mode, oid = record
        if stream.readline() != header + b"\n":
            raise Incomplete("blob-header")
        body = stream.read(size)
        if len(body) != size or stream.read(1) != b"\n":
            raise Incomplete("short-blob")
        yield Item(scope, (name,), mode, body, oid)
    if stream.read(1):
        raise Incomplete("extra-blob")


def _entries(listing: bytes, scope: str) -> Iterator[tuple[str, str, int, str]]:
    for line in listing.removesuffix(b"\0").split(b"\0") if listing else ():
        fields, name = line.split(b"\t", 1)
        mode, middle, last = fields.split()
        if mode not in (b"100644", b"100755"):
            raise Incomplete("git-link-or-submodule")
        if middle == b"blob":
            oid = last
        elif last == b"0":
            oid = middle
        else:
            raise Incomplete("unmerged-index")
        yield scope, name.decode(), int(mode, 8), oid.decode("ascii")


def staged(root: Path) -> Iterator[Item]:
    args = ("ls-files", "--stage", "-z", "--full-name", "--", ":/")
    listing = _git(root, *args)
    entries = list(_entries(listing, "index"))
    if not entries or len(entries) > MAX_ITEMS:
        raise Incomplete("empty-or-large-index")
    yield from _blobs(root, entries)
    if listing != _git(root, *args):
        raise Incomplete("changed-index")


def outgoing(root: Path, base: str, tip: str) -> Iterator[Item]:
    if not all(re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", oid) for oid in (base, tip)):
        raise Incomplete("full-commit-ids-required")
    if _git(root, "rev-parse", "--is-shallow-repository").strip() != b"false":
        raise Incomplete("shallow-history")
    for oid in (base, tip):
        if _git(root, "cat-file", "-t", oid).strip() != b"commit":
            raise Incomplete("expected-commit")
    _git(root, "merge-base", "--is-ancestor", base, tip)
    commits = (
        _git(root, "rev-list", "--topo-order", f"{base}..{tip}").decode().splitlines()
    )
    if not commits or commits[0] != tip:
        raise Incomplete("empty-or-invalid-range")
    # A final diff misses files added and removed in intermediate commits.
    # Visit the tip first, then each distinct historical path/mode/blob.
    seen = set()
    for commit in commits:
        if int(_git(root, "cat-file", "-s", commit)) > MAX_FILE:
            raise Incomplete("commit-limit")
        yield Item(
            "commit", ("commit",), 0, _git(root, "cat-file", "commit", commit), commit
        )
        listing = _git(root, "ls-tree", "-rz", "--full-tree", commit)
        records = []
        for entry in _entries(listing, "tip" if commit == tip else "history"):
            if entry[1:] not in seen:
                seen.add(entry[1:])
                records.append(entry)
        if len(seen) > MAX_ITEMS:
            raise Incomplete("item-limit")
        if records:
            yield from _blobs(root, records)


def _safe_name(name: str) -> None:
    if (
        not name
        or "\0" in name
        or "\\" in name
        or PureWindowsPath(name).anchor
        or ".." in name.split("/")
    ):
        raise Incomplete("unsafe-archive-path")


def _children(item: Item, kind: str) -> Iterator[Item]:
    stream = io.BytesIO(item.data)
    if kind == "zip":
        with zipfile.ZipFile(stream) as z:
            if len(z.infolist()) > MAX_ITEMS:
                raise Incomplete("item-limit")
            for entry in z.infolist():
                _safe_name(entry.orig_filename)
                mode = entry.external_attr >> 16
                if (
                    stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR)
                    or entry.flag_bits & 1
                    or entry.file_size > MAX_FILE
                ):
                    raise Incomplete("unsafe-zip-member")
                if entry.is_dir() and entry.file_size:
                    raise Incomplete("invalid-directory")
                meta = entry.comment.decode("utf-8", "replace")
                yield Item(
                    "member",
                    (*item.names, entry.filename),
                    mode,
                    z.read(entry),
                    metadata=meta,
                )
    else:
        # Bound decompression before tarfile parses extended headers and padding.
        if item.data.startswith(b"\x1f\x8b"):
            with gzip.GzipFile(fileobj=stream) as compressed:
                raw = compressed.read(MAX_TAR + 1)
            if len(raw) > MAX_TAR:
                raise Incomplete("tar-limit")
            stream = io.BytesIO(raw)
        with tarfile.open(fileobj=stream, mode="r:") as tar:
            for entry in tar:
                _safe_name(entry.name)
                meta = "\n".join(
                    [
                        entry.uname,
                        entry.gname,
                        *entry.pax_headers.keys(),
                        *entry.pax_headers.values(),
                    ]
                )
                if entry.isdir() and entry.size == 0:
                    yield Item(
                        "member",
                        (*item.names, entry.name + "/"),
                        entry.mode,
                        b"",
                        metadata=meta,
                    )
                    continue
                if (
                    not entry.isfile()
                    or not 0 <= entry.size <= MAX_FILE
                    or entry.issparse()
                ):
                    raise Incomplete("unsafe-tar-member")
                member = tar.extractfile(entry)
                if member is None:
                    raise Incomplete("unreadable-member")
                with member:
                    yield Item(
                        "member",
                        (*item.names, entry.name),
                        entry.mode,
                        member.read(),
                        metadata=meta,
                    )


def kind_of(item: Item) -> str:
    name = item.names[-1].lower()
    if item.scope == "member" and name.endswith("/"):
        return "directory"
    if name.endswith((".zip", ".whl", ".jar")) or item.data.startswith(
        (b"PK\x03\x04", b"PK\x05\x06")
    ):
        return "zip"
    if (
        name.endswith((".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tar.xz"))
        or item.data[257:262] == b"ustar"
        or item.data.startswith(b"\x1f\x8b")
    ):
        return "tar"
    if item.data.startswith(b"version https://git-lfs.github.com/spec/"):
        raise Incomplete("unresolved-lfs")
    return "file"


def expand(source: Iterator[Item]) -> Iterator[tuple[Item, str]]:
    """Apply one shared budget to the entire scope, including nested archives."""
    size = 0
    seen = set()

    def visit(item: Item) -> Iterator[tuple[Item, str]]:
        nonlocal size
        revision = (item.oid, item.mode) if item.scope in ("history", "commit") else ()
        key = (item.scope, item.names, item.parent, revision)
        if key in seen:
            raise Incomplete("duplicate-input")
        seen.add(key)
        size += len(item.data)
        if len(seen) > MAX_ITEMS or size > MAX_BYTES or len(item.data) > MAX_FILE:
            raise Incomplete("input-limit")
        kind = kind_of(item)
        if kind == "zip":
            with zipfile.ZipFile(io.BytesIO(item.data)) as z:
                item = replace(
                    item,
                    metadata=item.metadata
                    + "\n"
                    + z.comment.decode("utf-8", "replace"),
                )
        yield item, kind
        if kind in ("zip", "tar"):
            if len(item.names) > MAX_DEPTH:
                raise Incomplete("archive-depth")
            parent = hashlib.sha256(
                f"{item.scope}:{item.mode}:{item.parent}".encode() + item.data
            ).hexdigest()
            has_file = False
            for child in _children(item, kind):
                has_file |= not child.names[-1].endswith("/")
                yield from visit(replace(child, parent=parent))
            if not has_file:
                raise Incomplete("empty-archive")

    for entry in source:
        yield from visit(entry)
    if not seen:
        raise Incomplete("empty-input")
