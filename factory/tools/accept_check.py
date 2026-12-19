"""Program gate: run the checks that decide whether one commit is accepted for a stage.

The decision comes from running things against a fresh clone, never from reading claims.

    python accept_check.py --repo <path or URL> --sha <40-hex> --stage <n> --work <scratch dir>
                           --out <verdict.json> [--gate evidence/stage-<n>/gate.json]
                           [--var KEY=VALUE ...] [--trusted-author EMAIL ...]

What it does, in order:

a. Fresh clone. `git clone --no-local --no-checkout` into <work>/clone-<sha8>-<utc stamp>,
   `git checkout --detach <sha>`, then HEAD must equal the sha and `git status --porcelain`
   must be empty. Every later step reads this clone only, never the caller's work tree.
   The clone is kept (its path is in the verdict); deleting it is the caller's job.

b. Gate. gate.json is read from the clone and validated strictly (an unknown key is an
   error):

       {"stage": 2,
        "product_paths": ["stage-2/"],
        "product_exclude": ["stage-2/verify/"],          optional
        "carry_commit": "<40-hex>" | null,               optional
        "seal": {"file": "evidence/stage-2/seal.json", "dir": "{private}/stage-2"},
        "steps": [{"name": "build", "kind": "build", "cmd": ["docker", "build", "..."] or "shell string",
                   "cwd": ".", "timeout_s": 900, "env": {"K": "V"},
                   "result_json": "{work}/x.json",
                   "require": [{"path": "a.b", "op": ">=", "value": 0.9}],
                   "expect_exit": 0}]}

   kind is one of build, suite, external, objective, ui, regression, other. The gate
   must hold at least one build step and one suite step, or the result is FAIL.
   Placeholders {clone} {sha} {stage} {work} {python} and every --var KEY are expanded
   in cmd, cwd, env values, result_json and seal.dir; paths are given with forward
   slashes. An unknown {name} is an error; write {{ and }} for literal braces. A
   relative cwd or result_json is taken from the clone root, and both must resolve
   inside the clone or the --work dir. A step's env may not set PATH, PYTHONPATH,
   PYTHONHOME, LD_PRELOAD, DYLD_* or GIT_* (any letter case). Each of these is a
   gate error.

   Integrity (only with --trusted-author): every commit in the sha's history that
   touches the gate file or the seal file (`git log --full-history -- <path>`) must
   have an author email in the trusted list (case-insensitive); the others are listed
   under "integrity" and make the result FAIL.

c. Seal. The seal file must exist in the clone, belong to this stage, and the private
   suite directory (seal.dir) must match its latest version exactly. Seal precedence:
   the commit that first added the seal file (oldest of
   `git log --diff-filter=A -- <file>`) must be an ancestor of <sha>, and must come
   before product work, both by time and by history:
     * its committer time must be <= the committer time of the oldest product commit;
     * no product commit may be that commit or one of its ancestors.
   A product commit is a commit in carry_commit..sha (all of sha's history
   when carry_commit is null) whose diff against its parent (against the empty tree for
   a root commit) touches a path under product_paths that is not under product_exclude.
   A merge counts only through content that differs from every one of its parents
   (`git diff-tree --cc`): an ordinary merge only brings together commits that are checked
   on their own, so a seat may merge the main line (which holds the carried copy of the
   stage folder) before the seal lands, while an evil merge or a conflict resolution that
   adds product content is a product commit. No product commit at all is a FAIL ("no
   product work").

d. Hygiene, on the clone: every product path that ends with "/" and exists must hold a
   Dockerfile and a RUN.md; no .git file or directory anywhere under product paths; no
   symlink under product paths (read from the git tree, so it holds whatever
   core.symlinks says, and the file walk never follows links); no submodules (no
   .gitmodules and no gitlink entries in the tree).

e. Steps run in order, every one of them, except that once a build step fails the rest
   are marked "skipped: build failed". Each step's output goes to a log file in
   <clone>-logs/; the verdict keeps exit code, duration, the last 20 output lines and
   the require results. A step passes when it exits with expect_exit (default 0) within
   timeout_s (default 900; the whole process tree is killed on timeout), its
   result_json (deleted before the step runs, so a stale file cannot pass) is readable
   JSON, and every require holds. require.path is dotted; list items are addressed by
   index ("rows.0.score"). The ordering operators need numbers on both sides; "in"
   needs a list value. A list cmd runs without a shell; a string cmd runs under the
   platform shell (/bin/sh or cmd.exe).

f. Verdict JSON at --out: stage, sha, repo, clone, gate, gate_digest (sha256 of the
   gate.json bytes), integrity, seal, hygiene, steps, result (PASS or FAIL), failures (one readable
   line each), started_utc, finished_utc. A markdown summary of at most 40 lines goes to
   stdout.

Exit codes: 0 PASS, 1 FAIL, 2 usage error or a gate that cannot be read or validated
(the verdict is still written, with result FAIL, whenever --out is usable). A gate.json
or seal file that is a symlink, lies under one (in the work tree or in the git tree) or
resolves outside the clone is such an error.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

try:
    from factory.tools import seal as sealmod
    from factory.tools.bg import kill_tree
except ImportError:  # run as a script
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import seal as sealmod
    from bg import kill_tree

SHA_RE = re.compile(r"^[0-9a-f]{40}$")
KINDS = ("build", "suite", "external", "objective", "ui", "regression", "other")
OPS = ("==", "!=", "<", "<=", ">", ">=", "in")
TOP_KEYS = {"stage", "product_paths", "product_exclude", "carry_commit", "seal", "steps"}
TOP_REQUIRED = {"stage", "product_paths", "seal", "steps"}
SEAL_KEYS = {"file", "dir"}
STEP_KEYS = {"name", "kind", "cmd", "cwd", "timeout_s", "env", "result_json", "require", "expect_exit"}
STEP_REQUIRED = {"name", "kind", "cmd"}
REQUIRE_KEYS = {"path", "op", "value"}
BUILTIN_VARS = ("clone", "sha", "stage", "work", "python")
PLACEHOLDER_RE = re.compile(r"\{\{|\}\}|\{(\w+)\}")
DEFAULT_TIMEOUT_S = 900
TAIL_LINES = 20
SUMMARY_LINES = 40
GIT_ENV = {"GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "", "SSH_ASKPASS": ""}
BANNED_ENV = {"PATH", "PYTHONPATH", "PYTHONHOME", "LD_PRELOAD"}
BANNED_ENV_PREFIXES = ("DYLD_", "GIT_")


class GateError(Exception):
    """gate.json cannot be read, does not validate, or names an unknown placeholder (exit 2)."""


class CloneError(Exception):
    pass


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_of(epoch: int | None) -> str | None:
    if epoch is None:
        return None
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def git(args: list[str], cwd, timeout: float = 120) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, stdin=subprocess.DEVNULL,
                          env={**os.environ, **GIT_ENV})


def git_out(args: list[str], cwd, timeout: float = 120) -> str:
    r = git(args, cwd, timeout)
    if r.returncode != 0:
        raise CloneError(f"git {' '.join(args[:3])} failed: {(r.stderr or r.stdout).strip()[:300]}")
    return r.stdout


# --- a. clone -----------------------------------------------------------------------------

def fresh_clone(repo: str, sha: str, work: Path) -> Path:
    work.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    dest = work / f"clone-{sha[:8]}-{stamp}"
    r = git(["clone", "--no-local", "--no-checkout", "--quiet", "-c", "core.autocrlf=false", repo, str(dest)],
            cwd=work, timeout=900)
    if r.returncode != 0:
        raise CloneError(f"git clone failed: {(r.stderr or r.stdout).strip()[:300]}")
    r = git(["-c", "advice.detachedHead=false", "checkout", "--quiet", "--detach", sha], cwd=dest, timeout=600)
    if r.returncode != 0:
        raise CloneError(f"cannot check out {sha} (is it pushed to a branch?): {r.stderr.strip()[:300]}")
    head = git_out(["rev-parse", "HEAD"], dest).strip()
    if head != sha:
        raise CloneError(f"HEAD is {head}, expected {sha}")
    dirty = git_out(["status", "--porcelain"], dest).strip()
    if dirty:
        raise CloneError(f"fresh checkout is not clean: {dirty.splitlines()[0]}")
    return dest


# --- b. gate ------------------------------------------------------------------------------

def _keys(obj, allowed: set, required: set, where: str) -> None:
    if not isinstance(obj, dict):
        raise GateError(f"{where} must be an object")
    unknown = sorted(set(obj) - allowed)
    if unknown:
        raise GateError(f"{where}: unknown key(s) {unknown}")
    missing = sorted(required - set(obj))
    if missing:
        raise GateError(f"{where}: missing key(s) {missing}")


def _repo_path(value, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise GateError(f"{where} must be a non-empty string")
    p = value.replace("\\", "/")
    parts = [x for x in p.split("/") if x not in ("", ".")]
    if p.startswith("/") or re.match(r"^\w:", p) or ".." in parts or not parts:
        raise GateError(f"{where}: {value!r} must be a relative path inside the repository")
    return "/".join(parts) + ("/" if p.endswith("/") else "")


def _int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _env_banned(name: str) -> bool:
    up = name.upper()
    return up in BANNED_ENV or any(up.startswith(prefix) for prefix in BANNED_ENV_PREFIXES)


def validate_gate(gate, stage: int) -> dict:
    """The gate, validated and normalised (placeholders not yet expanded)."""
    _keys(gate, TOP_KEYS, TOP_REQUIRED, "gate")
    if not _int(gate["stage"]) or gate["stage"] != stage:
        raise GateError(f"gate.stage is {gate['stage']!r}, expected {stage}")
    paths = gate["product_paths"]
    if not isinstance(paths, list) or not paths:
        raise GateError("product_paths must be a non-empty list")
    out = {"stage": stage, "product_paths": [_repo_path(p, "product_paths[]") for p in paths]}
    excl = gate.get("product_exclude", [])
    if not isinstance(excl, list):
        raise GateError("product_exclude must be a list")
    out["product_exclude"] = [_repo_path(p, "product_exclude[]") for p in excl]
    carry = gate.get("carry_commit")
    if carry is not None and (not isinstance(carry, str) or not SHA_RE.match(carry.lower())):
        raise GateError("carry_commit must be a full 40-hex sha or null")
    out["carry_commit"] = carry.lower() if carry else None
    _keys(gate["seal"], SEAL_KEYS, SEAL_KEYS, "seal")
    if not isinstance(gate["seal"]["dir"], str) or not gate["seal"]["dir"].strip():
        raise GateError("seal.dir must be a non-empty string")
    out["seal"] = {"file": _repo_path(gate["seal"]["file"], "seal.file"), "dir": gate["seal"]["dir"]}
    steps = gate["steps"]
    if not isinstance(steps, list) or not steps:
        raise GateError("steps must be a non-empty list")
    names = set()
    out["steps"] = []
    for i, step in enumerate(steps):
        where = f"steps[{i}]"
        _keys(step, STEP_KEYS, STEP_REQUIRED, where)
        name = step["name"]
        if not isinstance(name, str) or not name.strip():
            raise GateError(f"{where}.name must be a non-empty string")
        if name in names:
            raise GateError(f"{where}: duplicate step name {name!r}")
        names.add(name)
        where = f"step {name!r}"
        if step["kind"] not in KINDS:
            raise GateError(f"{where}: kind must be one of {list(KINDS)}")
        cmd = step["cmd"]
        if isinstance(cmd, list):
            if not cmd or not all(isinstance(c, str) for c in cmd) or not cmd[0]:
                raise GateError(f"{where}: cmd list must be non-empty strings")
        elif not isinstance(cmd, str) or not cmd.strip():
            raise GateError(f"{where}: cmd must be a list of strings or a shell string")
        cwd = step.get("cwd", ".")
        if not isinstance(cwd, str) or not cwd:
            raise GateError(f"{where}: cwd must be a string")
        timeout = step.get("timeout_s", DEFAULT_TIMEOUT_S)
        if not _num(timeout) or timeout <= 0:
            raise GateError(f"{where}: timeout_s must be a number > 0")
        env = step.get("env", {})
        if not isinstance(env, dict) or not all(isinstance(k, str) and k and "=" not in k and isinstance(v, str)
                                                for k, v in env.items()):
            raise GateError(f"{where}: env must map names to strings")
        banned = sorted(k for k in env if _env_banned(k))
        if banned:
            raise GateError(f"{where}: env may not set {banned} (search paths, preload hooks and GIT_* stay "
                            "as the caller has them)")
        result_json = step.get("result_json")
        if result_json is not None and (not isinstance(result_json, str) or not result_json):
            raise GateError(f"{where}: result_json must be a string")
        require = step.get("require", [])
        if not isinstance(require, list):
            raise GateError(f"{where}: require must be a list")
        if require and result_json is None:
            raise GateError(f"{where}: require needs result_json")
        for j, req in enumerate(require):
            _keys(req, REQUIRE_KEYS, REQUIRE_KEYS, f"{where}.require[{j}]")
            if not isinstance(req["path"], str) or not req["path"]:
                raise GateError(f"{where}.require[{j}].path must be a non-empty string")
            if req["op"] not in OPS:
                raise GateError(f"{where}.require[{j}].op must be one of {list(OPS)}")
            if req["op"] == "in" and not isinstance(req["value"], list):
                raise GateError(f"{where}.require[{j}]: op 'in' needs a list value")
        expect = step.get("expect_exit", 0)
        if not _int(expect):
            raise GateError(f"{where}: expect_exit must be an integer")
        out["steps"].append({"name": name, "kind": step["kind"], "cmd": cmd, "cwd": cwd, "timeout_s": timeout,
                             "env": env, "result_json": result_json, "require": require, "expect_exit": expect})
    return out


def expand(text: str, variables: dict[str, str], where: str) -> str:
    def sub(m):
        token = m.group(0)
        if token == "{{":
            return "{"
        if token == "}}":
            return "}"
        name = m.group(1)
        if name not in variables:
            hint = f"; pass --var {name}=..." if name not in BUILTIN_VARS else ""
            raise GateError(f"{where}: unknown placeholder {{{name}}}{hint}")
        return variables[name]
    return PLACEHOLDER_RE.sub(sub, text)


def _within(path: Path, roots: list[Path]) -> bool:
    real = path.resolve()
    return any(real == r or r in real.parents for r in roots)


def confine_steps(gate: dict, clone: Path, work: Path) -> None:
    """Every step's cwd and result_json must resolve inside the clone or the --work dir."""
    roots = [clone.resolve(), work.resolve()]
    for step in gate["steps"]:
        where = f"step {step['name']!r}"
        if not _within(clone / step["cwd"], roots):
            raise GateError(f"{where}: cwd {step['cwd']!r} leaves the clone and the work dir")
        if step["result_json"] is not None and not _within(clone / step["result_json"], roots):
            raise GateError(f"{where}: result_json {step['result_json']!r} leaves the clone and the work dir")


