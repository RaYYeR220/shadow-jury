"""Host driver for the full-volume state-transfer timing probe (WI-9; R1.16).

    python volcheck.py --sha <commit> [--mode transfer|plans] [--repo C:/ws/result] [--seed 7] [--repeats 3]

Builds ``stage-1/`` at ``sha``, starts it with 2 CPU, 3 GiB and -e PORT on
designer-net, and runs volume.py from df-harness-runner:latest on that network.
``--mode plans`` (WI-12) also performs the SIGKILL restart volume.py asks for.
Results land in ``volume-<sha12>/`` (transfer) or ``plans-<sha12>/`` (plans). Run it under
``python factory/tools/bg.py run --lock heavy --timeout 1800 -- ...``.
"""

import argparse
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time

from netcheck import HERE, NETWORK, PORT, SERVICE, read_json, sh

RUNNER = "df-harness-runner:latest"
PROBE = "designer-probe-volume"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sha", required=True)
    parser.add_argument("--repo", default="C:/ws/result")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--mode", choices=("transfer", "plans"), default="transfer")
    args = parser.parse_args()

    work = HERE / f"{'volume' if args.mode == 'transfer' else 'plans'}-{args.sha[:12]}"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    image = f"designer-exposure:{args.sha[:12]}"
    report = {"sha": args.sha, "image": image}
    clone = pathlib.Path(tempfile.mkdtemp(prefix="designer-clone-"))
    try:
        sh("git", "clone", "-q", "--no-checkout", args.repo, str(clone))
        sh("git", "-C", str(clone), "checkout", "-q", args.sha)
        sh("docker", "build", "-q", "-t", image, str(clone / "stage-1"), timeout=900)
        sh("docker", "rm", "-f", SERVICE, check=False)
        sh("docker", "network", "create", NETWORK, check=False)
        sh("docker", "run", "-d", "--name", SERVICE, "--network", NETWORK, "--cpus", "2", "--memory", "3g",
           "-e", f"PORT={PORT}", image)
        probe = subprocess.Popen([
            "docker", "run", "--rm", "--name", PROBE, "--network", NETWORK,
            "-v", f"{HERE.as_posix()}:/probe:ro", "-v", f"{work.as_posix()}:/work", RUNNER,
            "sh", "-c", f"for i in $(seq 1 300); do python -c \"import httpx,sys; "
                        f"sys.exit(httpx.get('http://{SERVICE}:{PORT}/health').status_code != 200)\" "
                        f"2>/dev/null && break; sleep 0.2; done; "
                        f"python /probe/volume.py --base http://{SERVICE}:{PORT} --seed {args.seed} "
                        f"--repeats {args.repeats} --mode {args.mode}",
        ], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        while probe.poll() is None and not (work / "kill-now").exists():
            time.sleep(0.05)
        if probe.poll() is None and args.mode == "plans":
            sh("docker", "kill", "-s", "KILL", SERVICE)
            sh("docker", "start", SERVICE)
            (work / "restarted").write_text("1", encoding="utf-8")
        output, _ = probe.communicate(timeout=1700)
        (work / "volume.log").write_text(output, encoding="utf-8")
        for flag in ("kill-now", "restarted"):
            (work / flag).unlink(missing_ok=True)
        report["volume"] = read_json(work / "volume.json")
        report["memory"] = sh("docker", "stats", "--no-stream", "--format", "{{.MemUsage}}", SERVICE,
                              check=False).stdout.strip()
        report["service_log_tail"] = sh("docker", "logs", "--tail", "20", SERVICE, check=False).stdout[-3000:]
    except subprocess.CalledProcessError as error:
        report["error"] = f"{error.cmd[:3]} exited {error.returncode}: {(error.stderr or '')[-2000:]}"
    finally:
        for cmd in (("docker", "rm", "-f", SERVICE, PROBE), ("docker", "network", "rm", NETWORK),
                    ("docker", "image", "rm", "-f", image)):
            sh(*cmd, check=False)
        shutil.rmtree(clone, ignore_errors=True)

    volume = report.get("volume", {})
    report["ok"] = bool(volume.get("ok"))
    (work / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    if args.mode == "plans":
        print(json.dumps({"ok": report["ok"], "error": report.get("error"), "memory": report.get("memory"),
                          **{k: volume.get(k) for k in ("state", "restart_to_healthy_s", "plans", "reads",
                                                         "problems", "missing")}}))
        return 0 if report["ok"] else 1
    print(json.dumps({"ok": report["ok"], "error": report.get("error"), "memory": report.get("memory"),
                      "build": volume.get("build"), "open_exposures": volume.get("state", {}).get("open_exposures"),
                      "export_bytes": volume.get("export_bytes"),
                      "restores": volume.get("import_restores_state"),
                      "timings": {k: v["max_s"] for k, v in volume.get("timings", {}).items()},
                      "problems": volume.get("problems") or volume.get("missing")}))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
