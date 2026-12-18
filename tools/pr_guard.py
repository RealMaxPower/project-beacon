"""Local pre-publication checks. See docs/pr-guard.md for policy and exit codes."""

from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import html
import json
import os
import re
import subprocess
import sys
import tempfile
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from urllib.parse import unquote

if __package__:
    from . import pr_inputs as inputs
else:
    import pr_inputs as inputs

Incomplete = inputs.Incomplete
GITLEAKS_VERSION = "8.30.0"
HASH = re.compile("[0-9a-f]{64}")
BATCH_BYTES = 8 * 1024**2
BATCH_ITEMS = 512
# Contextual review is still necessary. In particular, no domain, comment or
# test marker exempts an entire line from inspection.
PATTERNS = {
    "email": r"[\w.+%-]{1,64}@[\w.-]{1,190}\.[a-z]{2,63}\b",
    "phone": r"(?<!\w)(?:\+\d{1,3}[ .-]?)?(?:\([2-9]\d\d\) ?|[2-9]\d\d[ .-])\d{3}[ .-]\d{4}\b|\+\d{10,15}\b",
    "address": r"\b\d{1,6} (?:[\w.'-]+ ){1,4}(?:street|road|avenue|drive|lane|blvd|avenida)\b",
    "id": r"\b\d{3}-\d{2}-\d{4}\b|(?<!\w)(?:\d[ -]?){12,18}\d(?!\w)",
    "machine": r"(?:/(?:home|users|private/var/folders|var/folders)/|[a-z]:[\\/](?:users|documents and settings)[\\/])[^\s/\\]+",
    "private-network": r"\b(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01]))(?:\.\d{1,3}){2}\b|\b[\w-]+\.(?:internal|lan)\b",
    "identity": r"""\b(?:username|tenant[_-]?id|account[_-]?id|device[_-]?id|passport|latitude|longitude|gpslatitude|gpslongitude)["']?\s*[:=]\s*["']?[\w.-]{3,}""",
    "credential-url": r"\b[\w+.-]+://[^\s/@]{1,256}@|[?&](?:token|secret|password|api[_-]?key|access_token|signature)=[^\s&]{4,}",
    "credential": r"(?<!\w)(?:sk-[\w-]{20,}|gh[pousr]_[\w-]{20,}|bearer\s+[\w./+=-]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY-----)",
}
RULES = {name: re.compile(pattern, re.I) for name, pattern in PATTERNS.items()}
ENCODED = re.compile(r"(?<![\w+/-])[a-zA-Z0-9_+/-]{12,}={0,2}(?![\w+/-])")
ESCAPE = re.compile(r"\\(?:u([0-9a-fA-F]{4})|x([0-9a-fA-F]{2}))")
REASONS = {"synthetic", "false-positive", "public-attribution", "manual-binary"}


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fingerprint(*parts: object) -> str:
    return digest(json.dumps(parts, ensure_ascii=True, separators=(",", ":")).encode())


def decoded(text: str) -> Iterator[str]:
    """Keep the raw form and supplement it with common text encodings."""
    current = text
    for _ in range(3):
        normalized = unicodedata.normalize("NFKC", html.unescape(unquote(current)))
        normalized = ESCAPE.sub(lambda m: chr(int(m[1] or m[2], 16)), normalized)
        normalized = normalized.encode("utf-16", "surrogatepass").decode(
            "utf-16", "replace"
        )
        normalized = normalized.replace(r"\/", "/").replace("\\\\", "\\")
        if normalized == current:
            break
        yield normalized
        current = normalized
    for match in ENCODED.finditer(current):
        token = match[0]
        for encoding in ("hex", "base64"):
            try:
                if encoding == "hex":
                    raw = bytes.fromhex(token)
                else:
                    raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
                value = raw.decode("utf-8")
            except (ValueError, binascii.Error):
                continue
            if all(c.isprintable() or c in "\r\n\t" for c in value):
                yield value


