"""Endpoint contract check for the stage-1 counter service.

Standard library only. Talks to a running service over HTTP and prints one
PASS/FAIL line per check, tagged with the requirement id it covers. Exits 0 when
every check passes, 1 otherwise, 2 when the service cannot be reached.

    python evidence/design/stage-1/contract_check.py http://127.0.0.1:8080 [--fresh] [--iterations 100] [--seed N]

--fresh asserts the counter reads 0 before anything else touches it (R1.4); use it
only against a service that has just started.
"""
from __future__ import annotations

import argparse
import http.client
import json
import random
import sys
import time
import urllib.parse

REQUEST_TIMEOUT_S = 5.0
RESET_TIMEOUT_S = 10.0
MAX_SEED = 1_000_000


class Response:
    def __init__(self, status: int, content_type: str, body: bytes):
        self.status = status
        self.content_type = content_type
        self.body = body

    def json(self):
        try:
            return json.loads(self.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return None


PORTS_EXHAUSTED = 10048  # WSAEADDRINUSE: this machine ran out of ephemeral client ports


def connect(host: str, port: int, timeout: float) -> http.client.HTTPConnection:
    """Open a connection, retrying only when the client host has no free local port.

    Nothing has been sent at that point, so a retry never repeats a request.
    """
    for attempt in range(40):
        conn = http.client.HTTPConnection(host, port, timeout=timeout)
        try:
            conn.connect()
            return conn
        except OSError as exc:
            conn.close()
            if getattr(exc, "winerror", None) != PORTS_EXHAUSTED or attempt == 39:
                raise
            time.sleep(0.5)
    raise AssertionError("unreachable")


class Client:
    def __init__(self, base_url: str):
        parsed = urllib.parse.urlsplit(base_url)
        if parsed.scheme != "http" or not parsed.hostname:
            raise ValueError(f"expected an http:// base URL, got {base_url!r}")
        self.host = parsed.hostname
        self.port = parsed.port or 80
        self.prefix = parsed.path.rstrip("/")

    def request(self, method: str, path: str, body: bytes | None = None,
                content_type: str | None = None, timeout: float = REQUEST_TIMEOUT_S) -> Response:
        conn = connect(self.host, self.port, timeout)
        headers = {"Connection": "close"}
        if content_type:
            headers["Content-Type"] = content_type
        if method == "POST":
            headers["Content-Length"] = str(len(body or b""))
        try:
            conn.request(method, self.prefix + path, body=body, headers=headers)
            resp = conn.getresponse()
            return Response(resp.status, resp.getheader("Content-Type", ""), resp.read())
        finally:
            conn.close()

    def read(self) -> Response:
        return self.request("GET", "/counter")

    def increment(self, body: bytes | None = None, content_type: str | None = None) -> Response:
        return self.request("POST", "/counter/increment", body, content_type)

    def reset(self, value) -> Response:
        payload = json.dumps({"value": value}).encode()
        return self.request("POST", "/_test/reset", payload, "application/json", RESET_TIMEOUT_S)


class Report:
    def __init__(self):
        self.failures = 0
        self.total = 0

    def check(self, req: str, name: str, ok: bool, detail: str = "") -> bool:
        self.total += 1
        if not ok:
            self.failures += 1
        line = f"{'PASS' if ok else 'FAIL'} {req:<6} {name}"
        if detail and not ok:
            line += f" -- {detail}"
        print(line, flush=True)
        return ok


def is_json_type(content_type: str) -> bool:
    """application/json, optionally with charset=utf-8 and nothing else (R1.10)."""
    parts = [p.strip().lower() for p in content_type.split(";")]
    if parts[0] != "application/json":
        return False
    return all(p.replace(" ", "") in ("charset=utf-8", "") for p in parts[1:])


def value_of(resp: Response):
    """The integer in a {"value": N} body, or None if the body has any other shape."""
    data = resp.json()
    if isinstance(data, dict) and set(data) == {"value"}:
        v = data["value"]
        if isinstance(v, int) and not isinstance(v, bool):
            return v
    return None


def describe(resp: Response) -> str:
    return f"status={resp.status} type={resp.content_type!r} body={resp.body[:120]!r}"


def expect_value(rep: Report, req: str, name: str, resp: Response, expected: int) -> bool:
    ok = (resp.status == 200 and is_json_type(resp.content_type)
          and value_of(resp) == expected)
    return rep.check(req, name, ok, f"expected 200 {{\"value\":{expected}}}; got {describe(resp)}")


def expect_reset(rep: Report, req: str, name: str, resp: Response) -> bool:
    return rep.check(req, name, resp.status == 204 and resp.body == b"",
                     f"expected 204 with empty body; got {describe(resp)}")


def check_fresh(c: Client, rep: Report) -> None:
    expect_value(rep, "R1.4", "counter starts at 0", c.read(), 0)


def check_health(c: Client, rep: Report, rng: random.Random) -> None:
    seed = rng.randint(0, MAX_SEED)
    c.reset(seed)
    resp = c.request("GET", "/health")
    rep.check("R1.11", "GET /health -> 200 {\"status\":\"ok\"}",
              resp.status == 200 and resp.json() == {"status": "ok"}, describe(resp))
    rep.check("R1.10", "GET /health Content-Type is application/json",
              is_json_type(resp.content_type), describe(resp))
    expect_value(rep, "R1.11", "GET /health leaves the counter unchanged", c.read(), seed)


def check_read(c: Client, rep: Report, rng: random.Random) -> None:
    seed = rng.randint(0, MAX_SEED)
    c.reset(seed)
    first = c.read()
    expect_value(rep, "R1.12", f"GET /counter returns current value {seed}", first, seed)
    rep.check("R1.10", "GET /counter Content-Type is application/json",
              is_json_type(first.content_type), describe(first))
    for _ in range(3):
        c.read()
    expect_value(rep, "R1.12", "repeated GET /counter does not change it", c.read(), seed)


def check_increment(c: Client, rep: Report, rng: random.Random) -> None:
    seed = rng.randint(0, MAX_SEED - 10)
    c.reset(seed)
    resp = c.increment()
    expect_value(rep, "R1.13", "increment adds exactly 1 and returns the new value", resp, seed + 1)
    rep.check("R1.10", "POST /counter/increment Content-Type is application/json",
              is_json_type(resp.content_type), describe(resp))
    expect_value(rep, "R1.18", "increment accepts an empty body with no Content-Type",
                 c.increment(), seed + 2)
    expect_value(rep, "R1.18", "increment accepts {} with application/json",
                 c.increment(b"{}", "application/json"), seed + 3)
    expect_value(rep, "R1.13", "read after increments sees the new value", c.read(), seed + 3)


def check_reset(c: Client, rep: Report, rng: random.Random) -> None:
    seed = rng.randint(0, MAX_SEED)
    expect_reset(rep, "R1.14", f"reset to {seed} -> 204 with empty body", c.reset(seed))
    expect_value(rep, "R1.14", "reset replaces the value", c.read(), seed)


def check_example_sequence(c: Client, rep: Report) -> None:
    expect_reset(rep, "R1.17", "reset to 7", c.reset(7))
    expect_value(rep, "R1.17", "first increment from 7 returns 8", c.increment(), 8)
    expect_value(rep, "R1.17", "second increment returns 9", c.increment(), 9)
    expect_value(rep, "R1.17", "next read returns 9", c.read(), 9)


def check_bounds(c: Client, rep: Report) -> None:
    for bound in (0, MAX_SEED):
        expect_reset(rep, "R1.21", f"reset to {bound} accepted", c.reset(bound))
        expect_value(rep, "R1.21", f"read after reset to {bound}", c.read(), bound)
        expect_value(rep, "R1.21", f"increment after reset to {bound}", c.increment(), bound + 1)


def check_repeated_resets(c: Client, rep: Report, rng: random.Random, iterations: int) -> None:
    sync_bad: list[str] = []
    state_bad: list[str] = []
    for i in range(iterations):
        seed = rng.randint(0, MAX_SEED)
        resp = c.reset(seed)
        got = c.read()
        if resp.status != 204 or value_of(got) != seed:
            sync_bad.append(f"#{i} reset {seed}: {resp.status}, read {describe(got)}")
        bumps = rng.randint(0, 3)
        for _ in range(bumps):
            c.increment()
        got = c.read()
        if value_of(got) != seed + bumps:
            state_bad.append(f"#{i} {seed}+{bumps}: read {describe(got)}")
    rep.check("R1.20", f"next read sees the seeded value ({iterations} resets)",
              not sync_bad, "; ".join(sync_bad[:3]))
    rep.check("R1.22", f"no earlier state remains across {iterations} resets",
              not state_bad, "; ".join(state_bad[:3]))


def check_rulings(c: Client, rep: Report, rng: random.Random) -> None:
    """Behaviour fixed by the Lead's rulings R-2 and R-3, beyond the spec's happy path."""
    seed = rng.randint(0, MAX_SEED)
    c.reset(seed)
    bad = c.request("POST", "/_test/reset", b"{\"value\":\"x\"}", "application/json", RESET_TIMEOUT_S)
    rep.check("R-2", "malformed reset -> 400 JSON",
              bad.status == 400 and is_json_type(bad.content_type), describe(bad))
    expect_value(rep, "R-2", "malformed reset leaves the counter unchanged", c.read(), seed)
    missing = c.request("GET", "/no-such-path")
    rep.check("R-3", "unknown path -> 404 JSON",
              missing.status == 404 and is_json_type(missing.content_type), describe(missing))
    wrong = c.request("GET", "/counter/increment")
    rep.check("R-3", "wrong method -> 405 JSON",
              wrong.status == 405 and is_json_type(wrong.content_type), describe(wrong))
    expect_value(rep, "R-3", "rejected requests leave the counter unchanged", c.read(), seed)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("base_url", help="for example http://127.0.0.1:8080")
    parser.add_argument("--fresh", action="store_true",
                        help="the service has just started; assert the counter reads 0 first")
    parser.add_argument("--iterations", type=int, default=100,
                        help="reset/read rounds for R1.20 and R1.22 (default 100)")
    parser.add_argument("--seed", type=int, default=None, help="random seed (default: random)")
    args = parser.parse_args(argv)

    seed = args.seed if args.seed is not None else random.SystemRandom().randrange(2**32)
    rng = random.Random(seed)
    client = Client(args.base_url)
    rep = Report()
    print(f"contract_check {args.base_url} seed={seed}", flush=True)

    try:
        if args.fresh:
            check_fresh(client, rep)
        check_health(client, rep, rng)
        check_read(client, rep, rng)
        check_increment(client, rep, rng)
        check_reset(client, rep, rng)
        check_example_sequence(client, rep)
        check_bounds(client, rep)
        check_repeated_resets(client, rep, rng, args.iterations)
        check_rulings(client, rep, rng)
    except OSError as exc:
        print(f"ERROR service unreachable or timed out: {exc!r}", flush=True)
        return 2

    print(f"{rep.total - rep.failures}/{rep.total} passed", flush=True)
    return 1 if rep.failures else 0


if __name__ == "__main__":
    sys.exit(main())
