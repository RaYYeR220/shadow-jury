"""Check that a black-box HTTP suite can fail, without reading the product's code.

A reverse proxy sits between the suite and the real service and changes exactly one
thing in the responses: a status code, one key, one number, one flag, the order or
length of one list, one string, or the timing. Each such change is a mutant. A suite
that still passes with a mutant in place did not notice the change; a suite that fails
"killed" it. The share of mutants killed says how much the suite actually checks.

    python faultproxy.py plan --seed S --count N --out plan.json [--delay-s 1.2]
    python faultproxy.py serve --upstream http://127.0.0.1:P --listen 127.0.0.1:Q --mutant K
                         --plan plan.json [--stats stats.json]
    python faultproxy.py run --upstream URL --plan plan.json --suite-cmd "<shell command using {url}>"
                         --out kills.json [--mutants 1-20] [--suite-timeout 600] [--cwd DIR]
                         [--min-kill-rate 0.8]

Mutant 0 is the control: the proxy forwards everything untouched. `run` starts with it,
and stops (exit 1) if the suite is red against the real service or never sent a request
through the proxy. It then runs the suite once per mutant, each time behind a fresh
proxy on a free port, with {url} in the command replaced by the proxy's base URL.

Families (each mutant applies one, on a deterministic trigger):

    status_2xx_to_2xx   a 2xx status becomes another 2xx
    status_2xx_to_4xx   a 2xx status becomes a 4xx
    status_4xx_to_4xx   a 4xx status becomes a different 4xx
    drop_key            one key is removed from a JSON object
    int_shift           one integer value is moved by +1 or -1
    bool_flip           one boolean value is negated
    array_reverse       one JSON array whose reverse differs from it is reversed
    array_truncate      the last item of one non-empty JSON array is removed
    string_swap         one string value is replaced by a different string
    delay               the response is held for delay_s seconds (default 1.2)

A trigger filters on the request method, the status class and, for JSON families, the
top-level JSON type, and fires on the nth matching response or on every one. Inside a
matching JSON body the target (which key, number, list or string) is chosen by the
mutant's `pick` modulo the number of candidates, in document order, so a given response
is always changed the same way.

A mutant whose trigger never fired is reported as not applied: whether the suite passed
or failed then says nothing about the mutant, so it is left out of the kill rate. A
suite that fails while an unapplied mutant was in place is flaky, and those ids are
listed under `unapplied_failed`.

Exit codes: `run` 0 when the control passed (and the kill rate met --min-kill-rate),
1 otherwise; 2 on usage errors.
"""
from __future__ import annotations

import argparse
import http.client
import json
import os
import random
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

try:
    from factory.tools.bg import kill_tree
except ImportError:  # run as a script
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from bg import kill_tree

FAMILIES = ("status_2xx_to_2xx", "status_2xx_to_4xx", "status_4xx_to_4xx", "drop_key", "int_shift",
            "bool_flip", "array_reverse", "array_truncate", "string_swap", "delay")
JSON_FAMILIES = {"drop_key", "int_shift", "bool_flip", "array_reverse", "array_truncate", "string_swap"}
STATUS_TARGETS = {
    "status_2xx_to_2xx": (200, 201, 202),
    "status_2xx_to_4xx": (400, 403, 404, 409, 422),
    "status_4xx_to_4xx": (400, 401, 403, 404, 405, 409, 410, 422, 429),
}
METHOD_CHOICES = (None, None, None, "GET", "GET", "POST", "POST", "PUT", "PATCH", "DELETE")
NTH_CHOICES = (1, 1, 2, 3, None)
HOP_HEADERS = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer",
               "trailers", "transfer-encoding", "upgrade"}
NO_BODY_STATUSES = {204, 304}
TAIL_LINES = 20


class UsageError(Exception):
    pass


# --- plan ---------------------------------------------------------------------------------

def _ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def describe_trigger(m: dict) -> str:
    t = m["trigger"]
    noun = "response"
    if m["family"] in JSON_FAMILIES:
        noun = "JSON response"
        if t.get("top"):
            noun += f" whose top-level value is an {t['top']}"
    parts = []
    if t.get("method"):
        parts.append(f"to {t['method']}")
    if t.get("status"):
        parts.append(f"with status {t['status']}")
    tail = (" " + " ".join(parts)) if parts else ""
    where = f"the {_ordinal(t['nth'])} {noun}{tail}" if t.get("nth") else f"every {noun}{tail}"
    if m["family"] in JSON_FAMILIES:
        where += " that has a target for the change"
    return where


