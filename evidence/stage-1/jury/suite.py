"""Sealed black-box suite, toy stage 1 (shared counter). Stdlib only.

Every test is named after the requirement it checks (J1.x in evidence/stage-1/jury-map.md).
The tests here talk HTTP only, through a base address; lifecycle tests that need container
control (start value, restart, PORT handling, limits) live in run_gate.py.

    python suite.py --base-url http://127.0.0.1:18401 [--out result.json] [--only NAME ...]

Prints one line per test and a JSON summary; exit 0 only when every test passed.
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

REQUEST_LIMIT_S = 5.0
RESET_LIMIT_S = 10.0
MAX_VALUE = 1_000_000


class Fail(AssertionError):
    pass


class Resp:
    def __init__(self, method, path, status, headers, body, elapsed):
        self.method, self.path, self.status = method, path, status
        self.headers = {k.lower(): v for k, v in headers}
        self.body, self.elapsed = body, elapsed

    def describe(self) -> str:
        b = self.body[:200].decode("utf-8", "replace")
        return f"{self.method} {self.path} -> {self.status} {self.headers.get('content-type')!r} {b!r} ({self.elapsed:.2f}s)"

    def json(self):
        try:
            return json.loads(self.body.decode("utf-8"))
        except Exception:
            raise Fail(f"body is not JSON: {self.describe()}")


class Api:
    def __init__(self, base_url: str):
        u = urlsplit(base_url)
        self.host, self.port = u.hostname, u.port or 80

    def request(self, method, path, body=None, headers=None, limit=REQUEST_LIMIT_S) -> Resp:
        conn = http.client.HTTPConnection(self.host, self.port, timeout=limit + 5)
        # A client-side shortage of local ports (the request never left this machine) is not the
        # candidate's fault: wait and connect again. Refused or reset connections are not retried.
        for attempt in range(40):
            t0 = time.monotonic()  # the limit counts from the attempt that got through, connect included
            try:
                conn.connect()
                break
            except OSError as e:
                local = getattr(e, "winerror", None) in (10048, 10049, 10055) or e.errno in (98, 99, 105)
                if not local or attempt == 39:
                    conn.close()
                    raise Fail(f"{method} {path} could not connect: {type(e).__name__}: {e}")
                conn.close()
                time.sleep(0.25)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            r = conn.getresponse()
            data = r.read()
            resp = Resp(method, path, r.status, r.getheaders(), data, time.monotonic() - t0)
        except Exception as e:
            raise Fail(f"{method} {path} failed after {time.monotonic() - t0:.2f}s: {type(e).__name__}: {e}")
        finally:
            conn.close()
        if resp.elapsed > limit:
            raise Fail(f"over the {limit:.0f}s limit: {resp.describe()}")
        return resp

    # helpers -------------------------------------------------------------------------------
    def get_value(self) -> int:
        r = self.request("GET", "/counter")
        return value_of(r)

    def increment(self, body=b"", headers=None) -> int:
        r = self.request("POST", "/counter/increment", body=body, headers=headers)
        return value_of(r)

    def reset(self, value: int) -> Resp:
        r = self.request("POST", "/_test/reset", body=json.dumps({"value": value}).encode(),
                         headers={"Content-Type": "application/json"}, limit=RESET_LIMIT_S)
        expect(r.status == 204, f"reset must answer 204: {r.describe()}")
        expect(r.body == b"", f"reset must answer an empty body: {r.describe()}")
        return r


def expect(cond, msg):
    if not cond:
        raise Fail(msg)


def is_json_ct(r: Resp) -> bool:
    ct = (r.headers.get("content-type") or "").lower()
    return ct.split(";")[0].strip() == "application/json"


def value_of(r: Resp) -> int:
    expect(r.status == 200, f"expected 200: {r.describe()}")
    expect(is_json_ct(r), f"expected Content-Type application/json: {r.describe()}")
    data = r.json()
    expect(isinstance(data, dict) and "value" in data, f"expected an object with 'value': {r.describe()}")
    v = data["value"]
    expect(isinstance(v, int) and not isinstance(v, bool), f"'value' must be a JSON integer: {r.describe()}")
    return v


# --- tests ----------------------------------------------------------------------------------
TESTS = []


def test(fn):
    TESTS.append(fn)
    return fn


@test
def J1_10_health_returns_200_status_ok_json(api: Api):
    r = api.request("GET", "/health")
    expect(r.status == 200, f"health must be 200: {r.describe()}")
    expect(is_json_ct(r), f"health must be application/json: {r.describe()}")
    data = r.json()
    expect(isinstance(data, dict) and data.get("status") == "ok", f"health body must be {{\"status\":\"ok\"}}: {r.describe()}")


@test
def J1_11_health_has_no_effect_on_counter(api: Api):
    api.reset(41)
    for _ in range(3):
        r = api.request("GET", "/health")
        expect(r.status == 200 and is_json_ct(r) and isinstance(r.json(), dict) and r.json().get("status") == "ok",
               f"every GET /health must be 200 application/json with status ok: {r.describe()}")
    expect(api.get_value() == 41, "GET /health changed the counter")


@test
def J1_12_get_counter_returns_value_json(api: Api):
    api.reset(0)
    r = api.request("GET", "/counter")
    expect(value_of(r) == 0, f"after reset to 0, GET /counter must give 0: {r.describe()}")


@test
def J1_13_get_counter_does_not_change_value(api: Api):
    api.reset(123)
    vals = [api.get_value() for _ in range(10)]
    expect(vals == [123] * 10, f"repeated reads must all give 123, got {vals}")


@test
def J1_14_increment_adds_exactly_one_and_returns_new_value(api: Api):
    api.reset(0)
    r = api.request("POST", "/counter/increment")
    expect(value_of(r) == 1, f"increment from 0 must return 1: {r.describe()}")
    expect(api.get_value() == 1, "read after increment from 0 must give 1")


@test
def J1_15_spec_example_7_then_8_then_9_then_read_9(api: Api):
    api.reset(7)
    a = api.increment()
    b = api.increment()
    c = api.get_value()
    expect((a, b, c) == (8, 9, 9), f"from 7: increment, increment, read must give 8, 9, 9; got {a}, {b}, {c}")


@test
def J1_16_increment_accepts_empty_body_without_content_type(api: Api):
    api.reset(10)
    v = api.increment(body=b"")
    expect(v == 11, f"empty-body increment from 10 must return 11, got {v}")


@test
def J1_17_increment_accepts_empty_object_body(api: Api):
    api.reset(20)
    v = api.increment(body=b"{}", headers={"Content-Type": "application/json"})
    expect(v == 21, f"'{{}}' increment from 20 must return 21, got {v}")


@test
def J1_18_increment_accepts_empty_body_with_json_content_type(api: Api):
    api.reset(30)
    v = api.increment(body=b"", headers={"Content-Type": "application/json"})
    expect(v == 31, f"empty-body increment (Content-Type: application/json) from 30 must return 31, got {v}")


@test
def J1_19_every_request_is_a_new_increment(api: Api):
    api.reset(100)
    got = [api.increment(body=b"{}", headers={"Content-Type": "application/json"}) for _ in range(25)]
    expect(got == list(range(101, 126)), f"25 identical increments from 100 must give 101..125, got {got}")
    expect(api.get_value() == 125, "read after 25 increments from 100 must give 125")


@test
def J1_20_reset_returns_204_empty_body(api: Api):
    r = api.reset(7)
    expect(r.body == b"", "reset body must be empty")


@test
def J1_21_reset_is_synchronous_next_read_sees_seed(api: Api):
    rng = random.Random(1_2026_12_19)
    for _ in range(40):
        v = rng.randint(0, MAX_VALUE)
        api.reset(v)
        got = api.get_value()
        expect(got == v, f"read right after reset to {v} gave {got}")


@test
def J1_22_reset_accepts_bounds_0_and_1000000(api: Api):
    for v in (MAX_VALUE, 0, MAX_VALUE):
        api.reset(v)
        expect(api.get_value() == v, f"reset to {v} not visible")
    api.reset(MAX_VALUE)
    expect(api.increment() == MAX_VALUE + 1, "increment from 1,000,000 must return 1,000,001")
    expect(api.get_value() == MAX_VALUE + 1, "read after increment from 1,000,000 must give 1,000,001")


@test
def J1_23_repeated_reset_leaves_no_earlier_state(api: Api):
    rng = random.Random(77)
    for i in range(15):
        seed = rng.randint(0, 5000)
        api.reset(seed)
        n = rng.randint(0, 4)
        for k in range(n):
            expect(api.increment() == seed + k + 1, f"round {i}: increment {k + 1} after reset to {seed} is wrong")
        expect(api.get_value() == seed + n, f"round {i}: read after {n} increments from {seed} is wrong")
    api.reset(5)
    api.reset(3)
    expect(api.get_value() == 3, "second reset must replace the first")
    expect(api.increment() == 4, "increment after reset 5 then 3 must return 4")


@test
def J1_24_reset_to_same_value_twice(api: Api):
    api.reset(9)
    api.increment()
    api.reset(9)
    expect(api.get_value() == 9, "reset to 9 after an increment from 9 must read 9")


@test
def J1_25_concurrent_increments_all_counted_distinct_results(api: Api):
    api.reset(500)
    threads, per = 16, 25
    results, errors = [], []
    lock = threading.Lock()

    def worker():
        local = []
        try:
            for _ in range(per):
                local.append(api.increment())
        except Exception as e:  # noqa: BLE001
            with lock:
                errors.append(str(e))
        with lock:
            results.extend(local)

    ts = [threading.Thread(target=worker) for _ in range(threads)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    expect(not errors, f"{len(errors)} concurrent increments failed; first: {errors[:1]}")
    n = threads * per
    expect(sorted(results) == list(range(501, 501 + n)),
           f"{n} concurrent increments from 500 must return each of 501..{500 + n} exactly once; "
           f"got {len(set(results))} distinct, min {min(results)}, max {max(results)}")
    expect(api.get_value() == 500 + n, f"read after {n} concurrent increments must give {500 + n}")


@test
def J1_26_concurrent_reads_during_increments_are_monotonic(api: Api):
    api.reset(0)
    stop = threading.Event()
    bad, errors = [], []

    def reader():
        last = -1
        try:
            for _ in range(300):
                if stop.is_set():
                    break
                time.sleep(0.01)
                v = api.get_value()
                if v < last:
                    bad.append((last, v))
                last = v
        except Exception as e:  # noqa: BLE001
            errors.append(str(e))

    rs = [threading.Thread(target=reader) for _ in range(4)]  # each reader paced, see reader()
    for t in rs:
        t.start()
    for _ in range(100):
        api.increment()
    stop.set()
    for t in rs:
        t.join()
    expect(not errors, f"reads failed during increments: {errors[:1]}")
    expect(not bad, f"a client saw the shared counter go backwards: {bad[:3]}")
    expect(api.get_value() == 100, "read after 100 increments from 0 must give 100")


@test
def J1_27_all_clients_share_one_counter(api: Api):
    api.reset(60)
    other = Api(f"http://{api.host}:{api.port}")
    a = api.increment()
    b = other.increment()
    c = other.get_value()
    d = api.get_value()
    expect((a, b, c, d) == (61, 62, 62, 62), f"two clients must share one counter; got {a}, {b}, {c}, {d}")


@test
def J1_28_request_time_limits_under_load(api: Api):
    api.reset(0)
    errors = []
    slow = []

    def burst():
        try:
            for _ in range(10):
                r = api.request("POST", "/counter/increment")
                if r.elapsed > REQUEST_LIMIT_S:
                    slow.append(r.elapsed)
                api.request("GET", "/counter")
        except Exception as e:  # noqa: BLE001
            errors.append(str(e))

    ts = [threading.Thread(target=burst) for _ in range(50)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    expect(not errors, f"{len(errors)} requests failed or exceeded {REQUEST_LIMIT_S}s under 50 clients: {errors[:2]}")
    expect(not slow, f"slow increments: {slow[:3]}")
    expect(api.get_value() == 500, "500 increments from 50 clients must read 500")
    t0 = time.monotonic()
    api.reset(1)
    expect(time.monotonic() - t0 <= RESET_LIMIT_S, "reset over 10 s")


@test
def J1_29_json_responses_carry_json_content_type(api: Api):
    api.reset(3)
    for method, path in (("GET", "/health"), ("GET", "/counter"), ("POST", "/counter/increment")):
        r = api.request(method, path)
        expect(r.status == 200 and is_json_ct(r), f"must be 200 application/json: {r.describe()}")


@test
def J1_30_endpoints_are_public_no_credentials(api: Api):
    # No Authorization header anywhere in this suite; check a full cycle once more explicitly.
    r = api.request("POST", "/_test/reset", body=b'{"value": 2}', headers={"Content-Type": "application/json"},
                    limit=RESET_LIMIT_S)
    expect(r.status == 204, f"reset without credentials must be 204: {r.describe()}")
    expect(api.increment() == 3, "increment without credentials must work")


def run(base_url: str, only=None) -> dict:
    api = Api(base_url)
    rows = []
    for fn in TESTS:
        if only and fn.__name__ not in only:
            continue
        t0 = time.monotonic()
        try:
            fn(api)
            rows.append({"name": fn.__name__, "ok": True, "s": round(time.monotonic() - t0, 2)})
        except Fail as e:
            rows.append({"name": fn.__name__, "ok": False, "error": str(e)[:600], "s": round(time.monotonic() - t0, 2)})
        except Exception as e:  # noqa: BLE001
            rows.append({"name": fn.__name__, "ok": False,
                         "error": f"{type(e).__name__}: {e}"[:600] + " | " + traceback.format_exc(limit=2)[-300:],
                         "s": round(time.monotonic() - t0, 2)})
        print(("PASS " if rows[-1]["ok"] else "FAIL ") + fn.__name__ + ("" if rows[-1]["ok"] else ": " + rows[-1]["error"]),
              flush=True)
    return {"total": len(rows), "passed": sum(r["ok"] for r in rows),
            "failed": sum(not r["ok"] for r in rows), "tests": rows}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--out")
    ap.add_argument("--only", nargs="*")
    a = ap.parse_args(argv)
    res = run(a.base_url, a.only)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(res, f, indent=2)
    print(json.dumps({k: res[k] for k in ("total", "passed", "failed")}))
    return 0 if res["failed"] == 0 and res["total"] > 0 else 1


if __name__ == "__main__":
    sys.exit(main())
