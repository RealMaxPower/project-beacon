# Check a proposed change for private data

Run this developer tool locally before sharing code or evidence. It reads selected
inputs, creates temporary numbered copies for detectors, and writes one JSON
report to standard output. It does not change the index, create commits or contact
a service. Keep reports, policies, working copies and temporary storage private.
Beacon and its test suite do not depend on the detectors.

## Prepare a trusted environment

Use a reviewed copy of both Python scripts, a trusted Git on PATH, Python 3.11+
and a private temporary directory outside the checkout. Work from the root of
a stable disposable checkout with no concurrent writers. Inspect any changes
to the scanner independently before relying on them. Provision and verify
[Gitleaks 8.30.0](https://github.com/gitleaks/gitleaks/releases/tag/v8.30.0)
before recording the executable hash. The guard uses its built-in rules in an
empty working directory, ignores inline allow comments and checks both a
positive and a negative control on each batch.

The companion macOS detector uses the local English [Natural Language
tagger](https://developer.apple.com/documentation/naturallanguage/nltagger).
Record the OS build and model environment alongside the executable hash.
For another platform supply a reviewed offline executable that reads a JSON
array of strings on stdin and writes one JSON Boolean per input, in order,
indicating a possible personal name. The detector must pass the controls.
Use no network or live credential validation.

The following example uses a fresh directory on macOS. Verify the tools
and source independently first. Hashing an untrusted program does not make
it safe to run.

```sh
umask 077
PRIVATE=$(mktemp -d) || exit 1
PRIVATE=$(cd "$PRIVATE" && pwd -P) || exit 1
swiftc -O tools/pr_entities.swift -o "$PRIVATE/entities" || exit 1
python3 - "$PRIVATE" <<'PY'
import hashlib, json, shutil, sys
from pathlib import Path

base = Path(sys.argv[1])
def pin(path):
    path = Path(path).resolve(strict=True)
    with path.open("rb") as source:
        return {"path": str(path), "sha256": hashlib.file_digest(source, "sha256").hexdigest()}

policy = {"gitleaks": pin(shutil.which("gitleaks")), "entities": pin(base / "entities"), "reviews": {}}
with (base / "policy.json").open("x") as out:
    json.dump(policy, out)
PY
```

## Select and verify the inputs

Run each applicable command separately and check its exit status. Replace
the example paths and use full lowercase commit IDs. Set `EXPORTS` to a
separate, curated directory. Keep reports outside all selected inputs.

```sh
python3 tools/pr_guard.py --policy "$PRIVATE/policy.json" files -- README.md docs/pr-guard.md > "$PRIVATE/files.json"
python3 tools/pr_guard.py --policy "$PRIVATE/policy.json" staged > "$PRIVATE/index.json"
python3 tools/pr_guard.py --policy "$PRIVATE/policy.json" exports "$EXPORTS" > "$PRIVATE/exports.json"
python3 tools/pr_guard.py --policy "$PRIVATE/policy.json" outgoing "$BASE_SHA" "$TIP_SHA" > "$PRIVATE/range.json"
```

- `files` reads the named checkout-relative files, including untracked and
  ignored files. Include additions and renamed paths. Use a separate export
  for the patch, proposed message, PR text, fixture reports and build outputs.
- `staged` reads **the whole index** through Git, including unchanged blobs.
  Compare with `git ls-files --stage -z` and review the staged diff separately.
  Unstaged edits and intent-to-add working contents require the files check.
- `exports` reads all files under one directory, including hidden entries.
  Inspect images, fonts, embedded metadata and other binary data manually.
- `outgoing` requires complete local history and an ancestor base. It reads
  raw commit objects, the full tip tree, and every distinct historical
  path, mode and blob in the range, including changes later removed.
  Confirm the intended base, parents, range, public author, committer,
  signatures, sign-offs and destination separately.

## Resolve findings

**Exit 0** means no outstanding signals for the supplied policy and scope.
**Exit 1** requires review. **Exit 2** means the check is incomplete.
Any other exit, missing report, unexpected inventory, skipped input or
detector error also blocks sharing. Correct the cause and retry.

Inspect the private inventory by zero-based `item` number. It contains
byte counts, octal modes, object IDs, SHA-256 digests and opaque path IDs.
To find a known path locally, compare `path_id` with
`tools.pr_guard.fingerprint("relative/path")` from Python. Pass nested member
names as additional arguments. Use forward slashes. Never paste a match,
filename containing an identity, raw report or patch into a public discussion.

Inspect the **entire item** for each flagged rule. A finding groups all
matches of that rule in the item. Replace private data with synthetic material.
Stop distribution of suspected credentials and arrange private remediation.
For a verified false alarm, synthetic fixture, approved public credit or
manually examined binary, add a single entry to `reviews` in the external
policy. Use the exact finding ID, a short opaque reviewer ID and an inclusive
local expiry date. For example, the value can be
`{"reason":"synthetic","reviewer":"r1","expires":"2027-01-01"}`.
The other reasons are `false-positive`, `public-attribution` and
`manual-binary`. Only the last reason clears a binary review. Record the
rationale privately. Repeat all applicable scans. Review IDs bind the rule,
scope, path, mode, bytes and containing archive. Reassess exceptions if
tools, policy, models or review context change.

## Coverage limits

The guard checks names, text, common escapes, URL and HTML encodings,
printable hex and Base64 payloads, UTF-16 with a byte order mark and
printable ASCII runs in binaries. It inspects ZIP files (including wheels),
plain tar and gzip tar members in memory, including ZIP comments and tar
owner and extended fields. It rejects links, special files, unresolved Git
LFS pointers, malformed or empty archives and incomplete Git reads.
Limits are three archive levels, 20,000 items, 8 MiB per item, 192 MiB in
total and 32 MiB per uncompressed gzip tar. Split oversized inputs into
independently inventoried sets without dropping files.

Pattern checks and the English name model can miss other languages, unusual
formats, embedded content and identifying details in combination. They also
flag ordinary code, examples and public notices. Check provenance, media,
metadata, unsupported formats and contextual risks separately. Keep a
private record of coverage and unresolved questions. A scan grants no
permission to commit, sign, push or publish.
