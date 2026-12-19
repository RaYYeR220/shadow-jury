"""Start, stop and bound long-running processes without hanging the caller.

A shell tool call stays open until every process holding its output pipe exits. A server
started from that call inherits the pipe, so the call never returns. This tool detaches
background processes completely (no inherited handles, output to a log file) and runs
foreground work with a hard timeout that kills the whole process tree.

    python bg.py start --name api [--cwd DIR] [--health http://127.0.0.1:18100/health] [--wait 60] -- <cmd> <args>
    python bg.py stop --name api          # or: stop --all
    python bg.py list
    python bg.py run --timeout 900 [--tail 40] [--log FILE] [--lock NAME [--lock-wait S]] -- <cmd> <args>

State (pid files and logs) lives in `.bg/` under the current directory, or BG_STATE_DIR.
`run` exits with the command's exit code, or 124 when the timeout killed it.

`run --lock NAME` holds a machine-wide exclusive lock for the whole run, so heavy checks
started by different seats never overlap. The lock is the directory
<tmpdir>/bg-locks/NAME (or BG_LOCK_DIR/NAME), created atomically, with the holder's pid
and start time in owner.json. A lock whose holder is gone, or that is older than twice
the holder's --timeout, is stale and is broken. Waiting uses backoff and prints a line
once the wait passes 30 s. With --lock-wait S, `run` gives up after S seconds and exits 75.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
from pathlib import Path

WINDOWS = os.name == "nt"
TIMEOUT_EXIT = 124
LOCK_BUSY_EXIT = 75
LOCK_NAME_RE = re.compile(r"^[\w.-]+$")
LOCK_NOTICE_S = float(os.environ.get("BG_LOCK_NOTICE_S", "30"))
LOCK_BIRTH_GRACE_S = 10.0


def state_dir() -> Path:
    d = Path(os.environ.get("BG_STATE_DIR") or (Path.cwd() / ".bg"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def _spawn(cmd, cwd, log_path: Path) -> subprocess.Popen:
    log = open(log_path, "ab")
    kwargs = dict(cwd=cwd, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, close_fds=True)
    if WINDOWS:
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    else:
        kwargs["start_new_session"] = True
    try:
        return subprocess.Popen(cmd, **kwargs)
    finally:
        log.close()


def kill_tree(pid: int) -> None:
    if WINDOWS:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return
    try:
        os.killpg(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


def alive(pid: int) -> bool:
    if WINDOWS:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], stdin=subprocess.DEVNULL,
                             capture_output=True, text=True).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, PermissionError):
        return False


def healthy(url: str, deadline: float) -> bool:
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                if 200 <= r.status < 300:
                    return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def cmd_start(a) -> int:
    d = state_dir()
    meta = d / f"{a.name}.json"
    if meta.exists():
        old = json.loads(meta.read_text())
        if alive(old["pid"]):
            print(json.dumps({"name": a.name, "error": "already running", **old}))
            return 1
    log = d / f"{a.name}.log"
    proc = _spawn(a.cmd, a.cwd, log)
    info = {"name": a.name, "pid": proc.pid, "log": str(log), "cmd": a.cmd}
    meta.write_text(json.dumps(info))
    if a.health:
        ok = healthy(a.health, time.monotonic() + a.wait)
        info["healthy"] = ok
        if not ok:
            kill_tree(proc.pid)
            meta.unlink(missing_ok=True)
            info["error"] = f"not healthy within {a.wait}s; stopped. Last log lines follow."
            info["log_tail"] = tail(log, 20)
            print(json.dumps(info, indent=2))
            return 1
    print(json.dumps(info, indent=2))
    return 0


def cmd_stop(a) -> int:
    d = state_dir()
    metas = sorted(d.glob("*.json")) if a.all else [d / f"{a.name}.json"]
    stopped = []
    for meta in metas:
        if not meta.exists():
            continue
        info = json.loads(meta.read_text())
        kill_tree(info["pid"])
        meta.unlink(missing_ok=True)
        stopped.append(info["name"])
    print(json.dumps({"stopped": stopped}))
    return 0


def cmd_list(_a) -> int:
    rows = []
    for meta in sorted(state_dir().glob("*.json")):
        info = json.loads(meta.read_text())
        info["alive"] = alive(info["pid"])
        rows.append(info)
    print(json.dumps(rows, indent=2))
    return 0


def tail(path: Path, n: int) -> str:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(lines[-n:])


def lock_root() -> Path:
    d = Path(os.environ.get("BG_LOCK_DIR") or (Path(tempfile.gettempdir()) / "bg-locks"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def _read_owner(lock: Path) -> dict | None:
    try:
        return json.loads((lock / "owner.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _stale(lock: Path, owner: dict | None) -> bool:
    if owner is None:
        # Between mkdir and the owner file there is a short window; past it, the holder died.
        try:
            return time.time() - lock.stat().st_mtime > LOCK_BIRTH_GRACE_S
        except OSError:
            return False
    age = time.time() - float(owner.get("started", 0))
    limit = 2 * float(owner.get("timeout", 0) or 0)
    return not alive(int(owner.get("pid", -1))) or (limit > 0 and age > limit)


def _break_stale(lock: Path, owner: dict | None) -> None:
    """Move a stale lock aside, then delete it. Put it back if it turned out to be fresh."""
    aside = lock.with_name(f"{lock.name}.stale-{uuid.uuid4().hex}")
    try:
        os.rename(lock, aside)
    except OSError:
        return
    if _read_owner(aside) != owner:
        try:
            os.rename(aside, lock)
            return
        except OSError:
            pass
    shutil.rmtree(aside, ignore_errors=True)


def acquire_lock(name: str, timeout: float, cmd, max_wait: float | None = None) -> dict | None:
    """Take the named lock; return its owner record, or None if max_wait ran out."""
    lock = lock_root() / name
    me = {"pid": os.getpid(), "started": time.time(), "timeout": timeout, "cmd": list(cmd),
          "token": uuid.uuid4().hex}
    began = time.monotonic()
    delay, next_notice = 0.2, LOCK_NOTICE_S
    while True:
        try:
            lock.mkdir()
        except FileExistsError:
            owner = _read_owner(lock)
            if _stale(lock, owner):
                _break_stale(lock, owner)
                continue
            waited = time.monotonic() - began
            if max_wait is not None and waited >= max_wait:
                return None
            if waited >= next_notice:
                who = f"pid {owner.get('pid')}" if owner else "a starting holder"
                print(f"[bg run] waiting {waited:.0f}s for lock {name!r} held by {who}", flush=True)
                next_notice += 60
            time.sleep(delay)
            delay = min(delay * 1.5, 5.0)
            continue
        me["started"] = time.time()
        (lock / "owner.json").write_text(json.dumps(me), encoding="utf-8")
        me["path"] = str(lock)
        return me


def unlock(me: dict) -> None:
    lock = Path(me["path"])
    owner = _read_owner(lock)
    if owner is not None and owner.get("token") == me["token"]:
        shutil.rmtree(lock, ignore_errors=True)


def cmd_run(a) -> int:
    if not a.lock:
        return _run(a)
    if not LOCK_NAME_RE.match(a.lock):
        print(f"[bg run] bad lock name {a.lock!r}: use letters, digits, '.', '-', '_'")
        return 2
    me = acquire_lock(a.lock, a.timeout, a.cmd, a.lock_wait)
    if me is None:
        print(f"[bg run] lock {a.lock!r} still busy after {a.lock_wait:.0f}s; command not started")
        return LOCK_BUSY_EXIT
    try:
        return _run(a)
    finally:
        unlock(me)


def _run(a) -> int:
    log = Path(a.log) if a.log else state_dir() / f"run-{int(time.time() * 1000)}.log"
    started = time.monotonic()
    proc = _spawn(a.cmd, a.cwd, log)
    try:
        code = proc.wait(timeout=a.timeout)
    except subprocess.TimeoutExpired:
        kill_tree(proc.pid)
        proc.wait()
        code = TIMEOUT_EXIT
    elapsed = time.monotonic() - started
    print(tail(log, a.tail))
    status = "timed out and was killed" if code == TIMEOUT_EXIT else f"exit {code}"
    print(f"[bg run] {status} after {elapsed:.1f}s; full output: {log}")
    return code


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = []
    if "--" in argv:
        i = argv.index("--")
        argv, cmd = argv[:i], argv[i + 1:]
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="action", required=True)
    s = sub.add_parser("start")
    s.add_argument("--name", required=True)
    s.add_argument("--cwd")
    s.add_argument("--health")
    s.add_argument("--wait", type=float, default=60)
    t = sub.add_parser("stop")
    g = t.add_mutually_exclusive_group(required=True)
    g.add_argument("--name")
    g.add_argument("--all", action="store_true")
    sub.add_parser("list")
    r = sub.add_parser("run")
    r.add_argument("--timeout", type=float, required=True)
    r.add_argument("--tail", type=int, default=40)
    r.add_argument("--log")
    r.add_argument("--cwd")
    r.add_argument("--lock", help="hold this machine-wide lock while the command runs")
    r.add_argument("--lock-wait", type=float, help="give up after this many seconds of waiting (exit 75)")
    a = ap.parse_args(argv)
    a.cmd = cmd
    if a.action in ("start", "run") and not cmd:
        ap.error("give the command after --")
    return {"start": cmd_start, "stop": cmd_stop, "list": cmd_list, "run": cmd_run}[a.action](a)


if __name__ == "__main__":
    sys.exit(main())
