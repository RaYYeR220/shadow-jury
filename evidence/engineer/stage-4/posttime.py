"""In-network cost of sending a large body: POST /_test/import with junk of the export's size
(refused at its first byte) against the real export (imported). Usage: posttime.py <base> <out>"""
import sys
import time
from pathlib import Path

import httpx

base, out = sys.argv[1], Path(sys.argv[2])
doc = (out / "before.json").read_bytes()
junk = b"x" * len(doc)
with httpx.Client(base_url=base, timeout=30) as c:
    for name, body in (("junk", junk), ("export", doc), ("junk", junk), ("export", doc)):
        started = time.monotonic()
        r = c.post("/_test/import", content=body)
        print(f"{name}: {r.status_code} {time.monotonic() - started:.3f}s {len(body) / 1e6:.1f} MB")