def make_plan(seed: int, count: int, delay_s: float = 1.2) -> dict:
    """`count` mutants, cycling through every family (in a seeded order) before repeating one."""
    if count < 1:
        raise UsageError("--count must be at least 1")
    rng = random.Random(seed)
    order: list[str] = []
    mutants = []
    for i in range(count):
        if not order:
            order = list(FAMILIES)
            rng.shuffle(order)
        family = order.pop()
        trigger = {"method": rng.choice(METHOD_CHOICES), "status": None, "top": None,
                   "nth": rng.choice(NTH_CHOICES)}
        if family in ("status_2xx_to_2xx", "status_2xx_to_4xx"):
            trigger["status"] = "2xx"
        elif family == "status_4xx_to_4xx":
            trigger["status"] = "4xx"
        elif family == "delay":
            trigger["status"] = rng.choice((None, "2xx"))
        else:
            trigger["status"] = rng.choice((None, "2xx", "2xx", "4xx"))
            trigger["top"] = rng.choice((None, None, "object", "array"))
        m = {"id": i + 1, "family": family, "trigger": trigger, "pick": rng.randrange(1_000_000),
             "delta": rng.choice((1, -1)) if family == "int_shift" else None}
        m["trigger_text"] = describe_trigger(m)
        mutants.append(m)
    return {"seed": seed, "delay_s": delay_s, "mutants": mutants}


def load_plan(path) -> dict:
    try:
        plan = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        raise UsageError(f"plan unreadable: {path}: {e}") from None
    if not isinstance(plan, dict) or not isinstance(plan.get("mutants"), list):
        raise UsageError(f"not a plan file: {path}")
    for m in plan["mutants"]:
        if (not isinstance(m, dict) or m.get("family") not in FAMILIES or not isinstance(m.get("id"), int)
                or not isinstance(m.get("trigger"), dict) or not isinstance(m.get("pick"), int)):
            raise UsageError(f"bad mutant entry in {path}: {m!r}")
    return plan


def find_mutant(plan: dict, mutant_id: int) -> dict | None:
    if mutant_id == 0:
        return None
    for m in plan["mutants"]:
        if m["id"] == mutant_id:
            return m
    raise UsageError(f"mutant {mutant_id} is not in the plan")


def parse_ids(spec: str | None, plan: dict) -> list[int]:
    known = [m["id"] for m in plan["mutants"]]
    if not spec:
        return known
    ids = []
    for part in spec.split(","):
        part = part.strip()
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
        if not m:
            raise UsageError(f"bad --mutants item {part!r}; use e.g. 1-20 or 1,3,5-7")
        lo, hi = int(m.group(1)), int(m.group(2) or m.group(1))
        ids.extend(range(lo, hi + 1))
    missing = [i for i in ids if i not in known and i != 0]
    if missing:
        raise UsageError(f"mutants not in the plan: {missing[:10]}")
    return [i for i in dict.fromkeys(ids) if i != 0]


# --- JSON targets -------------------------------------------------------------------------

def _walk(value, path=()):
    yield path, value
    if isinstance(value, dict):
        for k, v in value.items():
            yield from _walk(v, path + (k,))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _walk(v, path + (i,))


def _get(doc, path):
    for k in path:
        doc = doc[k]
    return doc


def _set(doc, path, value):
    if not path:
        return value
    _get(doc, path[:-1])[path[-1]] = value
    return doc


def targets(doc, family: str) -> list[tuple]:
    """Paths (tuples of keys and indexes) of every place `family` can change, in document order."""
    out = []
    for path, value in _walk(doc):
        if family == "drop_key" and path and isinstance(_get(doc, path[:-1]), dict):
            out.append(path)
        elif family == "int_shift" and isinstance(value, int) and not isinstance(value, bool):
            out.append(path)
        elif family == "bool_flip" and isinstance(value, bool):
            out.append(path)
        elif family == "string_swap" and isinstance(value, str):
            out.append(path)
        elif family == "array_reverse" and isinstance(value, list) and len(value) >= 2 and value[::-1] != value:
            out.append(path)
        elif family == "array_truncate" and isinstance(value, list) and value:
            out.append(path)
    return out


