# helmet_light.py - 灯带驱动（无爆闪）
from machine import Pin
import machine, time

SOS_PATTERN = bytes((1,0,1,0,1,0,0,1,1,1,0,1,1,1,0,1,1,1,0,0,1,0,1,0,1,0,0,0,0,0))
MAX_FRAME = 10000
BRIGHTNESS_DAY = 150
BRIGHTNESS_NIGHT = 255
BRIGHTNESS_BRAKE_DAY = 200
BRIGHTNESS_BRAKE_NIGHT = 255

class SideLED:
    def __init__(self, pin_id, num_leds=12):
        self.pin = Pin(pin_id, Pin.OUT, value=0)
        if type(num_leds) is not int or not 1 <= num_leds <= 64:
            raise ValueError('invalid LED count')
        self.num_leds = num_leds
        self.buf = bytearray(num_leds * 3)
        # 时序参数（可调整以匹配不同LED）
        self.timing = (350, 700, 700, 350)   # 标准WS2812

    def set_rgb(self, idx, r, g, b):
        if type(r) is not int or type(g) is not int or type(b) is not int or not (0 <= r <= 255 and 0 <= g <= 255 and 0 <= b <= 255):
            raise ValueError('invalid LED color')
        if 0 <= idx < self.num_leds:
            idx3 = idx * 3
            self.buf[idx3] = g
            self.buf[idx3+1] = r
            self.buf[idx3+2] = b

    def fill(self, r, g, b):
        for i in range(self.num_leds):
            self.set_rgb(i, r, g, b)

    def show(self):
        try:
            machine.bitstream(self.pin, 0, self.timing, self.buf)
        except Exception as e:
            raise  # controller owns error reporting/recovery

class SmartHelmet:
    def __init__(self, left_pin='PA0', right_pin='PB0', leds_per_side=12):
        self.left = SideLED(left_pin, leds_per_side)
        self.right = SideLED(right_pin, leds_per_side)
        self.num_leds = leds_per_side
        self._frame = 0
        self._lock = False
        self._day_night = 1
        self._brake_active = False

    def _inc(self):
        self._frame += 1
        if self._frame > MAX_FRAME:
            self._frame = 0

    def show_both(self):
        try:
            self.left.show()
            self.right.show()
            time.sleep_us(300)
        except Exception:
            raise

    def clear_all(self):
        self.left.fill(0,0,0)
        self.right.fill(0,0,0)
        self.show_both()

    def set_day_night(self, v):
        self._day_night = v

    def set_brake(self, v):
        self._brake_active = v

    def _get_brake_brightness(self):
        return BRIGHTNESS_BRAKE_NIGHT if self._day_night==0 else BRIGHTNESS_BRAKE_DAY

    # ---------- 效果函数 ----------
    def effect_night_reflector(self):
        if self._lock: return
        self._lock = True
        try:
            if self._day_night == 0:
                base = 25
                breath = int(25 + 50 * (0.5 + 0.5 * (self._frame % 20) / 20))
                self.left.fill(base,0,0)
                self.right.fill(base,0,0)
                self.left.set_rgb(0, breath, 0, 0)
                self.left.set_rgb(1, breath, 0, 0)
                self.right.set_rgb(0, breath, 0, 0)
                self.right.set_rgb(1, breath, 0, 0)
                self.show_both()
                self._inc()
            else:
                self.clear_all()
        finally:
            self._lock = False

    def effect_turn_left(self):
        if self._lock: return
        self._lock = True
        try:
            self.right.fill(30,0,0)
            self.left.fill(0,0,0)
            stage = self._frame % (self.num_leds + 1)
            for i in range(stage):
                self.left.set_rgb(i, 255, 120, 0)
            self.show_both()
            self._inc()
        finally:
            self._lock = False

    def effect_turn_right(self):
        if self._lock: return
        self._lock = True
        try:
            self.left.fill(30,0,0)
            self.right.fill(0,0,0)
            stage = self._frame % (self.num_leds + 1)
            for i in range(stage):
                self.right.set_rgb(i, 255, 120, 0)
            self.show_both()
            self._inc()
        finally:
            self._lock = False

    def effect_warning(self):
        if self._lock: return
        self._lock = True
        try:
            if (self._frame % 4) < 2:
                self.left.fill(255,100,0)
                self.right.fill(255,100,0)
            else:
                self.left.fill(0,0,0)
                self.right.fill(0,0,0)
            self.show_both()
            self._inc()
        finally:
            self._lock = False

    def effect_sos(self):
        if self._lock: return
        self._lock = True
        try:
            pattern = SOS_PATTERN
            step = self._frame % len(pattern)
            if pattern[step]:
                self.left.fill(255,0,0)
                self.right.fill(255,0,0)
            else:
                self.left.fill(0,0,0)
                self.right.fill(0,0,0)
            self.show_both()
            self._inc()
        finally:
            self._lock = False

    def effect_brake(self):
        if self._lock: return
        self._lock = True
        try:
            b = self._get_brake_brightness()
            self.left.fill(b,0,0)
            self.right.fill(b,0,0)
            self.show_both()
        finally:
            self._lock = False

    def effect_reflector(self):
        if self._lock: return
        self._lock = True
        try:
            if self._day_night == 0:
                self.left.fill(25,0,0)
                self.right.fill(25,0,0)
                self.show_both()
            else:
                self.clear_all()
        finally:
            self._lock = False