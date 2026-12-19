"""Contract check for `by` on POST /counter/increment (stage 4, ruling R-9).

Standard library only. One PASS/FAIL line per check, tagged with the requirement id.
Exits 0 when every check passes, 1 otherwise, 2 when the service cannot be reached.

Covers every row of R-9:
  - accepted: no body, whitespace, {}, {"by": 1}, {"by": 5} from 7 -> 12, extra keys
    next to a valid by, a large by;
  - rejected with 400 + JSON {"error": ...} and no state change: by 0, -1, "5", 1.5,
    2.0, 1e3, true, null, [], {}; invalid JSON; non-object JSON ([] and 5);
  - after every 400 the next increment works normally on the same keep-alive
    connection (same socket) and on a fresh one;
  - 20 clients sending by 1..20 at the same moment move the counter by exactly 210,
    no two are told the same value, and the responses chain without gaps.

    python evidence/design/stage-4/by_check.py http://127.0.0.1:8080 [--bursts 3]
"""
from __future__ import annotations

import argparse
import http.client
import json
import sys
import threading
import time
import urllib.parse

PORTS_EXHAUSTED = 10048  # WSAEADDRINUSE: this machine ran out of ephemeral client ports
INCREMENT = "/counter/increment"

ACCEPTED = [  # (name, body bytes or None, content type, amount added)
    ("no body", None, None, 1),
    ("whitespace body", b" \n\t ", "application/json", 1),
    ("{}", b"{}", "application/json", 1),
    ('{"by": 1}', b'{"by": 1}', "application/json", 1),
    ('{"by": 5}', b'{"by": 5}', "application/json", 5),
    ('{"by": 3, "note": "x"} (extra key ignored)', b'{"by": 3, "note": "x"}', "application/json", 3),
    ('{"by": 1000000}', b'{"by": 1000000}', "application/json", 1_000_000),
]

REJECTED = [  # (name, body bytes)
    ('{"by": 0}', b'{"by": 0}'),
    ('{"by": -1}', b'{"by": -1}'),
    ('{"by": "5"}', b'{"by": "5"}'),
    ('{"by": 1.5}', b'{"by": 1.5}'),
    ('{"by": 2.0}', b'{"by": 2.0}'),
    ('{"by": 1e3}', b'{"by": 1e3}'),
    ('{"by": true}', b'{"by": true}'),
    ('{"by": null}', b'{"by": null}'),
    ('{"by": []}', b'{"by": []}'),
    ('{"by": {}}', b'{"by": {}}'),
    ("invalid JSON", b'{"by": '),
    ("non-object JSON []", b"[]"),
    ("non-object JSON 5", b"5"),
]


def connect(host: str, port: int, timeout: float = 10) -> http.client.HTTPConnection:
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


