"""Stage 2 page check (WI-7): packaging, browser behaviour, offline assets, PORT, limits.

Run with the kickoff venv (Playwright 1.63 + Chromium):

    C:/ws/kickoff/.venv/Scripts/python.exe evidence/optimizer/stage-2/ui_check.py \
        [--context stage-2] [--port 18220] [--port2 18221] [--out report.json] [--rmi]

Checks (every container runs with --cpus 2 --memory 3g):
  image_layout        app/static/index.html in the image, no verify/, no PORT    R2.2 R2.13
  page_load           GET / -> counter-value text is exactly the server value,
                      one element per testid, a GET /counter on load            R2.3-R2.6 R-6
  single_click        one click -> exactly one POST, display = returned value   R2.7 R-7
  rapid_clicks        20 rapid clicks -> 20 POSTs, server +20, display matches  R2.7 R-7
  multi_client        2 browser contexts + an API client; reload shows all      R2.8
  same_origin_only    no request from the page leaves the container's origin;
                      requests to any other host are aborted by a route guard   R2.10
  no_store            /, /counter carry Cache-Control: no-store                 R2.8 R-5
  offline_assets      container on an --internal network: a sibling container
                      fetches / and every asset it references -> 200            R2.10
  port_env_page       with PORT=9123 the page loads and a click increments      R2.13
  page_under_load     GET / and assets < 5 s while 32 workers drive the API;
                      the page still loads and clicks in a browser              R2.14
The stage 1 API regression (R2.1, R2.12) is evidence/optimizer/stage-1/load_check.py
run with --context stage-2.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import http.client
import json
import re
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

REPO = Path(__file__).resolve().parents[3]
TAG = uuid.uuid4().hex[:8]
INT_RE = re.compile(r"^\d+$")


def sh(*args: str, check: bool = True, timeout: float = 600) -> subprocess.CompletedProcess:
    p = subprocess.run(list(args), stdin=subprocess.DEVNULL, capture_output=True, text=True,
                       timeout=timeout, encoding="utf-8", errors="replace")
    if check and p.returncode != 0:
        raise RuntimeError(f"{' '.join(args)} -> {p.returncode}\n{p.stdout[-2000:]}\n{p.stderr[-2000:]}")
    return p


def api(port: int, method: str, path: str, body: bytes | None = None, timeout: float = 15):
    for _ in range(100):  # ephemeral-port exhaustion on a shared Windows host is a client limit
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
        try:
            conn.connect()
            break
        except OSError as e:
            conn.close()
            if getattr(e, "winerror", None) != 10048:
                raise
            time.sleep(0.1)
    t0 = time.perf_counter()
    try:
        conn.request(method, path, body=body,
                     headers={"Content-Type": "application/json"} if body else {})
        r = conn.getresponse()
        data = r.read()
        return r.status, data, {k.lower(): v for k, v in r.getheaders()}, time.perf_counter() - t0
    finally:
        conn.close()


def value(port: int) -> int:
    return json.loads(api(port, "GET", "/counter")[1])["value"]


def reset(port: int, v: int) -> None:
    st = api(port, "POST", "/_test/reset", json.dumps({"value": v}).encode())[0]
    assert st == 204, st


def wait_health(port: int, limit: float = 60) -> float | None:
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < limit:
        try:
            if api(port, "GET", "/health", timeout=2)[0] == 200:
                return time.perf_counter() - t0
        except Exception:
            pass
        time.sleep(0.1)
    return None


def run_container(image: str, name: str, host_port: int, container_port: int | None = None) -> None:
    args = ["docker", "run", "-d", "--name", name, "--cpus", "2", "--memory", "3g",
            "-p", f"127.0.0.1:{host_port}:{container_port or 8080}"]
    if container_port is not None:
        args += ["-e", f"PORT={container_port}"]
    sh(*args, image)


class Report:
    def __init__(self) -> None:
        self.checks: list[dict] = []

    def add(self, name: str, ok: bool, reqs: str, **detail) -> None:
        self.checks.append({"check": name, "ok": bool(ok), "requirements": reqs, **detail})
        print(f"[{'PASS' if ok else 'FAIL'}] {name} ({reqs}) {json.dumps(detail, default=str)}",
              flush=True)

    @property
    def ok(self) -> bool:
        return bool(self.checks) and all(c["ok"] for c in self.checks)


class Browser:
    """Chromium with a route guard: any request to another origin is aborted and logged.

    The sync API serves route handlers only while a Playwright call runs, so code that
    waits with a page open must wait with page.wait_for_timeout, never time.sleep;
    otherwise a routed request stalls until the next Playwright call."""

    def __init__(self, pw, base: str):
        self.base = base.rstrip("/")
        self.origin = "{0.scheme}://{0.netloc}".format(urlsplit(base))
        self.browser = pw.chromium.launch(headless=True)
        self.foreign: list[str] = []
        self.console_errors: list[str] = []

    def context(self):
        ctx = self.browser.new_context()

        def guard(route):
            url = route.request.url
            if url.startswith(self.origin + "/") or url == self.origin:
                route.continue_()
            else:
                self.foreign.append(url)
                route.abort()

        ctx.route("**/*", guard)
        return ctx

    def page(self, ctx):
        page = ctx.new_page()
        page.on("console", lambda m: m.type == "error" and self.console_errors.append(m.text))
        return page

    def close(self):
        self.browser.close()


def counter_text(page) -> str:
    return page.get_by_test_id("counter-value").inner_text()


def wait_text(page, want: str, timeout: float = 10) -> str:
    t0 = time.perf_counter()
    txt = ""
    while time.perf_counter() - t0 < timeout:
        txt = counter_text(page)
        if txt.strip() == want:
            return txt
        page.wait_for_timeout(50)
    return txt


def posts_counter(page) -> list:
    reqs: list = []
    page.on("request", lambda r: r.method == "POST" and r.url.endswith("/counter/increment")
            and reqs.append(r))
    return reqs


def check_image(rep: Report, image: str) -> None:
    p = sh("docker", "run", "--rm", "--entrypoint", "python", image, "-c",
           "import os;print(os.getcwd());print(sorted(os.listdir('/srv')));"
           "print(os.path.exists('/srv/app/static/index.html'));print(os.environ.get('PORT'))")
    cwd, listing, has_index, port_env = p.stdout.strip().splitlines()[:4]
    rep.add("image_layout", cwd == "/srv" and listing == "['app']" and has_index == "True"
            and port_env == "None", "R2.2 R2.13", workdir=cwd, srv_contents=listing,
            static_index=has_index, port_env=port_env)


def check_browser(rep: Report, pw, port: int) -> None:
    base = f"http://127.0.0.1:{port}"
    b = Browser(pw, base)
    try:
        # page_load
        reset(port, 41)
        ctx = b.context()
        page = b.page(ctx)
        gets: list = []
        page.on("request", lambda r: r.method == "GET" and r.url.endswith("/counter") and gets.append(r))
        resp = page.goto(base + "/", wait_until="networkidle")
        txt = wait_text(page, "41")
        n_val = page.locator('[data-testid="counter-value"]').count()
        n_btn = page.locator('[data-testid="increment-button"]').count()
        tag = page.get_by_test_id("increment-button").evaluate("e => e.tagName") if n_btn else None
        visible = n_val == 1 and page.get_by_test_id("counter-value").is_visible()
        rep.add("page_load", resp is not None and resp.status == 200 and txt == "41"
                and INT_RE.match(txt) is not None and n_val == 1 and n_btn == 1 and visible
                and len(gets) >= 1, "R2.3 R2.4 R2.5 R2.6",
                status=resp.status if resp else None, inner_text=txt, counter_value_count=n_val,
                button_count=n_btn, button_tag=tag, visible=visible, get_counter_on_load=len(gets))

        # single_click: display equals the value the POST returned
        posts = posts_counter(page)
        with page.expect_response(lambda r: r.url.endswith("/counter/increment")) as ri:
            page.get_by_test_id("increment-button").click()
        returned = ri.value.json()["value"]
        txt = wait_text(page, str(returned))
        page.wait_for_timeout(300)
        rep.add("single_click", len(posts) == 1 and returned == 42 and txt == "42"
                and value(port) == 42, "R2.7", posts=len(posts), returned=returned, shown=txt,
                server=value(port))

        # rapid_clicks: 20 clicks without waiting for responses
        start = value(port)
        posts.clear()
        btn = page.get_by_test_id("increment-button")
        for _ in range(20):
            btn.click(delay=0, no_wait_after=True)
        t0 = time.perf_counter()
        while value(port) < start + 20 and time.perf_counter() - t0 < 30:
            page.wait_for_timeout(50)  # sync Playwright only serves the route guard inside its calls
        settle_s = time.perf_counter() - t0
        server = value(port)
        txt = wait_text(page, str(server))
        page.wait_for_timeout(500)
        server2, txt2 = value(port), counter_text(page)
        rep.add("rapid_clicks", len(posts) == 20 and server == start + 20 and server2 == server
                and txt2 == str(server), "R2.7 R-7", clicks=20, posts=len(posts), start=start, settle_s=round(settle_s, 3),
                server_first=server, server=server2, shown_first=txt, shown=txt2)
        ctx.close()

        # multi_client: contexts A and B plus an API client share one counter
        reset(port, 1000)
        ca, cb = b.context(), b.context()
        pa, pb = b.page(ca), b.page(cb)
        pa.goto(base + "/", wait_until="networkidle")
        pb.goto(base + "/", wait_until="networkidle")
        a0, b0 = wait_text(pa, "1000"), wait_text(pb, "1000")
        for _ in range(3):
            with pa.expect_response(lambda r: r.url.endswith("/counter/increment")):
                pa.get_by_test_id("increment-button").click()
        for _ in range(2):
            with pb.expect_response(lambda r: r.url.endswith("/counter/increment")):
                pb.get_by_test_id("increment-button").click()
        for _ in range(5):
            api(port, "POST", "/counter/increment")
        server = value(port)
        pa.reload(wait_until="networkidle")
        pb.reload(wait_until="networkidle")
        ra, rb = wait_text(pa, str(server)), wait_text(pb, str(server))
        # a fresh navigation (new page in A) also shows it
        pc = b.page(ca)
        pc.goto(base + "/", wait_until="networkidle")
        rc = wait_text(pc, str(server))
        rep.add("multi_client", (a0, b0) == ("1000", "1000") and server == 1010
                and ra == rb == rc == "1010", "R2.8", initial=[a0, b0], server=server,
                after_reload=[ra, rb], new_page=rc)
        ca.close()
        cb.close()

        rep.add("same_origin_only", not b.foreign, "R2.10", foreign_requests=b.foreign[:10],
                console_errors=b.console_errors[:10])
    finally:
        b.close()

    hs = {p: api(port, "GET", p)[2].get("cache-control", "") for p in ("/", "/counter")}
    ct = api(port, "GET", "/")[2].get("content-type", "")
    rep.add("no_store", all("no-store" in v for v in hs.values()) and ct.startswith("text/html"),
            "R2.8 R-5", cache_control=hs, root_content_type=ct)


OFFLINE_PROBE = r"""
import json, re, sys, time, urllib.request
host = sys.argv[1]
base = "http://%s:8080" % host
t0 = time.time()
while time.time() - t0 < 60:
    try:
        urllib.request.urlopen(base + "/health", timeout=2); break
    except Exception:
        time.sleep(0.1)
