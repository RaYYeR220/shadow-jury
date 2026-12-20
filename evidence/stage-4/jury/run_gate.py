"""Examiner gate runner, stage 4. Runs on the host; every client runs inside the service's Docker
network (df-harness-runner image), never through host port forwarding.

    python run_gate.py suite     --image IMG --s1-image I1 --s2-image I2 --s3-image I3 --work DIR --out RESULT.json
    python run_gate.py objective --image IMG --work DIR --out RESULT.json [--only N]
    python run_gate.py ui        --image IMG --work DIR --out RESULT.json

The suite is assembled in DIR/jury from the sealed stage-3 files listed in carried.json (each verified by
sha256 before use) and this folder's suite/, whose files take precedence.

suite:     start the image under the stated limits (2 vCPU, 3 GiB, -e PORT, no outbound network),
           time start to first healthy answer (<= 60 s), start the stage-1, stage-2 and stage-3 builds beside
           it (imports of their exports are checked against live services), run the sealed pytest suite,
           the kill-and-restart phases, the kill-under-load phase, and the full-volume limits check followed
           by a kill and restart at full volume.
objective: start the image twice (its own policy, and its control mode), play every sealed scenario
           against both, write paired rows and summarise them with factory/tools/paired.py.
ui:        start the image and walk the dashboard in headless Chromium (Playwright) inside the network.

Exit 0 only when every part holds. RESULT.json says which part failed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
S3 = HERE.parent / "s3"
SUITE: Path = HERE / "suite"
UI: Path = HERE / "ui"
RUNNER = "df-harness-runner:latest"
INSTRUMENTS = os.environ.get("EXAMINER_INSTRUMENTS", "C:/ws/instruments")
CONTROL_ENV = os.environ.get("EXAMINER_CONTROL_ENV", "PLANNER=reference")
PORT = 8080
START_LIMIT = 60.0


def assemble(work: Path):
    """Build work/jury (suite) and work/jury-ui from the verified carried files and this folder's files."""
    global SUITE, UI
    carried = json.loads((HERE / "carried.json").read_text())["files"]
    bad = []
    for rel, digest in carried.items():
        p = S3 / rel
        if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest() != digest:
            bad.append(rel)
    if bad:
        raise SystemExit(f"carried stage-3 files do not match carried.json: {bad}")
    suite, ui = work / "jury", work / "jury-ui"
    for d in (suite, ui):
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True)
    for rel in carried:
        dst = (suite if rel.startswith("suite/") else ui) / rel.split("/", 1)[1]
        shutil.copyfile(S3 / rel, dst)
    for sub, dst in (("suite", suite), ("ui", ui)):
        src = HERE / sub
        if src.is_dir():
            for p in src.iterdir():
                if p.is_file() and p.suffix in (".py", ".json", ".ini", ".txt"):
                    shutil.copyfile(p, dst / p.name)
    SUITE, UI = suite, ui


def sh(cmd, timeout=600, check=False, quiet=False):
    if not quiet:
        print("+", " ".join(cmd), flush=True)
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL,
                       encoding="utf-8", errors="replace")
    if not quiet and (r.stdout.strip() or r.stderr.strip()):
        tail = (r.stdout + r.stderr).strip().splitlines()[-25:]
        print("\n".join("  " + t for t in tail), flush=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"{cmd[:3]} exited {r.returncode}")
    return r