def expand_gate(gate: dict, variables: dict[str, str]) -> dict:
    gate = json.loads(json.dumps(gate))
    gate["seal"]["dir"] = expand(gate["seal"]["dir"], variables, "seal.dir")
    for step in gate["steps"]:
        where = f"step {step['name']!r}"
        cmd = step["cmd"]
        step["cmd"] = ([expand(c, variables, f"{where}.cmd") for c in cmd] if isinstance(cmd, list)
                       else expand(cmd, variables, f"{where}.cmd"))
        step["cwd"] = expand(step["cwd"], variables, f"{where}.cwd")
        step["env"] = {k: expand(v, variables, f"{where}.env.{k}") for k, v in step["env"].items()}
        if step["result_json"] is not None:
            step["result_json"] = expand(step["result_json"], variables, f"{where}.result_json")
    return gate


def contained_file(clone: Path, rel: str, what: str) -> Path:
    """clone/rel, refused (GateError) when it or a directory on the way is a symlink, in the
    working tree or in the git tree, or when it resolves outside the clone."""
    parts = [p for p in rel.rstrip("/").split("/") if p]
    prefixes = ["/".join(parts[:i]) for i in range(1, len(parts) + 1)]
    probe = clone
    for part in parts:
        probe = probe / part
        if sealmod.is_link(probe):
            raise GateError(f"{what} {rel} is a symlink or lies under one; refused")
    try:
        listing = git_out(["--literal-pathspecs", "ls-tree", "-z", "--full-tree", "HEAD", "--", *prefixes], clone)
    except CloneError as e:
        raise GateError(f"cannot read the tree for {what} {rel}: {e}") from None
    for item in listing.split("\0"):
        meta, _, name = item.partition("\t")
        if name in prefixes and meta.startswith("120000 "):
            raise GateError(f"{what} {rel} is a symlink in the git tree ({name}); refused")
    path = clone / rel
    if path.exists():
        real, root = path.resolve(), clone.resolve()
        if root not in real.parents:
            raise GateError(f"{what} {rel} resolves outside the clone; refused")
    return path


