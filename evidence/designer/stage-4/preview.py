"""Design preview of the dashboard against a mock API (design iteration only).

Not evidence of the service: final screenshots come from shots.py against a real
stage-4 build. This serves stage-4/app/dashboard.html with fake /summary and
/exposures answers shaped as the stage-4 spec says, and screenshots each state at
375, 768 and 1280 px with headless Chromium.

    docker run --rm -v <repo>:/repo df-harness-runner:latest python /repo/evidence/designer/stage-4/preview.py
"""

import json
import pathlib
import random
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import sync_playwright

REPO = pathlib.Path(__file__).resolve().parents[3]
PAGE = (REPO / "stage-4/app/dashboard.html").read_bytes()
OUT = pathlib.Path(__file__).resolve().parent / "preview"
MODE = {"fail": False}


def fleet():
    rng = random.Random(4)
    versions = {"plain": ["1.2.0", "1.10.3", "2.0.0"], "wren": ["1.4.0-rc.2", "1.4.0+exp.7", "2.0.0"],
                "heron": ["2.0rc1", "1!0.3", "3.1.dev0", "1.4.2.post3"], "crane": ["2:0.9~rc1-1", "1.10+dfsg.1", "1.2-3"]}
    rows = []
    for d in range(40):
        for a in rng.sample(range(90), 4):
            eco = rng.choice(["plain", "wren", "heron", "heron", "crane"])
            exploited = rng.random() < 0.1
            fix_by = rng.randint(20, 200)
            rows.append({"deployment_id": f"prod-eu-{d:02d}" if d != 7 else "prod-eu-west-1.payments:api-gateway-07",
                         "advisory_id": f"ADV-2026-{a:04d}", "ecosystem": eco,
                         "package": rng.choice(["libz", "openssl-compat", "requests", "left-pad", "yaml"]),
                         "version": rng.choice(versions[eco]), "opened_day": 3, "fix_by": fix_by,
                         "exploited": exploited, "overdue": fix_by < 41 and d % 5 != 2,
                         "accepted_until": 60 + d if d % 5 == 2 else None,
                         "via": rng.choice([[], ["api"], ["api", "worker"], ["billing-service", "checkout-web", "worker"]])})
    rows.sort(key=lambda r: (r["deployment_id"], r["advisory_id"]))
    return rows


ROWS = fleet()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, status, body, kind="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("content-type", kind)
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/dashboard":
            return self.send(200, PAGE, "text/html; charset=utf-8")
        if MODE["fail"]:
            return self.send(503, {"error": {"code": "unavailable", "message": "down"}})
        auth = self.headers.get("authorization", "")
        if auth == "Bearer team-token":
            return self.send(403, {"error": {"code": "forbidden", "message": "no"}})
        if auth != "Bearer ops-token":
            return self.send(401, {"error": {"code": "unauthenticated", "message": "no"}})
        query = parse_qs(url.query)
        as_of = query.get("as_of", [None])[0]
        known = query.get("known", [None])[0]
        if (as_of is not None and int(as_of) > 41) or (known is not None and int(known) > 41):
            return self.send(422, {"error": {"code": "validation_failed", "message": "as_of after the latest day"}})
        if url.path == "/summary":
            return self.send(200, {"day": int(as_of) if as_of is not None else 41, "open_exposures": len(ROWS), "overdue": sum(r["overdue"] for r in ROWS),
                                   "exploited_open": sum(r["exploited"] for r in ROWS), "risk": 187400})
        eco = query.get("ecosystem", [""])[0]
        rows = [r for r in ROWS if not eco or r["ecosystem"] == eco]
        if eco == "wren":
            rows = []
        return self.send(200, {"exposures": rows[:50], "has_more": len(rows) > 50})


def main():
    server = ThreadingHTTPServer(("127.0.0.1", 8765), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    OUT.mkdir(exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for width in (375, 768, 1280):
            page = browser.new_page(viewport={"width": width, "height": 900})
            page.goto("http://127.0.0.1:8765/dashboard")
            page.screenshot(path=str(OUT / f"before-{width}.png"), full_page=True)
            page.fill('[data-testid="dashboard-token"]', "team-token")
            page.click('[data-testid="dashboard-open"]')
            page.wait_for_selector('[data-testid="dashboard-error"]:visible')
            page.screenshot(path=str(OUT / f"refused-{width}.png"), full_page=True)
            page.fill('[data-testid="dashboard-token"]', "ops-token")
            page.click('[data-testid="dashboard-open"]')
            page.wait_for_selector('[data-testid="summary-risk"]')
            page.screenshot(path=str(OUT / f"success-{width}.png"), full_page=True)
            page.select_option('[data-testid="exposures-ecosystem"]', "wren")
            page.wait_for_selector("#empty:visible")
            page.screenshot(path=str(OUT / f"empty-{width}.png"), full_page=True)
            page.select_option('[data-testid="exposures-ecosystem"]', "")
            page.wait_for_selector('[data-testid^="exposure-"]')
            page.fill('[data-testid="dashboard-as-of"]', "12")
            page.press('[data-testid="dashboard-as-of"]', "Tab")
            page.wait_for_selector(".past")
            page.screenshot(path=str(OUT / f"past-{width}.png"))
            page.fill('[data-testid="dashboard-as-of"]', "1.5")
            page.press('[data-testid="dashboard-as-of"]', "Tab")
            page.wait_for_selector("#as-of-error:visible")
            page.screenshot(path=str(OUT / f"past-invalid-{width}.png"))
            page.fill('[data-testid="dashboard-as-of"]', "99")
            page.press('[data-testid="dashboard-as-of"]', "Tab")
            page.wait_for_selector("#problem:visible")
            page.screenshot(path=str(OUT / f"past-too-late-{width}.png"))
            page.fill('[data-testid="dashboard-as-of"]', "12")
            page.fill('[data-testid="dashboard-known"]', "20")
            page.press('[data-testid="dashboard-known"]', "Enter")
            page.wait_for_function("document.getElementById('asof').textContent.includes('known on day 20')")
            page.screenshot(path=str(OUT / f"known-{width}.png"))
            page.fill('[data-testid="dashboard-known"]', "5")
            page.press('[data-testid="dashboard-known"]', "Enter")
            page.wait_for_selector("#known-error:visible")
            page.screenshot(path=str(OUT / f"known-invalid-{width}.png"))
            page.fill('[data-testid="dashboard-known"]', "99")
            page.press('[data-testid="dashboard-known"]', "Enter")
            page.wait_for_selector("#problem:visible")
            page.screenshot(path=str(OUT / f"known-too-late-{width}.png"))
            page.click('[data-testid="dashboard-as-of-today"]')
            page.wait_for_selector('[data-testid^="exposure-"]')
            assert page.is_disabled('[data-testid="dashboard-known"]')
            assert page.input_value('[data-testid="dashboard-known"]') == ""
            MODE["fail"] = True
            page.click('[data-testid="dashboard-refresh"]')
            page.wait_for_selector("#problem:visible")
            page.screenshot(path=str(OUT / f"error-{width}.png"), full_page=True)
            MODE["fail"] = False
            scroll = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
            print(width, "horizontal overflow px:", scroll)
            page.close()
        browser.close()
    server.shutdown()


if __name__ == "__main__":
    main()
