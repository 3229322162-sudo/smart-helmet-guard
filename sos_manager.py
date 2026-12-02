"""Deadline-driven SOS controller. No sleeps, SDK calls, or new threads."""
import time


class SOSManager:
    def __init__(self, shared, sos_system, tts=None, countdown_s=30, duration_s=60, location_provider=None):
        self.shared, self.sos = shared, sos_system
        self.countdown_ms = int(countdown_s*1000)
        self.duration_ms = int(duration_s*1000)
        self.location_provider = location_provider
        self.state = 'IDLE'
        self._active = False
        self.started = None
        self.location = None
        self.remaining = 0

    def start(self, location=None, now=None):
        if self._active:
            return False
        self._active = True
        self.started = time.ticks_ms() if now is None else now
        self.state = 'COUNTDOWN'
        self.location = location
        self.remaining = (self.countdown_ms+999)//1000
        self.shared.set_sos_active(True)
        self.shared.sos_state = self.state
        self.sos.request_speech('SOS预警，{}秒内可取消'.format(self.remaining), 3)
        return True

    def poll(self, now):
        if not self.shared.get_sos_active():
            if self._active:
                self.cancel()
            return
        if not self._active:
            self.start(now=now)
        elapsed = time.ticks_diff(now, self.started)
        if self.state == 'COUNTDOWN':
            self.remaining = max(0, (self.countdown_ms-elapsed+999)//1000)
            if elapsed >= self.countdown_ms:
                location = self.location_provider() if self.location_provider else self.location
                if self.sos.execute_emergency(location):
                    self.state = 'ALERTING'
                    self.started = now
                else:
                    self.state = 'ERROR'
                    self.started = now
        elif elapsed >= self.duration_ms:
            outcome = self.sos.result()
            self.cancel()
            self.state = 'COMPLETE'
            self.shared.sos_state = self.state
            self.shared.sos_result = outcome
            return
        self.shared.sos_state = self.state
        self.shared.sos_result = self.sos.result()

    def cancel(self):
        self.sos.cancel()
        self._active = False
        self.state = 'IDLE'
        self.remaining = 0
        self.shared.set_sos_active(False)
        self.shared.sos_state = self.state
        self.shared.sos_result = self.sos.result()