class Env:
    def __init__(self, image, work: Path):
        self.id = uuid.uuid4().hex[:8]
        self.image = image
        self.work = work
        self.net = f"examiner-net-{self.id}"
        self.containers: list[str] = []
        sh(["docker", "network", "create", "--internal", self.net], check=True)

    def start_service(self, alias, extra_env=(), image=None):
        name = f"examiner-{alias}-{self.id}"
        cmd = ["docker", "run", "-d", "--name", name, "--network", self.net, "--network-alias", alias,
               "--cpus", "2", "--memory", "3g", "--memory-swap", "3g", "-e", f"PORT={PORT}"]
        for e in extra_env:
            cmd += ["-e", e]
        cmd.append(image or self.image)
        t0 = time.time()
        sh(cmd, check=True)
        self.containers.append(name)
        ok, waited = self.wait(alias)
        return name, ok, time.time() - t0

    def runner(self, args, alias="svc", timeout=1800, detach=False, mounts=(), env=()):
        cmd = ["docker", "run", "--network", self.net, "-e", f"EXPOSURE_BASE=http://{alias}:{PORT}",
               "-e", "PYTHONDONTWRITEBYTECODE=1", "-e", "PYTHONUNBUFFERED=1",
               "--mount", f"type=bind,source={SUITE.as_posix()},target=/jury,readonly",
               "--mount", f"type=bind,source={self.work.as_posix()},target=/out",
               "-w", "/jury"]
        for src, dst in mounts:
            cmd += ["--mount", f"type=bind,source={src},target={dst},readonly"]
        for e in env:
            cmd += ["-e", e]
        if detach:
            name = f"examiner-load-{uuid.uuid4().hex[:6]}"
            cmd[2:2] = ["-d", "--name", name]
            cmd += [RUNNER, *args]
            sh(cmd, check=True)
            self.containers.append(name)
            return name
        cmd[2:2] = ["--rm"]
        cmd += [RUNNER, *args]
        return sh(cmd, timeout=timeout)

    def wait(self, alias, timeout=START_LIMIT):
        r = self.runner(["python", "restart_phases.py", "wait", "--timeout", str(timeout),
                         "--out", f"/out/wait-{alias}.json"], alias=alias, timeout=timeout + 120)
        try:
            w = json.loads((self.work / f"wait-{alias}.json").read_text())
        except Exception:
            w = {"healthy": False, "seconds": None}
        return bool(w.get("healthy")), w.get("seconds")

    def kill_and_start(self, name, alias):
        sh(["docker", "kill", "--signal", "KILL", name])
        sh(["docker", "wait", name], timeout=120)
        t0 = time.time()
        sh(["docker", "start", name], check=True)
        ok, _ = self.wait(alias)
        return ok, time.time() - t0

    def close(self):
        for c in self.containers:
            sh(["docker", "rm", "-f", c], quiet=True)
        sh(["docker", "network", "rm", self.net], quiet=True)


def junit_counts(path: Path):
    try:
        root = ET.parse(path).getroot()
    except Exception:
        return {"tests": 0, "failures": 0, "errors": 1, "skipped": 0, "failed": ["junit report missing"]}
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    c = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0, "failed": []}
    for s in suites:
        for k in ("tests", "failures", "errors", "skipped"):
            c[k] += int(s.get(k, 0))
        for tc in s.iter("testcase"):
            if tc.find("failure") is not None or tc.find("error") is not None:
                c["failed"].append(f"{tc.get('classname', '')}::{tc.get('name')}")
    return c


