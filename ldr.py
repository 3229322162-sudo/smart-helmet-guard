"""Lazy ADC initialization with hysteresis; importing never touches GPIO."""
_ldr = None
_night = False
DARK_THRESHOLD = 2000
LIGHT_THRESHOLD = 1800


def init(pin='PC5'):
    global _ldr
    if _ldr is None:
        from machine import ADC, Pin
        _ldr = ADC(Pin(pin))


def get_adc_12bit():
    if _ldr is None:
        init()
    return _ldr.read_u16() >> 4


def light_status(adc_12bit=None):
    global _night
    value = get_adc_12bit() if adc_12bit is None else adc_12bit
    if not 0 <= value <= 4095:
        raise ValueError('invalid light reading')
    if value >= DARK_THRESHOLD:
        _night = True
    elif value <= LIGHT_THRESHOLD:
        _night = False
    return ('黑夜' if _night else '阴天' if value >= 800 else '晴天'), value


def get_voltage():
    return get_adc_12bit() * 3.3 / 4095


def get_percent():
    return get_adc_12bit() * 100.0 / 4095


def deinit():
    global _ldr
    _ldr = None
