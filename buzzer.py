"""Nonblocking buzzer supporting active/passive and high/low trigger variants."""
import time


class Buzzer:
    def __init__(self, pin, mode='active', active_level=1, frequency=2000):
        if mode not in ('active','passive') or type(active_level) is not int or active_level not in (0,1):
            raise ValueError('invalid buzzer mode or active level')
        if type(frequency) is not int or not 100 <= frequency <= 10000:
            raise ValueError('buzzer frequency must be 100..10000 Hz')
        import machine
        self.mode, self.active_level = mode, active_level
        self.pin = machine.Pin(pin,machine.Pin.OUT,value=1-active_level)
        self.pwm = None
        self.closed = False
        self.remaining = 0
        self.next = None
        self.high = False
        if mode == 'passive':
            if not hasattr(machine,'PWM'):
                raise OSError('PWM_UNAVAILABLE: select a supported PWM pin/firmware')
            try:
                self.pwm = machine.PWM(self.pin,freq=frequency,duty_u16=0 if active_level else 65535)
            except Exception:
                self.pin.value(1-active_level)
                raise

    def on(self):
        if self.closed:
            raise OSError('buzzer closed')
        if self.pwm is not None:
            self.pwm.duty_u16(32768)
        else:
            self.pin.value(self.active_level)
        self.high = True

    def off(self):
        if self.pwm is not None:
            self.pwm.duty_u16(0 if self.active_level else 65535)
        else:
            self.pin.value(1-self.active_level)
        self.high = False

    def play_beeps(self, count, on_ms, off_ms=0):
        if type(count) is not int or not 0 <= count <= 20 or type(on_ms) is not int or not 1 <= on_ms <= 2000 or type(off_ms) is not int or not 0 <= off_ms <= 2000:
            raise ValueError('invalid beep pattern')
        self.off()
        self.remaining = count*2
        self.on_ms, self.off_ms = on_ms, max(1,off_ms)
        self.next = time.ticks_ms()

    def poll(self, now):
        if self.remaining and time.ticks_diff(now,self.next) >= 0:
            if self.remaining % 2 == 0:
                self.on()
                delay = self.on_ms
            else:
                self.off()
                delay = self.off_ms
            self.remaining -= 1
            self.next = time.ticks_add(now,delay)

    def stop(self):
        self.remaining = 0
        self.off()

    def deinit(self):
        if not self.closed:
            try:
                self.stop()
            finally:
                if self.pwm is not None:
                    try:
                        self.pwm.deinit()
                    finally:
                        self.pwm = None
                self.pin.value(1-self.active_level)
                self.closed = True
