"""Run a service image under fixed resource limits, so measurements are comparable.

    python box.py up --image TAG --name NAME --port HOSTPORT [--container-port 8080]
                     [--container-port-env PORT] [--cpus 2] [--memory 3g] [--health /health]
                     [--health-timeout 60] [--volume-name VOL:/path] [--env K=V ...] [--replace]
    python box.py down --name NAME
    python box.py restart --name NAME [--hard] [--health-timeout 60]
    python box.py logs --name NAME [--tail 50]

`up` starts the container detached (`docker run -d`, deliberately without --rm so it
can be restarted), passes the container port in the environment variable named by
--container-port-env (default PORT), publishes it on 127.0.0.1:HOSTPORT only, caps CPU
and memory (swap is capped at the same value, so the box cannot page its way past the
limit) and waits until the health path answers with any 2xx. It prints
{name, url, started_s, ...}. A box that does not become healthy, or that exits while
starting, is removed and its last log lines are printed; the exit code is then 1.

The URL and health path are stored as container labels, so `restart` needs only the
name. `restart --hard` kills the container (SIGKILL, no graceful shutdown) and starts it
again, which is what a crash-durability check needs; without --hard it is a normal
`docker restart`. Both wait for health again and report restarted_s. `down` is
`docker rm -f` and succeeds whether or not the box existed (see `removed`).

--health may be given without its leading slash: Git Bash on Windows rewrites an
argument such as /health into a drive path, which `up` detects and refuses.

Exit codes: 0 ok, 1 failed, 2 usage error or docker missing.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

LABEL_URL = "kit.box.url"
LABEL_HEALTH = "kit.box.health"
LOG_TAIL = 40


class BoxError(Exception):
    def __init__(self, message: str, code: int = 1, **extra):
        super().__init__(message)
        self.code = code
        self.extra = extra


def docker(args: list[str], timeout: float = 120) -> subprocess.CompletedProcess:
    """Run `docker <args>`; the one place this module touches Docker (tests replace it)."""
    try:
        return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout,
                              stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        raise BoxError("docker not found on PATH", code=2) from None
    except subprocess.TimeoutExpired:
        raise BoxError(f"docker {args[0]} did not finish within {timeout:.0f}s") from None


def build_run_args(image: str, name: str, port: int, container_port: int = 8080, port_env: str = "PORT",
                   cpus: str = "2", memory: str = "3g", health: str = "/health",
                   volume: str | None = None, env: list[str] | None = None) -> list[str]:
    """The `docker run` argument list for one box."""
    url = f"http://127.0.0.1:{port}"
    args = ["run", "-d", "--name", name,
            "--label", f"{LABEL_URL}={url}", "--label", f"{LABEL_HEALTH}={health}",
            "-e", f"{port_env}={container_port}"]
    for item in env or []:
        args += ["-e", item]
    args += ["-p", f"127.0.0.1:{port}:{container_port}",
             "--cpus", str(cpus), "--memory", memory, "--memory-swap", memory]
    if volume:
        args += ["-v", volume]
    args.append(image)
    return args


def normalize_health(health: str) -> str:
    """'/health' or 'health' -> '/health'. Refuses a path Git Bash turned into a drive path."""
    if re.match(r"^\w:[\\/]", health):
        raise BoxError(f"--health {health!r} looks like a Windows path; under Git Bash write it without the "
                       "leading slash (--health health) or set MSYS_NO_PATHCONV=1", code=2)
    return health if health.startswith("/") else "/" + health


def _check_inputs(name: str, volume: str | None, env: list[str] | None, port_env: str) -> None:
    if not re.fullmatch(r"[\w][\w.-]*", name):
        raise BoxError(f"bad container name {name!r}", code=2)
    if volume is not None and not re.fullmatch(r"[\w][\w.-]*:/.*", volume):
        raise BoxError("--volume-name must look like NAME:/path (a named volume)", code=2)
    if not re.fullmatch(r"\w+", port_env):
        raise BoxError(f"bad --container-port-env {port_env!r}", code=2)
    for item in env or []:
        if not re.fullmatch(r"\w+=.*", item, flags=re.DOTALL):
            raise BoxError(f"bad --env {item!r}; use KEY=VALUE", code=2)


def healthy_once(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=2) as r:
            return 200 <= r.status < 300
    except (urllib.error.URLError, OSError, ValueError):
        return False


def running(name: str) -> bool:
    r = docker(["inspect", "-f", "{{.State.Running}}", name], timeout=30)
    return r.returncode == 0 and r.stdout.strip() == "true"


def wait_healthy(name: str, url: str, timeout: float) -> tuple[bool, str]:
    """(ok, why not). Polls the URL; about every 2 s also checks that the box is still up."""
    deadline = time.monotonic() + timeout
    last_check = time.monotonic()
    while time.monotonic() < deadline:
        if healthy_once(url):
            return True, ""
        if time.monotonic() - last_check >= 2:
            if not running(name):
                return False, "the container stopped while starting"
            last_check = time.monotonic()
        time.sleep(0.5)
    return False, f"no 2xx from {url} within {timeout:.0f}s"


def logs_tail(name: str, n: int = LOG_TAIL) -> str:
    r = docker(["logs", "--tail", str(n), name], timeout=30)
    return (r.stdout + r.stderr).strip()


def exists(name: str) -> bool:
    return docker(["inspect", "-f", "{{.Id}}", name], timeout=30).returncode == 0


def labels(name: str) -> dict:
    r = docker(["inspect", "-f", "{{json .Config.Labels}}", name], timeout=30)
    if r.returncode != 0:
        raise BoxError(f"no container named {name!r}: {r.stderr.strip()}")
    try:
        return json.loads(r.stdout.strip() or "{}") or {}
    except ValueError:
        return {}


def up(a) -> dict:
    a.health = normalize_health(a.health)
    _check_inputs(a.name, a.volume_name, a.env, a.container_port_env)
    if exists(a.name):
        if not a.replace:
            raise BoxError(f"a container named {a.name!r} exists; pass --replace or run `box.py down` first")
        docker(["rm", "-f", a.name])
    args = build_run_args(a.image, a.name, a.port, a.container_port, a.container_port_env, a.cpus, a.memory,
                          a.health, a.volume_name, a.env)
    started = time.monotonic()
    r = docker(args, timeout=300)
    if r.returncode != 0:
        raise BoxError(f"docker run failed: {r.stderr.strip()}")
    url = f"http://127.0.0.1:{a.port}"
    ok, why = wait_healthy(a.name, url + a.health, a.health_timeout)
    if not ok:
        tail = logs_tail(a.name)
        docker(["rm", "-f", a.name])
        raise BoxError(f"{why}; container removed", logs=tail)
    return {"name": a.name, "url": url, "health": url + a.health, "started_s": round(time.monotonic() - started, 2),
            "container_id": r.stdout.strip()[:12], "image": a.image, "cpus": a.cpus, "memory": a.memory}


def down(a) -> dict:
    r = docker(["rm", "-f", a.name])
    return {"name": a.name, "removed": r.returncode == 0}


def restart(a) -> dict:
    meta = labels(a.name)
    url, health = meta.get(LABEL_URL), meta.get(LABEL_HEALTH)
    if not url or not health:
        raise BoxError(f"{a.name!r} was not started by box.py (no {LABEL_URL} label)")
    started = time.monotonic()
    steps = [["kill", a.name], ["start", a.name]] if a.hard else [["restart", a.name]]
    for step in steps:
        r = docker(step)
        if r.returncode != 0:
            raise BoxError(f"docker {step[0]} failed: {r.stderr.strip()}")
    ok, why = wait_healthy(a.name, url + health, a.health_timeout)
    if not ok:
        raise BoxError(why, logs=logs_tail(a.name))
    return {"name": a.name, "url": url, "mode": "hard" if a.hard else "graceful",
            "restarted_s": round(time.monotonic() - started, 2)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="action", required=True)
    u = sub.add_parser("up")
    u.add_argument("--image", required=True)
    u.add_argument("--name", required=True)
    u.add_argument("--port", type=int, required=True, help="host port, bound on 127.0.0.1")
    u.add_argument("--container-port", type=int, default=8080)
    u.add_argument("--container-port-env", default="PORT")
    u.add_argument("--cpus", default="2")
    u.add_argument("--memory", default="3g")
    u.add_argument("--health", default="/health")
    u.add_argument("--health-timeout", type=float, default=60)
    u.add_argument("--volume-name", help="NAME:/path, a named volume to mount")
    u.add_argument("--env", action="append", default=[], help="extra KEY=VALUE, repeatable")
    u.add_argument("--replace", action="store_true", help="remove an existing container of that name first")
    d = sub.add_parser("down")
    d.add_argument("--name", required=True)
    r = sub.add_parser("restart")
    r.add_argument("--name", required=True)
    r.add_argument("--hard", action="store_true", help="docker kill + docker start")
    r.add_argument("--health-timeout", type=float, default=60)
    lg = sub.add_parser("logs")
    lg.add_argument("--name", required=True)
    lg.add_argument("--tail", type=int, default=50)
    a = ap.parse_args(argv)
    try:
        if a.action == "logs":
            print(logs_tail(a.name, a.tail))
            return 0
        result = {"up": up, "down": down, "restart": restart}[a.action](a)
    except BoxError as e:
        print(json.dumps({"error": str(e), **e.extra}, indent=2))
        return e.code
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
