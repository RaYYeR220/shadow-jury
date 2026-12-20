"""R2.26 over HTTP, in-network: drive a live stage-1 service with every recorded request of
stage-2/tests/fixtures/stage1-answers.json (successes and refusals of every endpoint), keep the
raw bytes it answered, move its export into a live stage-2 service, and compare every replay
byte for byte; then again after a stage-2 export, reset and import.

usage: s1import.py <stage-1 base> <stage-2 base> <answers.json>
"""
import json
import sys

import httpx

RESET = {
    "teams": [{"team_id": "t1", "token": "T1"}, {"team_id": "t2", "token": "T2"}],
    "deployments": [
        {"deployment_id": "d1", "team_id": "t1", "criticality": 3, "windows": [0, 3]},
        {"deployment_id": "d2", "team_id": "t2", "criticality": 5, "windows": [0, 1]},
    ],
    "feed_token": "F", "scanner_token": "S", "ops_token": "O",
}
NEW_TOKENS = {"T1": "T1b", "S": "S2"}


def send(client, a, token):
    return client.post(a["path"], content=json.dumps(a["body"]),
                       headers={"Authorization": f"Bearer {token}", "Idempotency-Key": a["key"],
                                "Content-Type": "application/json"})


def replay(client, answers, sent, label):
    same = 0
    for a in answers:
        r = send(client, a, NEW_TOKENS.get(a["token"], a["token"]))
        if (r.status_code, r.content) == sent[a["key"]]:
            same += 1
        else:
            print(f"  {a['key']}: stage 1 {sent[a['key']]}\n  {' ' * len(a['key'])}  stage 2 "
                  f"{(r.status_code, r.content)}")
    print(f"{label}: {same}/{len(answers)} replays byte-identical")
    return same == len(answers)


def main(base1, base2, path):
    answers = json.load(open(path, encoding="utf-8"))
    one, two = httpx.Client(base_url=base1, timeout=30), httpx.Client(base_url=base2, timeout=30)
    assert one.post("/_test/reset", json=RESET).status_code == 204
    sent = {}
    for a in answers:
        r = send(one, a, a["token"])
        sent[a["key"]] = (r.status_code, r.content)
    exported = one.get("/_test/export").content
    print("stage-1 export:", len(exported), "bytes; import into stage 2:",
          two.post("/_test/import", content=exported).status_code)
    ok = replay(two, answers, sent, "after the stage-1 import")
    doc = two.get("/_test/export").content
    assert two.post("/_test/reset", json=RESET).status_code == 204
    print("stage-2 export -> reset -> import:", two.post("/_test/import", content=doc).status_code)
    ok &= replay(two, answers, sent, "after a stage-2 export and import")
    tampered = exported.replace(b'"highest_day":8', b'"highest_day":9')
    print("tampered stage-1 export:", two.post("/_test/import", content=tampered).status_code)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main(*sys.argv[1:4])
