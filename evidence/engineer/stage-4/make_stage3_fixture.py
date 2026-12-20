"""Write stage-3 fixtures for the stage-4 tests ("Upgrades"): an export and a data directory
(snapshot + journal) made by the accepted stage-3 code in stage-3/, the exact bytes that code
sent for each idempotent request, and what it answered to reads of the past, so stage 4 can
check they replay and read the same.

usage (from the repository root): python evidence/engineer/stage-4/make_stage3_fixture.py
"""
import asyncio
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / "stage-4" / "tests" / "fixtures"
sys.path.insert(0, str(ROOT / "stage-3"))

from app.journal import Journal  # noqa: E402  (stage-3's)
from app.jsonio import response  # noqa: E402
from app.service import Service  # noqa: E402

ALL = [0, 1, 2, 3, 4, 5, 6]
RESET = {
    "teams": [{"team_id": "t1", "token": "T1"}, {"team_id": "t2", "token": "T2"}],
    "deployments": [
        {"deployment_id": "d1", "team_id": "t1", "criticality": 3, "windows": ALL},
        {"deployment_id": "d2", "team_id": "t2", "criticality": 5, "windows": [0, 1]},
        {"deployment_id": "d3", "team_id": "t2", "criticality": 2, "windows": ALL},
    ],
    "feed_token": "F", "scanner_token": "S", "ops_token": "O",
}


def rel(key, eco, package, version, day, requires=None):
    body = {"ecosystem": eco, "package": package, "version": version, "day": day}
    if requires is not None:
        body["requires"] = [{"package": p, "range": {"introduced": lo, "fixed": hi}}
                            for p, lo, hi in requires]
    return ("F", key, "/releases", body)


def scan(key, deployment, day, packages):
    return ("S", key, f"/deployments/{deployment}/scans", {"day": day, "packages": [
        {"ecosystem": e, "package": p, "version": v} for e, p, v in packages]})


CALLS = [   # token, key, path, body
    rel("r1", "wren", "libz", "1.0.0", 0), rel("r2", "wren", "libz", "1.1.0", 0),
    rel("r3", "wren", "libz", "2.0.0", 0),
    rel("r4", "wren", "app", "1.0.0", 0, [("libz", None, "1.1.0")]),
    rel("r5", "wren", "app", "2.0.0", 0, [("libz", "1.1.0", None)]),
    rel("r6", "heron", "api", "1.0", 0), rel("r7", "heron", "api", "1.2", 1),
    rel("r8", "wren", "libz", "1.0.0", 1),                                        # refused
    ("F", "y1", "/yanks", {"ecosystem": "wren", "package": "libz", "version": "2.0.0", "day": 1}),
    scan("s1", "d1", 2, [("wren", "libz", "1.0.0"), ("wren", "app", "1.0.0"),
                         ("heron", "api", "1.0")]),
    scan("s2", "d2", 2, [("wren", "libz", "1.0.0")]),
    scan("s3", "d3", 2, [("heron", "api", "1.0")]),
    ("F", "a1", "/advisories", {"advisory_id": "A1", "ecosystem": "wren", "package": "libz",
                                "ranges": [{"introduced": "1.0.0", "fixed": "1.1.0"}],
                                "severity": 75, "likelihood": 300, "day": 3}),
    ("F", "a2", "/advisories", {"advisory_id": "A2", "ecosystem": "heron", "package": "api",
                                "ranges": [{"introduced": None, "fixed": "1.2"}],
                                "severity": 30, "likelihood": 100, "day": 3}),
    ("F", "e1", "/advisories/A1/exploited", {"day": 4}),
    ("O", "c1", "/deployments/d2/changes", {"day": 5, "criticality": 4}),
    ("T1", "f1", "/freezes", {"deployment_id": "d1", "from": 9, "until": 10, "day": 5}),
    scan("s4", "d1", 6, [("wren", "libz", "1.1.0"), ("wren", "app", "2.0.0"),
                         ("heron", "api", "1.0")]),
    ("O", "p1", "/plans", {"day": 7, "slots": 2}),
    ("O", "t1", "/tokens", {"team_id": "t1", "token": "T1b", "day": 7}),
    rel("x1", "wren", "libz", "3.0.0", 6),                                        # stale
    ("O", "p2", "/plans", {"day": 7, "slots": 3}),                                # refused
    ("O", "c2", "/deployments/d1/changes", {"day": 8, "windows": [1, 2]}),
    scan("s5", "d3", 9, [("heron", "api", "1.2")]),
]
READS = [f"as_of={day}" for day in range(10)] + [""]


def main() -> None:
    work = Path(tempfile.mkdtemp())
    service = Service(Journal(work), None, "reference")

    async def call(method, token, key, path, body, query=""):
        headers = {"authorization": f"Bearer {token}"}
        if key is not None:
            headers["idempotency-key"] = key
        raw = b"" if body is None else json.dumps(body).encode()
        return await service.handle_async(method, path, query, headers, raw)

    def sent(payload):
        return (payload if isinstance(payload, bytes) else response(payload)).decode("utf-8")

    assert service.handle("POST", "/_test/reset", "", {}, json.dumps(RESET).encode())[0] == 204
    answers = []
    for token, key, path, body in CALLS:
        status, payload = asyncio.run(call("POST", token, key, path, body))
        answers.append({"token": token, "key": key, "path": path, "body": body,
                        "status": status, "sent": sent(payload)})
    reads = []
    for query in READS:
        for path in ("/exposures", "/summary"):
            status, payload = asyncio.run(call("GET", "O", None, path, None, query))
            assert status == 200, payload
            reads.append({"path": path, "query": query, "sent": sent(payload)})
    journal = service.journal
    journal._write(journal.pending, journal.generation)  # pylint: disable=protected-access
    journal.pending = []
    status, exported = service.handle("GET", "/_test/export", "", {}, b"")
    assert status == 200
    journal.close()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "stage3-export.json").write_bytes(exported)
    (OUT / "stage3-answers.json").write_text(json.dumps(answers, indent=1) + "\n", newline="\n")
    (OUT / "stage3-reads.json").write_text(json.dumps(reads, indent=1) + "\n", newline="\n")
    data = OUT / "stage3-data"
    shutil.rmtree(data, ignore_errors=True)
    data.mkdir()
    for path in work.iterdir():
        shutil.copy(path, data / path.name)
    shutil.rmtree(work, ignore_errors=True)
    print("wrote", sorted(p.name for p in OUT.glob("stage3*")), sorted(p.name for p in data.iterdir()))
    print([(a["key"], a["status"]) for a in answers])


if __name__ == "__main__":
    main()