def integrity_checks(clone: Path, sha: str, paths: dict[str, str], trusted: list[str]) -> dict:
    """Every commit in sha's history that touches the gate or seal file must be by a trusted author."""
    allowed = {t.strip().lower() for t in trusted}
    commits: dict[str, dict] = {}
    for what, rel in paths.items():
        out = git_out(["--literal-pathspecs", "log", "--full-history", "--format=%H %ae", sha, "--", rel], clone)
        for line in out.splitlines():
            commit, _, email = line.partition(" ")
            row = commits.setdefault(commit, {"sha": commit, "author": email, "touches": []})
            row["touches"].append(what)
    rows = list(commits.values())
    offending = [r for r in rows if r["author"].strip().lower() not in allowed]
    problems = [f"commit {r['sha'][:12]} by {r['author'] or '(no email)'} changes the {' and '.join(r['touches'])}"
                f" but is not by a trusted author" for r in offending]
    return {"trusted_authors": sorted(allowed), "commits": rows, "offending": [r["sha"] for r in offending],
            "ok": not offending, "problems": problems}


# --- c. seal and product history ----------------------------------------------------------

def _under(path: str, prefix: str) -> bool:
    prefix = prefix.rstrip("/")
    return path == prefix or path.startswith(prefix + "/")


def is_product(path: str, include: list[str], exclude: list[str]) -> bool:
    return any(_under(path, p) for p in include) and not any(_under(path, e) for e in exclude)