def run_suite(a):
    work = Path(a.work).resolve()
    work.mkdir(parents=True, exist_ok=True)
    assemble(work)
    res = {"part": "suite", "image": a.image, "ok": False}
    env = Env(a.image, work)
    try:
        name, healthy, start_s = env.start_service("svc")
        res["start"] = {"healthy": healthy, "seconds": round(start_s, 1), "limit": START_LIMIT,
                        "ok": healthy and start_s <= START_LIMIT}
        if not healthy:
            sh(["docker", "logs", "--tail", "30", name])
            return res
        # 1. sealed pytest suite, with live stage-1, stage-2 and stage-3 services for the upgrade tests
        olds = {}
        for alias, img in (("s1", a.s1_image), ("s2", a.s2_image), ("s3", a.s3_image)):
            n, ok, _ = env.start_service(alias, image=img)
            olds[alias] = (n, ok)
            res[f"stage{alias[1]}_service"] = {"image": img, "healthy": ok}
        r = env.runner(["python", "-m", "pytest", "/jury", "-q", "-p", "no:cacheprovider", "-rf",
                        "--junitxml=/out/junit.xml", "-o", "junit_family=xunit1"], timeout=3000,
                       env=["EXPOSURE_TIMING=1", f"EXPOSURE_S1_BASE=http://s1:{PORT}",
                            f"EXPOSURE_S2_BASE=http://s2:{PORT}", f"EXPOSURE_S3_BASE=http://s3:{PORT}"])
        sh(["docker", "rm", "-f", *[n for n, _ in olds.values()]], quiet=True)
        c = junit_counts(work / "junit.xml")
        c["passed"] = c["tests"] - c["failures"] - c["errors"] - c["skipped"]
        c["exit"] = r.returncode
        c["failed"] = c["failed"][:200]
        c["ok"] = r.returncode == 0 and c["failures"] == 0 and c["errors"] == 0 and c["tests"] > 0 and \
            c["skipped"] == 0 and all(ok for _, ok in olds.values())
        res["pytest"] = c
        # 2. kill with no chance to shut down; every answer stays true
        rb = env.runner(["python", "restart_phases.py", "before", "--state", "/out/restart-state.json"])
        ok, s = env.kill_and_start(name, "svc")
        ra = env.runner(["python", "restart_phases.py", "after", "--state", "/out/restart-state.json"]) \
            if ok else None
        res["restart"] = {"before_exit": rb.returncode, "healthy": ok, "start_seconds": round(s, 1),
                          "after_exit": None if ra is None else ra.returncode,
                          "after_out": None if ra is None else (ra.stdout + ra.stderr)[-1500:]}
        res["restart"]["ok"] = rb.returncode == 0 and ok and s <= START_LIMIT and ra is not None and \
            ra.returncode == 0
        # 3. kill under concurrent writes; every acknowledged write survives
        load = env.runner(["python", "restart_phases.py", "load", "--seconds", "90",
                           "--state", "/out/load-log.jsonl"], detach=True)
        time.sleep(8)
        ok, s = env.kill_and_start(name, "svc")
        sh(["docker", "wait", load], timeout=300)
        rv = env.runner(["python", "restart_phases.py", "verify", "--state", "/out/load-log.jsonl"]) \
            if ok else None
        res["kill_under_load"] = {"healthy": ok, "start_seconds": round(s, 1),
                                  "verify_exit": None if rv is None else rv.returncode,
                                  "verify_out": None if rv is None else (rv.stdout + rv.stderr)[-1500:]}
        res["kill_under_load"]["ok"] = ok and s <= START_LIMIT and rv is not None and rv.returncode == 0
        # 3b. stage-4 state (amendments, withdrawals, late flags and scans, acceptances, known) across a kill
        r4b = env.runner(["python", "restart4.py", "before", "--state", "/out/restart4-state.json"])
        ok, s = env.kill_and_start(name, "svc")
        r4a = env.runner(["python", "restart4.py", "after", "--state", "/out/restart4-state.json"]) if ok else None
        res["restart4"] = {"before_exit": r4b.returncode, "before_out": (r4b.stdout + r4b.stderr)[-800:],
                           "healthy": ok, "start_seconds": round(s, 1),
                           "after_exit": None if r4a is None else r4a.returncode,
                           "after_out": None if r4a is None else (r4a.stdout + r4a.stderr)[-1500:]}
        res["restart4"]["ok"] = r4b.returncode == 0 and ok and s <= START_LIMIT and r4a is not None and \
            r4a.returncode == 0
        # 4. full data volume, 180 days, 50 in flight; then a kill at full volume
        rl = env.runner(["python", "limits_check.py", "load", "--out", "/out/limits.json"], timeout=2400)
        try:
            lim = json.loads((work / "limits.json").read_text())
        except Exception:
            lim = {"ok": False, "failures": ["limits.json missing"]}
        ok, s = env.kill_and_start(name, "svc")
        rla = env.runner(["python", "limits_check.py", "after", "--state", "/out/limits.json",
                          "--out", "/out/limits-after.json"]) if ok else None
        res["limits"] = {k: lim.get(k) for k in ("ok", "requests", "slowest", "slowest_what", "late", "seconds",
                                                  "open", "load_seconds", "burst_seconds", "plans_checked",
                                                  "plan_slowest_before_kill")}
        res["limits"]["failures"] = (lim.get("failures") or [])[:20]
        res["limits"]["restart_healthy"] = ok
        res["limits"]["restart_seconds"] = round(s, 1)
        res["limits"]["after_exit"] = None if rla is None else rla.returncode
        res["limits"]["after_out"] = None if rla is None else (rla.stdout + rla.stderr)[-1000:]
        try:
            aft = json.loads((work / "limits-after.json").read_text())
            res["limits"]["after"] = {k: aft.get(k) for k in ("ok", "failures", "slowest", "slowest_what", "late",
                                                             "plans_checked_after_kill", "plan_slowest_after_kill")}
        except Exception:
            res["limits"]["after"] = None
        res["limits"]["ok"] = bool(lim.get("ok")) and rl.returncode == 0 and ok and s <= START_LIMIT and \
            rla is not None and rla.returncode == 0
        # 5. stage-4 requests at full volume (known reads, late scans, acceptances, amendments in flight);
        #    then a kill at full volume
        if ok:
            r5 = env.runner(["python", "limits4.py", "load", "--out", "/out/limits4.json"], timeout=1200)
            ok5, s5 = env.kill_and_start(name, "svc")
            r5a = env.runner(["python", "limits4.py", "after", "--state", "/out/limits4.json",
                              "--out", "/out/limits4-after.json"]) if ok5 else None
            res["limits4"] = {"load_exit": r5.returncode, "load_out": (r5.stdout + r5.stderr)[-1500:],
                              "healthy": ok5, "restart_seconds": round(s5, 1),
                              "after_exit": None if r5a is None else r5a.returncode,
                              "after_out": None if r5a is None else (r5a.stdout + r5a.stderr)[-1000:]}
            res["limits4"]["ok"] = r5.returncode == 0 and ok5 and s5 <= START_LIMIT and r5a is not None and \
                r5a.returncode == 0
        else:
            res["limits4"] = {"ok": False, "skipped": "service not healthy after the full-volume kill"}
        res["ok"] = all(res[k]["ok"] for k in ("start", "pytest", "restart", "kill_under_load", "restart4", "limits",
                                               "limits4"))
        if not res["ok"]:
            sh(["docker", "logs", "--tail", "20", name])
        return res
    finally:
        env.close()
        Path(a.out).write_text(json.dumps(res, indent=2))
        print(json.dumps({k: (v.get("ok") if isinstance(v, dict) else v) for k, v in res.items()}))