class Reply:
    def __init__(self, status: int, content_type: str, body: bytes):
        self.status, self.content_type, self.body = status, content_type, body

    def json(self):
        try:
            return json.loads(self.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return None

    def value(self):
        doc = self.json()
        if self.status == 200 and isinstance(doc, dict) and set(doc) == {"value"}:
            v = doc["value"]
            if isinstance(v, int) and not isinstance(v, bool):
                return v
        return None

    def __repr__(self) -> str:
        return f"status={self.status} type={self.content_type!r} body={self.body[:120]!r}"


def send(conn: http.client.HTTPConnection, method: str, path: str,
         body: bytes | None = None, content_type: str | None = None) -> Reply:
    headers = {}
    if content_type:
        headers["Content-Type"] = content_type
    if method == "POST":
        headers["Content-Length"] = str(len(body or b""))
    conn.request(method, path, body=body, headers=headers)
    resp = conn.getresponse()
    return Reply(resp.status, resp.getheader("Content-Type", ""), resp.read())


class Checker:
    def __init__(self, base: str):
        parts = urllib.parse.urlsplit(base)
        self.host, self.port = parts.hostname, parts.port or 80
        self.failures = self.total = 0

    def check(self, req: str, name: str, ok: bool, detail="") -> bool:
        self.total += 1
        self.failures += 0 if ok else 1
        print(f"{'PASS' if ok else 'FAIL'} {req:<5} {name}" + (f" -- {detail}" if detail and not ok else ""),
              flush=True)
        return ok

    def once(self, method: str, path: str, body: bytes | None = None, content_type: str | None = None) -> Reply:
        conn = connect(self.host, self.port)
        try:
            return send(conn, method, path, body, content_type)
        finally:
            conn.close()

    def reset(self, value: int) -> None:
        reply = self.once("POST", "/_test/reset", json.dumps({"value": value}).encode(), "application/json")
        assert reply.status == 204, reply

    def read(self):
        return self.once("GET", "/counter").value()

    def example_rows(self) -> None:
        self.reset(7)
        reply = self.once("POST", INCREMENT, b'{"by": 5}', "application/json")
        self.check("R4.3", '{"by": 5} from 7 -> 200 {"value":12}', reply.value() == 12, repr(reply))
        for name, body, ctype in (("absent", None, None), ("{}", b"{}", "application/json"),
                                  ('{"by": 1}', b'{"by": 1}', "application/json")):
            self.reset(7)
            reply = self.once("POST", INCREMENT, body, ctype)
            self.check("R4.4", f"{name} from 7 -> 200 {{\"value\":8}}", reply.value() == 8, repr(reply))

    def accepted(self) -> None:
        self.reset(7)
        expected = 7
        conn = connect(self.host, self.port)
        try:
            for name, body, ctype, amount in ACCEPTED:
                expected += amount
                reply = send(conn, "POST", INCREMENT, body, ctype)
                req = "R4.7" if name in ("no body", "{}", "whitespace body") else "R4.2"
                self.check(req, f"{name} adds {amount} -> {expected}", reply.value() == expected, repr(reply))
        finally:
            conn.close()
        self.check("R4.2", "read after accepted bodies agrees", self.read() == expected)

    def rejected(self) -> None:
        conn = connect(self.host, self.port)
        try:
            for name, body in REJECTED:
                self.reset(7)
                sock = conn.sock
                reply = send(conn, "POST", INCREMENT, body, "application/json")
                doc = reply.json()
                self.check("R4.5", f"{name} -> 400 JSON {{\"error\":...}}",
                           reply.status == 400 and reply.content_type.split(";")[0].strip() == "application/json"
                           and isinstance(doc, dict) and "error" in doc, repr(reply))
                self.check("R4.6", f"{name} leaves the value at 7", self.read() == 7)
                after = send(conn, "POST", INCREMENT)
                self.check("R4.6", f"after {name}: next increment on the same connection -> 8",
                           after.value() == 8 and conn.sock is sock and sock is not None,
                           f"{after!r} same_socket={conn.sock is sock}")
                fresh = self.once("POST", INCREMENT, b"{}", "application/json")
                self.check("R4.6", f"after {name}: next increment on a new connection -> 9",
                           fresh.value() == 9, repr(fresh))
        finally:
            conn.close()

    def burst(self, seed: int) -> None:
        """20 clients send by 1..20 together: +210 exactly, values distinct and chained."""
        self.reset(seed)
        conns = [connect(self.host, self.port) for _ in range(20)]
        gate = threading.Barrier(20)
        results: list = [None] * 20

        def client(i: int) -> None:
            gate.wait()
            try:
                results[i] = send(conns[i], "POST", INCREMENT, json.dumps({"by": i + 1}).encode(),
                                  "application/json")
            except OSError as exc:
                results[i] = exc

        threads = [threading.Thread(target=client, args=(i,), daemon=True) for i in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=15)
        for conn in conns:
            conn.close()

        bad = [f"by={i + 1}: {r!r}" for i, r in enumerate(results) if not isinstance(r, Reply) or r.value() is None]
        self.check("R4.9", f"seed {seed}: all 20 by-requests returned 200", not bad, "; ".join(bad[:3]))
        if bad:
            return
        values = [r.value() for r in results]
        self.check("R4.9", f"seed {seed}: no two clients told the same value", len(set(values)) == 20,
                   str(sorted(values)))
        chain, prev = True, seed
        for by, value in sorted(((i + 1, v) for i, v in enumerate(values)), key=lambda p: p[1]):
            chain &= value - by == prev
            prev = value
        self.check("R4.9", f"seed {seed}: each value is the previous one plus its own by (no gaps)", chain)
        final = self.read()
        self.check("R4.9", f"seed {seed}: counter moved by exactly 210 -> {seed + 210}", final == seed + 210,
                   f"got {final}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("base_url")
    parser.add_argument("--bursts", type=int, default=3, help="bursts per seed (default 3)")
    args = parser.parse_args(argv)
    c = Checker(args.base_url.rstrip("/"))
    print(f"by_check {args.base_url}", flush=True)
    try:
        c.example_rows()
        c.accepted()
        c.rejected()
        for seed in (0, 7, 1_000_000):
            for _ in range(args.bursts):
                c.burst(seed)
    except OSError as exc:
        print(f"ERROR service unreachable or timed out: {exc!r}", flush=True)
        return 2
    print(f"{c.total - c.failures}/{c.total} passed", flush=True)
    return 1 if c.failures else 0


if __name__ == "__main__":
    sys.exit(main())
