"""One network owner for GNSS and Qth. All queues and retries are bounded."""
import time
import json
from runtime_support import due, finite, close


def to_bool(value):
    if type(value) is bool:
        return value
    if type(value) in (int, float) and value in (0, 1):
        return bool(value)
    if isinstance(value, str) and len(value) <= 5 and value.lower() in ('true','false','1','0','on','off'):
        return value.lower() in ('true','1','on')
    raise ValueError('invalid boolean')


def receive_controls(shared, value):
    if not isinstance(value, dict) or len(value) > 9:
        raise ValueError('invalid downlink shape')
    checked = []
    lights = 0
    for key, raw in value.items():
        if isinstance(key, str) and len(key) <= 2 and key.isdigit():
            key = int(key)
        if type(key) is not int or key not in (6,7,10,11,12,13,15,17,19):
            raise ValueError('unknown command')
        if key in (7,13):
            if isinstance(raw, str) and len(raw) <= 3 and raw.isdigit():
                raw = int(raw)
            if type(raw) is not int or not 0 <= raw <= 100:
                raise ValueError('invalid sensitivity')
        else:
            raw = to_bool(raw)
        if key in (10,11,12,17) and raw:
            lights += 1
        checked.append((key, raw))
    if lights > 1:
        raise ValueError('conflicting light commands')
    shared.queue_controls(checked)


class DataStorage:
    def __init__(self, max_items=12):
        if type(max_items) is not int or not 1 <= max_items <= 32:
            raise ValueError('invalid history capacity')
        self.records = [None]*max_items
        self.head = self.size = self.sequence = self.dropped = 0

    def add(self, data, timestamp=None):
        self.sequence = (self.sequence+1) & 0x3FFFFFFF
        valid = int(data['hr_valid']) | (int(data['env_valid'])<<1) | (int(data['gps_valid'])<<2) | (int(data['battery_valid'])<<3) | (int(data['camera_valid'])<<4) | (int(data['speed_valid'])<<5)
        record = (self.sequence, time.time() if timestamp is None else timestamp, valid,
            data['hr'], data['spo2'], data['temp'], data['rh'], data['pace'], data['battery'],
            data['camera_battery'], data['lat'], data['lng'])
        capacity = len(self.records)
        if self.size == capacity:
            self.records[self.head] = None
            self.head = (self.head+1) % capacity
            self.size -= 1
            self.dropped = min(65535, self.dropped+1)
        self.records[(self.head+self.size) % capacity] = record
        self.size += 1

    def peek(self):
        return self.records[self.head] if self.size else None

    def confirm(self, sequence):
        if self.size and self.records[self.head][0] == sequence:
            self.records[self.head] = None
            self.head = (self.head+1) % len(self.records)
            self.size -= 1
            return True
        return False

    def count(self):
        return self.size


def build_tsl(data):
    tsl = {6:data['sos_active'], 15:data['power_saving'], 19:data['car_warning_enabled'],
        10:data['light_mode']==1, 11:data['light_mode']==2, 12:data['light_mode']==3, 17:data['light_mode']==6}
    for identifier,key in ((7,'crash_sensitivity'),(13,'fall_sensitivity')):
        value = data.get(key)
        if type(value) is int and 0 <= value <= 100:
            tsl[identifier] = value
    if data['hr_valid']:
        tsl[1] = data['hr']
        if data['spo2'] > 0:
            tsl[2] = int(data['spo2'])
    if data['env_valid']:
        tsl[3], tsl[4] = round(data['temp'],1), int(data['rh'])
    if data['speed_valid']:
        tsl[5] = round(data['pace'],2)  # Existing model uses km/min; keep wire compatibility.
    if data['battery_valid']:
        tsl[16] = data['battery']
    if data['camera_valid']:
        tsl[8] = data['camera_battery']
    tsl[9] = data['day_night']
    if data['gps_valid']:
        tsl[14], tsl[18] = data['lng'], data['lat']
    return tsl


def build_gpgga(data):
    def coordinate(value, lat):
        if not finite(value) or abs(value) > (90 if lat else 180):
            raise ValueError('invalid coordinate')
        degree = int(abs(value))
        minute = round((abs(value)-degree)*60,4)
        if minute >= 60:
            degree += 1
            minute = 0.0
        text = ('{:02d}{:07.4f}' if lat else '{:03d}{:07.4f}').format(degree,minute)
        return text, ('N' if value >= 0 else 'S') if lat else ('E' if value >= 0 else 'W')
    lat, ns = coordinate(data['lat'],True)
    lng, ew = coordinate(data['lng'],False)
    utc = data['gps_utc']
    sats, hdop, altitude = data['gps_satellites'], data['gps_hdop'], data['gps_altitude']
    if not isinstance(utc,str) or not 6 <= len(utc) <= 10 or any(c not in '0123456789.' for c in utc):
        raise ValueError('invalid UTC')
    if type(sats) is not int or not 0 <= sats <= 99 or not finite(hdop) or not 0 <= hdop < 100 or not finite(altitude):
        raise ValueError('invalid fix metadata')
    body = 'GPGGA,{},{},{},{},{},1,{:02d},{:.2f},{:.1f},M,,M,,'.format(utc,lat,ns,lng,ew,sats,hdop,altitude)
    checksum = 0
    for char in body:
        checksum ^= ord(char)
    return '${}*{:02X}'.format(body,checksum)


