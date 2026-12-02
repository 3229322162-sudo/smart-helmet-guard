"""Relative gravity-vector angle, stable calibration, timed posture confirmation."""
import math
import time
from runtime_support import Window, finite
G = 9.80665


class FallDetector:
    def __init__(self, default_sensitivity=50):
        self.road_factor = 1.0
        self.reference = None
        self.history = Window(30)
        self.set_sensitivity(default_sensitivity)
        self.reset()
        self.start_calibration()

    def _map_sensitivity(self, value):
        return 75.0 - (value-1) * 50.0 / 99.0 if value else 0.0

    def set_sensitivity(self, value):
        if type(value) is not int or not 0 <= value <= 100:
            raise ValueError('sensitivity must be 0..100')
        self.sensitivity = value
        self.enabled = value != 0
        self.base_threshold = self._map_sensitivity(value)
        self.current_threshold = min(85.0, self.base_threshold * self.road_factor)
        self.pending = None

    def set_road_condition(self, condition, level):
        self.road_factor = 1.0 if condition == 'flat' else 1.1 if condition == 'bumpy' else 1.2
        self.current_threshold = min(85.0, self.base_threshold * self.road_factor)

    def start_calibration(self):
        self.reference = None
        self.is_calibrated = False
        self.count = 0
        self.sx = self.sy = self.sz = 0.0
        self.calibration_start = None
        self.last_vector = None

    def feed_calibration(self, ax, ay, az, now=None):
        now = time.ticks_ms() if now is None else now
        if not all(finite(v) for v in (ax, ay, az)):
            self.start_calibration()
            return 0.0, False
        mag = math.sqrt(ax*ax+ay*ay+az*az)
        stable = 0.85*G <= mag <= 1.15*G
        if self.last_vector is not None:
            dx, dy, dz = ax-self.last_vector[0], ay-self.last_vector[1], az-self.last_vector[2]
            stable = stable and dx*dx+dy*dy+dz*dz < 0.16
        if not stable:
            self.start_calibration()
            return 0.0, False
        self.last_vector = (ax, ay, az)
        if self.calibration_start is None:
            self.calibration_start = now
        self.sx += ax
        self.sy += ay
        self.sz += az
        self.count += 1
        elapsed = time.ticks_diff(now, self.calibration_start)
        if self.count >= 50 and elapsed >= 1500:
            norm = math.sqrt(self.sx*self.sx+self.sy*self.sy+self.sz*self.sz)
            self.reference = (self.sx/norm, self.sy/norm, self.sz/norm)
            self.is_calibrated = True
            return 1.0, True
        return min(0.99, elapsed/1500.0), False

    def calibrate(self, ax, ay, az):
        norm = math.sqrt(ax*ax+ay*ay+az*az)
        if norm < 1:
            raise ValueError('invalid reference')
        self.reference = ax/norm, ay/norm, az/norm
        self.is_calibrated = True

    def update(self, ax, ay, az, now, moving=False, worn=True):
        if not self.enabled or not self.is_calibrated or not worn or not all(finite(v) for v in (ax, ay, az)):
            self.pending = None
            return False, 'unavailable'
        if self.previous is None or time.ticks_diff(now, self.previous) > 200:
            self.pending = None
            self.history.reset()
        self.previous = now
        if self.cooldown_start is not None and time.ticks_diff(now, self.cooldown_start) < 20000:
            return False, 'cooldown'
        mag = math.sqrt(ax*ax+ay*ay+az*az)
        if not 0.75*G <= mag <= 1.25*G:
            self.pending = None
            return False, 'dynamic'
        dot = (ax*self.reference[0]+ay*self.reference[1]+az*self.reference[2])/mag
        angle = math.degrees(math.acos(max(-1.0, min(1.0, dot))))
        change = 0.0
        if self.last_pose is not None:
            change = sum((a-b)**2 for a,b in zip((ax, ay, az), self.last_pose))
        self.last_pose = ax, ay, az
        self.history.add(change)
        if angle >= self.current_threshold and self.history.count >= 10 and self.history.total/self.history.count < 0.16:
            if self.pending is None:
                self.pending = now
            elif time.ticks_diff(now, self.pending) >= 1000:
                self.pending = None
                self.cooldown_start = now
                return True, 'fall'
        else:
            self.pending = None
        return False, 'normal'

    def reset(self):
        self.pending = self.cooldown_start = self.previous = self.last_pose = None
        self.history.reset()
