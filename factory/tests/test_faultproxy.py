import json
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from factory.tools import faultproxy as fp
from factory.tools.bg import kill_tree

FP = Path(fp.__file__)
ITEMS = {"items": [{"id": 1, "name": "a", "done": False}, {"id": 2, "name": "b", "done": True}], "count": 2}


class Upstream(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, code, obj, extra=()):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/items":
            self._send(200, ITEMS)
        elif self.path.startswith("/echo"):
            self._send(200, {"method": "GET", "path": self.path, "probe": self.headers.get("X-Probe")})
        elif self.path == "/moved":
            self._send(302, {}, [("Location", f"http://127.0.0.1:{self.server.server_address[1]}/items")])
        else:
            self._send(404, {"error": "absent"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        sent = json.loads(self.rfile.read(n) or b"{}")
        if self.path.startswith("/echo"):
            self._send(200, {"method": "POST", "path": self.path, "body": sent})
        else:
            self._send(201, {"id": 3, "name": sent.get("name"), "done": False})

    def do_DELETE(self):
        self.send_response(204)
        self.end_headers()


@pytest.fixture
def upstream():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


def call(base, method, path, body=None, headers=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(base + path, data=data, method=method,
                                 headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            raw = r.read()
            return r.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        raw = e.read()
        return e.code, json.loads(raw) if raw else None


def mutant(family, mid=1, method=None, status=None, top=None, nth=None, pick=0, delta=None):
    m = {"id": mid, "family": family, "trigger": {"method": method, "status": status, "top": top, "nth": nth},
         "pick": pick, "delta": delta}
    m["trigger_text"] = fp.describe_trigger(m)
    return m


def via(upstream, m, delay_s=1.2):
    mut = fp.Mutator(m, delay_s)
    return fp.start_proxy(upstream, mut), mut


# --- plan ---------------------------------------------------------------------------------

def test_plan_is_deterministic_and_covers_every_family():
    a, b = fp.make_plan(7, 25), fp.make_plan(7, 25)
    assert a == b
    assert fp.make_plan(8, 25) != a
    assert {m["family"] for m in a["mutants"][:10]} == set(fp.FAMILIES)
    assert [m["id"] for m in a["mutants"]] == list(range(1, 26))
    for m in a["mutants"]:
        if m["family"].startswith("status_2xx"):
            assert m["trigger"]["status"] == "2xx"
        assert m["trigger_text"]


def test_trigger_text_reads_like_a_sentence():
    m = mutant("drop_key", method="POST", status="2xx", top="object", nth=3)
    assert fp.describe_trigger(m) == ("the 3rd JSON response whose top-level value is an object to POST "
                                      "with status 2xx that has a target for the change")
    assert fp.describe_trigger(mutant("delay", method="POST", status="2xx")) == \
        "every response to POST with status 2xx"


def test_plan_cli_and_id_ranges(tmp_path):
    out = tmp_path / "plan.json"
    r = subprocess.run([sys.executable, str(FP), "plan", "--seed", "3", "--count", "12", "--out", str(out)],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    plan = fp.load_plan(out)
    assert len(plan["mutants"]) == 12 and plan["delay_s"] == 1.2
    assert fp.parse_ids("1-3,7", plan) == [1, 2, 3, 7]
    assert fp.parse_ids(None, plan) == list(range(1, 13))
    with pytest.raises(fp.UsageError):
        fp.parse_ids("11-14", plan)


# --- mutations ----------------------------------------------------------------------------

def test_control_forwards_untouched(upstream):
    srv, mut = via(upstream, None)
    try:
        assert call(srv.url, "GET", "/echo?q=1&r=two", headers={"X-Probe": "p"}) == \
            (200, {"method": "GET", "path": "/echo?q=1&r=two", "probe": "p"})
        assert call(srv.url, "POST", "/echo", {"k": [1, 2]}) == (200, {"method": "POST", "path": "/echo",
                                                                      "body": {"k": [1, 2]}})
        assert call(srv.url, "GET", "/items") == (200, ITEMS)
        assert call(srv.url, "DELETE", "/items") == (204, None)
        status, _ = call(srv.url, "GET", "/nothing")
        assert status == 404
        assert mut.stats() == {"mutant": 0, "requests": 5, "matched": 0, "applied": 0}
    finally:
        fp.stop_proxy(srv)


def test_location_header_points_back_at_the_proxy(upstream):
    srv, _ = via(upstream, None)
    try:
        assert call(srv.url, "GET", "/moved") == (200, ITEMS)       # followed through the proxy
    finally:
        fp.stop_proxy(srv)


@pytest.mark.parametrize("m, expect", [
    (mutant("drop_key", pick=0), {"count": 2}),
    (mutant("int_shift", pick=0, delta=1), {"items": [{"id": 2, "name": "a", "done": False},
                                                      ITEMS["items"][1]], "count": 2}),
    (mutant("int_shift", pick=2, delta=-1), {"items": ITEMS["items"], "count": 1}),
    (mutant("bool_flip", pick=1), {"items": [ITEMS["items"][0], {"id": 2, "name": "b", "done": False}],
                                   "count": 2}),
    (mutant("array_reverse", pick=0), {"items": ITEMS["items"][::-1], "count": 2}),
    (mutant("array_truncate", pick=0), {"items": ITEMS["items"][:1], "count": 2}),
    (mutant("string_swap", pick=1), {"items": [ITEMS["items"][0], {"id": 2, "name": "mutant1", "done": True}],
                                     "count": 2}),
])
def test_json_families(upstream, m, expect):
    srv, mut = via(upstream, m)
    try:
        assert call(srv.url, "GET", "/items") == (200, expect)
        assert mut.applied == 1
    finally:
        fp.stop_proxy(srv)


def test_status_families(upstream):
    for m, path, want in [(mutant("status_2xx_to_2xx", pick=0), "/items", 201),
                          (mutant("status_2xx_to_4xx", pick=3), "/items", 409),
                          (mutant("status_4xx_to_4xx", pick=0), "/nope", 400)]:
        srv, mut = via(upstream, m)
        try:
            status, _ = call(srv.url, "GET", path)
            assert status == want and mut.applied == 1
        finally:
            fp.stop_proxy(srv)


def test_nth_trigger_and_filters(upstream):
    m = mutant("drop_key", method="POST", status="2xx", top="object", nth=2, pick=0)
    srv, mut = via(upstream, m)
    try:
        assert call(srv.url, "GET", "/items") == (200, ITEMS)                    # method filter
        assert call(srv.url, "POST", "/items", {"name": "x"})[1] == {"id": 3, "name": "x", "done": False}
        assert call(srv.url, "POST", "/items", {"name": "y"})[1] == {"name": "y", "done": False}   # 2nd fires
        assert call(srv.url, "POST", "/items", {"name": "z"})[1] == {"id": 3, "name": "z", "done": False}
        assert mut.stats() == {"mutant": 1, "requests": 4, "matched": 3, "applied": 1}
    finally:
        fp.stop_proxy(srv)


def test_top_level_filter_and_no_target_do_not_count(upstream):
    srv, mut = via(upstream, mutant("drop_key", top="array"))
    try:
        assert call(srv.url, "GET", "/items") == (200, ITEMS)
        assert mut.matched == 0 and mut.applied == 0
    finally:
        fp.stop_proxy(srv)
    srv, mut = via(upstream, mutant("int_shift", status="4xx"))       # 404 body has no integer
    try:
        assert call(srv.url, "GET", "/nope") == (404, {"error": "absent"})
        assert mut.matched == 0
    finally:
        fp.stop_proxy(srv)


def test_delay(upstream):
    srv, mut = via(upstream, mutant("delay", nth=1), delay_s=0.6)
    try:
        t0 = time.monotonic()
        call(srv.url, "GET", "/items")
        first = time.monotonic() - t0
        t0 = time.monotonic()
        call(srv.url, "GET", "/items")
        second = time.monotonic() - t0
        assert first >= 0.55 and second < 0.5 and mut.applied == 1   # 0.05: coarse clocks
    finally:
        fp.stop_proxy(srv)


def test_array_reverse_skips_palindromes():
    assert fp.targets([1, 1], "array_reverse") == []
    assert fp.targets({"a": [1, 2], "b": [3, 3]}, "array_reverse") == [("a",)]
    assert fp.apply_json([1, 2, 3], "array_reverse", (), {"id": 1}) == [3, 2, 1]


# --- run ----------------------------------------------------------------------------------

STRICT = '''
import json, sys, time, urllib.error, urllib.request
base = sys.argv[1]
def call(method, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(base + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")
t0 = time.monotonic()
assert call("GET", "/items") == (200, %r)
assert call("POST", "/items", {"name": "c"}) == (201, {"id": 3, "name": "c", "done": False})
assert call("GET", "/nope") == (404, {"error": "absent"})
assert time.monotonic() - t0 < 1.0, "too slow"
''' % (ITEMS,)

WEAK = '''
import sys, urllib.request
with urllib.request.urlopen(sys.argv[1] + "/items", timeout=10) as r:
    assert r.status == 200
'''


def suite_cmd(tmp_path, name, body):
    script = tmp_path / f"{name}.py"
    script.write_text(body)
    return f'"{sys.executable}" "{script}" {{url}}'


def test_run_counts_kills_and_unapplied(upstream, tmp_path):
    plan = {"seed": None, "delay_s": 1.2, "mutants": [
        mutant("drop_key", mid=1, method="GET"),
        mutant("delay", mid=2, nth=1),
        mutant("bool_flip", mid=3, method="DELETE"),          # never fires
        mutant("status_2xx_to_4xx", mid=4, method="POST", pick=0),
    ]}
    strict, code = fp.run_all(upstream, plan, [1, 2, 3, 4], suite_cmd(tmp_path, "strict", STRICT),
                              tmp_path / "strict.json")
    assert code == 0 and strict["control_passed"] is True, strict["control"]
    assert strict["control"]["requests"] == 3
    assert strict["applied"] == 3 and strict["killed"] == 3 and strict["kill_rate"] == 1.0
    assert strict["unapplied"] == [3] and strict["unapplied_failed"] == []
    rows = {m["id"]: m for m in strict["mutants"]}
    assert rows[3]["applied"] is False and rows[3]["killed"] is False
    assert rows[1]["applied_count"] == 1                      # the suite stopped at its first failure
    weak, code = fp.run_all(upstream, plan, [1, 2, 3, 4], suite_cmd(tmp_path, "weak", WEAK),
                            tmp_path / "weak.json", min_kill_rate=0.5)
    assert code == 1 and weak["control_passed"] is True
    assert weak["killed"] == 0 and weak["kill_rate"] == 0.0 and weak["unapplied"] == [3, 4]


def test_run_cli_with_generated_plan(upstream, tmp_path):
    plan = tmp_path / "plan.json"
    fp._write_json(plan, fp.make_plan(11, 10, delay_s=1.2))
    out = tmp_path / "kills.json"
    r = subprocess.run([sys.executable, str(FP), "run", "--upstream", upstream, "--plan", str(plan),
                        "--suite-cmd", suite_cmd(tmp_path, "strict", STRICT), "--out", str(out),
                        "--mutants", "1-10"], capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr
    report = json.loads(out.read_text())
    assert report["control_passed"] is True and len(report["mutants"]) == 10
    assert report["applied"] + len(report["unapplied"]) == 10
    assert report["killed"] == report["applied"]              # the strict suite notices every change
    assert (tmp_path / "kills-logs" / "m0.log").exists()


def test_run_aborts_when_control_is_red(upstream, tmp_path):
    red = suite_cmd(tmp_path, "red", "import sys; print('boom'); sys.exit(3)")
    report, code = fp.run_all(upstream, fp.make_plan(1, 3), [1, 2, 3], red, tmp_path / "k.json")
    assert code == 1 and report["control_passed"] is False and report["mutants"] == []
    assert "boom" in report["control"]["output_tail"] and "mutant 0" in report["error"]


def test_run_aborts_when_suite_bypasses_the_proxy(upstream, tmp_path):
    idle = suite_cmd(tmp_path, "idle", "import sys; print(sys.argv[1])")
    report, code = fp.run_all(upstream, fp.make_plan(1, 2), [1, 2], idle, tmp_path / "k.json")
    assert code == 1 and "no request" in report["error"]
    r = subprocess.run([sys.executable, str(FP), "run", "--upstream", upstream, "--plan", str(tmp_path / "x"),
                        "--suite-cmd", "echo hi", "--out", str(tmp_path / "k.json")],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 2


def test_serve_cli_applies_one_mutant_and_keeps_stats(upstream, tmp_path):
    plan = tmp_path / "plan.json"
    fp._write_json(plan, {"seed": None, "delay_s": 1.2, "mutants": [mutant("array_truncate", nth=1)]})
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    stats = tmp_path / "stats.json"
    proc = subprocess.Popen([sys.executable, str(FP), "serve", "--upstream", upstream, "--listen",
                             f"127.0.0.1:{port}", "--mutant", "1", "--plan", str(plan), "--stats", str(stats)],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        banner = json.loads(proc.stdout.readline())
        assert banner["family"] == "array_truncate" and banner["listen"] == f"http://127.0.0.1:{port}"
        base = banner["listen"]
        assert call(base, "GET", "/items") == (200, {"items": ITEMS["items"][:1], "count": 2})
        assert call(base, "GET", "/items") == (200, ITEMS)
        assert json.loads(stats.read_text()) == {"mutant": 1, "requests": 2, "matched": 2, "applied": 1}
    finally:
        kill_tree(proc.pid)
        proc.wait(timeout=30)
        proc.stdout.close()
