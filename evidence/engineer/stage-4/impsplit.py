"""Split the cost of reading an export: orjson parse per state key, canonical encode, sign,
State.load, with the cyclic GC off as in the service. Usage: impsplit.py <export.json>"""
import gc
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, os.environ.get("APPDIR") or str(Path(__file__).resolve().parents[3] / "stage-4"))
import orjson  # noqa: E402
from app import service as s  # noqa: E402
from app.jsonio import encode  # noqa: E402
from app.model import State  # noqa: E402

raw = Path(sys.argv[1]).read_bytes()
gc.disable()
for _ in range(3):
    t = time.perf_counter(); doc = orjson.loads(raw); t_parse = time.perf_counter() - t
    t = time.perf_counter(); enc = encode(doc["state"]); t_enc = time.perf_counter() - t
    t = time.perf_counter(); s._sign(4, enc); t_sign = time.perf_counter() - t
    t = time.perf_counter(); st = State.load(doc["state"]); t_load = time.perf_counter() - t
    print(f"parse {t_parse:.3f} encode {t_enc:.3f} sign {t_sign:.3f} load {t_load:.3f}")
    del doc, st
    gc.collect()
doc = orjson.loads(raw)
parts = {k: orjson.dumps(v) for k, v in doc["state"].items()}
del doc
for k, b in sorted(parts.items(), key=lambda kv: -len(kv[1]))[:8]:
    t = time.perf_counter(); orjson.loads(b); print(f"  {k}: {len(b) // 1000} KB parse {time.perf_counter() - t:.3f}")
