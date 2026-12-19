"""Sealed black-box suite, toy stage 3 (no lost increments). Python stdlib only, so the same file runs on
the host and inside a container on the candidate's Docker network.

A burst opens N connections first (one per client), waits for all of them on a barrier, then sends N
`POST /counter/increment` at the same moment. Every test is named after the requirement it checks
(J3.x in evidence/stage-3/jury-map.md).

    python burst.py --base-url URL [--where host|docker-network] [--wait-health 60] [--out FILE] [--only NAME ...]
"""
from __future__ import annotations

import argparse
import http.client
import json
import random
import sys
import threading
import time
import traceback
from urllib.parse import urlsplit

LIMIT_S = 5.0
RESET_LIMIT_S = 10.0
MAX_SEED = 1_000_000


class Fail(AssertionError):
    pass


def expect(cond, msg):
    if not cond:
        raise Fail(msg)


def connect(host, port, timeout):
    """An open connection; retries only a client-side local-port shortage."""
    for attempt in range(40):
        conn = http.client.HTTPConnection(host, port, timeout=timeout)
        try:
            conn.connect()
            return conn
        except OSError as e:
            conn.close()
            local = getattr(e, "winerror", None) in (10048, 10049, 10055) or e.errno in (98, 99, 105)
            if not local or attempt == 39:
                raise Fail(f"could not connect to {host}:{port}: {type(e).__name__}: {e}")
            time.sleep(0.25)


class Api:
    def __init__(self, base_url):
        u = urlsplit(base_url)
        self.host, self.port = u.hostname, u.port or 80

    def call(self, method, path, body=None, headers=None, limit=LIMIT_S, conn=None):
        """(status, content-type, parsed JSON or None, raw body, seconds). Transport errors raise Fail."""
        own = conn is None
        if own:
            conn = connect(self.host, self.port, limit + 5)
        t0 = time.monotonic()
        try:
            conn.request(method, path, body=body, headers=headers or {})
            r = conn.getresponse()
            raw = r.read()
            status, ct = r.status, (r.getheader("Content-Type") or "")
        except Exception as e:  # noqa: BLE001
            raise Fail(f"{method} {path}: transport error after {time.monotonic() - t0:.2f}s: {type(e).__name__}: {e}")
        finally:
            if own:
                conn.close()
        el = time.monotonic() - t0
        try:
            data = json.loads(raw.decode("utf-8")) if raw else None
        except ValueError:
            data = None
        return status, ct, data, raw, el

    def value(self):
        s, ct, d, raw, el = self.call("GET", "/counter")
        expect(s == 200 and isinstance(d, dict) and isinstance(d.get("value"), int),
               f"GET /counter -> {s} {raw[:120]!r}")
        expect(el <= LIMIT_S, f"GET /counter took {el:.2f}s")
        return d["value"]

    def reset(self, v):
        s, ct, d, raw, el = self.call("POST", "/_test/reset", json.dumps({"value": v}).encode(),
                                      {"Content-Type": "application/json"}, limit=RESET_LIMIT_S)
        expect(s == 204, f"reset to {v} -> {s} {raw[:120]!r}")
        expect(el <= RESET_LIMIT_S, f"reset took {el:.2f}s")

    def wait_health(self, timeout):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                s, *_ = self.call("GET", "/health", limit=2)
                if s == 200:
                    return True
            except Fail:
                pass
            time.sleep(0.5)
        return False


BODIES = [(b"", {}), (b"{}", {"Content-Type": "application/json"}), (b"", {"Content-Type": "application/json"})]