def run_objective(a):
    work = Path(a.work).resolve()
    work.mkdir(parents=True, exist_ok=True)
    assemble(work)
    res = {"part": "objective", "image": a.image, "ok": False}
    env = Env(a.image, work)
    rows = work / "objective-rows.jsonl"
    try:
        _, h1, s1 = env.start_service("svc")
        _, h2, s2 = env.start_service("ctl", extra_env=[CONTROL_ENV])
        res["start"] = {"candidate": [h1, round(s1, 1)], "control": [h2, round(s2, 1)]}
        if not (h1 and h2):
            return res
        args = ["python", "/sealed/objective_play.py", "--scenarios", "/sealed/scenarios.json",
                "--rows", "/out/objective-rows.jsonl", "--instruments", "/instruments", "--sim", "world_4",
                "--stage", "4"]
        if a.only:
            args += ["--only", str(a.only)]
        r = env.runner(args, timeout=3000, mounts=[(INSTRUMENTS, "/instruments"),
                                                   ((HERE.parent / "objective-s4").as_posix(), "/sealed")])
        res["play_exit"] = r.returncode
        tool = a.paired
        out = work / "objective-summary.json"
        p = sh([sys.executable, tool, "summarize", "--rows", str(rows), "--out", str(out),
                "--latency-limit", "1.0"])
        summ = json.loads(out.read_text()) if out.exists() else {}
        res["summary"] = summ
        margin = 0.25
        res["ok"] = r.returncode == 0 and p.returncode == 0 and summ.get("broken") == 0 and \
            summ.get("n", 0) > 0 and (summ.get("latency_headroom") or -1) >= margin
        res["margin_required_s"] = margin
        return res
    finally:
        env.close()
        Path(a.out).write_text(json.dumps(res, indent=2))
        print(json.dumps({k: v for k, v in res.items() if k != "summary"}))
        if res.get("summary"):
            s = res["summary"]
            print(json.dumps({k: s.get(k) for k in ("n", "broken", "score_mean", "score_min", "wins", "ties",
                                                     "losses", "slowest_s_max", "latency_headroom")}))


def run_ui(a):
    work = Path(a.work).resolve()
    work.mkdir(parents=True, exist_ok=True)
    assemble(work)
    res = {"part": "ui", "image": a.image, "ok": False}
    env = Env(a.image, work)
    try:
        name, healthy, start_s = env.start_service("svc")
        res["start"] = {"healthy": healthy, "seconds": round(start_s, 1)}
        if not healthy:
            return res
        r = env.runner(["python", "-m", "pytest", "/ui", "-q", "-p", "no:cacheprovider", "-rf",
                        "--junitxml=/out/junit-ui.xml", "-o", "junit_family=xunit1"], timeout=1200,
                       mounts=[(UI.as_posix(), "/ui")])
        c = junit_counts(work / "junit-ui.xml")
        c["passed"] = c["tests"] - c["failures"] - c["errors"] - c["skipped"]
        c["exit"] = r.returncode
        c["out"] = (r.stdout + r.stderr)[-3000:]
        c["ok"] = r.returncode == 0 and c["failures"] == 0 and c["errors"] == 0 and c["skipped"] == 0 and \
            c["tests"] > 0
        res["walk"] = c
        res["ok"] = c["ok"]
        return res
    finally:
        env.close()
        Path(a.out).write_text(json.dumps(res, indent=2))
        print(json.dumps({k: (v.get("ok") if isinstance(v, dict) else v) for k, v in res.items()}))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("part", choices=["suite", "objective", "ui"])
    ap.add_argument("--s1-image", default=None)
    ap.add_argument("--s2-image", default=None)
    ap.add_argument("--s3-image", default=None)
    ap.add_argument("--image", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--only", type=int, default=0)
    ap.add_argument("--paired", default="factory/tools/paired.py")
    a = ap.parse_args()
    res = {"suite": run_suite, "objective": run_objective, "ui": run_ui}[a.part](a)
    sys.exit(0 if res.get("ok") else 1)


if __name__ == "__main__":
    main()