def changed_files(clone: Path, commit: str, parents: list[str]) -> list[str]:
    """Paths changed by `commit` against its first parent (the empty tree for a root commit)."""
    if parents:
        out = git_out(["diff-tree", "--no-commit-id", "--name-only", "-r", "-z", parents[0], commit], clone)
    else:
        out = git_out(["diff-tree", "--no-commit-id", "--name-only", "-r", "-z", "--root", commit], clone)
    return [p for p in out.split("\0") if p]


def product_commits(clone: Path, sha: str, gate: dict) -> list[dict]:
    """[{sha, time}] for every product commit in carry..sha, oldest committer time first."""
    rev = f"{gate['carry_commit']}..{sha}" if gate["carry_commit"] else sha
    specs = [p.rstrip("/") for p in gate["product_paths"]]
    out = git_out(["--literal-pathspecs", "log", "--full-history", "--format=%H %ct %P", rev, "--", *specs], clone)
    found = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        commit, ct, parents = parts[0], int(parts[1]), parts[2:]
        if len(parents) > 1:
            # A merge integrates commits that are judged on their own; only content that differs
            # from EVERY parent (an evil merge or a conflict resolution) is product work of its own.
            files = [f for f in git_out(["diff-tree", "--cc", "--no-commit-id", "--name-only", "-r", "-z", commit],
                                        clone).split("\0") if f]
        else:
            files = changed_files(clone, commit, parents)
        if any(is_product(f, gate["product_paths"], gate["product_exclude"]) for f in files):
            found.append({"sha": commit, "time": ct})
    found.sort(key=lambda c: (c["time"], c["sha"]))
    return found


