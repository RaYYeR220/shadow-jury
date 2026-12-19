"""The shared counter: one integer, every change serialised by one lock."""
import threading


class Counter:
    def __init__(self, value: int = 0) -> None:
        self._value = value
        self._lock = threading.Lock()

    def read(self) -> int:
        with self._lock:
            return self._value

    def increment(self, by: int = 1) -> int:
        """Adds `by` and returns the value right after this addition: read, add and store in one step."""
        with self._lock:
            self._value += by
            return self._value

    def reset(self, value: int) -> None:
        with self._lock:
            self._value = value
