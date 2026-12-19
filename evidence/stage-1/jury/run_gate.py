"""Gate driver for the sealed toy stage-1 suite: start the built image under the stated limits,
run the lifecycle tests and suite.py against it, stop everything, write one JSON result.

    python run_gate.py --image TAG --box <clone>/factory/tools/box.py --out <result.json>
                       [--port-base 18401] [--prefix examiner-s1]

Result: {"total", "passed", "failed", "tests": [...]}; exit 0 only when nothing failed.
Lifecycle tests (J1.0x) need container control; HTTP tests come from suite.py.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import suite  # noqa: E402

HEALTH_LIMIT_S = 60


def sh(cmd, timeout=600):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


class Runner:
    def __init__(self, a):
        self.a = a
        self.rows = []
        self.names = []

    def box(self, *args, timeout=600):
        code, out = sh([sys.executable, self.a.box, *args], timeout=timeout)
        try:
            data = json.loads(out[out.index("{"):]) if "{" in out else {}
        except ValueError:
            data = {"raw": out[-800:]}
        return code, data

    def up(self, suffix, port, container_port=8080, port_env="PORT"):
        name = f"{self.a.prefix}-{suffix}"
        self.names.append(name)
        code, data = self.box("up", "--image", self.a.image, "--name", name, "--port", str(port),
                              "--container-port", str(container_port), "--container-port-env", port_env,
                              "--cpus", "2", "--memory", "3g", "--health", "health",
                              "--health-timeout", str(HEALTH_LIMIT_S), "--replace")
        if code != 0:
            raise suite.Fail(f"container did not become healthy within {HEALTH_LIMIT_S}s "
                             f"(PORT env {port_env}={container_port}): {json.dumps(data)[:600]}")
        return name, data["url"]

    def down_all(self):
        for n in self.names:
            sh(["docker", "rm", "-f", n], timeout=120)

    def record(self, name, fn):
        t0 = time.monotonic()
        try:
            fn()
            row = {"name": name, "ok": True}
        except suite.Fail as e:
            row = {"name": name, "ok": False, "error": str(e)[:800]}
        except Exception as e:  # noqa: BLE001
            row = {"name": name, "ok": False, "error": f"{type(e).__name__}: {e}"[:800]}
        row["s"] = round(time.monotonic() - t0, 2)
        self.rows.append(row)
        print(("PASS " if row["ok"] else "FAIL ") + name + ("" if row["ok"] else ": " + row["error"]), flush=True)
        return row["ok"]

    def inspect(self, name, fmt):
        code, out = sh(["docker", "inspect", "-f", fmt, name], timeout=60)
        return out.strip() if code == 0 else None

    def run(self):
        pb = self.a.port_base
        main = {}

        def fresh_start():
            name, url = self.up("main", pb)
            main.update(name=name, url=url)
            v = suite.Api(url).get_value()
            suite.expect(v == 0, f"first read after start must be 0, got {v}")

        self.record("J1_01_starts_healthy_within_60s_counter_starts_at_0", fresh_start)
        if not main:
            for t in suite.TESTS:
                self.rows.append({"name": t.__name__, "ok": False, "error": "not run: service did not start", "s": 0})
            return

        res = suite.run(main["url"])
        self.rows.extend(res["tests"])

        def survived_load():
            running = self.inspect(main["name"], "{{.State.Running}}")
            oom = self.inspect(main["name"], "{{.State.OOMKilled}}")
            restarts = self.inspect(main["name"], "{{.RestartCount}}")
            suite.expect(running == "true" and oom == "false" and restarts in ("0", None),
                         f"service must stay up within 2 CPUs / 3 GiB through the suite: running={running} "
                         f"oom={oom} restarts={restarts}")

        self.record("J1_06_stays_up_within_2cpu_3gib_through_suite", survived_load)

        def restart_starts_at_0(hard):
            def fn():
                api = suite.Api(main["url"])
                api.reset(4242)
                api.increment()
                args = ["restart", "--name", main["name"], "--health-timeout", str(HEALTH_LIMIT_S)]
                if hard:
                    args.append("--hard")
                code, data = self.box(*args)
                suite.expect(code == 0, f"service not healthy within {HEALTH_LIMIT_S}s after "
                                        f"{'hard' if hard else 'graceful'} restart: {json.dumps(data)[:600]}")
                v = api.get_value()
                suite.expect(v == 0, f"counter must start at 0 when the service starts; after "
                                     f"{'kill+start' if hard else 'docker restart'} from 4243 it read {v}")
                suite.expect(api.increment() == 1, "first increment after restart must return 1")
            return fn

        self.record("J1_02_counter_starts_at_0_after_graceful_restart", restart_starts_at_0(False))
        self.record("J1_02b_counter_starts_at_0_after_hard_restart", restart_starts_at_0(True))
        sh(["docker", "rm", "-f", main["name"]], timeout=120)

        def port_from_env():
            name, url = self.up("port", pb + 1, container_port=9137, port_env="PORT")
            api = suite.Api(url)
            suite.expect(api.get_value() == 0, "service on PORT=9137 must answer GET /counter with 0")
            suite.expect(api.increment() == 1, "service on PORT=9137 must increment")
            sh(["docker", "rm", "-f", name], timeout=120)

        self.record("J1_03_listens_on_PORT_env_on_all_interfaces", port_from_env)

        def port_default():
            name, url = self.up("defport", pb + 2, container_port=8080, port_env="JURY_UNUSED_VAR")
            api = suite.Api(url)
            suite.expect(api.get_value() == 0, "service without PORT must listen on 8080")
            sh(["docker", "rm", "-f", name], timeout=120)

        self.record("J1_04_port_defaults_to_8080_when_PORT_unset", port_default)

        def no_network():
            name = f"{self.a.prefix}-nonet"
            self.names.append(name)
            sh(["docker", "rm", "-f", name], timeout=120)
            code, out = sh(["docker", "run", "-d", "--name", name, "--network", "none", "-e", "PORT=8080",
                            "--cpus", "2", "--memory", "3g", "--memory-swap", "3g", self.a.image], timeout=300)
            suite.expect(code == 0, f"docker run --network none failed: {out[-400:]}")
            time.sleep(20)
            running = self.inspect(name, "{{.State.Running}}")
            restarts = self.inspect(name, "{{.RestartCount}}")
            _, logs = sh(["docker", "logs", "--tail", "15", name], timeout=60)
            suite.expect(running == "true" and restarts == "0",
                         f"service must run with no network at run time; after 20 s running={running}: {logs[-500:]}")
            sh(["docker", "rm", "-f", name], timeout=120)

        self.record("J1_05_runs_with_no_network_at_run_time", no_network)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--box", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--port-base", type=int, default=18401)
    ap.add_argument("--prefix", default="examiner-s1")
    a = ap.parse_args(argv)
    r = Runner(a)
    try:
        r.run()
    finally:
        r.down_all()
    rows = r.rows
    res = {"total": len(rows), "passed": sum(x["ok"] for x in rows), "failed": sum(not x["ok"] for x in rows),
           "tests": rows}
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(json.dumps({k: res[k] for k in ("total", "passed", "failed")}))
    return 0 if res["failed"] == 0 and res["total"] > 0 else 1


if __name__ == "__main__":
    sys.exit(main())