def _is_ancestor(clone: Path, older: str, newer: str) -> bool:
    return git(["merge-base", "--is-ancestor", older, newer], clone).returncode == 0


def seal_checks(clone: Path, sha: str, gate: dict) -> dict:
    s = gate["seal"]
    info = {"file": s["file"], "dir": s["dir"], "present": False, "verify": None, "added_commit": None,
            "added_utc": None, "first_product_commit": None, "first_product_utc": None, "product_commits": 0,
            "precedence_ok": False, "ok": False, "problems": []}
    problems = info["problems"]
    seal_path = clone / s["file"]
    if gate["carry_commit"] and not _is_ancestor(clone, gate["carry_commit"], sha):
        problems.append(f"carry_commit {gate['carry_commit'][:12]} is not an ancestor of {sha[:12]}")
        return info
    products = product_commits(clone, sha, gate)
    info["product_commits"] = len(products)
    if products:
        info["first_product_commit"] = products[0]["sha"]
        info["first_product_utc"] = utc_of(products[0]["time"])
    else:
        problems.append("no product work: no commit after carry_commit touches product_paths")
    if not seal_path.is_file() or sealmod.is_link(seal_path):
        problems.append(f"seal file {s['file']} is missing at {sha[:12]}")
        return info
    info["present"] = True
    try:
        sealed = sealmod.load_seal(seal_path)
        if sealed.get("stage") != gate["stage"]:
            problems.append(f"seal file is for stage {sealed.get('stage')!r}, not {gate['stage']}")
        verify = sealmod.compare(s["dir"], seal_path)
        info["verify"] = verify
        if not verify["ok"]:
            c = verify["counts"]
            problems.append(f"private suite does not match seal version {verify['version']}: "
                            f"{c['missing']} missing, {c['extra']} extra, {c['changed']} changed")
    except sealmod.SealError as e:
        problems.append(f"seal: {e}")
    added = git_out(["--literal-pathspecs", "log", "--full-history", "--diff-filter=A", "--format=%H %ct",
                     sha, "--", s["file"]], clone).split()
    if not added:
        problems.append(f"no commit adds {s['file']} in the history of {sha[:12]}")
        return info
    added_sha, added_ct = added[-2], int(added[-1])
    info["added_commit"], info["added_utc"] = added_sha, utc_of(added_ct)
    if not _is_ancestor(clone, added_sha, sha):
        problems.append(f"seal commit {added_sha[:12]} is not an ancestor of {sha[:12]}")
        return info
    if products:
        precedence = True
        first = products[0]
        if added_ct > first["time"]:
            precedence = False
            problems.append(f"seal added at {utc_of(added_ct)} ({added_sha[:12]}), after product work began at "
                            f"{utc_of(first['time'])} ({first['sha'][:12]})")
        history = set(git_out(["rev-list", added_sha], clone).split())
        early = [c["sha"] for c in products if c["sha"] in history]
        if early:
            precedence = False
            problems.append(f"product commit {early[0][:12]} is the seal commit or comes before it in history")
        info["precedence_ok"] = precedence
    info["ok"] = not problems
    return info


# --- d. hygiene ---------------------------------------------------------------------------