class CloudClient:
    def __init__(self, shared, config):
        self.shared, self.config = shared, config
        self.qth = None
        self.started = False
        self.retry_at = None
        self.retry_ms = 5000
        self.last_live = self.last_history = self.last_nmea = None
        self.pending_read = None
        self.connected = False
        self.errors = 0
        self.last_error = None

    def _recv(self, value):
        try:
            receive_controls(self.shared, value)
        except (ValueError,TypeError,OverflowError):
            self.shared.downlink_errors = min(65535,self.shared.downlink_errors+1)

    def _read(self, ids, pkg_id):
        if isinstance(ids,(list,tuple)) and len(ids) <= 20 and type(pkg_id) is int and 1 <= pkg_id <= 65535:
            self.pending_read = (tuple(ids),pkg_id)

    def _event(self, event, result):
        # state() is the authoritative boolean. A start() success is not a connection.
        if event == 2 and result == 0:
            self.connected = True

    def _initialize(self):
        import Qth
        self.qth = Qth
        if Qth.init() is not True:
            raise OSError('cloud init failed')
        for key in ('product_key','product_secret','device_key','server'):
            if not isinstance(self.config.get(key),str) or not 1 <= len(self.config[key]) <= 128:
                raise ValueError('cloud configuration missing')
        if self.config.get('cloud_tls',True):
            # setBsEt('tls') configures bootstrap transport only. Do not equate it
            # with a verified MQTT TLS endpoint or permit a plaintext fallback.
            if not self.config['server'].startswith('mqtts://') or self.config.get('tls_server_verified') is not True:
                raise OSError('TLS_CONFIG_REQUIRED')
            if not hasattr(Qth,'setBsEt'):
                raise OSError('firmware TLS configuration unavailable')
            if Qth.setBsEt('tls') is False:
                raise OSError('TLS configuration rejected')
        elif self.config.get('allow_plaintext',False) is not True:
            raise OSError('plaintext needs explicit configuration')
        if Qth.setProductInfo(self.config['product_key'],self.config['product_secret']) is False or Qth.setDK(self.config['device_key']) is False or Qth.setServer(self.config['server']) is False:
            raise OSError('cloud configuration rejected')
        Qth.setVer('v16.1.2')
        Qth.setEventCb({'devEvent':self._event,'recvTsl':self._recv,'readTsl':self._read})

    def step(self, now, data, storage):
        if not self.started:
            if self.retry_at is not None and time.ticks_diff(now,self.retry_at) < 0:
                return
            if self.qth is None:
                self._initialize()
            if self.qth.start() is not True:
                raise OSError('cloud start failed')
            self.started = True
            self.retry_ms = 5000
        self.connected = self.qth.state() is True
        if not self.connected:
            return  # SDK owns login/bootstrap/reconnection; never start duplicate SDK threads.
        if self.pending_read:
            ids, package = self.pending_read
            self.pending_read = None
            current = build_tsl(data)
            reply = {key:current[key] for key in ids if type(key) is int and key in current}
            self.qth.ackTsl(1,reply,package)
        if due(now,self.last_live,15000):
            self.last_live = now
            if self.qth.sendTsl(1,build_tsl(data)) is not True:
                self.errors = min(65535,self.errors+1)
        # Independent timer. Historical packets use sendTrans with timestamps, so
        # old SOS/power/light states cannot overwrite current platform properties.
        if not data['sos_active'] and due(now,self.last_history,20000):
            self.last_history = now
            record = storage.peek()
            if record:
                packet = json.dumps({'type':'helmet_history','seq':record[0],'t':record[1],'values':record[2:]})
                if self.qth.sendTrans(1,packet) is True:
                    storage.confirm(record[0])
        if data['gps_valid'] and due(now,self.last_nmea,15000):
            self.last_nmea = now
            self.qth.sendOutsideLocation(build_gpgga(data))

    def failed(self, now, error):
        self.errors = min(65535,self.errors+1)
        # Store only exception type, never log secrets or the received payload.
        self.last_error = 'TLS_CONFIG_REQUIRED' if error.args and error.args[0] == 'TLS_CONFIG_REQUIRED' else type(error).__name__
        self.close()
        self.retry_at = time.ticks_add(now,self.retry_ms)
        self.retry_ms = min(60000,self.retry_ms*2)

    def close(self):
        if self.qth:
            try:
                self.qth.setEventCb({})
            except Exception:
                pass
            close(self.qth,'stop')
        self.qth = None
        self.started = self.connected = False
        self.pending_read = None


def network_worker(shared, ctx):
    import gnss
    storage = DataStorage(12)
    client = CloudClient(shared,ctx['config'])
    data = {}
    last_fix = last_store = None
    ctx['network_exited'] = False
    try:
        while ctx.get('running',False):
            now = time.ticks_ms()
            ctx['network_heartbeat'] = now
            if due(now,last_fix,2000):
                last_fix = now
                try:
                    shared.update_gps(gnss.poll(now))
                except Exception:
                    shared.update_gps(None)
                    ctx['gnss_errors'] = min(65535,ctx.get('gnss_errors',0)+1)
            shared.snapshot_into(data)
            if ctx['config'].get('history_enabled',True) and due(now,last_store,60000):
                last_store = now
                storage.add(data)
            try:
                if ctx['config'].get('cloud_enabled',True):
                    client.step(now,data,storage)
            except Exception as error:
                client.failed(time.ticks_ms(),error)
            ctx['cloud_connected'] = client.connected
            ctx['cloud_errors'] = client.errors
            ctx['cloud_last_error'] = client.last_error
            ctx['history_count'] = storage.count()
            for _ in range(10):
                if not ctx.get('running',False):
                    break
                time.sleep_ms(20)
    finally:
        client.close()
        gnss.stop()
        ctx['network_exited'] = True
