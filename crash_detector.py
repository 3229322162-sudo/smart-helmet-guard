"""Single short impact capture, gravity removal, elapsed-time confirmation/cooldown."""
import math
import time
from runtime_support import finite
GRAVITY = 9.80665


class CrashDetector:
    def __init__(self, default_sensitivity=50):
        self.road_factor = 1.0
        self.gravity = None
        self.cooldown_start = self.pending = self.previous = None
        self.peak = 0.0
        self.set_sensitivity(default_sensitivity)

    def _map_sensitivity(self, value):
        return 8.0 - (value-1) * 6.5 / 99.0 if value else 0.0

    def set_sensitivity(self, value):
        if type(value) is not int or not 0 <= value <= 100:
            raise ValueError('sensitivity must be 0..100')
        self.sensitivity = value
        self.enabled = value != 0
        self.threshold_g = self._map_sensitivity(value)
        self.current_threshold = self.threshold_g * GRAVITY * self.road_factor
        self.pending = None

    def set_road_condition(self, condition, level):
        self.road_factor = 1.0 if condition == 'flat' else 1.15 if condition == 'bumpy' else 1.3
        self.current_threshold = self.threshold_g * GRAVITY * self.road_factor

    def update(self, ax, ay, az, now, moving=False):
        if not self.enabled or not all(finite(v) for v in (ax, ay, az)):
            return False, 'disabled_or_invalid'
        mag = math.sqrt(ax*ax + ay*ay + az*az)
        if self.previous is None or time.ticks_diff(now, self.previous) > 200:
            self.pending = None
            self.gravity = GRAVITY
        self.previous = now
        if self.cooldown_start is not None and time.ticks_diff(now, self.cooldown_start) < 15000:
            return False, 'cooldown'
        impact = max(0.0, mag - self.gravity)
        # Do not let an impact immediately contaminate the gravity estimate.
        if impact < GRAVITY * 0.5:
            self.gravity += 0.01 * (mag-self.gravity)
        if impact >= self.current_threshold:
            if self.pending is None:
                self.pending = now
            self.peak = max(self.peak, impact)
        # One captured impulse survives until its confirmation window expires;
        # no requirement for three consecutive high-g samples or vibration gating.
        if self.pending is not None and time.ticks_diff(now, self.pending) >= 40:
            self.pending = None
            self.cooldown_start = now
            return True, 'impact'
        return False, 'normal'

    def reset(self):
        self.pending = self.cooldown_start = self.previous = None
        self.gravity = None