def inspection_text(item: inputs.Item, kind: str) -> tuple[str, bool]:
    lines = list(item.names)
    if item.metadata:
        lines.append(item.metadata)
    binary = False
    if kind == "file":
        try:
            encoding = (
                "utf-16"
                if item.data.startswith((b"\xff\xfe", b"\xfe\xff"))
                else "utf-8"
            )
            text = item.data.decode(encoding)
            if "\x00" in text:
                binary = True
        except UnicodeError:
            binary = True
        if binary:
            # Extract printable strings as an additional check. A reviewer must
            # still examine the original binary and metadata before clearance.
            lines.extend(
                x.decode("ascii") for x in re.findall(rb"[ -~]{6,}", item.data)
            )
        else:
            lines.append(text)
    raw = "\n".join(lines)
    return "\n".join((raw, *decoded(raw))), binary


@dataclass(frozen=True)
class Review:
    reason: str
    reviewer: str
    expires: str

    def valid(self, rule: str) -> bool:
        return (
            self.reason in REASONS
            and (self.reason == "manual-binary") == (rule == "binary-review")
            and bool(re.fullmatch(r"[a-zA-Z0-9_-]{1,32}", self.reviewer))
            and date.fromisoformat(self.expires) >= date.today()
        )


def policy_at(path: Path, protected: list[Path]) -> tuple[dict, str]:
    def external(p: Path) -> Path:
        real = p.resolve(strict=True)
        if (
            any(real.is_relative_to(folder) for folder in protected)
            or not real.is_file()
        ):
            raise Incomplete("untrusted-policy-location")
        return real

    raw = external(path).read_bytes()
    policy = json.loads(raw)
    if set(policy) != {"gitleaks", "entities", "reviews"}:
        raise Incomplete("policy-keys")
    for name in ("gitleaks", "entities"):
        tool = policy[name]
        file = Path(tool["path"])
        if not file.is_absolute():
            raise Incomplete("absolute-detector-path-required")
        file = external(file)
        with file.open("rb") as f:
            actual = hashlib.file_digest(f, "sha256").hexdigest()
        if actual != tool["sha256"] or not os.access(file, os.X_OK):
            raise Incomplete("detector-pin")
        tool["path"] = file
    for key, value in policy["reviews"].items():
        if not HASH.fullmatch(key):
            raise Incomplete("review-key")
        policy["reviews"][key] = Review(**value)
    return policy, digest(raw)


def run_detector(
    program: Path, args: list[str], cwd: Path, payload: bytes | None = None
) -> tuple[int, bytes]:
    # No inherited credentials or scanner configuration. A scanner may print
    # the matched secret even on errors. Never forward its output to the caller.
    env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR") if k in os.environ}
    env.update(HOME=str(cwd), TMPDIR=str(cwd), PATH=os.defpath)
    process = subprocess.run(
        [str(program), *args],
        cwd=cwd,
        env=env,
        input=payload or b"",
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=240,
    )
    if process.stderr:
        raise Incomplete("detector-diagnostic")
    return process.returncode, process.stdout


def external_checks(
    policy: dict, work: Path, docs: list[str]
) -> Iterator[tuple[int, str]]:
    """Send only neutral numbered copies to the scanners, with live controls."""
    gitleaks = policy["gitleaks"]["path"]
    code, version = run_detector(gitleaks, ["version"], work)
    if code or version.decode().strip() != GITLEAKS_VERSION:
        raise Incomplete("gitleaks-version")
    clean = "The quick brown fox jumps over the lazy dog."
    probe = "test_token = gh" + "p_" + hashlib.sha256(clean.encode()).hexdigest()[:36]
    scan = work / "scan"
    scan.mkdir(mode=0o700)
    files = {}
    for n, text in enumerate([*docs, clean, probe]):
        path = scan / f"{n}.txt"
        path.write_bytes(text.encode("utf-8", "replace"))
        files[path.name] = n
    code, result = run_detector(
        gitleaks,
        [
            "dir",
            "--no-banner",
            "--no-color",
            "--log-level",
            "error",
            "--redact=100",
            "--ignore-gitleaks-allow",
            "--report-format",
            "json",
            "--report-path",
            "-",
            "--exit-code",
            "23",
            "scan",
        ],
        work,
    )
    if code != 23:
        raise Incomplete("gitleaks-control")
    matches = {files[Path(entry["File"]).name] for entry in json.loads(result)}
    if len(docs) + 1 not in matches or len(docs) in matches:
        raise Incomplete("gitleaks-control")
    matches.remove(len(docs) + 1)
    for n in sorted(matches):
        yield n, "gitleaks"

    payload = json.dumps(
        [*docs, clean, "My name is Jane Smith."], ensure_ascii=True
    ).encode()
    code, result = run_detector(policy["entities"]["path"], [], work, payload)
    if code:
        raise Incomplete("entity-detector")
    flags = json.loads(result)
    if (
        not isinstance(flags, list)
        or len(flags) != len(docs) + 2
        or not all(type(flag) is bool for flag in flags)
        or flags[-2:] != [False, True]
    ):
        raise Incomplete("entity-control")
    for n, flag in enumerate(flags[:-2]):
        if flag:
            yield n, "person"