def burst(api, n, reads=0):
    """Fire n increments (and `reads` GETs) at the same moment from n(+reads) clients.

    Returns (increment rows, read rows); each row is (status, content-type, data, raw, seconds) or an error string.
    """
    total = n + reads
    conns = [connect(api.host, api.port, LIMIT_S + 5) for _ in range(total)]
    barrier = threading.Barrier(total)
    out = [None] * total

    def client(i):
        if i < n:
            body, headers = BODIES[i % len(BODIES)]
            method, path = "POST", "/counter/increment"
        else:
            body, headers, method, path = None, {}, "GET", "/counter"
        try:
            barrier.wait(timeout=30)
            out[i] = api.call(method, path, body, headers, conn=conns[i])
        except Exception as e:  # noqa: BLE001
            out[i] = f"{type(e).__name__}: {e}"

    ts = [threading.Thread(target=client, args=(i,)) for i in range(total)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(60)
    for c in conns:
        c.close()
    return out[:n], out[n:]


def check_burst(api, seed, n, label, reads=0):
    """The burst rules: all 200 JSON, no transport error, each of seed+1..seed+n exactly once, final read seed+n."""
    incs, rds = burst(api, n, reads)
    errors = [r for r in incs + rds if isinstance(r, str)]
    expect(not errors, f"{label}: {len(errors)} of {n + reads} requests had transport errors: {errors[:2]}")
    bad = [(r[0], r[3][:80]) for r in incs if r[0] != 200]
    expect(not bad, f"{label}: {len(bad)} of {n} increments were not 200: {bad[:3]}")
    nonjson = [r[1] for r in incs if r[1].lower().split(";")[0].strip() != "application/json"]
    expect(not nonjson, f"{label}: increment responses must be application/json, got {nonjson[:2]}")
    slow = [round(r[4], 2) for r in incs + rds if r[4] > LIMIT_S]
    expect(not slow, f"{label}: {len(slow)} requests took over {LIMIT_S:.0f}s: {slow[:3]}")
    vals = []
    for r in incs:
        d = r[2]
        expect(isinstance(d, dict) and isinstance(d.get("value"), int) and not isinstance(d.get("value"), bool),
               f"{label}: increment body must be {{\"value\": <int>}}, got {r[3][:80]!r}")
        vals.append(d["value"])
    want = list(range(seed + 1, seed + n + 1))
    if sorted(vals) != want:
        dup = sorted({v for v in vals if vals.count(v) > 1})
        missing = sorted(set(want) - set(vals))
        raise Fail(f"{label}: from {seed}, {n} simultaneous increments must return each of {seed + 1}..{seed + n} "
                   f"exactly once; duplicates {dup[:5]}, missing {missing[:5]}, min {min(vals)}, max {max(vals)}")
    for r in rds:
        s, ct, d, raw, el = r
        expect(s == 200 and isinstance(d, dict) and isinstance(d.get("value"), int), f"{label}: read -> {s} {raw[:80]!r}")
        expect(seed <= d["value"] <= seed + n, f"{label}: a read during the burst gave {d['value']}, outside {seed}..{seed + n}")
    final = api.value()
    expect(final == seed + n, f"{label}: final read after {n} increments from {seed} must be {seed + n}, got {final}")


# --- tests -------------------------------------------------------------------------------------
TESTS = []


def test(fn):
    TESTS.append(fn)
    return fn


@test
def J3_01_burst_of_20_from_seed_7_repeated_3_times(api):
    for k in range(3):
        api.reset(7)
        check_burst(api, 7, 20, f"burst {k + 1}/3 from 7")


@test
def J3_02_burst_of_20_from_zero_repeated_3_times(api):
    for k in range(3):
        api.reset(0)
        check_burst(api, 0, 20, f"burst {k + 1}/3 from 0")


@test
def J3_03_burst_of_20_from_nonzero_seeds_up_to_1000000(api):
    rng = random.Random(3_2026_12_19)
    for seed in (MAX_SEED, rng.randint(1, MAX_SEED - 1), rng.randint(1, 999)):
        api.reset(seed)
        check_burst(api, seed, 20, f"burst from {seed}")


@test
def J3_04_three_back_to_back_bursts_without_reset(api):
    api.reset(7)
    for k in range(3):
        check_burst(api, 7 + 20 * k, 20, f"back-to-back burst {k + 1}/3 starting at {7 + 20 * k}")


@test
def J3_05_burst_right_after_reset_sees_the_seed(api):
    for seed in (0, 7, 500):
        api.reset(999)
        api.reset(seed)
        check_burst(api, seed, 20, f"burst immediately after reset to {seed}")


@test
def J3_06_burst_with_concurrent_reads(api):
    api.reset(7)
    check_burst(api, 7, 20, "20 increments with 10 simultaneous reads", reads=10)


@test
def J3_07_many_bursts_no_lost_increment(api):
    rng = random.Random(77)
    for k in range(10):
        seed = rng.choice([0, 7, rng.randint(0, MAX_SEED)])
        api.reset(seed)
        check_burst(api, seed, 20, f"burst {k + 1}/10 from {seed}")


@test
def J3_08_larger_burst_of_50_every_call_counts(api):
    api.reset(7)
    check_burst(api, 7, 50, "burst of 50 from 7")


def run(base_url, where="host", only=None):
    api = Api(base_url)
    rows = []
    for fn in TESTS:
        name = f"{fn.__name__}[{where}]"
        if only and fn.__name__ not in only and name not in only:
            continue
        t0 = time.monotonic()
        try:
            fn(api)
            row = {"name": name, "ok": True}
        except Fail as e:
            row = {"name": name, "ok": False, "error": str(e)[:700]}
        except Exception as e:  # noqa: BLE001
            row = {"name": name, "ok": False, "error": f"{type(e).__name__}: {e}"[:500] + traceback.format_exc(limit=2)[-200:]}
        row["s"] = round(time.monotonic() - t0, 2)
        rows.append(row)
        print(("PASS " if row["ok"] else "FAIL ") + name + ("" if row["ok"] else ": " + row["error"]), file=sys.stderr,
              flush=True)
    return {"total": len(rows), "passed": sum(r["ok"] for r in rows), "failed": sum(not r["ok"] for r in rows),
            "tests": rows}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--where", default="host")
    ap.add_argument("--wait-health", type=float, default=0)
    ap.add_argument("--out")
    ap.add_argument("--only", nargs="*")
    a = ap.parse_args(argv)
    if a.wait_health and not Api(a.base_url).wait_health(a.wait_health):
        res = {"total": 1, "passed": 0, "failed": 1,
               "tests": [{"name": f"J3_00_reachable[{a.where}]", "ok": False,
                          "error": f"no 200 from /health within {a.wait_health:.0f}s", "s": a.wait_health}]}
    else:
        res = run(a.base_url, a.where, a.only)
    text = json.dumps(res)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(text)
    print(text)
    return 0 if res["failed"] == 0 and res["total"] > 0 else 1


if __name__ == "__main__":
    sys.exit(main())
