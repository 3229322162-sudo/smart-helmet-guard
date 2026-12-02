"""Bounded storage and portable monotonic-time helpers (no hardware on import)."""
import time
from array import array


def finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) < 1e30


def due(now, previous, interval):
    return previous is None or time.ticks_diff(now, previous) >= interval


def close(obj, method="deinit"):
    if obj is not None:
        try:
            getattr(obj, method)()
        except Exception:
            pass


def join_exited(thread_api, thread_id, exited):
    """UniKnect retains exited threads until join; never block the controller."""
    if not exited:
        return False
    if thread_id is None:
        return True
    join = getattr(thread_api, 'join', None)
    if not callable(join):
        return False
    try:
        return join(thread_id, 0) is True
    except Exception:
        # Keep the handle: errors do not prove that native resources were freed.
        return False


class Window:
    def __init__(self, size):
        if not isinstance(size, int) or not 1 <= size <= 512:
            raise ValueError("window size must be 1..512")
        self.data = array('f', [0] * size)
        self.size = size
        self.reset()

    def reset(self):
        self.index = self.count = self.updates = 0
        self.total = self.squares = 0.0

    def add(self, value):
        old = self.data[self.index] if self.count == self.size else 0.0
        self.data[self.index] = value
        # Accumulate stored float32, not the unrounded Python input.
        value = self.data[self.index]
        self.total += value - old
        self.squares += value * value - old * old
        self.index = (self.index + 1) % self.size
        self.count = min(self.size, self.count + 1)
        self.updates = (self.updates + 1) & 255
        if self.updates == 0:
            self.total = self.squares = 0.0
            for i in range(self.count):
                stored = self.data[i]
                self.total += stored
                self.squares += stored * stored
        return self.total / self.count

    def variance(self):
        return max(0.0, self.squares / self.count - (self.total / self.count) ** 2) if self.count else 0.0

    def median(self, scratch):
        n = self.count
        for i in range(n):
            value = self.data[i]
            j = i
            while j and scratch[j-1] > value:
                scratch[j] = scratch[j-1]
                j -= 1
            scratch[j] = value
        return scratch[n//2] if n else 0.0
