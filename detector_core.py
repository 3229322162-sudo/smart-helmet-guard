"""Validated configuration, atomic replacement and byte-bounded rotating log."""
import json
import os
import time
from runtime_support import finite

CONFIG_FILE = 'crash_cfg.json'
DEFAULT_CONFIG = {
    'ultrasonic_range_thresh': 200, 'ultrasonic_confirm_count': 3,
    'ultrasonic_cooldown_s': 3, 'battery_low_threshold': 20,
    'battery_recover_threshold': 25, 'log_size': 16,
    'crash_sensitivity': 50, 'fall_sensitivity': 50,
    'sos_countdown_s': 30, 'sos_duration_s': 60,
}
LIMITS = {
    'ultrasonic_range_thresh': (10, 400), 'ultrasonic_confirm_count': (1, 10),
    'ultrasonic_cooldown_s': (1, 60), 'battery_low_threshold': (5, 40),
    'battery_recover_threshold': (10, 80), 'log_size': (1, 32),
    'crash_sensitivity': (0, 100), 'fall_sensitivity': (0, 100),
    'sos_countdown_s': (1, 60), 'sos_duration_s': (10, 120),
}


def bounded_json(path, limit=4096):
    with open(path, 'r') as f:
        text = f.read(limit + 1)
    if len(text) > limit:
        raise ValueError('configuration too large')
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError('configuration must be an object')
    return data


class ConfigManager:
    def __init__(self, path=CONFIG_FILE):
        self.path = path
        self.data = DEFAULT_CONFIG.copy()
        self.errors = 0
        for name in (path, path + '.bak'):
            try:
                saved = bounded_json(name)
                candidate = DEFAULT_CONFIG.copy()
                for key, value in saved.items():
                    if key in LIMITS and self.valid(key, value):
                        candidate[key] = value
                self._validate_pair(candidate)
                self.data = candidate
                break
            except (OSError, ValueError, TypeError):
                self.errors += 1

    @staticmethod
    def valid(key, value):
        return key in LIMITS and type(value) is int and LIMITS[key][0] <= value <= LIMITS[key][1]

    @staticmethod
    def _validate_pair(data):
        if data['battery_recover_threshold'] <= data['battery_low_threshold']:
            raise ValueError('battery recovery threshold must exceed low threshold')

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value):
        if not self.valid(key, value):
            raise ValueError('invalid configuration')
        candidate = self.data.copy()
        candidate[key] = value
        self._validate_pair(candidate)
        temp = self.path + '.tmp'
        with open(temp, 'w') as f:
            json.dump(candidate, f)
            f.flush()
        try:
            os.remove(self.path + '.bak')
        except OSError:
            pass
        try:
            os.rename(self.path, self.path + '.bak')
        except OSError:
            pass
        os.rename(temp, self.path)
        self.data = candidate


class EventLogger:
    def __init__(self, max_size=16, path='crash.log', max_bytes=8192):
        if type(max_size) is not int or not 1 <= max_size <= 32:
            raise ValueError('invalid log size')
        self.path = path
        self.max_bytes = max(512, min(32768, max_bytes))
        self.errors = 0

    def add(self, event_type, details=''):
        try:
            # Bound strings before serialization; keep no duplicate in-memory log.
            line = json.dumps((time.time(), str(event_type)[:32], str(details)[:96])) + '\n'
            encoded = line.encode('utf-8')
            try:
                size = os.stat(self.path)[6]
            except OSError:
                size = 0
            if len(encoded) > self.max_bytes:
                encoded = (json.dumps((time.time(),str(event_type)[:16],'detail omitted: entry too large'))+'\n').encode('utf-8')
            if size + len(encoded) > self.max_bytes:
                try:
                    os.remove(self.path + '.1')
                except OSError:
                    pass
                os.rename(self.path, self.path + '.1')
            with open(self.path, 'ab') as f:
                f.write(encoded)
        except Exception:
            self.errors = min(65535, self.errors + 1)


def load_device_config(path='device_config.json'):
    data = bounded_json(path, 2048)
    number = data.get('emergency_number', '')
    if not isinstance(number, str) or not 5 <= len(number) <= 20 or not (number[1:] if number.startswith('+') else number).isdigit():
        raise ValueError('invalid emergency phone number')
    if data.get('gnss_coordinate_system', 'WGS84') not in ('WGS84', 'GCJ02'):
        raise ValueError('invalid coordinate system')
    return data