html = urllib.request.urlopen(base + "/", timeout=5).read().decode()
refs = sorted(set(re.findall(r'(?:src|href)\s*=\s*["\']([^"\']+)["\']', html)))
res = {"refs": refs, "status": {}, "absolute": [r for r in refs if re.match(r"(?i)^(https?:)?//", r)]}
for r in refs:
    if re.match(r"(?i)^(https?:)?//|^#|^data:|^mailto:", r):
        continue
    url = base + (r if r.startswith("/") else "/" + r)
    try:
        res["status"][r] = urllib.request.urlopen(url, timeout=5).status
    except Exception as e:
        res["status"][r] = str(e)
res["has_testids"] = 'data-testid="counter-value"' in html and 'data-testid="increment-button"' in html
print(json.dumps(res))
"""


def check_offline(rep: Report, image: str) -> None:
    net, srv = f"optimizer-s2-net-{TAG}", f"optimizer-s2-off-{TAG}"
    try:
        sh("docker", "network", "create", "--internal", net)
        sh("docker", "run", "-d", "--name", srv, "--network", net, "--cpus", "2",
           "--memory", "3g", image)
        p = sh("docker", "run", "--rm", "--network", net, "--entrypoint", "python", image,
               "-c", OFFLINE_PROBE, srv, timeout=120)
        res = json.loads(p.stdout.strip().splitlines()[-1])
        ok = (res["has_testids"] and not res["absolute"]
              and all(v == 200 for v in res["status"].values()))
        rep.add("offline_assets", ok, "R2.10", **res)
    finally:
        sh("docker", "rm", "-f", srv, check=False)
        sh("docker", "network", "rm", net, check=False)


def check_port_env(rep: Report, pw, image: str, port: int) -> None:
    name = f"optimizer-s2-port-{TAG}"
    try:
        run_container(image, name, port, 9123)
        up = wait_health(port)
        b = Browser(pw, f"http://127.0.0.1:{port}")
        try:
            page = b.page(b.context())
            reset(port, 5)
            page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
            t1 = wait_text(page, "5")
            with page.expect_response(lambda r: r.url.endswith("/counter/increment")):
                page.get_by_test_id("increment-button").click()
            t2 = wait_text(page, "6")
            rep.add("port_env_page", up is not None and t1 == "5" and t2 == "6"
                    and value(port) == 6 and not b.foreign, "R2.13", shown=[t1, t2],
                    foreign=b.foreign)
        finally:
            b.close()
    finally:
        sh("docker", "rm", "-f", name, check=False)


def check_under_load(rep: Report, pw, port: int, seconds: float = 8, workers: int = 32) -> None:
    stop = threading.Event()
    counts = {"api": 0, "api_bad": 0}
    lock = threading.Lock()

    def worker():
        conn = None
        while not stop.is_set():
            try:
                if conn is None:
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
                conn.request("POST", "/counter/increment")
                r = conn.getresponse()
                r.read()
                with lock:
                    counts["api"] += 1
                    counts["api_bad"] += r.status != 200
            except Exception:
                with lock:
                    counts["api_bad"] += 1
                conn = None
        if conn:
            conn.close()

    html = api(port, "GET", "/")[1].decode()
    assets = sorted({r for r in re.findall(r'(?:src|href)\s*=\s*["\']([^"\']+)["\']', html)
                     if not re.match(r"(?i)^(https?:)?//|^#|^data:", r)})
    paths = ["/"] + [a if a.startswith("/") else "/" + a for a in assets]
    lat: dict[str, float] = {}
    bad: list = []
    threads = [threading.Thread(target=worker, daemon=True) for _ in range(workers)]
    for t in threads:
        t.start()
    try:
        time.sleep(1)
        t_end = time.perf_counter() + seconds
        while time.perf_counter() < t_end:
            for p in paths:
                st, _, _, d = api(port, "GET", p)
                lat[p] = max(lat.get(p, 0), d)
                if st != 200:
                    bad.append((p, st))
        b = Browser(pw, f"http://127.0.0.1:{port}")
        try:
            page = b.page(b.context())
            t0 = time.perf_counter()
            page.goto(f"http://127.0.0.1:{port}/", wait_until="load")
            load_s = time.perf_counter() - t0
            txt0 = counter_text(page)
            with page.expect_response(lambda r: r.url.endswith("/counter/increment")) as ri:
                page.get_by_test_id("increment-button").click()
            returned = ri.value.json()["value"]
            page.wait_for_timeout(200)
            txt1 = counter_text(page)
        finally:
            b.close()
    finally:
        stop.set()
        for t in threads:
            t.join(20)
    worst = max(lat.values(), default=0)
    rep.add("page_under_load", not bad and worst < 5 and load_s < 5 and INT_RE.match(txt0)
            is not None and int(txt1) >= returned and counts["api_bad"] == 0, "R2.14",
            paths=paths, max_ms={k: round(v * 1000, 1) for k, v in lat.items()},
            browser_load_s=round(load_s, 3), api_requests=counts["api"],
            api_bad=counts["api_bad"], shown_after_click=txt1, returned=returned)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--context", default=str(REPO / "stage-2"))
    ap.add_argument("--image", default="optimizer-stage2:check")
    ap.add_argument("--port", type=int, default=18220)
    ap.add_argument("--port2", type=int, default=18221)
    ap.add_argument("--no-build", action="store_true")
    ap.add_argument("--rmi", action="store_true")
    ap.add_argument("--out")
    a = ap.parse_args()

    rep = Report()
    main_name = None
    try:
        if not a.no_build:
            t0 = time.perf_counter()
            sh("docker", "build", "-t", a.image, a.context, timeout=900)
            rep.add("docker_build", True, "R2.2", seconds=round(time.perf_counter() - t0, 2))
        check_image(rep, a.image)
        main_name = f"optimizer-s2-main-{TAG}"
        run_container(a.image, main_name, a.port)
        up = wait_health(a.port)
        rep.add("startup_health", up is not None, "R2.1", seconds=None if up is None else round(up, 2))
        with sync_playwright() as pw:
            check_browser(rep, pw, a.port)
            check_under_load(rep, pw, a.port)
            sh("docker", "rm", "-f", main_name, check=False)
            main_name = None
            check_port_env(rep, pw, a.image, a.port2)
        check_offline(rep, a.image)
    except Exception as e:  # noqa: BLE001
        rep.add("harness_error", False, "-", error=f"{type(e).__name__}: {str(e)[-1500:]}")
    finally:
        if main_name:
            sh("docker", "rm", "-f", main_name, check=False)
        if a.rmi:
            sh("docker", "rmi", "-f", a.image, check=False)
    result = {"ok": rep.ok, "checks": rep.checks}
    if a.out:
        Path(a.out).write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    print(f"RESULT {'PASS' if rep.ok else 'FAIL'} ({sum(c['ok'] for c in rep.checks)}/{len(rep.checks)})")
    return 0 if rep.ok else 1


if __name__ == "__main__":
    sys.exit(main())
