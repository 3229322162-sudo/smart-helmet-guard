"""LIS2DH12 at +-16g/100Hz plus validated GNSS speed (no unsigned integration)."""
import time
from runtime_support import finite


class LIS2DH12:
    def __init__(self, i2c):
        self.i2c = i2c
        self.buffer = bytearray(6)
        self.address = None
        for address in (0x18, 0x19):
            try:
                if i2c.readfrom_mem(address, 0x0F, 1)[0] == 0x33:
                    self.address = address
                    break
            except OSError:
                pass
        if self.address is None:
            raise OSError('LIS2DH12 missing')
        i2c.writeto_mem(self.address, 0x20, b'\x57')  # 100Hz XYZ
        i2c.writeto_mem(self.address, 0x23, b'\xb8')  # BDU, +-16g, high resolution
        if i2c.readfrom_mem(self.address, 0x23, 1)[0] & 0xB8 != 0xB8:
            raise OSError('LIS2DH12 configuration mismatch')

    @property
    def acceleration(self):
        if hasattr(self.i2c, 'readfrom_mem_into'):
            self.i2c.readfrom_mem_into(self.address, 0x28 | 0x80, self.buffer)
        else:
            self.buffer[:] = self.i2c.readfrom_mem(self.address, 0x28 | 0x80, 6)
        result = []
        for i in (0, 2, 4):
            raw = self.buffer[i] | self.buffer[i+1] << 8
            if raw & 0x8000:
                raw -= 65536
            result.append((raw >> 4) * 0.012 * 9.80665)
        return result[0], result[1], result[2]

    def deinit(self):
        self.i2c.writeto_mem(self.address, 0x20, b'\x00')


class SpeedTracker:
    def __init__(self, i2c_channel=1, freq=400000, i2c=None, **unused):
        if i2c is None:
            from machine import I2C
            i2c = I2C(i2c_channel, freq=freq)
        self.i2c = i2c
        self.lis2dh = LIS2DH12(i2c)
        self.speed_kmh = 0.0
        self.valid = False
        self.updated = None

    def set_gnss_speed(self, speed_kmh, now):
        if not finite(speed_kmh) or not 0 <= speed_kmh <= 250:
            self.valid = False
            return
        self.speed_kmh = speed_kmh
        self.updated = now
        self.valid = True

    def update(self):
        now = time.ticks_ms()
        if self.updated is None or time.ticks_diff(now, self.updated) > 5000:
            self.valid = False
        return (self.speed_kmh if self.valid else 0.0), None

    def deinit(self):
        self.lis2dh.deinit()
