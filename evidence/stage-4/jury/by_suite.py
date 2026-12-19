"""Sealed black-box suite, toy stage 4 (increment by a chosen amount). Python stdlib only, so the same file runs
on the host and inside a container on the candidate's Docker network.

Every test is named after the requirement it checks (J4.x in evidence/stage-4/jury-map.md). Bursts open one
connection per client, hold them on a barrier, then send every request at the same moment.

    python by_suite.py --base-url URL [--where host|docker-network] [--wait-health 60] [--out FILE] [--only NAME ...]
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

if hasattr(sys, "set_int_max_str_digits"):
    sys.set_int_max_str_digits(0)  # R-9: by has no upper bound (5,000-digit values)

LIMIT_S = 5.0
RESET_LIMIT_S = 10.0
JSON_CT = {"Content-Type": "application/json"}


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


def jbody(obj):
    return json.dumps(obj).encode()


class Api:
    def __init__(self, base_url):
        u = urlsplit(base_url)
        self.host, self.port = u.hostname, u.port or 80

    def call(self, method, path, body=None, headers=None, limit=LIMIT_S, conn=None):
        """(status, content-type, parsed JSON or None, raw, seconds). Transport errors raise Fail."""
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
            raise Fail(f"{method} {path} body={body!r}: transport error after {time.monotonic() - t0:.2f}s: "
                       f"{type(e).__name__}: {e}")
        finally:
            if own:
                conn.close()
        el = time.monotonic() - t0
        expect(el <= limit, f"{method} {path} body={body!r} took {el:.2f}s, over {limit:.0f}s")
        try:
            data = json.loads(raw.decode("utf-8")) if raw else None
        except ValueError:
            data = None
        return status, ct, data, raw, el

    def value(self):
        s, ct, d, raw, el = self.call("GET", "/counter")
        expect(s == 200 and isinstance(d, dict) and isinstance(d.get("value"), int), f"GET /counter -> {s} {raw[:120]!r}")
        return d["value"]

    def reset(self, v):
        s, ct, d, raw, el = self.call("POST", "/_test/reset", jbody({"value": v}), JSON_CT, limit=RESET_LIMIT_S)
        expect(s == 204, f"reset to {v} -> {s} {raw[:120]!r}")

    def inc(self, body=b"", headers=None):
        """Increment that must succeed; returns the value."""
        s, ct, d, raw, el = self.call("POST", "/counter/increment", body, headers)
        expect(s == 200, f"POST /counter/increment body={body!r} must be 200, got {s} {raw[:120]!r}")
        expect(ct.lower().split(";")[0].strip() == "application/json",
               f"POST /counter/increment body={body!r} must answer application/json, got {ct!r}")
        expect(isinstance(d, dict) and isinstance(d.get("value"), int) and not isinstance(d.get("value"), bool),
               f"POST /counter/increment body={body!r} must answer {{\"value\": <int>}}, got {raw[:120]!r}")
        return d["value"]

    def inc_by(self, by):
        return self.inc(jbody({"by": by}), JSON_CT)


def burst(api, requests):
    """Send every (body, headers) in `requests` at the same moment, one client each. Returns rows or error strings."""
    n = len(requests)
    conns = [connect(api.host, api.port, LIMIT_S + 5) for _ in range(n)]
    barrier = threading.Barrier(n)
    out = [None] * n

    def client(i):
        body, headers = requests[i]
        try:
            barrier.wait(timeout=30)
            out[i] = api.call("POST", "/counter/increment", body, headers, conn=conns[i])
        except Exception as e:  # noqa: BLE001
            out[i] = f"{type(e).__name__}: {e}"

    ts = [threading.Thread(target=client, args=(i,)) for i in range(n)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(60)
    for c in conns:
        c.close()
    return out


def check_amount_burst(api, seed, amounts, label, invalid=()):
    """Clients send {"by": a} for each a in `amounts` (None = empty body), plus the `invalid` bodies, all at once.

    Valid ones: all 200; values distinct; ordered by value they must be prefix sums from `seed` (each client is told
    the value right after its own amount). Invalid ones: 400. Final read = seed + sum(amounts).
    """
    reqs = []
    for a in amounts:
        reqs.append((b"", {}) if a is None else (jbody({"by": a}), JSON_CT))
    for body in invalid:
        reqs.append((body, JSON_CT))
    rows = burst(api, reqs)
    errors = [r for r in rows if isinstance(r, str)]
    expect(not errors, f"{label}: {len(errors)} of {len(rows)} requests had transport errors: {errors[:2]}")
    got = []
    for a, r in zip(amounts, rows[:len(amounts)]):
        s, ct, d, raw, el = r
        expect(s == 200, f"{label}: by={a} must be 200, got {s} {raw[:80]!r}")
        expect(isinstance(d, dict) and isinstance(d.get("value"), int), f"{label}: by={a} body {raw[:80]!r}")
        got.append((d["value"], 1 if a is None else a))
    for body, r in zip(invalid, rows[len(amounts):]):
        s, ct, d, raw, el = r
        expect(s == 400, f"{label}: invalid body {body!r} must be 400, got {s} {raw[:80]!r}")
    vals = [v for v, _ in got]
    dup = sorted({v for v in vals if vals.count(v) > 1})
    expect(not dup, f"{label}: two clients were told the same value: {dup[:5]}")
    prev = seed
    for v, a in sorted(got):
        if v - prev != a:
            raise Fail(f"{label}: from {seed}, responses sorted by value must step by each client's own amount; "
                       f"after {prev} a client with by={a} was told {v} (step {v - prev}); all (value, by): "
                       f"{sorted(got)[:12]}")
        prev = v
    total = sum(1 if a is None else a for a in amounts)
    final = api.value()
    expect(final == seed + total, f"{label}: final read must be {seed}+{total}={seed + total}, got {final}")


INVALID = [
    (jbody({"by": 0}), "0"),
    (jbody({"by": -1}), "-1"),
    (jbody({"by": "5"}), '"5"'),
    (jbody({"by": 1.5}), "1.5"),
    (jbody({"by": -100}), "-100"),
    (jbody({"by": 0.5}), "0.5"),
    (jbody({"by": "abc"}), '"abc"'),
    (jbody({"by": ""}), '""'),
]

# --- tests -------------------------------------------------------------------------------------
TESTS = []


def test(fn):
    TESTS.append(fn)
    return fn


@test
def J4_01_by_5_from_7_returns_12(api):
    api.reset(7)
    v = api.inc_by(5)
    expect(v == 12, f'{{"by": 5}} from 7 must return 12, got {v}')
    expect(api.value() == 12, "read after by 5 from 7 must be 12")


@test
def J4_02_absent_empty_object_and_by_1_add_exactly_1(api):
    for body, headers, what in ((b"", {}, "no body"), (b"{}", JSON_CT, "{}"), (b"", JSON_CT, "empty body with JSON type"),
                                (jbody({"by": 1}), JSON_CT, '{"by": 1}')):
        api.reset(7)
        v = api.inc(body, headers)
        expect(v == 8, f"{what} from 7 must return 8, got {v}")
        expect(api.value() == 8, f"read after {what} from 7 must be 8")


@test
def J4_03_invalid_by_rejected_with_400_value_unchanged(api):
    for body, what in INVALID:
        api.reset(7)
        s, ct, d, raw, el = api.call("POST", "/counter/increment", body, JSON_CT)
        expect(s == 400, f'{{"by": {what}}} must be rejected with 400, got {s} {raw[:80]!r}')
        expect(api.value() == 7, f'{{"by": {what}}} must not move the value from 7; read {api.value()}')


@test
def J4_04_next_request_works_normally_after_a_rejection(api):
    api.reset(7)
    for body, what in INVALID:
        s, *_ = api.call("POST", "/counter/increment", body, JSON_CT)
        expect(s == 400, f'{{"by": {what}}} must be 400, got {s}')
    expect(api.value() == 7, "eight rejected increments must leave 7")
    expect(api.inc() == 8, "a plain increment after rejections must return 8")
    expect(api.inc_by(3) == 11, "by 3 after that must return 11")
    s, *_ = api.call("POST", "/counter/increment", jbody({"by": 0}), JSON_CT)
    expect(s == 400, "by 0 must still be 400")
    expect(api.inc(b"{}", JSON_CT) == 12, "{} right after a rejection must return 12")


@test
def J4_05_each_response_is_the_value_after_its_own_amount(api):
    api.reset(0)
    expected = 0
    for by in (1, 2, 3, 10, 1, 100, 7, 1):
        expected += by
        v = api.inc_by(by)
        expect(v == expected, f"by {by} must return {expected}, got {v}")
    expect(api.value() == expected, f"read must be {expected}")


@test
def J4_06_large_amounts(api):
    api.reset(1_000_000)
    expect(api.inc_by(1_000_000) == 2_000_000, "by 1,000,000 from 1,000,000 must return 2,000,000")
    expect(api.inc_by(1_000_000_000) == 1_002_000_000, "by 1,000,000,000 from 2,000,000 must return 1,002,000,000")
    expect(api.value() == 1_002_000_000, "read must be 1,002,000,000")
    expect(api.inc() == 1_002_000_001, "a plain increment after that must add exactly 1")


@test
def J4_07_twenty_clients_by_1_to_20_move_exactly_210_from_7(api):
    for k in range(3):
        api.reset(7)
        amounts = list(range(1, 21))
        random.Random(k).shuffle(amounts)
        check_amount_burst(api, 7, amounts, f"amount burst {k + 1}/3 from 7")


@test
def J4_08_twenty_clients_by_1_to_20_from_zero_and_large_seed(api):
    for seed in (0, 0, 0, 1_000_000):
        api.reset(seed)
        check_amount_burst(api, seed, list(range(1, 21)), f"amount burst from {seed}")


@test
def J4_09_back_to_back_amount_bursts_without_reset(api):
    api.reset(7)
    for k in range(3):
        check_amount_burst(api, 7 + 210 * k, list(range(1, 21)), f"back-to-back amount burst {k + 1}/3")


@test
def J4_10_mixed_plain_and_amount_burst(api):
    rng = random.Random(410)
    for k in range(3):
        seed = rng.randint(0, 1_000_000)
        api.reset(seed)
        amounts = [None] * 5 + [1] * 3 + [rng.randint(2, 50) for _ in range(12)]
        check_amount_burst(api, seed, amounts, f"mixed burst {k + 1}/3 from {seed}")


@test
def J4_11_rejections_inside_a_burst_change_nothing(api):
    api.reset(7)
    invalid = [b for b, _ in INVALID] + [b for b, _ in INVALID[:2]]
    check_amount_burst(api, 7, list(range(1, 21)), "20 amounts + 10 invalid bodies at once", invalid=invalid)


@test
def J4_12_plain_burst_of_20_still_counts_exactly(api):
    for seed in (0, 7):
        api.reset(seed)
        check_amount_burst(api, seed, [None] * 20, f"20 empty-body increments from {seed}")


@test
def J4_13_many_amount_bursts_nothing_lost(api):
    rng = random.Random(413)
    for k in range(8):
        seed = rng.choice([0, 7, rng.randint(0, 1_000_000)])
        api.reset(seed)
        amounts = rng.sample(range(1, 200), 20)
        check_amount_burst(api, seed, amounts, f"burst {k + 1}/8 from {seed}")


# --- v2: ruling R-9 (evidence/stage-4/rulings.md at c84cbd1) -----------------------------------------
R9_REJECT = [
    (b'{"by": 2.0}', "by 2.0 (float token)"),
    (b'{"by": 1e3}', "by 1e3 (float token)"),
    (b'{"by": true}', "by true"),
    (b'{"by": false}', "by false"),
    (b'{"by": null}', "by null"),
    (b'{"by": [5]}', "by an array"),
    (b'{"by": {"n": 5}}', "by an object"),
    (b'{"by": 5', "invalid JSON"),
    (b"not json", "invalid JSON text"),
    (b'{"by": "\xff\xfe"}', "not UTF-8"),
    (b"[]", "a JSON array body"),
    (b"5", "a JSON number body"),
    (b'"x"', "a JSON string body"),
]


@test
def J4_16_R9_non_integer_by_and_bad_bodies_are_400_and_change_nothing(api):
    for body, what in R9_REJECT:
        for headers in (JSON_CT, {}):
            api.reset(7)
            s, ct, d, raw, el = api.call("POST", "/counter/increment", body, headers)
            expect(s == 400, f"{what} ({body!r}, Content-Type {headers.get('Content-Type')!r}) must be 400, got {s} {raw[:80]!r}")
            expect(api.value() == 7, f"{what} must not move the value from 7; read {api.value()}")
            expect(api.inc() == 8, f"the next request after {what} must work normally and return 8")


@test
def J4_17_R9_bodies_that_mean_1(api):
    for body, what in ((b"   ", "whitespace-only body"), (b"\n", "newline body"), (b'{"x": 1}', "object without by"),
                       (b'{"by": 1}', '{"by": 1}'), (b"{}", "{}"), (b"", "empty body")):
        for headers in (JSON_CT, {}):
            api.reset(7)
            v = api.inc(body, headers)
            expect(v == 8, f"{what} ({body!r}) from 7 must add 1 and return 8, got {v}")


@test
def J4_18_R9_extra_keys_ignored_and_content_type_ignored(api):
    api.reset(7)
    expect(api.inc(b'{"by": 3, "x": 1}', JSON_CT) == 10, '{"by": 3, "x": 1} from 7 must return 10')
    expect(api.inc(b'{"by": 5}', {}) == 15, '{"by": 5} without Content-Type must add 5 (10 -> 15)')
    expect(api.inc(b'{"by": 2}', {"Content-Type": "text/plain"}) == 17, '{"by": 2} as text/plain must add 2 (15 -> 17)')


@test
def J4_19_R9_next_request_works_on_the_same_keep_alive_connection(api):
    api.reset(7)
    conn = connect(api.host, api.port, LIMIT_S + 5)
    try:
        sequence = [(jbody({"by": 0}), 400, None), (jbody({"by": 2}), 200, 9), (b'{"by": true}', 400, None),
                    (b"{bad", 400, None), (b"", 200, 10), (jbody({"by": "5"}), 400, None), (jbody({"by": 5}), 200, 15)]
        for body, want, value in sequence:
            try:
                conn.request("POST", "/counter/increment", body=body, headers=JSON_CT)
                r = conn.getresponse()
                raw = r.read()
            except Exception as e:  # noqa: BLE001
                raise Fail(f"on one keep-alive connection, POST {body!r} failed: {type(e).__name__}: {e}")
            expect(r.status == want, f"on one keep-alive connection, POST {body!r} must be {want}, got {r.status} {raw[:80]!r}")
            if value is not None:
                got = json.loads(raw)["value"]
                expect(got == value, f"on one keep-alive connection, POST {body!r} must return {value}, got {got}")
            if (r.getheader("Connection") or "").lower() == "close":
                conn.close()  # the server announced the close; reconnecting is correct HTTP
                conn = connect(api.host, api.port, LIMIT_S + 5)
    finally:
        conn.close()
    expect(api.value() == 15, "read after the keep-alive sequence must be 15")


@test
def J4_20_R9_by_has_no_upper_bound(api):
    api.reset(7)
    big = int("9" * 5000)
    s, ct, d, raw, el = api.call("POST", "/counter/increment", b'{"by": ' + str(big).encode() + b"}", JSON_CT)
    expect(s == 200, f"a 5,000-digit by must be accepted with 200, got {s} {raw[:80]!r}")
    expect(isinstance(d, dict) and d.get("value") == big + 7, "a 5,000-digit by from 7 must return 7 + by")
    expect(api.value() == big + 7, "a read after the 5,000-digit by must return 7 + by")
    api.reset(7)
    expect(api.inc_by(2 ** 63) == 2 ** 63 + 7, "by 2**63 from 7 must return 2**63 + 7")
    api.reset(3)
    expect(api.value() == 3 and api.inc() == 4, "reads and increments keep working after huge values")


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


def wait_health(api, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if api.call("GET", "/health", limit=2)[0] == 200:
                return True
        except Fail:
            pass
        time.sleep(0.5)
    return False


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--where", default="host")
    ap.add_argument("--wait-health", type=float, default=0)
    ap.add_argument("--out")
    ap.add_argument("--only", nargs="*")
    a = ap.parse_args(argv)
    if a.wait_health and not wait_health(Api(a.base_url), a.wait_health):
        res = {"total": 1, "passed": 0, "failed": 1,
               "tests": [{"name": f"J4_00_reachable[{a.where}]", "ok": False,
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
