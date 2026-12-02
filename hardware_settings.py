"""Bounded hardware overrides. Imports perform no GPIO or network operations."""
import json
import os
from runtime_support import finite

PATH = 'hardware_config.json'
PIN_KEYS = ('LEFT_LED','RIGHT_LED','BUTTON','VIBRATION','BUZZER','BATTERY',
    'CAMERA_BATTERY','LDR','ULTRASONIC_TRIG','ULTRASONIC_ECHO',
    'UART_TX','UART_RX','SPI_SCK','SPI_MISO','SPI_MOSI','LCD_DC','LCD_CS')
BOOL_KEYS = ('LCD_ENABLED','CAMERA_BATTERY_ENABLED','REQUIRE_WEAR_FOR_FALL',
    'BATTERY_CALIBRATED','CAMERA_CALIBRATED')
INT_LIMITS = {'I2C_ID':(0,4),'UART_ID':(1,8),'UART_BAUD':(1200,115200),
    'SPI_ID':(1,6),'LEDS_PER_SIDE':(1,64),'BUTTON_ACTIVE':(0,1),
    'BUZZER_ACTIVE_LEVEL':(0,1),'BUZZER_FREQUENCY':(100,10000)}
NUMBER_LIMITS = {'BATTERY_FACTOR':(.1,20),'CAMERA_FACTOR':(.1,20),
    'BATTERY_MAX':(1,30),'CAMERA_MAX':(1,30),'BATTERY_MIN':(.1,29),
    'CAMERA_MIN':(.1,29)}


def pin_name(value):
    if not isinstance(value,str):
        raise ValueError('pin must be a string')
    pin = value.upper()
    if not pin.startswith('P'):
        pin = 'P'+pin
    if len(pin) not in (3,4) or pin[1] not in 'ABCDEFGHIJK' or not pin[2:].isdigit():
        raise ValueError('invalid pin name')
    number = int(pin[2:])
    if not 0 <= number <= 15:
        raise ValueError('invalid pin number')
    return 'P'+pin[1]+str(number)


def curve_ok(value):
    if value is None:
        return True
    if not isinstance(value,(list,tuple)) or not 2 <= len(value) <= 12:
        return False
    previous_v,previous_p = 31,101
    for point in value:
        if not isinstance(point,(list,tuple)) or len(point) != 2:
            return False
        voltage,percent = point
        if not finite(voltage) or not .1 <= voltage <= 30 or type(percent) is not int or not 0 <= percent <= 100:
            return False
        if voltage >= previous_v or percent >= previous_p:
            return False
        previous_v,previous_p = voltage,percent
    return value[0][1] == 100 and value[-1][1] == 0


def voice_frames_ok(frames):
    if frames is None:
        return True
    if not isinstance(frames,dict) or not 1 <= len(frames) <= 7:
        return False
    try:
        from ubinascii import unhexlify
    except ImportError:
        from binascii import unhexlify
    patterns = []
    commands = set()
    for command,encoded in frames.items():
        if isinstance(command,str) and len(command) == 1 and command in '1234567':
            command = int(command)
        if type(command) is not int or not 1 <= command <= 7 or command in commands:
            return False
        if not isinstance(encoded,str) or not 4 <= len(encoded) <= 64 or len(encoded) % 2:
            return False
        if any(char not in '0123456789abcdefABCDEF' for char in encoded):
            return False
        pattern = unhexlify(encoded)
        if any(pattern in old or old in pattern for old in patterns):
            return False
        patterns.append(pattern)
        commands.add(command)
    return True


def validate(data):
    if not isinstance(data,dict) or len(data) > 64:
        raise ValueError('hardware configuration must be a small object')
    result = {}
    for key,value in data.items():
        if key in PIN_KEYS:
            value = pin_name(value)
        elif key in BOOL_KEYS:
            if type(value) is not bool:
                raise ValueError('boolean required: '+key)
        elif key in INT_LIMITS:
            low,high = INT_LIMITS[key]
            if type(value) is not int or not low <= value <= high:
                raise ValueError('invalid integer: '+key)
        elif key in NUMBER_LIMITS:
            low,high = NUMBER_LIMITS[key]
            if not finite(value) or not low <= value <= high:
                raise ValueError('invalid number: '+key)
        elif key == 'BUZZER_MODE':
            if value not in ('active','passive'):
                raise ValueError('buzzer mode must be active/passive')
        elif key == 'VOICE_FRAMES':
            if not voice_frames_ok(value):
                raise ValueError('invalid, duplicate or ambiguous voice frames')
            if value is not None:
                value = {str(command):encoded.lower() for command,encoded in value.items()}
        elif key in ('BATTERY_CURVE','CAMERA_CURVE'):
            if not curve_ok(value):
                raise ValueError('invalid voltage/percentage curve')
        else:
            raise ValueError('unknown hardware setting: '+str(key)[:32])
        result[key] = value
    for prefix in ('BATTERY','CAMERA'):
        if prefix+'_MIN' in result and prefix+'_MAX' in result and result[prefix+'_MIN'] >= result[prefix+'_MAX']:
            raise ValueError('battery voltage endpoints must descend')
    return result


def _read(path):
    with open(path,'r') as stream:
        text = stream.read(4097)
    if len(text) > 4096:
        raise ValueError('hardware configuration too large')
    return validate(json.loads(text))


def load(path=PATH):
    for candidate,status in ((path,'CONFIGURED'),(path+'.bak','BACKUP')):
        try:
            return _read(candidate),status
        except (OSError,ValueError,TypeError):
            pass
    return {},'DEFAULTS_UNCONFIRMED'


def save(updates,path=PATH):
    existing,status = load(path)
    existing.update(validate(updates))
    existing = validate(existing)
    encoded = json.dumps(existing)
    if len(encoded) > 4096:
        raise ValueError('hardware configuration too large')
    temp = path+'.tmp'
    with open(temp,'w') as stream:
        stream.write(encoded)
        stream.flush()
    _read(temp)
    if hasattr(os,'sync'):
        os.sync()
    moved = False
    # Only replace the good backup with a valid primary configuration.
    if status == 'CONFIGURED':
        try:
            os.remove(path+'.bak')
        except OSError:
            pass
        os.rename(path,path+'.bak')
        moved = True
    else:
        try:
            os.remove(path)
        except OSError:
            pass
    try:
        os.rename(temp,path)
    except OSError:
        if moved:
            os.rename(path+'.bak',path)
        raise
    if hasattr(os,'sync'):
        os.sync()
    return existing
