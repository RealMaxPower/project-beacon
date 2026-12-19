"""Run or independently recheck Beacon's local PR checks. See CONTRIBUTING.md."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

if __package__:
    from .pr_snapshot import Incomplete, Snapshot, guard, inputs, require
    from .pr_suites import Suite
else:
    from pr_snapshot import Incomplete, Snapshot, guard, inputs, require
    from pr_suites import Suite


def parse(argv):
    parser = guard.Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("mode", choices=("candidate", "committed"))
    parser.add_argument("--base", required=True)
    parser.add_argument("--tip")
    parser.add_argument("--destination", required=True, help="owner/repository:branch")
    for option in ("policy", "proposal", "work"):
        parser.add_argument("--" + option, type=Path, required=True)
    parser.add_argument("--focus", action="append", default=[])
    parser.add_argument(
        "--verify", help="expected SHA-256 of a completed local receipt"
    )
    parser.add_argument(
        "--reviews", type=Path, help="additional scoped reviews for generated data"
    )
    parser.add_argument(
        "paths", nargs="+", help="complete changed path list, relative to checkout"
    )
    args = parser.parse_args(argv)
    require(all(re.fullmatch(r"tests\.test_\w+", name) for name in args.focus), "focus")
    require(not args.reviews or args.verify, "reviews-require-receipt")
    return args


def external(path, root):
    absolute = path.absolute()
    inputs._no_links(absolute)
    resolved = absolute.resolve()
    require(not resolved.is_relative_to(root), "external-path-required")
    return resolved


def environment(scratch: Path):
    paths = [Path(sys.executable).parent]
    for name in ("python3.11", "python3.12", "python3.13", "git", "node", "npm"):
        path = shutil.which(name)
        require(path and Path(path).is_absolute(), "missing-tool")
        paths.append(Path(path).parent)
    env = dict(
        PATH=os.pathsep.join(
            map(str, dict.fromkeys([*paths, "/usr/bin", "/bin", "/usr/sbin", "/sbin"]))
        ),
        HOME=str(scratch),
        TMPDIR=str(scratch),
        LANG="en_US.UTF-8",
        PYTHONNOUSERSITE="1",
        PYTHONDONTWRITEBYTECODE="1",
        PIP_NO_INDEX="1",
        PIP_DISABLE_PIP_VERSION_CHECK="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_TERMINAL_PROMPT="0",
        GIT_ALLOW_PROTOCOL="file",
        npm_config_offline="true",
        npm_config_logs_max="0",
        npm_config_cache=os.environ.get("npm_config_cache", str(Path.home() / ".npm")),
        PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD="1",
        PLAYWRIGHT_BROWSERS_PATH=os.environ.get(
            "PLAYWRIGHT_BROWSERS_PATH",
            str(
                Path.home()
                / (
                    "Library/Caches/ms-playwright"
                    if sys.platform == "darwin"
                    else ".cache/ms-playwright"
                )
            ),
        ),
    )
    return env


def file_digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def bindings(root, args, snapshot):
    policy, pin = guard.policy_at(args.policy, [root, args.work])
    proposal = inputs._disk(args.proposal, "proposal.txt", "proposal")
    require(proposal.data.strip(), "empty-proposal")
    scripts = {p.name: file_digest(p) for p in Path(__file__).parent.glob("pr_*.py")}
    executables = [
        sys.executable,
        *(
            shutil.which(k)
            for k in ("python3.11", "python3.12", "python3.13", "git", "node", "npm")
        ),
    ]
    require(all(executables), "missing-tool")
    pins = [file_digest(Path(p)) for p in executables]
    binding = dict(
        snapshot.inputs,
        proposal=guard.digest(proposal.data),
        policy=pin,
        tools=guard.fingerprint(sorted(scripts.items()), pins),
        focus=guard.fingerprint(args.focus),
    )
    return binding, policy, proposal


def before(copy, args, snapshot, proposal):
    yield "source", inputs.staged(copy)
    patch = inputs._git(
        copy,
        "diff",
        "--cached",
        "--no-textconv",
        "--no-ext-diff",
        "--binary",
        "--full-index",
        args.base,
    )
    yield (
        "message",
        iter(
            [
                proposal,
                inputs.Item(
                    "destination", ("destination",), 0, args.destination.encode()
                ),
                inputs.Item("patch", ("change.patch",), 0, patch),
            ]
        ),
    )
    if args.mode == "committed":
        yield "outgoing", inputs.outgoing(copy, args.base, snapshot.head)


def generated(folder):
    names = {
        "site",
        "packages",
        "controls",
        "source-controls",
        "logs",
        "installed",
        "runtime",
    }
    require(set(p.name for p in folder.iterdir()) == names, "missing-output")
    for name in sorted(names):
        yield name, inputs.exports(folder / name, name + "/")


def scan(groups, policy, work, pin, *, save=True):
    summaries = {}
    for name, items in groups:
        report = guard.scan(items, policy, pin)
        require(report["inventory"] and not report["skipped"], "scan-incomplete")
        if save:
            write_new(work / (name + ".json"), report)
        summaries[name] = dict(
            items=len(report["inventory"]),
            manifest=report["manifest_sha256"],
            unresolved=report["unresolved"],
            findings=len(report["findings"]),
        )
    return summaries


def write_new(path: Path, value):
    with path.open("x", encoding="utf-8") as f:
        json.dump(value, f, sort_keys=True, indent=2)
        f.write("\n")


def require_same(previous, current):
    require(previous == current, "inputs-changed")


def check_review(path, policy):
    if not path:
        return None
    data = path.read_bytes()
    for key, review in json.loads(data)["reviews"].items():
        require(
            guard.HASH.fullmatch(key) and key not in policy["reviews"], "review-key"
        )
        policy["reviews"][key] = guard.Review(**review)
    return guard.digest(data)


def run(root, args):
    for key in ("work", "policy", "proposal", "reviews"):
        if path := getattr(args, key):
            setattr(args, key, external(path, root))
    work = args.work
    if not args.verify:
        work.mkdir(mode=0o700)
    require(
        work.is_dir()
        and work.stat().st_uid == os.getuid()
        and not work.stat().st_mode & 0o077,
        "private-work",
    )
    snapshot = Snapshot.read(root, args)
    binding, policy, proposal = bindings(root, args, snapshot)
    receipt = work / "receipt.json"
    outputs = work / "generated"
    if args.verify:
        raw = inputs._disk(receipt, "receipt.json", "receipt").data
        require(guard.digest(raw) == args.verify, "receipt-digest")
        record = json.loads(raw)
        require_same(record["inputs"], binding)
        require(record["complete"] is True, "incomplete-receipt")
    with tempfile.TemporaryDirectory(dir=work, prefix="private-") as tmp:
        scratch = Path(tmp)
        copy = scratch / "checkout"
        snapshot.materialize(root, copy)
        pre = scan(
            before(copy, args, snapshot, proposal),
            policy,
            work,
            binding["policy"],
            save=not args.verify,
        )
        if any(s["unresolved"] for s in pre.values()):
            return {"status": "review", "stage": "source"}
        if args.verify:
            require_same(pre, record["pre"])
            reviews = check_review(args.reviews, policy)
        else:
            reviews = None
            snapshot.check_copy(copy)
            require_same(binding, bindings(root, args, Snapshot.read(root, args))[0])
            (scratch / ".pydistutils.cfg").write_text(
                "[sdist]\nowner = root\ngroup = "
                + ("wheel" if sys.platform == "darwin" else "root")
                + "\n"
            )
            suite = Suite(scratch, outputs, copy, environment(scratch))
            try:
                results = suite.execute(args.focus, snapshot)
                snapshot.check_copy(copy)
            except Exception:
                # Never return a usable receipt on a failed stage. Scan even
                # partial outputs before leaving them in the private directory.
                if any(p.is_file() or p.is_symlink() for p in outputs.rglob("*")):
                    scan(
                        [("partial", inputs.exports(outputs))],
                        policy,
                        work,
                        binding["policy"],
                    )
                raise
        post = scan(
            generated(outputs), policy, work, binding["policy"], save=not args.verify
        )
        if args.verify:
            require_same(
                {k: s["manifest"] for k, s in record["post"].items()},
                {k: s["manifest"] for k, s in post.items()},
            )
        else:
            require_same(binding, bindings(root, args, Snapshot.read(root, args))[0])
            record = dict(
                inputs=binding,
                pre=pre,
                post=post,
                tests=results,
                complete=True,
                pending="commit" if args.mode == "candidate" else "push",
            )
            write_new(receipt, record)
        receipt_scan = scan(
            [("receipt-scan", inputs.files(work, ["receipt.json"]))],
            policy,
            work,
            binding["policy"],
            save=not args.verify,
        )
        require_same(binding, bindings(root, args, Snapshot.read(root, args))[0])
        digest = file_digest(receipt)
        require_same(record, json.loads(receipt.read_bytes()))
        if args.verify:
            require_same(args.verify, digest)
        if args.reviews:
            require_same(reviews, file_digest(args.reviews))
        unresolved = sum(
            s["unresolved"] for s in (*post.values(), *receipt_scan.values())
        )
        return dict(
            status="review" if unresolved else "checked",
            pending=record["pending"],
            receipt=digest,
            reviews=reviews,
            unresolved=unresolved,
        )


def main(argv=None):
    old = os.umask(0o077)
    try:
        result = run(Path.cwd().resolve(), parse(argv))
    except Incomplete as exc:
        result = {"status": "incomplete", "reason": str(exc)}
    except Exception:
        # Errors can include matched values, proposal text or user paths.
        result = {"status": "incomplete", "reason": "input-or-tool-error"}
    finally:
        os.umask(old)
    print(json.dumps(result, sort_keys=True))
    return {"checked": 0, "review": 1, "incomplete": 2}[result["status"]]


if __name__ == "__main__":
    sys.exit(main())
