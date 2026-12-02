"""One fixed worker owns SMS, Voice and Audio; cancellation uses generation tokens."""
import time
import math
import _thread
from runtime_support import finite, close, join_exited


def gcj02(lng, lat):
    if not finite(lng) or not finite(lat) or not -180 <= lng <= 180 or not -90 <= lat <= 90:
        raise ValueError('invalid coordinates')
    if not (72.004 <= lng <= 137.8347 and 0.8293 <= lat <= 55.8271):
        return lng, lat
    x, y = lng-105, lat-35
    pi = math.pi
    common = (20*math.sin(6*x*pi)+20*math.sin(2*x*pi))*2/3
    dlat = -100+2*x+3*y+.2*y*y+.1*x*y+.2*math.sqrt(abs(x))+common
    dlat += (20*math.sin(y*pi)+40*math.sin(y*pi/3))*2/3
    dlat += (160*math.sin(y*pi/12)+320*math.sin(y*pi/30))*2/3
    dlng = 300+x+2*y+.1*x*x+.1*x*y+.1*math.sqrt(abs(x))+common
    dlng += (20*math.sin(x*pi)+40*math.sin(x*pi/3))*2/3
    dlng += (150*math.sin(x*pi/12)+300*math.sin(x*pi/30))*2/3
    rad = lat*pi/180
    magic = 1-0.00669342162296594323*math.sin(rad)**2
    root = math.sqrt(magic)
    dlat = dlat*180/((6378245*(1-0.00669342162296594323))/(magic*root)*pi)
    dlng = dlng*180/(6378245/root*math.cos(rad)*pi)
    return lng+dlng, lat+dlat


