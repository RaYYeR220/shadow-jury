"""Write stage-1 fixtures for the stage-2 tests (R2-7): an export and a data directory
(snapshot + journal) made by the accepted stage-1 code in stage-1/, plus the responses that
code gave to idempotent requests, so stage 2 can check they replay exactly.

usage (from the repository root): python evidence/engineer/stage-2/make_stage1_fixture.py
"""
import asyncio
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / "stage-2" / "tests" / "fixtures"
sys.path.insert(0, str(ROOT / "stage-1"))

from app.journal import Journal  # noqa: E402  (stage-1's)
from app.service import Service  # noqa: E402

RESET = {
    "teams": [{"team_id": "t1", "token": "T1"}, {"team_id": "t2", "token": "T2"}],
    "deployments": [
        {"deployment_id": "d1", "team_id": "t1", "criticality": 3, "windows": [0, 3]},
        {"deployment_id": "d2", "team_id": "t2", "criticality": 5, "windows": [0, 1]},
    ],
    "feed_token": "F", "scanner_token": "S", "ops_token": "O",
}
CALLS = [   # token, key, path, body
    ("F", "r1", "/releases", {"package": "libz", "version": "1.0.0", "day": 0}),
    ("F", "r2", "/releases", {"package": "libz", "version": "1.1.0", "day": 0}),
    ("F", "r3", "/releases", {"package": "libz", "version": "2.0.0", "day": 1}),
    ("F", "r4", "/releases", {"package": "zlib", "version": "0.9.0", "day": 1}),
    ("F", "r5", "/releases", {"package": "libz", "version": "1.0.0", "day": 1}),   # refused
    ("S", "s1", "/deployments/d1/scans", {"day": 2, "packages": [
        {"package": "libz", "version": "1.0.0"}, {"package": "zlib", "version": "0.9.0"}]}),
    ("S", "s2", "/deployments/d2/scans", {"day": 2, "packages": [
        {"package": "libz", "version": "1.1.0"}]}),
    ("F", "a1", "/advisories", {"advisory_id": "A1", "package": "libz", "ranges": [
        {"introduced": "1.0.0", "fixed": "2.0.0"}], "severity": 75, "likelihood": 300, "day": 3}),
    ("F", "e1", "/advisories/A1/exploited", {"day": 4}),
    ("O", "c1", "/deployments/d2/changes", {"day": 5, "criticality": 4}),
    ("O", "t1", "/tokens", {"team_id": "t1", "token": "T1b", "day": 5}),
    ("O", "p1", "/plans", {"day": 7, "slots": 1}),
    ("F", "x1", "/releases", {"package": "libz", "version": "3.0.0", "day": 6}),   # stale
    # every other refusal a stage-1 service records (§12)
    ("F", "a2", "/advisories", {"advisory_id": "A1", "package": "zlib", "ranges": [
        {"introduced": None, "fixed": None}], "severity": 10, "likelihood": 0, "day": 7}),
    ("F", "e2", "/advisories/A1/exploited", {"day": 7}),
    ("S", "s3", "/deployments/d1/scans", {"day": 7, "packages": [
        {"package": "libz", "version": "9.9.9"}]}),
    ("O", "t2", "/tokens", {"role": "feed", "token": "T2", "day": 7}),
    ("O", "t3", "/tokens", {"team_id": "t9", "token": "X9", "day": 7}),
    ("O", "p2", "/plans", {"day": 7, "slots": 3}),
    ("O", "t4", "/tokens", {"role": "scanner", "token": "S2", "day": 7}),
    ("O", "c2", "/deployments/d1/changes", {"day": 8, "windows": [1, 2]}),
    ("O", "p3", "/plans", {"day": 8, "slots": 0}),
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
        status, response = asyncio.run(call(token, key, path, body))
        sent = json.dumps(response, separators=(",", ":"), ensure_ascii=False)  # stage-1 main.py
        answers.append({"token": token, "key": key, "path": path, "body": body,
                        "status": status, "sent": sent})
    journal = service.journal
    journal._write(journal.pending, journal.generation)  # pylint: disable=protected-access
    journal.pending = []
    status, exported = service.handle("GET", "/_test/export", "", {}, b"")
    assert status == 200
    journal.close()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "stage1-export.json").write_bytes(exported)
    (OUT / "stage1-answers.json").write_text(json.dumps(answers, indent=1) + "\n", newline="\n")
    data = OUT / "stage1-data"
    shutil.rmtree(data, ignore_errors=True)
    data.mkdir()
    for path in work.iterdir():
        shutil.copy(path, data / path.name)
    shutil.rmtree(work, ignore_errors=True)
    print("wrote", sorted(p.name for p in OUT.rglob("*") if p.is_file()))


if __name__ == "__main__":
    main()
