"""Lazy optional LCD; framebuffer is reused, flush only after completed drawing."""
from runtime_support import close


class Display:
    def __init__(self, spi_id=1, baudrate=10000000, dc='PF12', cs='PD14', rotation=1):
        from machine import SPI
        from st7735 import LCD
        self.spi = self.lcd = None
        try:
            self.spi = SPI(spi_id, baudrate=baudrate, polarity=0, phase=0)
            self.lcd = LCD(self.spi, dc_pin=dc, cs_pin=cs)
            self.lcd.set_rotation(rotation)
            self.clear()
        except Exception:
            self.deinit()
            raise

    def clear(self):
        self.lcd.fill_screen(self.lcd.BLACK)

    def print(self, text, x=0, y=0, color=None, flush=False):
        self.lcd.show_string(x, y, str(text), self.lcd.WHITE if color is None else color)
        if flush:
            self.show()

    def show(self):
        self.lcd.flush()

    def deinit(self):
        close(self.lcd)
        close(self.spi)
        self.lcd = self.spi = None
