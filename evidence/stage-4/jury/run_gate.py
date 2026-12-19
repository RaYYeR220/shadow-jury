"""Gate driver for the sealed toy stage-4 suite.

1. Start the image under 2 CPUs / 3 GiB with a published port; run every by_suite test from the host; check the
   box stayed up.
2. Start the image again on a private Docker network and run every by_suite test from a python:3.12-slim
   container on that network.

    python run_gate.py --image TAG --box <clone>/factory/tools/box.py --out <result.json>
                       [--port-base 18441] [--prefix examiner-s4] [--client-image python:3.12-slim]
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import by_suite as suite  # noqa: E402

HEALTH_LIMIT_S = 60


def sh(cmd, timeout=600):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        return r.returncode, r.stdout or "", r.stderr or ""
    except subprocess.TimeoutExpired:
        return 124, "", f"timed out after {timeout}s"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--box", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--port-base", type=int, default=18441)
    ap.add_argument("--prefix", default="examiner-s4")
    ap.add_argument("--client-image", default="python:3.12-slim")
    a = ap.parse_args(argv)
    rows, containers = [], []
    net = f"{a.prefix}-net"

    def record(name, fn):
        t0 = time.monotonic()
        try:
            fn()
            row = {"name": name, "ok": True}
        except suite.Fail as e:
            row = {"name": name, "ok": False, "error": str(e)[:800]}
        except Exception as e:  # noqa: BLE001
            row = {"name": name, "ok": False, "error": f"{type(e).__name__}: {e}"[:800]}
        row["s"] = round(time.monotonic() - t0, 2)
        rows.append(row)
        print(("PASS " if row["ok"] else "FAIL ") + name + ("" if row["ok"] else ": " + row["error"]), flush=True)
        return row["ok"]

    def show(res):
        rows.extend(res["tests"])
        for r in res["tests"]:
            print(("PASS " if r["ok"] else "FAIL ") + r["name"] + ("" if r["ok"] else ": " + r["error"]), flush=True)

    main_box = {}

    def start_host():
        name = f"{a.prefix}-main"
        containers.append(name)
        code, out, err = sh([sys.executable, a.box, "up", "--image", a.image, "--name", name,
                             "--port", str(a.port_base), "--cpus", "2", "--memory", "3g", "--health", "health",
                             "--health-timeout", str(HEALTH_LIMIT_S), "--replace"])
        suite.expect(code == 0, f"container did not become healthy within {HEALTH_LIMIT_S}s: {(out + err)[-600:]}")
        main_box.update(name=name, url=json.loads(out[out.index("{"):])["url"])

    def fresh_amount():
        api = suite.Api(main_box["url"])
        v = api.inc_by(5)
        suite.expect(v == 5, f'first {{"by": 5}} after start (counter starts at 0) must return 5, got {v}')

    def survived():
        code, out, err = sh(["docker", "inspect", "-f", "{{.State.Running}} {{.State.OOMKilled}} {{.RestartCount}}",
                             main_box["name"]])
        suite.expect(out.strip() == "true false 0", f"service must stay up within 2 CPUs / 3 GiB: {out.strip()}")

    try:
        if record("J4_00_starts_healthy_within_60s[host]", start_host):
            record("J4_14_first_amount_after_start_counts_from_0[host]", fresh_amount)
            show(suite.run(main_box["url"], "host"))
            record("J4_15_stays_up_within_2cpu_3gib[host]", survived)
        sh(["docker", "rm", "-f", f"{a.prefix}-main"], timeout=120)

        svc = f"{a.prefix}-netsvc"
        containers.append(svc)
        sh(["docker", "rm", "-f", svc], timeout=120)
        sh(["docker", "network", "rm", net], timeout=120)
        code, out, err = sh(["docker", "network", "create", net], timeout=120)
        if code != 0:
            rows.append({"name": "J4_00_docker_network_setup", "ok": False, "error": (out + err)[-400:], "s": 0})
        else:
            code, out, err = sh(["docker", "run", "-d", "--name", svc, "--network", net, "-e", "PORT=8080",
                                 "--cpus", "2", "--memory", "3g", "--memory-swap", "3g", a.image], timeout=300)
            if code != 0:
                rows.append({"name": "J4_00_starts[docker-network]", "ok": False, "error": (out + err)[-400:], "s": 0})
            else:
                code, out, err = sh(["docker", "run", "--rm", "--network", net,
                                     "--mount", f"type=bind,source={HERE},target=/jury,readonly",
                                     "-e", "PYTHONDONTWRITEBYTECODE=1", a.client_image,
                                     "python", "/jury/by_suite.py", "--base-url", f"http://{svc}:8080",
                                     "--where", "docker-network", "--wait-health", str(HEALTH_LIMIT_S)], timeout=1500)
                try:
                    show(json.loads(out.strip().splitlines()[-1]))
                except Exception:  # noqa: BLE001
                    rows.append({"name": "J4_00_client_ran[docker-network]", "ok": False,
                                 "error": f"exit {code}: {(out + err)[-600:]}", "s": 0})
    finally:
        for n in containers:
            sh(["docker", "rm", "-f", n], timeout=120)
        sh(["docker", "network", "rm", net], timeout=120)
    res = {"total": len(rows), "passed": sum(r["ok"] for r in rows), "failed": sum(not r["ok"] for r in rows),
           "tests": rows}
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(json.dumps({k: res[k] for k in ("total", "passed", "failed")}))
    return 0 if res["failed"] == 0 and res["total"] > 0 else 1


if __name__ == "__main__":
    sys.exit(main())
