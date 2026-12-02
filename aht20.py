"""Split trigger/read AHT20 with status, frame length and CRC validation."""
import time
ADDRESS = 0x38


def crc8(data, count=6):
    crc = 0xFF
    for i in range(count):
        crc ^= data[i]
        for _ in range(8):
            crc = ((crc << 1) ^ 0x31) & 255 if crc & 128 else (crc << 1) & 255
    return crc


def init(i2c):
    i2c.writeto(ADDRESS, b'\xba')
    time.sleep_ms(20)
    i2c.writeto(ADDRESS, b'\xbe\x08\x00')


def trigger(i2c):
    i2c.writeto(ADDRESS, b'\xac\x33\x00')


def read(i2c, buffer=None):
    if buffer is not None and hasattr(i2c, 'readfrom_into'):
        i2c.readfrom_into(ADDRESS, buffer)
        data = buffer
    else:
        data = i2c.readfrom(ADDRESS, 7)
    if len(data) != 7 or data[0] & 0x80 or not data[0] & 0x08:
        raise OSError('AHT20 busy/uncalibrated/short frame')
    if crc8(data) != data[6]:
        raise OSError('AHT20 CRC')
    hum = ((data[1] << 12) | (data[2] << 4) | (data[3] >> 4)) * 100.0 / 1048576
    temp = (((data[3] & 15) << 16) | (data[4] << 8) | data[5]) * 200.0 / 1048576 - 50.0
    return temp, hum


def measure(i2c):
    # Compatibility API only; the control loop uses split trigger/read.
    trigger(i2c)
    time.sleep_ms(85)
    return read(i2c)