def tree_entries(clone: Path) -> list[tuple[str, str]]:
    """(mode, path) for every entry of HEAD's tree, recursively."""
    out = git_out(["ls-tree", "-r", "-z", "--full-tree", "HEAD"], clone)
    entries = []
    for item in out.split("\0"):
        if not item:
            continue
        meta, _, path = item.partition("\t")
        entries.append((meta.split()[0], path))
    return entries


def hygiene_checks(clone: Path, gate: dict) -> dict:
    include, exclude = gate["product_paths"], []
    problems, folders = [], []
    for p in include:
        if not p.endswith("/"):
            continue
        d = clone / p
        if not d.is_dir() or sealmod.is_link(d):
            continue
        row = {"path": p, "dockerfile": (d / "Dockerfile").is_file(), "run_md": (d / "RUN.md").is_file()}
        folders.append(row)
        for name, key in (("Dockerfile", "dockerfile"), ("RUN.md", "run_md")):
            if not row[key]:
                problems.append(f"{p} has no {name}")
    entries = tree_entries(clone)
    for mode, path in entries:
        if mode == "160000":
            problems.append(f"gitlink (submodule or nested repository) at {path}")
        elif mode == "120000" and is_product(path, include, exclude):
            problems.append(f"symlink under product paths: {path}")
    if (clone / ".gitmodules").exists():
        problems.append(".gitmodules present: submodules are not allowed")
    for p in include:
        root = clone / p.rstrip("/")
        if not root.is_dir() or sealmod.is_link(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            base = Path(dirpath)
            for name in dirnames + filenames:
                if name == ".git":
                    problems.append(f"nested .git at {(base / name).relative_to(clone).as_posix()}")
            dirnames[:] = [n for n in dirnames if n != ".git" and not sealmod.is_link(base / n)]
    problems = list(dict.fromkeys(problems))
    return {"ok": not problems, "stage_folders": folders, "problems": problems}


# --- e. steps -----------------------------------------------------------------------------

def lookup(doc, path: str):
    for part in path.split("."):
        if isinstance(doc, list) and re.fullmatch(r"-?\d+", part):
            doc = doc[int(part)]
        elif isinstance(doc, dict) and part in doc:
            doc = doc[part]
        else:
            raise KeyError(path)
    return doc


def holds(actual, op: str, value) -> bool:
    if op == "==":
        return actual == value
    if op == "!=":
        return actual != value
    if op == "in":
        return actual in value
    if not (_num(actual) and _num(value)):
        raise TypeError(f"{op} needs numbers, got {type(actual).__name__} and {type(value).__name__}")
    return {"<": actual < value, "<=": actual <= value, ">": actual > value, ">=": actual >= value}[op]


def evaluate(result_path: Path, require: list[dict]) -> tuple[list[dict], str | None]:
    try:
        doc = json.loads(result_path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return [], f"result_json {result_path.as_posix()} was not written"
    except (OSError, ValueError) as e:
        return [], f"result_json unreadable: {e}"
    rows = []
    for req in require:
        row = {"path": req["path"], "op": req["op"], "value": req["value"], "actual": None, "ok": False}
        try:
            row["actual"] = lookup(doc, req["path"])
            row["ok"] = bool(holds(row["actual"], req["op"], req["value"]))
        except (KeyError, IndexError):
            row["error"] = "path not found"
        except TypeError as e:
            row["error"] = str(e)
        rows.append(row)
    return rows, None


def _tail(path: Path) -> str:
    try:
        return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-TAIL_LINES:])
    except OSError:
        return ""


def _safe(name: str) -> str:
    return re.sub(r"[^\w.-]+", "_", name)[:40] or "step"


