"""The shared counter: one integer, every change serialised by one lock."""
import threading


class Counter:
    def __init__(self, value: int = 0) -> None:
        self._value = value
        self._lock = threading.Lock()

    def read(self) -> int:
        with self._lock:
            return self._value

    def increment(self) -> int:
        with self._lock:
            self._value += 1
            return self._value

    def reset(self, value: int) -> None:
        with self._lock:
            self._value = value
