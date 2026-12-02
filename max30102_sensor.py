"""Streaming heart intervals and real-DC-normalized SpO2 at 100Hz."""
import math
import time
from array import array
from runtime_support import Window, finite
SAMPLE_RATE = 100


class BandPassFilter:
    def __init__(self):
        self.reset()

    def reset(self):
        self.v0 = self.v1 = self.offset = 0.0

    def process(self, value):
        v = value-self.offset + 1.771679507400775*self.v0 - 0.884733416969045*self.v1
        y = 0.057633291515523*(v-self.v1)
        self.v1, self.v0 = self.v0, v
        self.offset += 0.01*(value-self.offset)
        return y


class HeartRateDetector:
    def __init__(self):
        self.intervals = Window(7)
        self.scratch = array('f', [0]*7)
        self.reset()

    def reset(self):
        self.intervals.reset()
        self.prev2 = self.prev = self.amplitude = self.sample = 0.0
        self.previous_ts = self.last_peak = None
        self.last_hr = 0

    def add_sample(self, value):
        self.sample = value

    def update(self, ts):
        value = self.sample
        self.amplitude = max(abs(value), self.amplitude*0.995)
        if self.prev > self.prev2 and self.prev >= value and self.prev > max(0.15, self.amplitude*0.25):
            peak = self.previous_ts
            if peak is not None:
                interval = time.ticks_diff(peak, self.last_peak) if self.last_peak is not None else None
                if interval is None or interval >= 300:
                    if interval is not None and interval <= 2500:
                        self.intervals.add(interval)
                    elif interval is not None:
                        self.intervals.reset()
                    self.last_peak = peak
        self.prev2, self.prev = self.prev, value
        self.previous_ts = ts
        if self.last_peak is None or time.ticks_diff(ts, self.last_peak) > 3000:
            self.last_hr = 0
            return 0
        if self.intervals.count >= 2:
            hr = 60000.0 / self.intervals.median(self.scratch)
            self.last_hr = int(round(hr)) if 24 <= hr <= 200 else 0
        return self.last_hr


class SpO2Estimator:
    def __init__(self):
        self.red, self.ir = Window(200), Window(200)
        self.reset()

    def reset(self):
        self.red.reset()
        self.ir.reset()
        self.last_spo2 = 0.0

    def update(self, red_ac, ir_ac, red_dc, ir_dc):
        self.red.add(red_ac)
        self.ir.add(ir_ac)
        if self.red.count < 150 or red_dc <= 500 or ir_dc <= 500:
            return 0.0
        red_rms = math.sqrt(self.red.squares/self.red.count)
        ir_rms = math.sqrt(self.ir.squares/self.ir.count)
        if ir_rms < 0.1 or red_rms < 0.1 or not 0.00005 <= ir_rms/ir_dc <= 0.2:
            return 0.0
        ratio = (red_rms/red_dc)/(ir_rms/ir_dc)
        raw = 112.0 - 25.0*ratio
        if not finite(raw) or not 60 <= raw <= 103:
            return 0.0
        value = min(100.0, raw)
        self.last_spo2 = value if not self.last_spo2 else self.last_spo2+0.2*(value-self.last_spo2)
        return round(self.last_spo2, 1)


class MAX30102Sensor:
    def __init__(self, i2c=None, retries=1):
        if i2c is None:
            from machine import I2C
            i2c = I2C(1, freq=400000)
        from max30102 import MAX30102
        self.s = MAX30102(i2c)
        self.ir_dc = self.red_dc = 0.0
        try:
            if not self.s.check_part_id():
                raise OSError('MAX30102 ID mismatch')
            self.s.setup_sensor(sample_rate=SAMPLE_RATE, sample_avg=1, led_mode=2)
            self.s.set_pulse_amplitude_red(0x7F)
            self.s.set_pulse_amplitude_it(0x7F)
            config = self.s.i2c_read_register(0x0A)[0]
            if config & 0x1C != 4:
                raise OSError('MAX30102 rate mismatch')
        except Exception:
            try:
                self.s.shutdown()
            except Exception:
                pass
            raise

    def _set_sample_rate(self, rate):
        self.s.set_sample_rate(rate)

    def is_contact(self):
        return self.ir_dc > 500 and self.red_dc > 500

    def read(self):
        self.s.check()
        if self.s.available():
            return self.s.pop_red_from_storage(), self.s.pop_ir_from_storage()
        return None, None

    def deinit(self):
        self.s.shutdown()


class VitalSignMonitor:
    def __init__(self, debug=False, i2c=None):
        self.sensor = MAX30102Sensor(i2c)
        self.ir_f, self.red_f = BandPassFilter(), BandPassFilter()
        self.hr_det, self.spo2_det = HeartRateDetector(), SpO2Estimator()
        self.debug = debug
        self._overflows = 0
        self.reset()

    def reset(self):
        self.ir_f.reset()
        self.red_f.reset()
        self.hr_det.reset()
        self.spo2_det.reset()
        self.hr = 0
        self.spo2 = 0.0
        self.worn = False
        self.wear_status = '未佩戴'
        self.contact_since = self.next_sample = self.last_sample = None
        self.sensor.ir_dc = self.sensor.red_dc = 0.0
        self.warmup = 0

    def update(self, red, ir, ts):
        if not all(finite(v) and 0 <= v < 260000 for v in (red, ir)):
            self.reset()
            return 0, 0.0, '无效'
        if self.last_sample is not None and time.ticks_diff(ts, self.last_sample) > 500:
            self.reset()
        self.last_sample = ts
        if red <= 500 or ir <= 500:
            self.reset()
            return 0, 0.0, '未佩戴'
        if self.contact_since is None:
            self.contact_since = ts
        self.worn = time.ticks_diff(ts, self.contact_since) >= 100
        self.wear_status = '佩戴' if self.worn else '初始化中'
        s = self.sensor
        s.red_dc = red if not s.red_dc else s.red_dc+0.02*(red-s.red_dc)
        s.ir_dc = ir if not s.ir_dc else s.ir_dc+0.02*(ir-s.ir_dc)
        ir_ac, red_ac = self.ir_f.process(ir), self.red_f.process(red)
        self.warmup = min(200, self.warmup+1)
        if self.warmup < 200:
            return 0, 0.0, self.wear_status
        self.hr_det.add_sample(ir_ac)
        self.hr = self.hr_det.update(ts)
        self.spo2 = self.spo2_det.update(red_ac, ir_ac, s.red_dc, s.ir_dc)
        return self.hr, self.spo2, self.wear_status

    def poll(self, now, budget=16):
        self.sensor.s.check()
        overflows = getattr(self.sensor.s, 'overflows', 0)
        if overflows != self._overflows:
            self._overflows = overflows
            self.reset()
        pending = self.sensor.s.available()
        if pending:
            if self.next_sample is None or (self.last_sample is not None and time.ticks_diff(now, self.last_sample) > 500):
                self.next_sample = time.ticks_add(now, -(pending-1)*10)
            for _ in range(min(pending, budget)):
                red, ir = self.sensor.s.pop_red_from_storage(), self.sensor.s.pop_ir_from_storage()
                ts = self.next_sample
                # update can reset state; maintain the sample clock outside that reset.
                self.update(red, ir, ts)
                self.next_sample = time.ticks_add(ts, 10)
        if self.last_sample is None or time.ticks_diff(now, self.last_sample) > 500:
            self.reset()
        return self.hr, self.spo2, self.worn

    def deinit(self):
        self.sensor.deinit()