def run_step(step: dict, index: int, clone: Path, logs: Path) -> dict:
    record = {"name": step["name"], "kind": step["kind"], "cmd": step["cmd"], "cwd": None, "status": "fail",
              "exit_code": None, "expect_exit": step["expect_exit"], "timed_out": False, "duration_s": 0.0,
              "output_tail": "", "log": None, "require": [], "reason": None}
    cwd = (clone / step["cwd"]).resolve()
    record["cwd"] = cwd.as_posix()
    if not cwd.is_dir():
        record["reason"] = f"cwd {step['cwd']!r} does not exist"
        return record
    result_path = (clone / step["result_json"]) if step["result_json"] else None
    if result_path is not None:
        result_path.parent.mkdir(parents=True, exist_ok=True)
        if result_path.exists():
            result_path.unlink()
    log = logs / f"{index:02d}-{_safe(step['name'])}.log"
    record["log"] = log.as_posix()
    kwargs = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    started = time.monotonic()
    with open(log, "wb") as fh:
        try:
            proc = subprocess.Popen(step["cmd"], shell=isinstance(step["cmd"], str), cwd=cwd,
                                    env={**os.environ, **step["env"]}, stdin=subprocess.DEVNULL, stdout=fh,
                                    stderr=subprocess.STDOUT, **kwargs)
        except OSError as e:
            record["reason"] = f"cannot start: {e}"
            return record
        try:
            record["exit_code"] = proc.wait(timeout=step["timeout_s"])
        except subprocess.TimeoutExpired:
            kill_tree(proc.pid)
            proc.wait()
            record["timed_out"] = True
    record["duration_s"] = round(time.monotonic() - started, 2)
    record["output_tail"] = _tail(log)
    if record["timed_out"]:
        record["reason"] = f"timed out after {step['timeout_s']}s; process tree killed"
        return record
    if record["exit_code"] != step["expect_exit"]:
        record["reason"] = f"exit {record['exit_code']} (expected {step['expect_exit']})"
        return record
    if result_path is not None:
        rows, error = evaluate(result_path, step["require"])
        record["require"] = rows
        if error:
            record["reason"] = error
            return record
        bad = [r for r in rows if not r["ok"]]
        if bad:
            r = bad[0]
            detail = r.get("error") or f"actual {json.dumps(r['actual'])}"
            record["reason"] = (f"require {r['path']} {r['op']} {json.dumps(r['value'])} failed ({detail})"
                                + (f" and {len(bad) - 1} more" if len(bad) > 1 else ""))
            return record
    record["status"] = "pass"
    return record


# --- the whole gate -----------------------------------------------------------------------

def run_gate(repo: str, sha: str, stage: int, work: Path, gate_rel: str | None = None,
             user_vars: dict[str, str] | None = None,
             trusted_authors: list[str] | None = None) -> tuple[dict, int]:
    gate_rel = gate_rel or f"evidence/stage-{stage}/gate.json"
    verdict = {"stage": stage, "sha": sha, "repo": repo, "clone": None, "gate": gate_rel, "gate_digest": None,
               "integrity": None, "seal": None, "hygiene": None, "steps": [], "result": "FAIL", "failures": [],
               "started_utc": utc_now(), "finished_utc": None}
    failures = verdict["failures"]

    def done(code: int) -> tuple[dict, int]:
        verdict["finished_utc"] = utc_now()
        verdict["result"] = "PASS" if code == 0 else "FAIL"
        return verdict, code

    try:
        clone = fresh_clone(repo, sha, work)
    except (CloneError, subprocess.TimeoutExpired) as e:
        failures.append(f"clone: {e}")
        return done(1)
    verdict["clone"] = clone.as_posix()
    variables = {"clone": clone.as_posix(), "sha": sha, "stage": str(stage), "work": work.as_posix(),
                 "python": Path(sys.executable).as_posix(), **(user_vars or {})}
    try:
        gate_path = contained_file(clone, _repo_path(gate_rel, "--gate"), "gate")
        try:
            raw = gate_path.read_bytes()
        except OSError:
            raise GateError(f"{gate_rel} not found at {sha[:12]}") from None
        verdict["gate_digest"] = hashlib.sha256(raw).hexdigest()
        try:
            parsed = json.loads(raw.decode("utf-8-sig"))
        except (UnicodeDecodeError, ValueError) as e:
            raise GateError(f"{gate_rel} is not JSON: {e}") from None
        gate = expand_gate(validate_gate(parsed, stage), variables)
        contained_file(clone, gate["seal"]["file"], "seal file")
        confine_steps(gate, clone, work)
    except GateError as e:
        failures.append(f"gate: {e}")
        return done(2)
    if trusted_authors:
        try:
            verdict["integrity"] = integrity_checks(clone, sha, {"gate": _repo_path(gate_rel, "--gate"),
                                                                 "seal file": gate["seal"]["file"]},
                                                    trusted_authors)
            failures.extend(f"integrity: {p}" for p in verdict["integrity"]["problems"])
        except (CloneError, subprocess.TimeoutExpired) as e:
            failures.append(f"integrity: {e}")
    kinds = {s["kind"] for s in gate["steps"]}
    for need in ("build", "suite"):
        if need not in kinds:
            failures.append(f"gate: no step of kind {need!r}")
    try:
        verdict["seal"] = seal_checks(clone, sha, gate)
        failures.extend(f"seal: {p}" for p in verdict["seal"]["problems"])
        verdict["hygiene"] = hygiene_checks(clone, gate)
        failures.extend(f"hygiene: {p}" for p in verdict["hygiene"]["problems"])
    except (CloneError, subprocess.TimeoutExpired) as e:
        failures.append(f"git: {e}")
    logs = clone.parent / (clone.name + "-logs")
    logs.mkdir(parents=True, exist_ok=True)
    build_failed = False
    for i, step in enumerate(gate["steps"], 1):
        if build_failed:
            verdict["steps"].append({"name": step["name"], "kind": step["kind"], "cmd": step["cmd"],
                                     "status": "skipped", "reason": "skipped: build failed"})
            continue
        rec = run_step(step, i, clone, logs)
        verdict["steps"].append(rec)
        if rec["status"] != "pass":
            failures.append(f"step {step['name']} ({step['kind']}): {rec['reason']}")
            build_failed = step["kind"] == "build"
    skipped = [s["name"] for s in verdict["steps"] if s["status"] == "skipped"]
    if skipped:
        failures.append(f"skipped after a failed build: {', '.join(skipped)}")
    return done(0 if not failures else 1)


