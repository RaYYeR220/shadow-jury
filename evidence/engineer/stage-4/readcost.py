"""Cost of one GET /exposures?limit=500&as_of=D (and the response encoding) on an exported
state, in process. Usage: readcost.py <export.json>   (APPDIR: where `app` lives)"""
import os
import random
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, os.environ.get("APPDIR") or str(Path(__file__).resolve().parents[3] / "stage-4"))
from app import service as s  # noqa: E402
from app.journal import Journal  # noqa: E402
from app.jsonio import response  # noqa: E402
from app.planning import load_planner, policy_from_env  # noqa: E402

raw = Path(sys.argv[1]).read_bytes()
with tempfile.TemporaryDirectory() as d:
    svc = s.Service(Journal(d), load_planner(), policy_from_env())
    svc.import_(raw)
    st = svc.state
    ops = next(tok for tok, caller in st.tokens.items() if caller == "ops")
    hdr = {"authorization": f"Bearer {ops}"}
    rng = random.Random(1)
    for query in ("limit=500&as_of={d}", "limit=500&as_of={d}&known={h}", "limit=500"):
        times = []
        for _ in range(200):
            q = query.format(d=rng.randint(st.history_from, st.highest_day), h=st.highest_day)
            t = time.perf_counter()
            status, body = svc.handle("GET", "/exposures", q, hdr, b"")
            response(body)
            times.append(time.perf_counter() - t)
        times.sort()
        print(f"{query}: status {status} median {times[100] * 1000:.1f} ms p95 {times[190] * 1000:.1f} ms max {times[-1] * 1000:.1f} ms")
    svc.journal.close()
