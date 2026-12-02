"""Shared state: scalar getters, owner snapshots, bounded downlink mailbox."""
import time
import _thread
from runtime_support import finite

SNAPSHOT_FIELDS = ('hr_valid','hr','spo2','temp','rh','env_valid','pace','speed_kmh',
    'speed_valid','gps_valid','lat','lng','gps_utc','gps_satellites','gps_hdop',
    'gps_altitude','day_night','battery','battery_valid','camera_battery','camera_valid',
    'light_mode','sos_active','sos_state','sos_result','power_saving','road_condition',
    'car_warning_enabled','brake_active','vehicle_active','detection_ok','crash_ready','fall_ready',
    'crash_sensitivity','fall_sensitivity')


class SharedData:
    def __init__(self):
        self.lock = _thread.allocate_lock()
        self.hr_valid = self.env_valid = self.speed_valid = self.gps_valid = False
        self.battery_valid = self.camera_valid = False
        self.battery_voltage_valid = self.camera_voltage_valid = False
        self.battery_voltage = self.camera_voltage = 0.0
        self.battery_raw = self.camera_raw = None
        self.hr = self.spo2 = self.temp = self.rh = self.pace = self.speed_kmh = 0
        self.lat = self.lng = self.gps_hdop = self.gps_altitude = 0.0
        self.gps_utc = '000000.00'
        self.gps_satellites = self.battery = self.camera_battery = 0
        self.day_night = 0  # Fail-safe illumination until the light sensor succeeds.
        self.light_mode = 0
        self.sos_active = self.power_saving = self.manual_power_saving = False
        self.sos_state, self.sos_result = 'IDLE', 'IDLE'
        self.road_condition = 'flat'
        self.car_warning_enabled = self.brake_active = self.vehicle_active = False
        self.batt_active = self.detection_ok = self.crash_ready = self.fall_ready = False
        self.batt_start = 0
        self.hr_updated = self.env_updated = self.gps_updated = self.battery_updated = self.camera_updated = None
        self.controls = [None]*20
        self.dirty = 0
        self.downlink_errors = 0
        self.crash_sensitivity = self.fall_sensitivity = 50

    def set_sos_active(self, value):
        with self.lock:
            self.sos_active = bool(value)

    def get_sos_active(self):
        with self.lock:
            return self.sos_active

    def toggle_sos(self):
        with self.lock:
            self.sos_active = not self.sos_active
            return self.sos_active

    def set_light_mode(self, mode):
        if mode not in (0,1,2,3,6):
            raise ValueError('invalid light mode')
        with self.lock:
            self.light_mode = mode

    def get_light_mode(self):
        with self.lock:
            return self.light_mode

    def set_power_saving(self, value):
        with self.lock:
            self.manual_power_saving = bool(value)

    def get_power_saving(self):
        return self.power_saving

    def set_car_warning_enabled(self, value):
        self.car_warning_enabled = bool(value)

    def get_car_warning_enabled(self):
        return self.car_warning_enabled

    def update_sensitivities(self, crash, fall):
        if type(crash) is not int or type(fall) is not int or not 0 <= crash <= 100 or not 0 <= fall <= 100:
            raise ValueError('invalid detector sensitivity')
        with self.lock:
            self.crash_sensitivity = crash
            self.fall_sensitivity = fall

    def update_hr_spo2(self, hr, valid, spo2):
        with self.lock:
            self.hr, self.hr_valid, self.spo2 = hr, bool(valid), spo2
            self.hr_updated = time.ticks_ms()

    def update_env(self, temp, rh):
        with self.lock:
            self.temp, self.rh = temp, rh
            self.env_valid = finite(temp) and finite(rh) and -50 <= temp <= 85 and 0 <= rh <= 100
            self.env_updated = time.ticks_ms()

    def update_gps(self, location):
        now = time.ticks_ms()
        with self.lock:
            self.gps_valid = isinstance(location, dict) and finite(location.get('latitude')) and finite(location.get('longitude')) and -90 <= location['latitude'] <= 90 and -180 <= location['longitude'] <= 180
            if not self.gps_valid:
                location = None
            self.speed_valid = False
            if location:
                self.lat, self.lng = location['latitude'], location['longitude']
                self.gps_utc = location.get('utc_time', '000000.00')
                self.gps_satellites = location.get('satellites', 0)
                self.gps_hdop = location.get('hdop', 0.0)
                self.gps_altitude = location.get('altitude', 0.0)
                speed = location.get('speed_kmh')
                if finite(speed) and 0 <= speed <= 250:
                    self.speed_kmh, self.pace = speed, speed/60.0
                    self.speed_valid = True
                self.gps_updated = now
            else:
                self.gps_updated = None

    def fresh_location(self):
        with self.lock:
            if self.gps_valid and self.gps_updated is not None and time.ticks_diff(time.ticks_ms(), self.gps_updated) <= 10000:
                return self.lng, self.lat
        return None

    def expire(self, now):
        with self.lock:
            for stamp, age, valid in (('hr_updated',1000,'hr_valid'),('env_updated',5000,'env_valid'),
                ('gps_updated',10000,'gps_valid'),('battery_updated',5000,'battery_valid'),('camera_updated',5000,'camera_valid')):
                updated = getattr(self, stamp)
                if updated is None or time.ticks_diff(now, updated) > age:
                    setattr(self, valid, False)
            if not self.battery_valid and (self.battery_updated is None or time.ticks_diff(now,self.battery_updated) > 5000):
                self.battery_voltage_valid = False
            if not self.camera_valid and (self.camera_updated is None or time.ticks_diff(now,self.camera_updated) > 5000):
                self.camera_voltage_valid = False
            if not self.gps_valid or self.gps_updated is None or time.ticks_diff(now, self.gps_updated) > 5000:
                self.speed_valid = False

    def snapshot_into(self, target):
        with self.lock:
            for field in SNAPSHOT_FIELDS:
                target[field] = getattr(self, field)
        return target

    def get_all(self):
        return self.snapshot_into({})

    def queue_control(self, key, value):
        if type(key) is not int or key not in (6,7,10,11,12,13,15,17,19):
            return False
        with self.lock:
            self.controls[key] = value
            self.dirty |= 1 << key
        return True

    def queue_controls(self, commands):
        with self.lock:
            for key, value in commands:
                self.controls[key] = value
                self.dirty |= 1 << key

    def consume_controls(self, target):
        with self.lock:
            mask, self.dirty = self.dirty, 0
            for key in range(20):
                if mask & (1 << key):
                    target[key] = self.controls[key]
        return mask


# Kept for older imports. Implementation is lazy, so importing state never loads hardware/SDK.
def sensor_collector(shared, ctx):
    from helmet_runtime import HelmetRuntime
    runtime = HelmetRuntime(shared, ctx)
    runtime.run()


def upload_thread(shared, ctx):
    from cloud_worker import network_worker
    network_worker(shared, ctx)
