"""Edge-capture ultrasonic measurement: no echo busy-wait in the controller."""
import time
from runtime_support import Window


class HCSR04:
    def __init__(self, trig_pin, echo_pin, history_len=3):
        from machine import Pin
        self.trig = Pin(trig_pin, Pin.OUT, value=0)
        self.echo = Pin(echo_pin, Pin.IN)
        self.history = Window(history_len)
        self.started = self.rise = None
        self.width = -1
        self.failures = 0
        try:
            self.echo.irq(handler=self._edge, trigger=Pin.IRQ_RISING | Pin.IRQ_FALLING, hard=True)
        except TypeError:
            self.echo.irq(handler=self._edge, trigger=Pin.IRQ_RISING | Pin.IRQ_FALLING)

    def _edge(self, pin):
        if self.started is not None:
            now = time.ticks_us()
            if pin.value():
                self.rise = now
            elif self.rise is not None:
                self.width = time.ticks_diff(now, self.rise)
                self.rise = None

    def trigger(self, now=None):
        if self.started is not None:
            return False
        self.width = -1
        self.rise = None
        self.started = time.ticks_us()
        self.trig.value(0)
        time.sleep_us(2)
        self.trig.value(1)
        time.sleep_us(12)
        self.trig.value(0)
        return True

    def poll(self):
        if self.started is None:
            return False, None
        width = self.width
        if width >= 0:
            self.started = None
            if 100 <= width <= 24000:
                return True, self.history.add(width * 0.01715)
            self.history.reset()
            return True, None
        if time.ticks_diff(time.ticks_us(), self.started) >= 30000:
            self.started = None
            self.history.reset()
            self.failures = min(65535, self.failures + 1)
            return True, None
        return False, None

    def distance(self):
        ready, value = self.poll()
        if not ready:
            self.trigger()
        return value

    def reset(self):
        self.started = self.rise = None
        self.history.reset()

    def deinit(self):
        self.echo.irq(handler=None)
        self.trig.value(0)
