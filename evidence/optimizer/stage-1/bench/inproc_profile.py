"""Per-route handler time of the real service code (stage-1/app Service.handle plus the
journal write and fsync the HTTP layer awaits), in process, for one world_1 quarter.

    python inproc_profile.py <seed> <group> [policy]
"""
import json
import re
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, "C:/ws/instruments")
sys.path.insert(0, str(ROOT / "stage-1"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import world_1  # noqa: E402
import bench  # noqa: E402
from app.journal import Journal  # noqa: E402
from app.planning import load_planner  # noqa: E402
from app.service import Service  # noqa: E402

PROF = defaultdict(list)
TOP = []


def route(path):
    return re.sub(r"/deployments/[^/]+", "/deployments/{id}",
                  re.sub(r"/advisories/[^/?]+", "/advisories/{id}", path))


class InProc:
    def __init__(self, directory, policy):
        self.service = Service(Journal(directory), load_planner(), policy)
        self.calls, self.slowest = 0, 0.0

    def _call(self, method, path, token, body=None, key=None, query=""):
        headers = {} if token is None else {"authorization": f"Bearer {token}"}
        if key:
            headers["idempotency-key"] = key
        data = b"" if body is None else json.dumps(body).encode()
        t = time.perf_counter()
        status, answer = self.service.handle(method, path, query, headers, data)
        j = self.service.journal
        if j.pending:
            j._write(j.pending, j.generation)  # pylint: disable=protected-access
            j.pending = []
        s = time.perf_counter() - t
        self.calls += 1
        self.slowest = max(self.slowest, s)
        PROF[f"{method} {route(path)}"].append(s)
        TOP.append((s, method, path, (body or {}).get("day") if isinstance(body, dict) else None))
        return status, answer

    def reset(self, body):
        status, _ = self._call("POST", "/_test/reset", None, body)
        assert status == 204, status

    def get(self, path, token, **params):
        from urllib.parse import urlencode
        status, answer = self._call("GET", path, token, query=urlencode(params))
        if status != 200:
            raise world_1.WorldError(f"GET {path} {status} {answer}")
        return answer

    def post(self, path, token, body, key):
        return self._call("POST", path, token, body, key)

    def close(self):
        pass


def main():
    seed, group = int(sys.argv[1]), sys.argv[2]
    policy = sys.argv[3] if len(sys.argv) > 3 else "candidate"
    with tempfile.TemporaryDirectory() as d:
        svc = InProc(d, policy)
        w = world_1.World(bench.quarter(seed, group), svc)
        w.play()
        world_1.audit(w)
        svc.service.journal.close()
    print(json.dumps({"seed": seed, "group": group, "policy": policy, "loss": w.result.loss,
                      "calls": svc.calls, "slowest": round(svc.slowest, 4)}))
    for k, v in sorted(PROF.items(), key=lambda kv: -max(kv[1])):
        v.sort()
        print(f"  {k:40} n={len(v):6} mean={1000*sum(v)/len(v):7.2f}ms "
              f"p99={1000*v[int(len(v)*0.99)]:7.2f}ms max={1000*v[-1]:7.2f}ms")
    for s, m, p, day in sorted(TOP, reverse=True)[:6]:
        print(f"  top {1000*s:7.2f}ms {m} {p} day={day}")


if __name__ == "__main__":
    main()
