"""Bounded streaming binary/text parser; polled by the controller, no UART thread."""
import time
CMD_LEFT, CMD_RIGHT, CMD_WARNING, CMD_REFLECTOR = 1, 2, 3, 4
CMD_SOS_ON, CMD_SOS_OFF, CMD_ALL_OFF = 5, 6, 7
VOICE_MAP = {'左转':1, '右转':2, '双闪':3, '反光':4, '关灯':7, '救命':5, '关闭紧急求救':6}
_shared = _uart = _parser = None


class CommandParser:
    def __init__(self, callback, frames=None):
        self.callback = callback
        self.state = self.command = self.length = 0
        self.text = bytearray(96)
        self.last = None
        self.errors = 0
        self.patterns = None
        if frames is not None:
            from hardware_settings import voice_frames_ok
            if not voice_frames_ok(frames):
                raise ValueError('invalid custom voice frames')
            try:
                from ubinascii import unhexlify
            except ImportError:
                from binascii import unhexlify
            self.patterns = tuple((int(code),unhexlify(encoded)) for code,encoded in frames.items())
            self.match_buffer = bytearray(32)
            self.match_index = self.match_count = 0

    def _text_command(self):
        if self.length:
            try:
                self.callback(bytes(memoryview(self.text)[:self.length]).decode('utf-8').strip())
            except UnicodeError:
                self.errors = min(65535, self.errors+1)
        self.length = 0

    def feed(self, data, now):
        if self.patterns is not None:
            if self.last is not None and time.ticks_diff(now,self.last) >= 100:
                self.match_count = 0
            for byte in data:
                self.match_buffer[self.match_index] = byte
                self.match_index = (self.match_index+1) % 32
                self.match_count = min(32,self.match_count+1)
                for code,pattern in self.patterns:
                    size = len(pattern)
                    if self.match_count >= size:
                        for index in range(size):
                            if self.match_buffer[(self.match_index-size+index) % 32] != pattern[index]:
                                break
                        else:
                            self.callback(code)
                            self.match_count = 0
                            break
            self.last = now
            return
        for byte in data:
            self.last = now
            state = self.state
            if state == 0:
                if byte == 0xAA:
                    self.state = 1
                    self.length = 0
                elif byte in (10, 13):
                    self._text_command()
                elif byte >= 32:
                    if self.length < len(self.text):
                        self.text[self.length] = byte
                        self.length += 1
                    else:
                        self.length = 0
                        self.errors = min(65535, self.errors+1)
            elif state == 1:
                self.state = 2 if byte == 0x55 else 1 if byte == 0xAA else 0
            elif state == 2:
                if 1 <= byte <= 7:
                    self.command = byte
                    self.state = 3
                else:
                    self.errors = min(65535,self.errors+1)
                    self.state = 1 if byte == 0xAA else 0
            elif state == 3:
                self.state = 4 if byte == 0x55 else 1 if byte == 0xAA else 0
            else:
                self.state = 0
                if byte == 0xAA:
                    if 1 <= self.command <= 7:
                        self.callback(self.command)
                elif byte == 0x55:
                    self.state = 0

    def poll(self, now):
        if self.last is not None and time.ticks_diff(now, self.last) >= 100:
            if self.patterns is not None:
                self.match_count = 0
                self.last = None
                return
            if self.state == 0:
                self._text_command()
            self.state = 0
            self.last = None


def init_system_with_shared(shared):
    global _shared
    _shared = shared


def process_command(command):
    if _shared is None:
        return
    if isinstance(command, str):
        if len(command) == 10 and command.startswith('aa55') and command.endswith('55aa'):
            try:
                command = int(command[4:6], 16)
            except ValueError:
                return
        else:
            command = VOICE_MAP.get(command.strip())
    if command in (1, 2, 3, 4):
        _shared.set_light_mode(6 if command == 4 else command)
    elif command == 5:
        _shared.set_sos_active(True)
    elif command in (6, 7):
        _shared.set_sos_active(False)
        if command == 7:
            _shared.set_light_mode(0)


def start_voice_uart(uart_id=2, baudrate=115200):
    global _uart, _parser
    if _uart is not None:
        return True
    from machine import UART
    uart = None
    try:
        uart = UART(uart_id, baudrate, rxbuf=256, timeout=0)
        import board_config
        _parser = CommandParser(process_command,frames=board_config.VOICE_FRAMES)
        _uart = uart
        return True
    except Exception:
        if uart:
            try:
                uart.deinit()
            except Exception:
                pass
        _uart = _parser = None
        raise


def poll(now):
    if _uart is not None:
        for _ in range(4):
            count = _uart.any()
            if not count:
                break
            data = _uart.read(min(64, count))
            if data:
                _parser.feed(data, now)
        _parser.poll(now)


def stop_voice_uart():
    global _uart, _parser
    uart, _uart = _uart, None
    _parser = None
    if uart:
        uart.deinit()


def cleanup():
    stop_voice_uart()
