"""Seal an acceptance suite by content hash before the code it judges exists.

The suite lives in a private directory outside the result repository. `make` records
the hash of every file in it into a seal file inside the repository; the commit that
adds the seal file is the proof that the suite was fixed before product work began.
`verify` checks that a directory still holds exactly what the latest seal version
records. `publish` copies the suite into the repository after acceptance, so anyone
can re-verify it against the seal that was committed first.

    python seal.py make --dir <private suite dir> --out <repo>/evidence/stage-<n>/seal.json --stage <n> [--note TEXT]
    python seal.py verify --dir <dir> --seal <seal.json>
    python seal.py publish --dir <private suite dir> --dest <repo path> [--seal <seal.json>] [--clean]

Seal file:

    {"stage": n,
     "versions": [{"version": k, "created_utc": "...", "note": "...",
                   "files": [{"path": "rel/posix", "sha256": "...", "bytes": 123}, ...],
                   "digest": "..."}]}

Rules:

* The walk is sorted and skips `__pycache__`, `.pytest_cache` and `.git` directories and
  `*.pyc` files. Symlinks are never followed: a symlink in a walked tree is an error.
* A file with no NUL byte in it is treated as text and hashed with CRLF line endings
  turned into LF, so a copy that went through git's line-ending normalisation still
  verifies. `bytes` is the length of what was hashed.
* `digest` is the sha256 of the lines "<path>:<sha256>\\n", sorted by path.
* `make` appends version k+1 when the content differs from the latest version and does
  nothing when it is identical. It refuses a suite directory that lies inside the git
  work tree of the seal file, because seats that build the product can read that tree.
* `verify` exits 0 only when the directory matches the latest version exactly: no file
  missing, none extra, none changed.
* `publish` refuses a destination that is, or contains, a directory symlink, checks that
  every write lands inside the destination, and writes each file as a new file renamed
  over the old one, so a symlink or hard link there is replaced, never written through.

Every command prints one JSON object. Exit codes: 0 ok, 1 mismatch, 2 usage error.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

SKIP_DIRS = {"__pycache__", ".pytest_cache", ".git"}
SKIP_SUFFIXES = (".pyc",)
DIFF_LIMIT = 20


class SealError(Exception):
    """A usage or input problem (exit 2)."""


# --- hashing ------------------------------------------------------------------------------

def _hashable_bytes(data: bytes) -> bytes:
    return data if b"\0" in data else data.replace(b"\r\n", b"\n")


def file_entry(path: Path, rel: str) -> dict:
    data = _hashable_bytes(path.read_bytes())
    return {"path": rel, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}


def is_link(path: Path) -> bool:
    """True for a symlink, and on Windows also for a directory junction."""
    if path.is_symlink():
        return True
    is_junction = getattr(path, "is_junction", None)
    return bool(is_junction and is_junction())


def walk(root) -> list[dict]:
    """[{path, sha256, bytes}] for every file under `root`, sorted by relative posix path.

    Symlinks are never followed: one anywhere in the walked tree is an error.
    """
    root = Path(root)
    if not root.is_dir():
        raise SealError(f"not a directory: {root}")
    entries = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        base = Path(dirpath)
        keep = []
        for name in sorted(dirnames):
            if name in SKIP_DIRS:
                continue
            if is_link(base / name):
                raise SealError(f"symlink not allowed: {(base / name).relative_to(root).as_posix()}")
            keep.append(name)
        dirnames[:] = keep
        for name in sorted(filenames):
            path = base / name
            if name.endswith(SKIP_SUFFIXES):
                continue
            rel = path.relative_to(root).as_posix()
            if is_link(path):
                raise SealError(f"symlink not allowed: {rel}")
            if path.is_file():
                entries.append(file_entry(path, rel))
    entries.sort(key=lambda e: e["path"])
    return entries


def digest(files: list[dict]) -> str:
    lines = "".join(f"{f['path']}:{f['sha256']}\n" for f in sorted(files, key=lambda f: f["path"]))
    return hashlib.sha256(lines.encode("utf-8")).hexdigest()


# --- seal file ----------------------------------------------------------------------------

def load_seal(path) -> dict:
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise SealError(f"seal file not found: {path}") from None
    except (OSError, ValueError) as e:
        raise SealError(f"seal file unreadable: {path}: {e}") from None
    if not isinstance(data, dict) or not isinstance(data.get("versions"), list) or not data["versions"]:
        raise SealError(f"seal file has no versions: {path}")
    for v in data["versions"]:
        if not isinstance(v, dict) or not isinstance(v.get("files"), list) or "digest" not in v:
            raise SealError(f"malformed version entry in {path}")
    return data


def latest(seal: dict) -> dict:
    return max(seal["versions"], key=lambda v: v.get("version", 0))


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _git_toplevel(path: Path) -> Path | None:
    probe = path
    while not probe.exists():
        if probe.parent == probe:
            return None
        probe = probe.parent
    try:
        r = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=probe, capture_output=True,
                           text=True, timeout=30, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return Path(r.stdout.strip()).resolve() if r.returncode == 0 and r.stdout.strip() else None


def _inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def make(suite_dir, out, stage: int, note: str = "") -> dict:
    suite_dir, out = Path(suite_dir), Path(out)
    top = _git_toplevel(out.parent)
    if top is not None and _inside(suite_dir, top):
        raise SealError(f"suite directory {suite_dir} is inside the work tree {top}; keep it private")
    files = walk(suite_dir)
    if not files:
        raise SealError(f"suite directory is empty: {suite_dir}")
    new_digest = digest(files)
    if out.exists():
        seal = load_seal(out)
        if seal.get("stage") != stage:
            raise SealError(f"{out} belongs to stage {seal.get('stage')}, not {stage}")
    else:
        seal = {"stage": stage, "versions": []}
    if seal["versions"]:
        last = latest(seal)
        if last["digest"] == new_digest:
            return {"changed": False, "seal": str(out), "version": last["version"], "digest": new_digest,
                    "files": len(files)}
        number = last["version"] + 1
    else:
        number = 1
    seal["versions"].append({"version": number, "created_utc": _now(), "note": note, "files": files,
                             "digest": new_digest})
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(seal, indent=2) + "\n")
    return {"changed": True, "seal": str(out), "version": number, "digest": new_digest, "files": len(files)}


def compare(suite_dir, seal_path) -> dict:
    """Compare a directory to the latest seal version.

    Returns {ok, version, digest, actual_digest, files, missing, extra, changed}; the three
    lists are capped at DIFF_LIMIT entries each, with the full counts alongside.
    """
    seal = load_seal(seal_path)
    last = latest(seal)
    want = {f["path"]: f["sha256"] for f in last["files"]}
    have_files = walk(suite_dir)
    have = {f["path"]: f["sha256"] for f in have_files}
    missing = sorted(set(want) - set(have))
    extra = sorted(set(have) - set(want))
    changed = sorted(p for p in set(want) & set(have) if want[p] != have[p])
    ok = not (missing or extra or changed) and digest(have_files) == last["digest"]
    return {"ok": ok, "stage": seal.get("stage"), "version": last.get("version"), "digest": last["digest"],
            "actual_digest": digest(have_files), "files": len(want),
            "missing": missing[:DIFF_LIMIT], "extra": extra[:DIFF_LIMIT], "changed": changed[:DIFF_LIMIT],
            "counts": {"missing": len(missing), "extra": len(extra), "changed": len(changed)}}


def _dest_entries(dest: Path) -> tuple[list[str], list[str], list[str]]:
    """(regular files, file symlinks, directory symlinks) under dest, relative posix paths.

    Applies the same skip rules as `walk` and never descends through a link.
    """
    files, file_links, dir_links = [], [], []
    for dirpath, dirnames, filenames in os.walk(dest, followlinks=False):
        base = Path(dirpath)
        keep = []
        for name in dirnames:
            if name in SKIP_DIRS:
                continue
            if is_link(base / name):
                dir_links.append((base / name).relative_to(dest).as_posix())
            else:
                keep.append(name)
        dirnames[:] = keep
        for name in filenames:
            if name.endswith(SKIP_SUFFIXES):
                continue
            path = base / name
            rel = path.relative_to(dest).as_posix()
            (file_links if is_link(path) else files).append(rel)
    return sorted(files), sorted(file_links), sorted(dir_links)


def _inside_dest(path: Path, dest_real: Path) -> None:
    real = path.resolve()
    if real != dest_real and dest_real not in real.parents:
        raise SealError(f"refusing to write outside {dest_real}: {path}")


def _write_new(target: Path, data: bytes) -> None:
    """Write to a fresh, exclusively created file next to target, then rename it over target.

    The rename replaces the directory entry, so a symlink or a hard link at target is
    replaced, never written through.
    """
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".seal-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def publish(suite_dir, dest, seal_path, clean: bool = False) -> dict:
    """Copy the sealed files to dest and re-verify. Never writes through a symlink.

    Each source file is read and hashed once; the bytes that matched the seal are the
    bytes written (text files therefore land with LF line endings).
    """
    suite_dir, dest = Path(suite_dir), Path(dest)
    before = compare(suite_dir, seal_path)
    if not before["ok"]:
        return {"ok": False, "error": "the suite directory does not match the seal; nothing copied",
                "source": before}
    sealed = {f["path"]: f["sha256"] for f in latest(load_seal(seal_path))["files"]}
    want = sorted(sealed)
    payload = {}
    for rel in want:
        src = suite_dir / rel
        if is_link(src):
            raise SealError(f"symlink not allowed: {rel}")
        data = _hashable_bytes(src.read_bytes())
        if hashlib.sha256(data).hexdigest() != sealed[rel]:
            return {"ok": False, "error": f"{rel} changed during publish; nothing copied"}
        payload[rel] = data
    if is_link(dest):
        raise SealError(f"destination is a symlink: {dest}")
    dest.mkdir(parents=True, exist_ok=True)
    dest_real = dest.resolve()
    files, file_links, dir_links = _dest_entries(dest)
    if dir_links:
        raise SealError(f"destination holds a directory symlink: {dir_links[0]}; nothing copied")
    wanted = set(want)
    doomed = list(file_links) + ([rel for rel in files if rel not in wanted] if clean else [])
    removed = []
    for rel in sorted(set(doomed)):
        if rel not in wanted and not clean:
            continue                        # a stray link is left alone, and the final check fails
        path = dest / rel
        _inside_dest(path.parent, dest_real)
        path.unlink()                       # a link is removed itself, never its target
        if rel not in wanted:
            removed.append(rel)
    for rel in want:
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        _inside_dest(target.parent, dest_real)
        _write_new(target, payload[rel])
    after = compare(dest, seal_path)
    return {"ok": after["ok"], "dest": str(dest), "copied": len(want), "removed": removed, "check": after}


# --- CLI ----------------------------------------------------------------------------------

def _emit(obj: dict) -> None:
    print(json.dumps(obj, indent=2))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="action", required=True)
    m = sub.add_parser("make", help="record a new seal version if the suite changed")
    m.add_argument("--dir", required=True)
    m.add_argument("--out", required=True)
    m.add_argument("--stage", type=int, required=True)
    m.add_argument("--note", default="")
    v = sub.add_parser("verify", help="exit 0 iff the directory matches the latest version")
    v.add_argument("--dir", required=True)
    v.add_argument("--seal", required=True)
    p = sub.add_parser("publish", help="copy the sealed suite into the repository and re-verify")
    p.add_argument("--dir", required=True)
    p.add_argument("--dest", required=True)
    p.add_argument("--seal", help="seal file; default <dest>/../seal.json")
    p.add_argument("--clean", action="store_true", help="delete files under --dest that the seal does not list")
    a = ap.parse_args(argv)
    try:
        if a.action == "make":
            _emit(make(a.dir, a.out, a.stage, a.note))
            return 0
        if a.action == "verify":
            result = compare(a.dir, a.seal)
            _emit(result)
            return 0 if result["ok"] else 1
        seal_path = Path(a.seal) if a.seal else Path(a.dest).resolve().parent / "seal.json"
        if not seal_path.exists():
            raise SealError(f"seal file not found: {seal_path}; give --seal")
        result = publish(a.dir, a.dest, seal_path, a.clean)
        _emit(result)
        return 0 if result["ok"] else 1
    except SealError as e:
        _emit({"ok": False, "error": str(e)})
        return 2


if __name__ == "__main__":
    sys.exit(main())
