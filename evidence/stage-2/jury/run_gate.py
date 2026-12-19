"""Gate driver for the sealed toy stage-2 suite: start the built image under the stated limits
(2 CPUs, 3 GiB), run the lifecycle checks and ui_suite.py against it, stop everything, write one JSON.

    python run_gate.py --image TAG --box <clone>/factory/tools/box.py --out <result.json>
                       [--port-base 18421] [--prefix examiner-s2]
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ui_suite as ui  # noqa: E402

HEALTH_LIMIT_S = 60


def sh(cmd, timeout=600):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--box", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--port-base", type=int, default=18421)
    ap.add_argument("--prefix", default="examiner-s2")
    a = ap.parse_args(argv)
    names = []

    def box(*args):
        code, out = sh([sys.executable, a.box, *args])
        try:
            data = json.loads(out[out.index("{"):]) if "{" in out else {}
        except ValueError:
            data = {"raw": out[-800:]}
        return code, data

    def up(suffix, port, container_port=8080):
        name = f"{a.prefix}-{suffix}"
        names.append(name)
        code, data = box("up", "--image", a.image, "--name", name, "--port", str(port),
                         "--container-port", str(container_port), "--cpus", "2", "--memory", "3g",
                         "--health", "health", "--health-timeout", str(HEALTH_LIMIT_S), "--replace")
        if code != 0:
            raise ui.Fail(f"container did not become healthy within {HEALTH_LIMIT_S}s: {json.dumps(data)[:600]}")
        return name, data["url"]

    main_box = {}

    def fresh_start(env_unused=None):
        name, url = up("main", a.port_base)
        main_box.update(name=name, url=url)

    def page_shows_zero_on_start(env):
        p = env.page()
        p.goto()
        p.wait_shows(0, "first page load after the service starts")

    def survived(env):
        fmt = "{{.State.Running}} {{.State.OOMKilled}} {{.RestartCount}}"
        code, out = sh(["docker", "inspect", "-f", fmt, main_box["name"]])
        ui.expect(out.strip() == "true false 0", f"service must stay up within 2 CPUs / 3 GiB: {out.strip()}")

    def restart_shows_zero(env):
        env.api.reset(77)
        code, data = box("restart", "--name", main_box["name"], "--hard", "--health-timeout", str(HEALTH_LIMIT_S))
        ui.expect(code == 0, f"not healthy after kill+start: {json.dumps(data)[:400]}")
        p = env.page()
        p.goto()
        p.wait_shows(0, "page after the service restarts (counter starts at 0)")
        p.click()
        p.wait_shows(1, "first click after restart")

    def page_on_custom_port(env):
        name, url = up("port", a.port_base + 1, container_port=9137)
        p = ui.Page(env.browser, url)
        try:
            p.goto()
            p.wait_shows(0, "page on a service started with PORT=9137")
            p.click()
            p.wait_shows(1, "click on the PORT=9137 service")
        finally:
            p.close()
            sh(["docker", "rm", "-f", name])

    rows = []
    try:
        t0 = time.monotonic()
        try:
            fresh_start()
            rows.append({"name": "J2_00_starts_healthy_within_60s", "ok": True, "s": round(time.monotonic() - t0, 2)})
        except ui.Fail as e:
            rows.append({"name": "J2_00_starts_healthy_within_60s", "ok": False, "error": str(e), "s": 0})
        if main_box:
            # fresh-start check must come first, before any reset
            first = ui.run(main_box["url"], only=["J2_20_page_shows_0_on_fresh_start"],
                           extra=[("J2_20_page_shows_0_on_fresh_start", page_shows_zero_on_start)])
            rows.extend(first["tests"])
            body = ui.run(main_box["url"])
            rows.extend(body["tests"])
            tail = ui.run(main_box["url"], extra=[
                ("J2_21_stays_up_within_2cpu_3gib", survived),
                ("J2_22_page_shows_0_after_restart", restart_shows_zero),
                ("J2_23_page_works_when_PORT_is_set", page_on_custom_port),
            ], only=["J2_21_stays_up_within_2cpu_3gib", "J2_22_page_shows_0_after_restart",
                     "J2_23_page_works_when_PORT_is_set"])
            rows.extend(tail["tests"])
    finally:
        for n in names:
            sh(["docker", "rm", "-f", n], timeout=120)
    res = {"total": len(rows), "passed": sum(r["ok"] for r in rows), "failed": sum(not r["ok"] for r in rows),
           "tests": rows}
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(json.dumps({k: res[k] for k in ("total", "passed", "failed")}))
    return 0 if res["failed"] == 0 and res["total"] > 0 else 1


if __name__ == "__main__":
    sys.exit(main())