def apply_json(doc, family: str, path: tuple, mutant: dict):
    """Return the document with the change made at `path`."""
    value = _get(doc, path)
    if family == "drop_key":
        del _get(doc, path[:-1])[path[-1]]
        return doc
    if family == "int_shift":
        return _set(doc, path, value + (mutant.get("delta") or 1))
    if family == "bool_flip":
        return _set(doc, path, not value)
    if family == "string_swap":
        new = f"mutant{mutant['id']}"
        return _set(doc, path, new if new != value else new + "x")
    if family == "array_reverse":
        return _set(doc, path, value[::-1])
    if family == "array_truncate":
        return _set(doc, path, value[:-1])
    raise ValueError(family)


def _parse_json(headers: list[tuple[str, str]], body: bytes):
    """(document, True) when the body is JSON; (None, False) otherwise."""
    ctype = next((v for k, v in headers if k.lower() == "content-type"), "")
    stripped = body.lstrip()
    if not stripped or ("json" not in ctype.lower() and stripped[:1] not in (b"{", b"[")):
        return None, False
    try:
        return json.loads(body.decode("utf-8-sig")), True
    except (UnicodeDecodeError, ValueError):
        return None, False


# --- the mutant at run time ---------------------------------------------------------------

class Mutator:
    """Counts matching responses and applies one mutant's change on its trigger. Thread-safe."""

    def __init__(self, mutant: dict | None, delay_s: float = 1.2):
        self.mutant = mutant
        self.delay_s = float(delay_s)
        self.lock = threading.Lock()
        self.requests = 0
        self.matched = 0
        self.applied = 0

    def stats(self) -> dict:
        with self.lock:
            return {"mutant": self.mutant["id"] if self.mutant else 0, "requests": self.requests,
                    "matched": self.matched, "applied": self.applied}

    def _fires(self) -> bool:
        with self.lock:
            self.matched += 1
            nth = self.mutant["trigger"].get("nth")
            fire = nth is None or self.matched == nth
            if fire:
                self.applied += 1
            return fire

    def process(self, method: str, status: int, headers: list, body: bytes):
        """(status, headers, body, delay seconds) after the mutant, if any, had its say."""
        with self.lock:
            self.requests += 1
        m = self.mutant
        unchanged = (status, headers, body, 0.0)
        if m is None:
            return unchanged
        t, family = m["trigger"], m["family"]
        if t.get("method") and method.upper() != t["method"]:
            return unchanged
        if t.get("status") and f"{status // 100}xx" != t["status"]:
            return unchanged
        if family in STATUS_TARGETS:
            if not self._fires():
                return unchanged
            choices = [c for c in STATUS_TARGETS[family] if c != status]
            return choices[m["pick"] % len(choices)], headers, body, 0.0
        if family == "delay":
            return status, headers, body, (self.delay_s if self._fires() else 0.0)
        doc, ok = _parse_json(headers, body)
        if not ok:
            return unchanged
        top = t.get("top")
        if (top == "object" and not isinstance(doc, dict)) or (top == "array" and not isinstance(doc, list)):
            return unchanged
        spots = targets(doc, family)
        if not spots or not self._fires():
            return unchanged
        doc = apply_json(doc, family, spots[m["pick"] % len(spots)], m)
        return status, headers, json.dumps(doc, separators=(",", ":"), ensure_ascii=False).encode("utf-8"), 0.0


# --- proxy --------------------------------------------------------------------------------

class ProxyServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, listen: tuple[str, int], upstream: str, mutator: Mutator, upstream_timeout: float = 60,
                 stats_path: Path | None = None):
        u = urlsplit(upstream)
        if u.scheme != "http" or not u.hostname:
            raise UsageError(f"--upstream must be an http:// URL, got {upstream!r}")
        super().__init__(listen, ProxyHandler)
        self.up_host, self.up_port = u.hostname, u.port or 80
        self.up_prefix = u.path.rstrip("/")
        self.up_base = f"http://{u.netloc}"
        self.mutator = mutator
        self.upstream_timeout = upstream_timeout
        self.stats_path = stats_path
        self.stats_lock = threading.Lock()

    @property
    def url(self) -> str:
        host, port = self.server_address[:2]
        return f"http://{host}:{port}"


class ProxyHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: ProxyServer

    def log_message(self, *args):
        pass

    def _read_body(self) -> bytes | None:
        if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
            chunks = []
            while True:
                size = int(self.rfile.readline().split(b";")[0].strip() or b"0", 16)
                if size == 0:
                    while self.rfile.readline() not in (b"\r\n", b"\n", b""):
                        pass
                    break
                chunks.append(self.rfile.read(size))
                self.rfile.readline()
            return b"".join(chunks)
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length) if length else None

    def _forward(self):
        srv = self.server
        body = self._read_body()
        skip = HOP_HEADERS | {"host", "content-length", "accept-encoding"}
        headers = {k: v for k, v in self.headers.items() if k.lower() not in skip}
        headers["Accept-Encoding"] = "identity"
        try:
            conn = http.client.HTTPConnection(srv.up_host, srv.up_port, timeout=srv.upstream_timeout)
            try:
                conn.request(self.command, srv.up_prefix + self.path, body=body, headers=headers)
                resp = conn.getresponse()
                data = resp.read()
                status, rheaders = resp.status, resp.getheaders()
            finally:
                conn.close()
        except (OSError, http.client.HTTPException) as e:
            status, rheaders = 502, [("Content-Type", "application/json")]
            data = json.dumps({"proxy_error": str(e)}).encode()
        status, rheaders, data, delay = srv.mutator.process(self.command, status, rheaders, data)
        if srv.stats_path:
            with srv.stats_lock:
                srv.stats_path.write_text(json.dumps(srv.mutator.stats()), encoding="utf-8")
        if delay:
            time.sleep(delay)
        self.send_response(status)
        base = srv.up_base + srv.up_prefix
        for k, v in rheaders:
            low = k.lower()
            if low in HOP_HEADERS or low in ("content-length", "date", "server"):
                continue
            if low == "location" and v.startswith(base):
                v = srv.url + v[len(base):]
            self.send_header(k, v)
        no_body = status in NO_BODY_STATUSES or 100 <= status < 200
        if not no_body:
            self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD" and not no_body:
            self.wfile.write(data)

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = _forward


def start_proxy(upstream: str, mutator: Mutator, host: str = "127.0.0.1", port: int = 0,
                stats_path: Path | None = None) -> ProxyServer:
    srv = ProxyServer((host, port), upstream, mutator, stats_path=stats_path)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    return srv


def stop_proxy(srv: ProxyServer) -> None:
    srv.shutdown()
    srv.server_close()


# --- run ----------------------------------------------------------------------------------

def _tail(path: Path, n: int = TAIL_LINES) -> str:
    try:
        return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-n:])
    except OSError:
        return ""


def run_suite(cmd: str, cwd, log: Path, timeout: float) -> dict:
    """Run a shell command with its output in `log`; kill the whole tree on timeout."""
    started = time.monotonic()
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    with open(log, "wb") as fh:
        proc = subprocess.Popen(cmd, shell=True, cwd=cwd, stdin=subprocess.DEVNULL, stdout=fh,
                                stderr=subprocess.STDOUT, **kwargs)
        try:
            code, timed_out = proc.wait(timeout=timeout), False
        except subprocess.TimeoutExpired:
            kill_tree(proc.pid)
            proc.wait()
            code, timed_out = None, True
    return {"exit_code": code, "timed_out": timed_out, "duration_s": round(time.monotonic() - started, 2),
            "passed": code == 0 and not timed_out}


def run_one(upstream: str, plan: dict, mutant_id: int, suite_cmd: str, cwd, log: Path, timeout: float) -> dict:
    mutator = Mutator(find_mutant(plan, mutant_id), plan.get("delay_s", 1.2))
    srv = start_proxy(upstream, mutator)
    try:
        result = run_suite(suite_cmd.replace("{url}", srv.url), cwd, log, timeout)
    finally:
        stop_proxy(srv)
    result.update(mutator.stats())
    return result


