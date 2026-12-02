"""Reusable ADC sampling; runtime uses poll(), never a blocking multi-read."""
import time
from runtime_support import finite, due, Window


class BatterySensor:
    def __init__(self, pin='PC0', factor=5.0, volt_max=12.0, volt_min=9.0, camera=False, calibrated=False, curve=None):
        from machine import ADC, Pin
        if not finite(factor) or not 0 < factor <= 20 or not finite(volt_max) or not finite(volt_min) or volt_max <= volt_min:
            raise ValueError('invalid battery calibration')
        self.factor, self.volt_max, self.volt_min = factor, volt_max, volt_min
        from hardware_settings import curve_ok
        if type(calibrated) is not bool or not curve_ok(curve):
            raise ValueError('invalid battery calibration or curve')
        self.calibrated = calibrated
        self.curve = curve
        self.last_raw = None
        self.levels = (100, 80, 60, 40, 20, 0) if camera else (100, 90, 75, 55, 35, 20, 10, 5, 0)
        self.volts = (volt_max, volt_max-.3, volt_max-.6, volt_max-.9, volt_max-1.2, volt_min) if camera else (volt_max, volt_max-.2, volt_max-.5, volt_max-.8, volt_max-1.1, volt_max-1.4, volt_max-1.7, volt_max-2.1, volt_min)
        if curve is not None:
            self.volts = tuple(point[0] for point in curve)
            self.levels = tuple(point[1] for point in curve)
        if any(self.volts[i] <= self.volts[i+1] for i in range(len(self.volts)-1)):
            raise ValueError('voltage table must descend')
        self.adc = ADC(Pin(pin))
        self.smooth = Window(5)
        self.last = None
        self.count = self.total = 0
        self.minimum, self.maximum = 65535, 0

    def _voltage(self, raw):
        if not 50 < raw < 65485:
            raise OSError('ADC open/rail reading')
        return raw * (3.3 * self.factor / 65535.0)

    def poll(self, now):
        if not due(now, self.last, 20):
            return None
        self.last = now
        value = self.adc.read_u16()
        self.count += 1
        self.total += value
        self.minimum = min(self.minimum, value)
        self.maximum = max(self.maximum, value)
        if self.count < 10:
            return None
        mean = (self.total - self.minimum - self.maximum) / 8.0
        self.count = self.total = 0
        self.minimum, self.maximum = 65535, 0
        self.last_raw = int(mean)
        voltage = self.smooth.add(self._voltage(mean))
        return voltage, self.get_percent(voltage)

    def get_percent(self, voltage):
        # Unknown divider/chemistry must not be presented as a valid charge level.
        if not self.calibrated or self.curve is None:
            return None
        if not finite(voltage):
            raise ValueError('invalid voltage')
        if voltage >= self.volts[0]:
            return 100
        if voltage <= self.volts[-1]:
            return 0
        for i in range(len(self.volts)-1):
            high, low = self.volts[i], self.volts[i+1]
            if voltage >= low:
                return int(round(self.levels[i+1] + (voltage-low) * (self.levels[i]-self.levels[i+1]) / (high-low)))
        return 0

    def read_voltage(self, samples=20, delay_ms=5):
        if type(samples) is not int or not 1 <= samples <= 20 or not 0 <= delay_ms <= 100:
            raise ValueError('invalid sample parameters')
        total = 0
        minimum, maximum = 65535, 0
        for i in range(samples):
            value = self.adc.read_u16()
            total += value
            minimum, maximum = min(minimum, value), max(maximum, value)
            if delay_ms:
                time.sleep_ms(delay_ms)
        return self._voltage((total-minimum-maximum)/(samples-2) if samples >= 3 else total/samples)

    def read_and_get_percent(self, samples=20, delay_ms=5):
        value = self.read_voltage(samples, delay_ms)
        return value, self.get_percent(value)

    def read_smooth_voltage(self, samples=20, delay_ms=5):
        return self.smooth.add(self.read_voltage(samples, delay_ms))

    def read_and_get_percent_smooth(self, samples=20, delay_ms=5):
        value = self.read_smooth_voltage(samples, delay_ms)
        return value, self.get_percent(value)

    def deinit(self):
        self.adc = None
