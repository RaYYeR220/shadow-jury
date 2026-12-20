"""Write stage-2 fixtures for the stage-3 tests ("Upgrades"): an export and a data directory
(snapshot + journal) made by the accepted stage-2 code in stage-2/, plus the exact bytes that
code sent for each idempotent request, so stage 3 can check they replay exactly.

usage (from the repository root): python evidence/engineer/stage-3/make_stage2_fixture.py
"""
import asyncio
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / "stage-3" / "tests" / "fixtures"
sys.path.insert(0, str(ROOT / "stage-2"))

from app.journal import Journal  # noqa: E402  (stage-2's)
from app.jsonio import response  # noqa: E402
from app.service import Service  # noqa: E402

RESET = {
    "teams": [{"team_id": "t1", "token": "T1"}, {"team_id": "t2", "token": "T2"}],
    "deployments": [
        {"deployment_id": "d1", "team_id": "t1", "criticality": 3, "windows": [0, 1, 2, 3, 4, 5, 6]},
        {"deployment_id": "d2", "team_id": "t2", "criticality": 5, "windows": [0, 1]},
    ],
    "feed_token": "F", "scanner_token": "S", "ops_token": "O",
}


def rel(key, eco, package, version, day):
    return ("F", key, "/releases", {"ecosystem": eco, "package": package, "version": version,
                                    "day": day})


CALLS = [   # token, key, path, body
    rel("r1", "wren", "libz", "1.0.0", 0), rel("r2", "wren", "libz", "1.1.0", 0),
    rel("r3", "wren", "libz", "2.0.0", 0), rel("r4", "heron", "api", "1.0", 0),
    rel("r5", "heron", "api", "1.2", 1), rel("r6", "plain", "zlib", "0.9.0", 1),
    rel("r7", "wren", "libz", "1.0.0", 1),                                        # refused
    ("F", "y1", "/yanks", {"ecosystem": "wren", "package": "libz", "version": "1.1.0", "day": 1}),
    ("S", "s1", "/deployments/d1/scans", {"day": 2, "packages": [
        {"ecosystem": "wren", "package": "libz", "version": "1.0.0"},
        {"ecosystem": "heron", "package": "api", "version": "1.0"},
        {"package": "zlib", "version": "0.9.0"}]}),
    ("S", "s2", "/deployments/d2/scans", {"day": 2, "packages": [
        {"ecosystem": "wren", "package": "libz", "version": "1.0.0"}]}),
    ("F", "a1", "/advisories", {"advisory_id": "A1", "ecosystem": "wren", "package": "libz",
                                "ranges": [{"introduced": "1.0.0", "fixed": "2.0.0"}],
                                "severity": 75, "likelihood": 300, "day": 3}),
    ("F", "a2", "/advisories", {"advisory_id": "A2", "ecosystem": "heron", "package": "api",
                                "ranges": [{"introduced": None, "fixed": "1.2"}],
                                "severity": 40, "likelihood": 100, "day": 3}),
    ("F", "e1", "/advisories/A1/exploited", {"day": 4}),
    ("O", "c1", "/deployments/d2/changes", {"day": 5, "criticality": 4}),
    ("T1", "f1", "/freezes", {"deployment_id": "d1", "from": 9, "until": 10, "day": 5}),
    ("S", "s3", "/deployments/d1/scans", {"day": 6, "packages": [
        {"ecosystem": "wren", "package": "libz", "version": "1.1.0"},
        {"ecosystem": "heron", "package": "api", "version": "1.2"},
        {"package": "zlib", "version": "0.9.0"}]}),
    ("O", "p1", "/plans", {"day": 7, "slots": 1}),
    ("O", "t1", "/tokens", {"team_id": "t1", "token": "T1b", "day": 7}),
    rel("x1", "wren", "libz", "3.0.0", 6),                                        # stale
    ("O", "p2", "/plans", {"day": 7, "slots": 3}),                                # refused
    ("O", "c2", "/deployments/d1/changes", {"day": 8, "windows": [1, 2]}),
]


def main() -> None:
    work = Path(tempfile.mkdtemp())
    service = Service(Journal(work), None, "reference")

    async def call(token, key, path, body):
        headers = {"authorization": f"Bearer {token}", "idempotency-key": key}
        return await service.handle_async("POST", path, "", headers, json.dumps(body).encode())

    assert service.handle("POST", "/_test/reset", "", {}, json.dumps(RESET).encode())[0] == 204
    answers = []
    for token, key, path, body in CALLS:
        status, payload = asyncio.run(call(token, key, path, body))
        sent = (payload if isinstance(payload, bytes) else response(payload)).decode("utf-8")
        answers.append({"token": token, "key": key, "path": path, "body": body,
                        "status": status, "sent": sent})
    journal = service.journal
    journal._write(journal.pending, journal.generation)  # pylint: disable=protected-access
    journal.pending = []
    status, exported = service.handle("GET", "/_test/export", "", {}, b"")
    assert status == 200
    journal.close()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "stage2-export.json").write_bytes(exported)
    (OUT / "stage2-answers.json").write_text(json.dumps(answers, indent=1) + "\n", newline="\n")
    data = OUT / "stage2-data"
    shutil.rmtree(data, ignore_errors=True)
    data.mkdir()
    for path in work.iterdir():
        shutil.copy(path, data / path.name)
    shutil.rmtree(work, ignore_errors=True)
    print("wrote", sorted(p.name for p in OUT.rglob("stage2*") if p.is_file()),
          sorted(p.name for p in data.iterdir()))
    print([(a["key"], a["status"]) for a in answers])


if __name__ == "__main__":
    main()
