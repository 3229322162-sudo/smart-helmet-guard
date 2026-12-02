"""Audio owner API. Only the fixed communication worker invokes SDK methods."""
import time


class TTSEngine:
    def __init__(self):
        self.audio = None
        self.busy = False
        self.started = None
        self.timeout_ms = 0

    def _event_callback(self, event):
        if self.audio and event in (self.audio.TTS_END, self.audio.TTS_STOP):
            self.busy = False

    def init(self):
        from quectel import Audio
        self.audio = Audio()
        try:
            if not self.audio.init(self._event_callback):
                self.deinit()
                return False
            if hasattr(self.audio, 'tts_set_volume'):
                self.audio.tts_set_volume(70)
            if hasattr(self.audio, 'set_speaker_volume'):
                self.audio.set_speaker_volume(5)
            return True
        except Exception:
            self.deinit()
            raise

    def speak(self, text, timeout=4):
        if self.audio is None or not text:
            return False
        self.stop()
        self.started = time.ticks_ms()
        self.timeout_ms = max(100, min(10000, int(timeout*1000)))
        self.busy = True
        if self.audio.tts_play(text) is False:
            self.busy = False
            return False
        return True

    def poll(self, now):
        if self.busy and time.ticks_diff(now, self.started) >= self.timeout_ms:
            self.stop()
        return self.busy

    def speak_and_wait(self, text, timeout=4):
        if not self.speak(text, timeout):
            return False
        while self.poll(time.ticks_ms()):
            time.sleep_ms(20)
        return True

    def stop(self):
        if self.audio:
            try:
                self.audio.tts_stop()
            finally:
                self.busy = False

    def deinit(self):
        audio, self.audio = self.audio, None
        self.busy = False
        if audio:
            try:
                audio.tts_stop()
            finally:
                audio.deinit()
