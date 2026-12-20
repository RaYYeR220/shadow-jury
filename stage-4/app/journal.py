"""Durable storage: a snapshot plus a journal of mutations, with group commit.

Files in the data directory:
  snapshot.json   {"format", "version", "generation", "state"}; replaced atomically
  journal-<generation>.log   one mutation per line: "<crc32 hex> <json>\\n", applied on top

Files written by an earlier version of the service (stage 1: format version 1) are read and
upgraded at start-up, then replaced by a current snapshot.

`append` queues a mutation; `wait(seq)` returns once every mutation up to `seq` is on disk
(write + fsync). Many requests share one fsync. `compact` writes a new snapshot of the current
state and starts an empty journal; everything queued before it is covered by the snapshot.
"""
from __future__ import annotations

import asyncio
import json
import os
import threading
import zlib
from pathlib import Path
from .jsonio import encode, paused_gc
from .formats import FORMAT_VERSION, upgrade_mutation, upgrade_state
from .model import FORMAT, State


def _encode(mutation: dict) -> bytes:
    text = json.dumps(mutation, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return b"%08x %s\n" % (zlib.crc32(text), text)


def _decode(line: bytes) -> dict | None:
    if not line.endswith(b"\n") or len(line) < 10 or line[8:9] != b" ":
        return None
    text = line[9:-1]
    try:
        if int(line[:8], 16) != zlib.crc32(text):
            return None
        return json.loads(text)
    except ValueError:
        return None


def _fsync_dir(path: Path) -> None:
    if os.name == "nt":
        return
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_atomic(path: Path, data: bytes) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    _fsync_dir(path.parent)


class Journal:
    """The durable log of one service process."""

    def __init__(self, directory: str | os.PathLike):
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.generation = 0
        self.file = None
        self.lock = threading.Lock()       # guards self.file between the flusher and compact
        self.pending: list[bytes] = []
        self.appended = 0                  # mutations queued so far
        self.durable = 0                   # mutations known to be on disk
        self.waiters: list[tuple[int, asyncio.Future]] = []
        self.flushing = False

    # --- recovery --------------------------------------------------------------------

    def recover(self) -> State:
        """The state on disk: the snapshot with its journal replayed. Leaves a fresh snapshot
        and an empty journal behind."""
        snapshot = self.dir / "snapshot.json"
        state, version = State(), FORMAT_VERSION
        if snapshot.exists():
            with paused_gc(keep=True):
                doc = json.loads(snapshot.read_bytes())
                if doc["format"] != FORMAT:
                    raise ValueError(f"{snapshot} is not an {FORMAT} snapshot")
                self.generation = doc["generation"]
                version = doc["version"]
                state = State.load(upgrade_state(doc["version"], doc["state"]))
        log = self._log_path(self.generation)
        if log.exists():
            with open(log, "rb") as f, paused_gc(keep=True):
                for line in f:
                    mutation = _decode(line)
                    if mutation is None:
                        break                      # a torn tail: never acknowledged
                    state.apply(upgrade_mutation(mutation))
        if version < FORMAT_VERSION:
            state.start_history(version)
        self.compact(state)
        return state

    def _log_path(self, generation: int) -> Path:
        return self.dir / f"journal-{generation}.log"

    # --- writing ---------------------------------------------------------------------

    def append(self, mutation: dict) -> int:
        self.pending.append(_encode(mutation))
        self.appended += 1
        return self.appended

    def write_now(self) -> None:
        """Make every appended mutation durable before returning, on the calling (event loop)
        thread, unless a group flush is under way (it would then write after this, out of
        order; `wait` covers that case). For a rare commit that must not queue behind busy
        reads for its flush: a plan's."""
        if self.flushing or not self.pending:
            return
        batch, self.pending = self.pending, []
        target = self.appended
        try:
            self._write(batch, self.generation)
        except Exception as error:  # pylint: disable=broad-exception-caught
            self._release(target, error)
            raise
        self._release(target)

    async def wait(self, seq: int | None = None) -> None:
        """Return once mutations up to `seq` (default: all appended) are durable."""
        seq = self.appended if seq is None else seq
        if seq <= self.durable:
            return
        future = asyncio.get_running_loop().create_future()
        self.waiters.append((seq, future))
        if not self.flushing:
            self.flushing = True
            asyncio.get_running_loop().create_task(self._flush())
        await future

    async def _flush(self) -> None:
        try:
            while self.pending:
                batch, self.pending = self.pending, []
                target = self.appended
                try:
                    await asyncio.to_thread(self._write, batch, self.generation)
                except Exception as error:  # pylint: disable=broad-exception-caught
                    self._release(target, error)
                    continue
                self._release(target)
        finally:
            self.flushing = False
            if self.pending:                       # appended while we were finishing
                self.flushing = True
                asyncio.get_running_loop().create_task(self._flush())

    def _write(self, batch: list[bytes], generation: int) -> None:
        with self.lock:
            if generation != self.generation:
                return                             # a snapshot already covers this batch
            self.file.write(b"".join(batch))
            self.file.flush()
            os.fsync(self.file.fileno())

    def _release(self, target: int, error: Exception | None = None) -> None:
        if error is None:
            self.durable = max(self.durable, target)
        still = []
        for seq, future in self.waiters:
            if future.done():
                continue
            if seq <= target and error is not None:
                future.set_exception(error)
            elif seq <= self.durable:
                future.set_result(None)
            else:
                still.append((seq, future))
        self.waiters = still

    def stage(self, encoded: bytes | memoryview) -> tuple[Path, int]:
        """Write, durably, the snapshot the next `compact` would write for a state whose
        encoding is `encoded`, to a side file; `compact(state, staged=...)` puts it in place.
        Touches no journal field, so it may run in a worker thread while the event loop
        thread waits for it (an import writes while it parses)."""
        generation = self.generation + 1
        path = self.dir / "snapshot.json.staged"
        with open(path, "wb") as f:
            f.write(b'{"format":"%s","generation":%d,"state":' % (FORMAT.encode(), generation))
            f.write(encoded)
            f.write(b',"version":%d}' % FORMAT_VERSION)
            f.flush()
            os.fsync(f.fileno())
        return path, generation

    def compact(self, state: State, encoded: bytes | None = None,
                staged: tuple[Path, int] | None = None) -> None:
        """Write `state` as the new snapshot and start an empty journal (synchronous).
        `encoded` is `encode(state.dump())` when the caller already has it; `staged` is what
        `stage` returned for that encoding, when the caller already wrote it."""
        with self.lock:
            self.generation += 1
            if staged is not None and staged[1] == self.generation:
                os.replace(staged[0], self.dir / "snapshot.json")
            else:
                if encoded is None:
                    with paused_gc():
                        encoded = encode(state.dump())
                write_atomic(self.dir / "snapshot.json", b"".join((
                    b'{"format":"%s","generation":%d,"state":' % (FORMAT.encode(),
                                                                   self.generation),
                    encoded, b',"version":%d}' % FORMAT_VERSION)))
            if self.file is not None:
                self.file.close()
            self.file = open(self._log_path(self.generation), "ab")
            _fsync_dir(self.dir)
            for stale in self.dir.glob("journal-*.log"):
                if stale.name != self._log_path(self.generation).name:
                    stale.unlink(missing_ok=True)
            self.pending = []
            self.durable = self.appended
        self._release(self.appended)

    def close(self) -> None:
        with self.lock:
            if self.file is not None:
                self.file.close()
                self.file = None
