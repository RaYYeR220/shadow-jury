"""Host driver for the stage-4 in-network evidence check (WI-25; R1.13-R1.17, R1.52, R2.*, R3.*, R4.*).

    python netcheck.py --sha <commit> [--repo C:/ws/result] [--seed 9301] [--kill-day 90]
                       [--profile interrupted|staggered|shared|standard] [--planner reference|candidate] [--skip-walk]

Clones the repository at ``sha``, builds ``stage-4/`` and (for the import checks) the
accepted ``stage-3/``, ``stage-2/`` and ``stage-1/`` of the same commit, starts them with the spec's
limits (2 CPU, 3 GiB, -e PORT) on a private Docker network, and runs from
df-harness-runner:latest on that network, with evidence/designer mounted at /probe:

1. start to first healthy response (< 60 s), timed from inside the network;
2. the black-box contract probe, contract4.py: the stage-3 probe re-run with the new fields
   checked, then amendments, withdrawals, since, late scans, known, acceptances and the
   stage-3 import;
3. the dashboard walk, walk.py: every state at 375, 768 and 1280 px in Chromium;
4. a largest-size world_4 quarter with 50-request bursts (as_of and known reads mixed in),
   all under 1 s, audited with reads of the past and as known on earlier days;
5. ``docker kill -s KILL`` then ``docker start`` mid-quarter: every acknowledged
   response and idempotent replay must survive, and the quarter must finish.

Results land in ``run-<sha12>[-<planner>]/``. ``--planner`` starts the service
with ``-e PLANNER=<value>`` (ruling R-2); without it the variable is unset. Run it under
``python factory/tools/bg.py run --lock heavy --timeout 3000 -- ...``.
Every container, network and image it creates is named ``designer-*`` and
removed at the end.
"""

import argparse
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time

HERE = pathlib.Path(__file__).resolve().parent
PROBE = HERE.parent                  # evidence/designer: stage-4 scripts reuse stage-3's and stage-2's
INSTRUMENTS = "C:/ws/instruments"
RUNNER = "df-harness-runner:latest"
NETWORK = "designer-net"
SERVICE = "designer-svc"
STAGE1 = "designer-svc1"
STAGE2 = "designer-svc2"
STAGE3 = "designer-svc3"
PORT = 8080
HOST_PORT = 18300


def sh(*cmd, check=True, timeout=900) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=check, timeout=timeout, capture_output=True, text=True)


