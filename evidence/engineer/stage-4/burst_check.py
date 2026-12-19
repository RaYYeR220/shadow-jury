"""Raw-socket burst check for stage 3 (R3.2-R3.8): simultaneous increments, nothing lost.

    python evidence/engineer/stage-4/burst_check.py <port> [--host H] [--bursts 50] [--clients 20] [--seeds 0,7|current] [--amounts]

For each seed: reset (or, for `current`, read the value without resetting), then run `bursts` bursts. Each burst opens `clients` fresh TCP connections,
releases them together with a barrier, and sends one raw HTTP/1.1 POST /counter/increment on each:
an empty body, or with --amounts client i sends {"by": i+1}. A burst passes when every response is
200 with a JSON value and the responses, ordered by value, form a chain from s where each step equals
that request's own amount (so no value is told twice and none is lost), and the following
GET /counter reads s + sum(amounts). Exit 0 only with zero failures.
"""
import argparse
import json
import socket
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

HOST = "127.0.0.1"
CURRENT = "current"  # seed meaning: no reset, start from the value the service holds now


def raw_request(port: int, method: str, path: str, body: bytes = b"", sock=None, timeout: float = 5.0):
    """Send one request with Connection: close and return (status, body bytes)."""
    sock = sock or socket.create_connection((HOST, port), timeout=timeout)
    with sock:
        head = (f"{method} {path} HTTP/1.1\r\nHost: {HOST}:{port}\r\nContent-Length: {len(body)}\r\n"
                "Connection: close\r\n\r\n").encode()
        sock.sendall(head + body)
        chunks = []
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            chunks.append(chunk)
    raw = b"".join(chunks)
    header, _, payload = raw.partition(b"\r\n\r\n")
    status = int(header.split(b" ", 2)[1])
    return status, payload


def burst(port: int, amounts):
    """Returns [(status or error string, value or None, seconds, amount)], one simultaneous increment per amount
    (None: empty body)."""
    barrier = threading.Barrier(len(amounts))

    def one(amount):
        body = b"" if amount is None else json.dumps({"by": amount}).encode()
        try:
            sock = socket.create_connection((HOST, port), timeout=5)
        except OSError as exc:
            barrier.abort()
            return f"connect: {exc!r}", None, 0.0, amount
        try:
            barrier.wait()
            start = time.perf_counter()
            status, payload = raw_request(port, "POST", "/counter/increment", body, sock=sock)
            return status, json.loads(payload)["value"], time.perf_counter() - start, amount
        except Exception as exc:  # any transport error counts as a failure
            return f"error: {exc!r}", None, 0.0, amount

    with ThreadPoolExecutor(max_workers=len(amounts)) as pool:
        return list(pool.map(one, amounts))


def chained(seed: int, results) -> bool:
    """True when the responses, ordered by value, step from `seed` by exactly each request's amount."""
    if any(r[0] != 200 for r in results):
        return False
    current = seed
    for _, value, _, amount in sorted(results, key=lambda r: r[1]):
        current += 1 if amount is None else amount
        if value != current:
            return False
    return True


def run(port: int, bursts: int, clients: int, seeds, amounts: bool = False) -> int:
    failures, worst = 0, 0.0
    plan = [i + 1 for i in range(clients)] if amounts else [None] * clients
    step = sum(1 if a is None else a for a in plan)
    for seed in seeds:
        if seed == CURRENT:
            seed = json.loads(raw_request(port, "GET", "/counter")[1])["value"]
        else:
            status, _ = raw_request(port, "POST", "/_test/reset", json.dumps({"value": seed}).encode())
            if status != 204:
                print(f"seed={seed}: reset returned {status}")
                return 1
        for i in range(bursts):
            start = seed + step * i
            results = burst(port, plan)
            final = json.loads(raw_request(port, "GET", "/counter")[1])["value"]
            ok = chained(start, results) and final == start + step
            worst = max([worst] + [r[2] for r in results])
            if not ok:
                failures += 1
                print(f"FAIL seed={seed} burst={i}: statuses={sorted({str(r[0]) for r in results})} "
                      f"values={sorted(str(r[1]) for r in results)} final={final} expected={start + step}")
        print(f"seed={seed}: {bursts} bursts x {clients} clients{' (by 1..n)' if amounts else ''}, final={final}")
    print(f"failures={failures} max_request_s={worst:.3f}")
    return 1 if failures else 0


def main() -> None:
    global HOST
    ap = argparse.ArgumentParser()
    ap.add_argument("port", type=int)
    ap.add_argument("--bursts", type=int, default=50)
    ap.add_argument("--clients", type=int, default=20)
    ap.add_argument("--seeds", default="0,7", help=f"comma list of integers or '{CURRENT}'")
    ap.add_argument("--host", default=HOST)
    ap.add_argument("--amounts", action="store_true", help="client i sends {\"by\": i+1} instead of an empty body")
    args = ap.parse_args()
    HOST = args.host
    seeds = [s if s == CURRENT else int(s) for s in args.seeds.split(",")]
    sys.exit(run(args.port, args.bursts, args.clients, seeds, args.amounts))


if __name__ == "__main__":
    main()
