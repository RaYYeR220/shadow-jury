import json
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

BG = Path(__file__).resolve().parents[1] / "factory" / "tools" / "bg.py"
if not BG.exists():  # tests shipped under factory/tests
    BG = Path(__file__).resolve().parents[1] / "tools" / "bg.py"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def bg(args, cwd, timeout=60):
    """Call bg.py the way a seat's shell tool does: with captured pipes."""
    return subprocess.run([sys.executable, str(BG), *args], cwd=cwd, capture_output=True, text=True,
                          timeout=timeout, stdin=subprocess.DEVNULL)


def test_start_returns_promptly_and_stop_kills(tmp_path):
    port = free_port()
    t0 = time.monotonic()
    r = bg(["start", "--name", "web", "--health", f"http://127.0.0.1:{port}/", "--wait", "30", "--",
            sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1"], tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert time.monotonic() - t0 < 30          # the caller's pipes did not keep it open
    info = json.loads(r.stdout)
    assert info["healthy"] is True
    rows = json.loads(bg(["list"], tmp_path).stdout)
    assert rows[0]["name"] == "web" and rows[0]["alive"] is True
    assert json.loads(bg(["stop", "--name", "web"], tmp_path).stdout)["stopped"] == ["web"]
    time.sleep(1)
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", port), timeout=1).close()


def test_unhealthy_start_is_stopped_and_reported(tmp_path):
    port = free_port()
    r = bg(["start", "--name", "dead", "--health", f"http://127.0.0.1:{port}/", "--wait", "2", "--",
            sys.executable, "-c", "import time; time.sleep(60)"], tmp_path)
    assert r.returncode == 1 and "not healthy" in r.stdout
    assert json.loads(bg(["list"], tmp_path).stdout) == []


def test_run_timeout_kills_tree(tmp_path):
    t0 = time.monotonic()
    r = bg(["run", "--timeout", "2", "--", sys.executable, "-c", "import time; print('working', flush=True); time.sleep(60)"],
           tmp_path)
    assert r.returncode == 124
    assert time.monotonic() - t0 < 20
    assert "working" in r.stdout and "timed out" in r.stdout


def test_run_does_not_wait_for_detached_grandchildren(tmp_path):
    child = ("import subprocess, sys; "
             "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
             "print('parent done', flush=True)")
    t0 = time.monotonic()
    r = bg(["run", "--timeout", "30", "--", sys.executable, "-c", child], tmp_path)
    assert r.returncode == 0 and "parent done" in r.stdout
    assert time.monotonic() - t0 < 20


def test_run_passes_exit_code(tmp_path):
    r = bg(["run", "--timeout", "10", "--", sys.executable, "-c", "import sys; sys.exit(3)"], tmp_path)
    assert r.returncode == 3


# --- run --lock ---------------------------------------------------------------------------

STAMP = ("import sys, time; p = sys.argv[1]; tag = sys.argv[2]; "
         "open(p, 'a').write(f'start {tag} {time.time()}\\n'); time.sleep(float(sys.argv[3])); "
         "open(p, 'a').write(f'end {tag} {time.time()}\\n')")


def _lock_env(tmp_path, **extra):
    import os
    env = dict(os.environ, BG_LOCK_DIR=str(tmp_path / "locks"), **extra)
    return env


def test_lock_serialises_two_processes(tmp_path):
    marks = tmp_path / "marks.txt"
    env = _lock_env(tmp_path)

    def launch(tag, hold):
        return subprocess.Popen([sys.executable, str(BG), "run", "--lock", "heavy", "--timeout", "60", "--",
                                 sys.executable, "-c", STAMP, str(marks), tag, str(hold)],
                                cwd=tmp_path, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    first = launch("a", 3)
    deadline = time.monotonic() + 20
    while not marks.exists() and time.monotonic() < deadline:
        time.sleep(0.1)
    second = launch("b", 0.5)
    out_a, _ = first.communicate(timeout=60)
    out_b, _ = second.communicate(timeout=60)
    assert first.returncode == 0 and second.returncode == 0, out_a + out_b
    rows = [line.split() for line in marks.read_text().splitlines()]
    times = {(kind, tag): float(t) for kind, tag, t in rows}
    assert [r[:2] for r in rows] == [["start", "a"], ["end", "a"], ["start", "b"], ["end", "b"]]
    assert times[("start", "b")] >= times[("end", "a")]
    assert not (tmp_path / "locks" / "heavy").exists()      # freed after the run


def test_lock_wait_gives_up(tmp_path):
    env = _lock_env(tmp_path)
    done = tmp_path / "done"                  # the holder keeps the lock until this file appears
    hold = (f"import os, time\nt = time.monotonic()\n"
            f"while not os.path.exists({str(done)!r}) and time.monotonic() - t < 120: time.sleep(0.1)")
    holder = subprocess.Popen([sys.executable, str(BG), "run", "--lock", "busy", "--timeout", "180", "--",
                               sys.executable, "-c", hold],
                              cwd=tmp_path, env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 20
        while not (tmp_path / "locks" / "busy" / "owner.json").exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        r = subprocess.run([sys.executable, str(BG), "run", "--lock", "busy", "--lock-wait", "1",
                            "--timeout", "10", "--", sys.executable, "-c", "print('ran')"],
                           cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60,
                           stdin=subprocess.DEVNULL)
        assert r.returncode == 75 and "ran" not in r.stdout and "still busy" in r.stdout
    finally:
        done.write_text("")
        holder.wait(timeout=60)
    assert not (tmp_path / "locks" / "busy").exists()


def test_stale_lock_of_dead_holder_is_broken(tmp_path):
    env = _lock_env(tmp_path, BG_LOCK_NOTICE_S="0")
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait(timeout=30)
    lock = tmp_path / "locks" / "old"
    lock.mkdir(parents=True)
    (lock / "owner.json").write_text(json.dumps({"pid": gone.pid, "started": time.time(), "timeout": 600,
                                                 "token": "x"}))
    t0 = time.monotonic()
    r = subprocess.run([sys.executable, str(BG), "run", "--lock", "old", "--timeout", "10", "--",
                        sys.executable, "-c", "print('ran')"],
                       cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60,
                       stdin=subprocess.DEVNULL)
    assert r.returncode == 0 and "ran" in r.stdout
    assert time.monotonic() - t0 < 20
    assert not lock.exists()


def test_lock_older_than_twice_its_timeout_is_stale(tmp_path, monkeypatch):
    from factory.tools import bg as bgmod
    monkeypatch.setenv("BG_LOCK_DIR", str(tmp_path / "locks"))
    lock = tmp_path / "locks" / "slow"
    lock.mkdir(parents=True)
    import os
    owner = {"pid": os.getpid(), "started": time.time() - 100, "timeout": 40, "token": "t"}
    (lock / "owner.json").write_text(json.dumps(owner))
    assert bgmod._stale(lock, owner) is True
    owner["timeout"] = 60
    assert bgmod._stale(lock, owner) is False
    (lock / "owner.json").write_text(json.dumps(owner))
    me = bgmod.acquire_lock("slow", 30, ["x"], max_wait=0)
    assert me is None                                        # fresh holder: no wait allowed
    owner["timeout"] = 10
    (lock / "owner.json").write_text(json.dumps(owner))
    me = bgmod.acquire_lock("slow", 30, ["x"], max_wait=0)
    assert me is not None and json.loads((lock / "owner.json").read_text())["token"] == me["token"]
    bgmod.unlock(me)
    assert not lock.exists()


def test_bad_lock_name_is_refused(tmp_path):
    r = bg(["run", "--lock", "../x", "--timeout", "5", "--", sys.executable, "-c", "pass"], tmp_path)
    assert r.returncode == 2 and "bad lock name" in r.stdout
