"""IRQ-safe fixed-size timestamp ring. Statistics execute outside the IRQ."""
import time
from array import array
import machine


class VibrationSensor:
    def __init__(self, pin_name='PE13', debounce_ms=20):
        if not 1 <= debounce_ms <= 1000:
            raise ValueError('invalid debounce')
        self.pin = machine.Pin(pin_name, machine.Pin.IN, machine.Pin.PULL_UP)
        self.debounce_ms = debounce_ms
        self.history = array('I', [0] * 100)
        self.index = self.count = self.trigger_count = 0
        self.last_trigger_time = time.ticks_add(time.ticks_ms(), -debounce_ms)
        try:
            self.pin.irq(trigger=machine.Pin.IRQ_FALLING, handler=self._irq_handler, hard=True)
        except TypeError:
            self.pin.irq(trigger=machine.Pin.IRQ_FALLING, handler=self._irq_handler)

    def _irq_handler(self, pin):
        now = time.ticks_ms()
        if time.ticks_diff(now, self.last_trigger_time) >= self.debounce_ms:
            self.last_trigger_time = now
            self.history[self.index] = now
            self.index = (self.index + 1) % 100
            if self.count < 100:
                self.count += 1
            if self.trigger_count < 65535:
                self.trigger_count += 1

    def get_vibration_frequency(self, window_ms=1000):
        if not 1 <= window_ms <= 3000:
            raise ValueError('invalid window')
        now = time.ticks_ms()
        count = 0
        # Keep the critical section bounded to 100 integer timestamp reads.
        irq = machine.disable_irq()
        try:
            for i in range(self.count):
                age = time.ticks_diff(now, self.history[i])
                if 0 <= age <= window_ms:
                    count += 1
        finally:
            machine.enable_irq(irq)
        return count * 1000.0 / window_ms

    def get_road_condition(self):
        freq = self.get_vibration_frequency(2000)
        return ('rough', 3) if freq >= 20 else ('bumpy', 2) if freq >= 8 else ('flat', 1 if freq >= 2 else 0)

    def is_moving(self, threshold=3):
        return self.get_vibration_frequency(1000) > threshold

    def read(self):
        return self.pin.value()

    def reset(self):
        irq = machine.disable_irq()
        try:
            self.count = self.index = self.trigger_count = 0
        finally:
            machine.enable_irq(irq)

    def deinit(self):
        self.pin.irq(handler=None)