def runner(work: pathlib.Path, script: str, *args, name: str) -> subprocess.Popen:
    return subprocess.Popen([
        "docker", "run", "--rm", "--name", name, "--network", NETWORK,
        "-v", f"{INSTRUMENTS}:/instruments:ro", "-v", f"{PROBE.as_posix()}:/probe:ro",
        "-v", f"{work.as_posix()}:/work", RUNNER,
        "python", f"/probe/stage-4/{script}", *args, "--base", f"http://{SERVICE}:{PORT}",
    ], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def read_json(path: pathlib.Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"ok": False, "missing": path.name}


def cleanup(*images: str) -> None:
    for cmd in (("docker", "rm", "-f", SERVICE, STAGE1, STAGE2, STAGE3, "designer-probe-health", "designer-probe-contract",
                 "designer-probe-play", "designer-probe-walk"),
                ("docker", "network", "rm", NETWORK), ("docker", "image", "rm", "-f", *images)):
        sh(*cmd, check=False)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sha", required=True)
    parser.add_argument("--repo", default="C:/ws/result")
    parser.add_argument("--seed", type=int, default=9301)
    parser.add_argument("--kill-day", type=int, default=90)
    parser.add_argument("--planner", choices=("reference", "candidate"))
    parser.add_argument("--profile", choices=("interrupted", "staggered", "shared", "standard"), default="interrupted")
    parser.add_argument("--skip-walk", action="store_true")
    args = parser.parse_args()

    work = HERE / (f"run-{args.sha[:12]}" + (f"-{args.planner}" if args.planner else ""))
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    image = f"designer-exposure:{args.sha[:12]}"
    image1 = f"designer-exposure1:{args.sha[:12]}"
    image2 = f"designer-exposure2:{args.sha[:12]}"
    image3 = f"designer-exposure3:{args.sha[:12]}"
    report = {"sha": args.sha, "image": image, "planner": args.planner or "(unset)", "profile": args.profile}
    planner_env = ["-e", f"PLANNER={args.planner}"] if args.planner else []
    clone = pathlib.Path(tempfile.mkdtemp(prefix="designer-clone-"))
    try:
        sh("git", "clone", "-q", "--no-checkout", args.repo, str(clone))
        sh("git", "-C", str(clone), "checkout", "-q", args.sha)
        started = time.monotonic()
        sh("docker", "build", "-q", "-t", image, str(clone / "stage-4"), timeout=900)
        report["build_s"] = round(time.monotonic() - started, 1)
        sh("docker", "build", "-q", "-t", image1, str(clone / "stage-1"), timeout=900)
        sh("docker", "build", "-q", "-t", image2, str(clone / "stage-2"), timeout=900)
        sh("docker", "build", "-q", "-t", image3, str(clone / "stage-3"), timeout=900)

        sh("docker", "rm", "-f", SERVICE, STAGE1, STAGE2, STAGE3, check=False)
        sh("docker", "network", "create", NETWORK, check=False)
        for name, older in ((STAGE1, image1), (STAGE2, image2), (STAGE3, image3)):
            sh("docker", "run", "-d", "--name", name, "--network", NETWORK, "--cpus", "1",
               "--memory", "1g", "-e", f"PORT={PORT}", older)
        started = time.monotonic()
        sh("docker", "run", "-d", "--name", SERVICE, "--network", NETWORK, "--cpus", "2",
           "--memory", "3g", "-e", f"PORT={PORT}", *planner_env, "-p", f"127.0.0.1:{HOST_PORT}:{PORT}", image)
        health = runner(work, "probe4.py", "health", name="designer-probe-health")
        health.communicate(timeout=120)
        report["cold_start_upper_bound_s"] = round(time.monotonic() - started, 2)
        report["health"] = read_json(work / "health.json")

        contract = runner(work, "contract4.py", "--out", "/work/contract.json",
                          "--stage1-base", f"http://{STAGE1}:{PORT}", "--stage2-base", f"http://{STAGE2}:{PORT}",
                          "--stage3-base", f"http://{STAGE3}:{PORT}", name="designer-probe-contract")
        output, _ = contract.communicate(timeout=600)
        (work / "contract.log").write_text(output, encoding="utf-8")
        full = read_json(work / "contract.json")
        report["contract"] = {k: full.get(k) for k in ("ok", "checks", "passed", "failed",
                                                       "failures_by_id", "crashed_sections")}
        report["contract"]["changed_by_stage_4"] = len(full.get("changed_by_stage_4") or [])

        sh("docker", "rm", "-f", STAGE1, STAGE2, STAGE3, check=False)
        if not args.skip_walk:
            walk = runner(work, "walk.py", "--out", "/work", name="designer-probe-walk")
            output, _ = walk.communicate(timeout=1500)
            (work / "walk.log").write_text(output, encoding="utf-8")
            walked = read_json(work / "walk.json")
            report["walk"] = {k: walked.get(k) for k in ("ok", "checks", "failed", "shots", "day")}

        play = runner(work, "probe4.py", "play", "--seed", str(args.seed), "--kill-day", str(args.kill_day),
                      "--profile", args.profile, name="designer-probe-play")
        while play.poll() is None and not (work / "kill-now").exists():
            time.sleep(0.05)
        if play.poll() is None:
            sh("docker", "kill", "-s", "KILL", SERVICE)
            sh("docker", "start", SERVICE)
            (work / "restarted").write_text("1", encoding="utf-8")
        output, _ = play.communicate(timeout=3000)
        (work / "probe.log").write_text(output, encoding="utf-8")
        report["memory"] = sh("docker", "stats", "--no-stream", "--format", "{{.MemUsage}}",
                              SERVICE, check=False).stdout.strip()
        report["play"] = json.loads((work / "play.json").read_text()) \
            if (work / "play.json").exists() else {"ok": False, "problems": [output[-2000:]]}
        report["service_log_tail"] = sh("docker", "logs", "--tail", "40", SERVICE,
                                        check=False).stdout[-4000:]
    except subprocess.CalledProcessError as error:
        report["error"] = f"{error.cmd[:3]} exited {error.returncode}: {(error.stderr or '')[-2000:]}"
    finally:
        cleanup(image, image1, image2, image3)
        shutil.rmtree(clone, ignore_errors=True)

    parts = ("health", "contract", "play") + (() if args.skip_walk else ("walk",))
    report["ok"] = all(bool(report.get(part, {}).get("ok")) for part in parts)
    (work / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    play = report.get("play", {})
    print(json.dumps({"ok": report["ok"], "planner": report["planner"], "error": report.get("error"),
                      "health_s": report.get("health", {}).get("start_to_healthy_s"),
                      "contract": report.get("contract"),
                      "walk": {k: report.get("walk", {}).get(k) for k in ("ok", "checks", "failed")},
                      "restart_s": play.get("restart_to_healthy_s"), "slowest_s": play.get("slowest_any_s"),
                      "replayed": play.get("replayed_after_kill"), "problems": play.get("problems"),
                      "quarter_slowest_s": play.get("after_kill", {}).get("slowest_s"),
                      "loss": play.get("after_kill", {}).get("loss")}))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
