# This work is a lot based on:
# - https://github.com/sparkfun/SparkFun_MAX3010x_Sensor_Library
#   Written by Peter Jansen and Nathan Seidle (SparkFun)
#   This is a library written for the Maxim MAX30105 Optical Smoke Detector
#   It should also work with the MAX30105, which has a Green LED, too.
#   These sensors use I2C to communicate, as well as a single (optional)
#   interrupt line that is not currently supported in this driver.
#   Written by Peter Jansen and Nathan Seidle (SparkFun)
#   BSD license, all text above must be included in any redistribution.
#
# - https://github.com/kandizzy/esp32-micropython/blob/master/PPG/ppg/MAX30105.py
#   A port of the library to MicroPython by kandizzy
#
# This driver aims at giving almost full access to Maxim MAX30102 functionalities.
#                                                                          n-elia

"""MAX30102-only bounded FIFO implementation; preserve upstream attribution above."""
import time
from max30102.circular_buffer import CircularBuffer


class SensorData:
    def __init__(self):
        self.red = CircularBuffer(32)
        self.IR = CircularBuffer(32)


class MAX30102:
    def __init__(self, i2c, i2c_hex_address=0x57):
        self._i2c, self.i2c_address = i2c, i2c_hex_address
        self.sense = SensorData()
        self.buffer = bytearray(6)
        self.overflows = 0
        self._sample_rate, self._sample_avg, self._pulse_width = 100, 1, 3
        self._active_leds = 2

    def i2c_read_register(self, reg, n_bytes=1):
        return self._i2c.readfrom_mem(self.i2c_address,reg,n_bytes)

    def i2c_set_register(self, reg, value):
        self._i2c.writeto_mem(self.i2c_address,reg,bytes((value,)))

    def set_bitmask(self, reg, mask, value):
        self.i2c_set_register(reg,(self.i2c_read_register(reg)[0] & mask) | value)

    def soft_reset(self, timeout_ms=100):
        self.set_bitmask(0x09,~0x40,0x40)
        start = time.ticks_ms()
        while self.i2c_read_register(0x09)[0] & 0x40:
            if time.ticks_diff(time.ticks_ms(),start) >= timeout_ms:
                raise OSError('MAX30102 reset timeout')
            time.sleep_ms(2)

    def setup_sensor(self, led_mode=2, adc_range=16384, sample_rate=100, led_power=0x7F, sample_avg=1, pulse_width=411):
        self.soft_reset()
        self.set_fifo_average(sample_avg)
        self.set_bitmask(0x08,~0x10,0x10)
        self.set_led_mode(led_mode)
        self.set_adc_range(adc_range)
        self.set_sample_rate(sample_rate)
        self.set_pulse_width(pulse_width)
        self.set_pulse_amplitude_red(led_power)
        self.set_pulse_amplitude_it(led_power)
        self.clear_fifo()

    def set_sample_rate(self, rate):
        rates = (50,100,200,400,800,1000,1600,3200)
        if rate not in rates:
            raise ValueError('invalid sample rate')
        self.set_bitmask(0x0A,~0x1C,rates.index(rate) << 2)
        self._sample_rate = rate

    def set_fifo_average(self, count):
        values = (1,2,4,8,16,32)
        if count not in values:
            raise ValueError('invalid FIFO averaging')
        self.set_bitmask(0x08,~0xE0,values.index(count) << 5)
        self._sample_avg = count

    def set_led_mode(self, mode):
        if mode not in (1,2):
            raise ValueError('MAX30102 supports red/red+IR only')
        self.set_bitmask(0x09,~7,2 if mode == 1 else 3)
        self._active_leds = mode

    def set_adc_range(self, value):
        ranges = (2048,4096,8192,16384)
        if value not in ranges:
            raise ValueError('invalid ADC range')
        self.set_bitmask(0x0A,~0x60,ranges.index(value) << 5)

    def set_pulse_width(self, value):
        widths = (69,118,215,411)
        if value not in widths:
            raise ValueError('invalid pulse width')
        self._pulse_width = widths.index(value)
        self.set_bitmask(0x0A,~3,self._pulse_width)

    def set_pulse_amplitude_red(self, value):
        if type(value) is not int or not 0 <= value <= 255:
            raise ValueError('invalid current')
        self.i2c_set_register(0x0C,value)

    def set_pulse_amplitude_it(self, value):
        if type(value) is not int or not 0 <= value <= 255:
            raise ValueError('invalid current')
        self.i2c_set_register(0x0D,value)

    def check_part_id(self):
        return self.i2c_read_register(0xFF)[0] == 0x15

    def get_acquisition_frequency(self):
        return self._sample_rate / self._sample_avg

    def clear_fifo(self):
        for reg in (0x04,0x05,0x06):
            self.i2c_set_register(reg,0)
        self.sense.red.clear()
        self.sense.IR.clear()

    def fifo_bytes_to_int(self, data):
        return ((data[0]<<16)|(data[1]<<8)|data[2]) & 0x3FFFF

    def read_pair(self):
        if self._active_leds != 2:
            raise ValueError('PPG requires both LEDs')
        if hasattr(self._i2c,'readfrom_mem_into'):
            self._i2c.readfrom_mem_into(self.i2c_address,0x07,self.buffer)
        else:
            self.buffer[:] = self._i2c.readfrom_mem(self.i2c_address,0x07,6)
        b = self.buffer
        return ((b[0]<<16)|(b[1]<<8)|b[2]) & 0x3FFFF, ((b[3]<<16)|(b[4]<<8)|b[5]) & 0x3FFFF

    def check(self, max_samples=32):
        if type(max_samples) is not int or not 1 <= max_samples <= 32:
            raise ValueError('invalid FIFO budget')
        overflow = self.i2c_read_register(0x05)[0]
        count = (self.i2c_read_register(0x04)[0]-self.i2c_read_register(0x06)[0]) & 31
        if overflow or count + len(self.sense.red) > 32:
            self.overflows = min(65535,self.overflows+1)
            self.clear_fifo()
            return False
        count = min(count,max_samples)
        for _ in range(count):
            red,ir = self.read_pair()
            self.sense.red.append(red)
            self.sense.IR.append(ir)
        return bool(count)

    def available(self):
        return len(self.sense.red)

    def pop_red_from_storage(self):
        return self.sense.red.pop() if len(self.sense.red) else 0

    def pop_ir_from_storage(self):
        return self.sense.IR.pop() if len(self.sense.IR) else 0

    def get_red(self):
        return self.sense.red.pop_head() if len(self.sense.red) else 0

    def get_ir(self):
        return self.sense.IR.pop_head() if len(self.sense.IR) else 0

    def shutdown(self):
        self.set_bitmask(0x09,~0x80,0x80)
        self.sense.red.clear()
        self.sense.IR.clear()

    deinit = shutdown
