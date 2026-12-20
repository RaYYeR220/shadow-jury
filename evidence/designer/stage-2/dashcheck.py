"""Host driver for the dashboard walk (WI-14; R2.27-R2.31, R2-8).

    python dashcheck.py --sha <commit> [--repo C:/ws/result] [--seed 9302]

Clones the repository at ``sha``, builds ``stage-2/``, starts it with the spec's limits
(2 CPU, 3 GiB, -e PORT) on a private Docker network, and runs walk.py from
df-harness-runner:latest on that network. Screenshots and walk.json land in
``dash-<sha12>/``. Run it under
``python factory/tools/bg.py run --lock heavy --timeout 1800 -- ...``.
Every container, network and image it creates is named ``designer-*`` and removed at the end.
"""

import argparse
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
INSTRUMENTS = "C:/ws/instruments"
RUNNER = "df-harness-runner:latest"
NETWORK = "designer-net"
SERVICE = "designer-svc"
WALKER = "designer-walk"
PORT = 8080


def sh(*cmd, check=True, timeout=900) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=check, timeout=timeout, capture_output=True, text=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sha", required=True)
    parser.add_argument("--repo", default="C:/ws/result")
    parser.add_argument("--seed", type=int, default=9302)
    args = parser.parse_args()

    work = HERE / f"dash-{args.sha[:12]}"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    image = f"designer-exposure:{args.sha[:12]}"
    report: dict = {"sha": args.sha, "image": image}
    clone = pathlib.Path(tempfile.mkdtemp(prefix="designer-clone-"))
    try:
        sh("git", "clone", "-q", "--no-checkout", args.repo, str(clone))
        sh("git", "-C", str(clone), "checkout", "-q", args.sha)
        sh("docker", "build", "-q", "-t", image, str(clone / "stage-2"))
        sh("docker", "rm", "-f", SERVICE, WALKER, check=False)
        sh("docker", "network", "create", NETWORK, check=False)
        sh("docker", "run", "-d", "--name", SERVICE, "--network", NETWORK, "--cpus", "2",
           "--memory", "3g", "-e", f"PORT={PORT}", image)
        walk = sh("docker", "run", "--rm", "--name", WALKER, "--network", NETWORK,
                  "-v", f"{INSTRUMENTS}:/instruments:ro", "-v", f"{HERE.as_posix()}:/probe:ro",
                  "-v", f"{work.as_posix()}:/work", RUNNER,
                  "python", "/probe/walk.py", "--base", f"http://{SERVICE}:{PORT}", "--out", "/work",
                  "--seed", str(args.seed), check=False, timeout=1500)
        (work / "walk.log").write_text(walk.stdout + walk.stderr, encoding="utf-8")
        report["walk_exit"] = walk.returncode
        report["service_log_tail"] = sh("docker", "logs", "--tail", "20", SERVICE, check=False).stdout[-2000:]
    except subprocess.CalledProcessError as error:
        report["error"] = f"{error.cmd[:3]} exited {error.returncode}: {(error.stderr or '')[-2000:]}"
    finally:
        for cmd in (("docker", "rm", "-f", SERVICE, WALKER), ("docker", "network", "rm", NETWORK),
                    ("docker", "image", "rm", "-f", image)):
            sh(*cmd, check=False)
        shutil.rmtree(clone, ignore_errors=True)

    walked = json.loads((work / "walk.json").read_text(encoding="utf-8")) if (work / "walk.json").exists() else {}
    report["ok"] = report.get("walk_exit") == 0 and bool(walked.get("ok"))
    report["checks"] = walked.get("checks")
    report["failed"] = walked.get("failed", [])[:10]
    (work / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: report.get(k) for k in ("ok", "checks", "failed", "error")}))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