def run_all(upstream: str, plan: dict, ids: list[int], suite_cmd: str, out: Path, cwd=None,
            timeout: float = 600, min_kill_rate: float | None = None) -> tuple[dict, int]:
    logs = out.parent / (out.stem + "-logs")
    logs.mkdir(parents=True, exist_ok=True)
    report = {"upstream": upstream, "suite_cmd": suite_cmd, "seed": plan.get("seed"), "logs": str(logs),
              "control_passed": False, "control": None, "mutants": [], "killed": 0, "applied": 0,
              "kill_rate": None, "unapplied": [], "unapplied_failed": [], "error": None}
    control = run_one(upstream, plan, 0, suite_cmd, cwd, logs / "m0.log", timeout)
    control["output_tail"] = _tail(logs / "m0.log")
    report["control"] = control
    if not control["passed"]:
        report["error"] = "the suite fails against the real service (mutant 0); fix that first"
        return report, 1
    if control["requests"] == 0:
        report["error"] = "the suite sent no request through the proxy; does --suite-cmd use {url}?"
        return report, 1
    report["control_passed"] = True
    by_id = {m["id"]: m for m in plan["mutants"]}
    for mid in ids:
        m = by_id[mid]
        r = run_one(upstream, plan, mid, suite_cmd, cwd, logs / f"m{mid}.log", timeout)
        entry = {"id": mid, "family": m["family"], "trigger": m.get("trigger_text") or describe_trigger(m),
                 "killed": not r["passed"], "applied": r["applied"] > 0, "applied_count": r["applied"],
                 "matched": r["matched"], "requests": r["requests"], "exit_code": r["exit_code"],
                 "timed_out": r["timed_out"], "duration_s": r["duration_s"]}
        report["mutants"].append(entry)
        if entry["applied"]:
            report["applied"] += 1
            report["killed"] += int(entry["killed"])
        else:
            report["unapplied"].append(mid)
            if entry["killed"]:
                report["unapplied_failed"].append(mid)
    if report["applied"]:
        report["kill_rate"] = round(report["killed"] / report["applied"], 4)
    code = 0
    if min_kill_rate is not None and (report["kill_rate"] or 0) < min_kill_rate:
        report["error"] = f"kill rate {report['kill_rate']} is below {min_kill_rate}"
        code = 1
    return report, code


# --- CLI ----------------------------------------------------------------------------------

def _listen(spec: str) -> tuple[str, int]:
    host, _, port = spec.rpartition(":")
    if not host or not port.isdigit():
        raise UsageError(f"--listen must be host:port, got {spec!r}")
    return host, int(port)


def _write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(obj, indent=2) + "\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="action", required=True)
    p = sub.add_parser("plan", help="generate N deterministic mutants from a seed")
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--count", type=int, required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--delay-s", type=float, default=1.2)
    s = sub.add_parser("serve", help="run one mutant's proxy until interrupted")
    s.add_argument("--upstream", required=True)
    s.add_argument("--listen", required=True)
    s.add_argument("--mutant", type=int, required=True)
    s.add_argument("--plan", required=True)
    s.add_argument("--stats", help="keep {mutant, requests, matched, applied} in this file")
    r = sub.add_parser("run", help="run the suite against the control and each mutant")
    r.add_argument("--upstream", required=True)
    r.add_argument("--plan", required=True)
    r.add_argument("--suite-cmd", required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--mutants")
    r.add_argument("--suite-timeout", type=float, default=600)
    r.add_argument("--cwd")
    r.add_argument("--min-kill-rate", type=float)
    a = ap.parse_args(argv)
    try:
        if a.action == "plan":
            plan = make_plan(a.seed, a.count, a.delay_s)
            _write_json(Path(a.out), plan)
            print(json.dumps({"out": a.out, "mutants": len(plan["mutants"]),
                              "families": sorted({m["family"] for m in plan["mutants"]})}))
            return 0
        plan = load_plan(a.plan)
        if a.action == "serve":
            mutant = find_mutant(plan, a.mutant)
            srv = ProxyServer(_listen(a.listen), a.upstream, Mutator(mutant, plan.get("delay_s", 1.2)),
                              stats_path=Path(a.stats) if a.stats else None)
            print(json.dumps({"listen": srv.url, "upstream": a.upstream, "mutant": a.mutant,
                              "family": mutant["family"] if mutant else None,
                              "trigger": mutant.get("trigger_text") if mutant else None}), flush=True)
            try:
                srv.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                srv.server_close()
            return 0
        if "{url}" not in a.suite_cmd:
            raise UsageError("--suite-cmd must contain {url}")
        out = Path(a.out)
        report, code = run_all(a.upstream, plan, parse_ids(a.mutants, plan), a.suite_cmd, out, a.cwd,
                               a.suite_timeout, a.min_kill_rate)
        _write_json(out, report)
        print(json.dumps({k: report[k] for k in ("control_passed", "killed", "applied", "kill_rate",
                                                 "unapplied", "unapplied_failed", "error")}, indent=2))
        return code
    except UsageError as e:
        print(json.dumps({"error": str(e)}))
        return 2


if __name__ == "__main__":
    sys.exit(main())