def scan(source: Iterator[inputs.Item], policy: dict, policy_hash: str) -> dict:
    inventory, docs, problems = [], [], []

    def flush() -> None:
        offset = len(inventory) - len(docs)
        with tempfile.TemporaryDirectory(prefix="beacon-guard-") as scratch:
            for index, rule in external_checks(policy, Path(scratch), docs):
                problems.append((offset + index, rule))
        docs.clear()

    batch_size = 0
    for item, kind in inputs.expand(source):
        text, binary = inspection_text(item, kind)
        batch_size += len(text.encode())
        n = len(inventory)
        docs.append(text)
        blob = digest(item.data)
        path_key = fingerprint(*item.names)
        key = fingerprint(item.scope, path_key, item.mode, blob, item.parent)
        inventory.append(
            {
                "id": key,
                "scope": item.scope,
                "path_id": path_key,
                "type": "binary" if binary else kind,
                "mode": oct(item.mode),
                "bytes": len(item.data),
                "sha256": blob,
                "git_id": item.oid,
                "parent": item.parent,
            }
        )
        if binary:
            problems.append((n, "binary-review"))
        problems.extend((n, name) for name, rule in RULES.items() if rule.search(text))
        if len(docs) >= BATCH_ITEMS or batch_size >= BATCH_BYTES:
            flush()
            batch_size = 0
    if docs:
        flush()
    findings = []
    for n, rule in sorted(problems):
        key = fingerprint(inventory[n]["id"], rule)
        review = policy["reviews"].get(key)
        findings.append(
            {
                "id": key,
                "item": n,
                "rule": rule,
                "reviewed": review is not None and review.valid(rule),
            }
        )
    unresolved = sum(not f["reviewed"] for f in findings)
    return {
        "status": "review" if unresolved else "clear",
        "policy_sha256": policy_hash,
        "manifest_sha256": fingerprint(inventory),
        "inventory": inventory,
        "findings": findings,
        "unresolved": unresolved,
        "skipped": 0,
    }


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Incomplete("arguments")


def main(argv: list[str] | None = None, *, root: Path | None = None) -> int:
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--policy", required=True, type=Path)
    parser.add_argument("scope", choices=("files", "exports", "staged", "outgoing"))
    parser.add_argument(
        "paths", nargs="*", help="relative files, export root, or base and tip SHAs"
    )
    try:
        args = parser.parse_args(argv)
        root = (root or Path.cwd()).resolve()
        if not (root / ".git").exists() and any(
            (p / ".git").exists() for p in root.parents
        ):
            raise Incomplete("use-checkout-root")
        protected = [root]
        match args.scope, args.paths:
            case "files", [_, *_]:
                source = inputs.files(root, args.paths)
            case "exports", [directory]:
                folder = Path(directory).absolute()
                protected.append(folder.resolve())
                source = inputs.exports(folder)
            case "staged", []:
                source = inputs.staged(root)
            case "outgoing", [base, tip]:
                source = inputs.outgoing(root, base, tip)
            case _:
                raise Incomplete("arguments")
        policy, key = policy_at(args.policy, protected)
        result = scan(source, policy, key)
        print(json.dumps(result, sort_keys=True))
        return int(result["unresolved"] > 0)
    except Incomplete as exc:
        reason = str(exc)
    except Exception:
        # Git, parsers and detectors can include private data in exceptions.
        reason = "input-or-detector-error"
    print(json.dumps({"status": "incomplete", "reason": reason}))
    return 2


if __name__ == "__main__":
    sys.exit(main())