class SOSSystem:
    def __init__(self, number, tts_instance=None, coordinate_system='WGS84'):
        if number != '' and (not isinstance(number, str) or not 5 <= len(number) <= 20 or not (number[1:] if number.startswith('+') else number).isdigit()):
            raise ValueError('invalid emergency phone')
        self.number = number
        self.coordinate_system = coordinate_system
        self.lock = _thread.allocate_lock()
        self.generation = 0
        self.pending = self.location = self.speech = None
        self.desired = False
        self._result = 'IDLE'
        self.voice = None
        self.tts = tts_instance
        self._calling = False
        self.connected_at = None
        self.call_started = None
        self._sms_sent = False
        self.started = False
        self.exited = True
        self.thread_id = None
        self.worker_status = 'NOT_STARTED'
        self.heartbeat = time.ticks_ms()
        self.active_token = None
        self.last_shout = None
        self.shouts = 0

    def reap_worker(self):
        if not join_exited(_thread,self.thread_id,self.exited):
            return False
        self.thread_id = None
        return True

    def start_worker(self, ctx):
        if not ctx.get('running',True) or self.started or not self.reap_worker():
            return False
        if not callable(getattr(_thread,'join',None)):
            self.worker_status = 'JOIN_UNSUPPORTED'
            return False
        self.started, self.exited = True, False
        self.worker_status = 'STARTED'
        try:
            self.thread_id = _thread.start_new_thread(self._worker, (ctx,))
        except Exception:
            self.started, self.exited = False, True
            self.worker_status = 'START_FAILED'
            raise
        return True

    def execute_emergency(self, location=None):
        with self.lock:
            if not self.started or not self.number:
                self._result = 'WORKER_UNAVAILABLE' if self.number else 'CONTACT_REQUIRED'
                return False
            self.generation = (self.generation+1) & 0x3FFFFFFF
            self.desired = True
            self.pending = self.generation
            self.location = location
            self.speech = None
            self._result = 'QUEUED'
        return True

    def _current(self, token):
        with self.lock:
            return self.desired and token == self.generation

    def _publish(self, token, result):
        with self.lock:
            if self.desired and token == self.generation:
                self._result = result

    def result(self):
        with self.lock:
            return self._result

    def cancel(self):
        # Never invoke a blocking modem method in the controller.
        with self.lock:
            self.generation = (self.generation+1) & 0x3FFFFFFF
            self.desired = False
            self.pending = self.location = self.speech = None
            self._result = 'CANCELLED'

    def request_speech(self, text, timeout=3):
        with self.lock:
            self.speech = (text[:64], timeout, self.generation)

    def _cb(self, call_id, direction, state, number):
        if self.voice is not None:
            if state == self.voice.STATE_CONNECT:
                self._calling = True
                self.connected_at = time.ticks_ms()
            elif state in (self.voice.STATE_END, self.voice.STATE_IDLE):
                self._calling = False

    def _send_sms(self, location, token):
        from quectel import SMS
        message = 'SOS紧急求救！暂时无法获得有效定位。'
        if location:
            lng, lat = location[0], location[1]
            if self.coordinate_system == 'WGS84':
                lng, lat = gcj02(lng, lat)
            elif not finite(lng) or not finite(lat) or not -180 <= lng <= 180 or not -90 <= lat <= 90:
                raise ValueError('invalid location')
            message = 'SOS紧急求救！最新定位:https://uri.amap.com/marker?position={:.6f},{:.6f}&name=SOS'.format(lng, lat)
        sms = None
        try:
            if not self._current(token):
                return False
            sms = SMS()
            if not self._current(token):
                return False
            # UniKnect SMS API: boolean success, not merely absence of an exception.
            return sms.send(self.number, message) is True
        finally:
            close(sms)

    def _begin(self, token, location):
        self.active_token = token
        self._sms_sent = False
        self.call_started = time.ticks_ms()
        self.last_shout = self.call_started
        self.shouts = 0
        for _ in range(2):
            if not self._current(token):
                break
            try:
                self._sms_sent = self._send_sms(location, token)
            except Exception:
                self._publish(token, 'SMS_FAILED')
            if self._sms_sent:
                break
        if not self._current(token):
            return
        dialled = False
        try:
            from quectel import Voice
            self.voice = Voice()
            if self.voice.init(self._cb) is True and self._current(token):
                dialled = self.voice.dial(self.number) is True
        except Exception:
            dialled = False
        self._publish(token, 'SMS_AND_DIAL_OK' if self._sms_sent and dialled else 'PARTIAL' if self._sms_sent or dialled else 'FAILED')

    def _cleanup_call(self):
        voice, self.voice = self.voice, None
        close(voice, 'hangup')
        close(voice)
        self._calling = False
        self.connected_at = self.call_started = self.active_token = None
        if self.tts:
            close(self.tts, 'stop')

    def _worker(self, ctx):
        try:
            if self.tts is None:
                try:
                    from tts_module import TTSEngine
                    self.tts = TTSEngine()
                    if not self.tts.init():
                        self.tts = None
                except Exception:
                    close(self.tts)
                    self.tts = None
            while ctx.get('running', False):
                self.heartbeat = time.ticks_ms()
                with self.lock:
                    token, location = self.pending, self.location
                    self.pending = None
                    speech, self.speech = self.speech, None
                    generation = self.generation
                if self.active_token is not None and not self._current(self.active_token):
                    self._cleanup_call()
                if token is not None and self._current(token):
                    self._cleanup_call()
                    self._begin(token, location)
                now = time.ticks_ms()
                if self.tts:
                    try:
                        if speech and speech[2] == generation:
                            self.tts.speak(speech[0], speech[1])
                        self.tts.poll(now)
                        if self.active_token is not None and self._current(self.active_token) and self.shouts < 3 and time.ticks_diff(now, self.last_shout) >= 6000:
                            self.last_shout = now
                            self.shouts += 1
                            self.tts.speak('救命', 2)
                    except Exception:
                        close(self.tts)
                        self.tts = None
                if self.voice and self.call_started is not None:
                    # Bound both unanswered dialing and connected calls.
                    base = self.connected_at if self.connected_at is not None else self.call_started
                    if time.ticks_diff(now, base) >= 30000:
                        self._cleanup_call()
                time.sleep_ms(20)
        finally:
            self._cleanup_call()
            close(self.tts)
            self.tts = None
            self.started, self.exited = False, True