def summary(verdict: dict, out: str) -> str:
    lines = [f"## accept_check stage {verdict['stage']} @ {verdict['sha'][:12]}: {verdict['result']}", ""]
    s = verdict.get("seal")
    if s:
        v = s.get("verify") or {}
        state = "ok" if s["ok"] else "FAIL"
        lines.append(f"- seal: {state}; version {v.get('version', '-')}, added {(s['added_commit'] or '-')[:12]} "
                     f"{s['added_utc'] or ''}; first product commit {(s['first_product_commit'] or '-')[:12]} "
                     f"{s['first_product_utc'] or ''} ({s['product_commits']} product commits)")
    h = verdict.get("hygiene")
    if h:
        lines.append(f"- hygiene: {'ok' if h['ok'] else 'FAIL'}")
    i = verdict.get("integrity")
    if i:
        lines.append(f"- integrity: {'ok' if i['ok'] else 'FAIL'}; {len(i['commits'])} commits touch the gate or "
                     f"seal file, {len(i['offending'])} by untrusted authors")
    if verdict["steps"]:
        lines += ["", "| step | kind | status | exit | s |", "|---|---|---|---:|---:|"]
        shown = verdict["steps"][:20]
        for st in shown:
            lines.append(f"| {st['name']} | {st['kind']} | {st['status']} | {st.get('exit_code', '')} "
                         f"| {st.get('duration_s', '')} |")
        if len(verdict["steps"]) > len(shown):
            lines.append(f"| ... {len(verdict['steps']) - len(shown)} more | | | | |")
    if verdict["failures"]:
        lines += ["", "Failures:"]
    room = SUMMARY_LINES - len(lines) - 3
    for f in verdict["failures"][:max(room, 1)]:
        lines.append(f"- {f[:200]}")
    if len(verdict["failures"]) > max(room, 1):
        lines.append(f"- ... {len(verdict['failures']) - max(room, 1)} more in the verdict")
    lines += ["", f"verdict: {out}" + (f"; clone kept at {verdict['clone']}" if verdict.get("clone") else "")]
    return "\n".join(lines[:SUMMARY_LINES])


def _parse_vars(items: list[str]) -> dict[str, str]:
    out = {}
    for item in items:
        key, eq, value = item.partition("=")
        if not eq or not re.fullmatch(r"\w+", key):
            raise ValueError(f"bad --var {item!r}; use KEY=VALUE")
        if key in BUILTIN_VARS:
            raise ValueError(f"--var {key} would shadow a built-in placeholder")
        out[key] = value
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", required=True, help="path or URL of the result repository")
    ap.add_argument("--sha", required=True, help="full 40-hex commit to judge")
    ap.add_argument("--stage", type=int, required=True)
    ap.add_argument("--work", required=True, help="scratch directory for the clone and step logs")
    ap.add_argument("--out", required=True, help="verdict JSON path")
    ap.add_argument("--gate", help="gate path inside the repository (default evidence/stage-<n>/gate.json)")
    ap.add_argument("--var", action="append", default=[], help="KEY=VALUE for {KEY} placeholders, repeatable")
    ap.add_argument("--trusted-author", action="append", default=[], metavar="EMAIL",
                    help="only these author emails may have changed the gate or seal file; repeatable")
    a = ap.parse_args(argv)
    sha = a.sha.strip().lower()
    if not SHA_RE.match(sha):
        ap.error("--sha must be a full 40-hex commit id")
    try:
        user_vars = _parse_vars(a.var)
    except ValueError as e:
        ap.error(str(e))
    repo = a.repo
    if "://" not in repo and not re.match(r"^[\w.-]+@[\w.-]+:", repo) and Path(repo).exists():
        repo = Path(repo).resolve().as_posix()
    work = Path(a.work).resolve()
    verdict, code = run_gate(repo, sha, a.stage, work, a.gate, user_vars, a.trusted_author)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(verdict, indent=2) + "\n")
    print(summary(verdict, out.as_posix()))
    return code


if __name__ == "__main__":
    sys.exit(main())
