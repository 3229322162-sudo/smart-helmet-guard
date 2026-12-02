"""GNSS adapter polled by the network worker, without a dedicated Python thread."""
import time
import _thread
from runtime_support import finite, close
_lock = _thread.allocate_lock()
_device = None
_latest_location = None
_updated = None
_started = False
_next_retry = None


def start():
    global _device, _started
    if _started:
        return True
    from quectel import GNSS
    device = GNSS()
    try:
        if device.start() is not True:
            close(device, 'stop')
            return False
        _device, _started = device, True
        return True
    except Exception:
        close(device, 'stop')
        raise


def poll(now):
    global _latest_location, _updated, _next_retry
    if not _started:
        if _next_retry is not None and time.ticks_diff(now, _next_retry) < 0:
            return None
        _next_retry = time.ticks_add(now, 30000)
        if not start():
            return None
    try:
        location = _device.get_location()
        good = isinstance(location, dict)
        if good:
            lat, lng = location.get('latitude'), location.get('longitude')
            good = finite(lat) and finite(lng) and -90 <= lat <= 90 and -180 <= lng <= 180
            if location.get('fix_mode') not in ('2D', '3D'):
                good = False
        with _lock:
            _latest_location = location if good else None
            _updated = time.ticks_ms() if good else None
        return _latest_location
    except Exception:
        stop()
        _next_retry = time.ticks_add(time.ticks_ms(), 30000)
        raise


def get_full_location(max_age_ms=10000):
    with _lock:
        if _updated is None or time.ticks_diff(time.ticks_ms(), _updated) > max_age_ms:
            return None
        return _latest_location.copy() if _latest_location else None


def get_location():
    location = get_full_location()
    return (location['latitude'], location['longitude']) if location else None


def stop():
    global _device, _started, _latest_location, _updated
    device, _device = _device, None
    try:
        close(device, 'stop')
    finally:
        _started = False
        with _lock:
            _latest_location = _updated = None


def release():
    stop()
