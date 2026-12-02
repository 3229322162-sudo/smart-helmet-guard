"""Board resources. Edit only after checking physical wiring and MCU AF mapping."""
I2C_ID = 1
LEFT_LED = 'PA0'
RIGHT_LED = 'PB0'
LEDS_PER_SIDE = 12
BUTTON = 'PC13'
BUTTON_ACTIVE = 1
VIBRATION = 'PE13'
BUZZER = 'PA5'
BUZZER_MODE = 'active'
BUZZER_ACTIVE_LEVEL = 1
BUZZER_FREQUENCY = 2000
BATTERY = 'PC0'
BATTERY_FACTOR = 5.0
BATTERY_NOMINAL = 12.0  # User-confirmed nominal voltage, not a charge-curve endpoint.
BATTERY_MAX = 12.0  # Legacy endpoint; unused until an explicit curve is configured.
BATTERY_MIN = 9.0
BATTERY_CALIBRATED = False
BATTERY_CURVE = None
CAMERA_BATTERY = 'PA3'
CAMERA_FACTOR = 5.0
CAMERA_MAX = 5.0
CAMERA_MIN = 3.0
CAMERA_CALIBRATED = False
CAMERA_CURVE = None
LDR = 'PC5'
ULTRASONIC_TRIG = 'PD14'
ULTRASONIC_ECHO = 'PA6'
UART_ID = 2
UART_BAUD = 115200
VOICE_FRAMES = None  # Optional command-number -> learned hex packet map.
# Conservative reservations until the installed firmware's alternate functions are checked.
UART_TX = 'PA2'
UART_RX = 'PA3'
SPI_ID = 1
SPI_SCK = 'PA5'
SPI_MISO = 'PA6'
SPI_MOSI = 'PA7'
LCD_DC = 'PF12'
LCD_CS = 'PD14'
REQUIRE_WEAR_FOR_FALL = True
LCD_ENABLED = True
CAMERA_BATTERY_ENABLED = True


from hardware_settings import load as _load_hardware, pin_name as canonical
_hardware, HARDWARE_CONFIG_STATUS = _load_hardware()
for _key, _value in _hardware.items():
    globals()[_key] = _value
del _hardware
RUNTIME_OWNER = None


def required_conflicts():
    roles = (('left_led',LEFT_LED),('right_led',RIGHT_LED),('button',BUTTON),
        ('vibration',VIBRATION),('buzzer',BUZZER),('battery',BATTERY),('light_sensor',LDR),
        ('ultrasonic_trig',ULTRASONIC_TRIG),('ultrasonic_echo',ULTRASONIC_ECHO),
        ('uart_tx_reservation',UART_TX),('uart_rx_reservation',UART_RX))
    allocated = {}
    conflicts = []
    for role,pin in roles:
        pin = canonical(pin)
        if pin in allocated:
            conflicts.append((pin,allocated[pin],role))
        else:
            allocated[pin] = role
    return conflicts


def feature_flags():
    used = set(canonical(p) for p in (LEFT_LED, RIGHT_LED, BUTTON, VIBRATION,
               BUZZER, BATTERY, LDR, ULTRASONIC_TRIG, ULTRASONIC_ECHO, UART_TX, UART_RX))
    lcd_pins = set(canonical(p) for p in (SPI_SCK, SPI_MISO, SPI_MOSI, LCD_DC, LCD_CS))
    # Never initialize an optional peripheral over an already reserved safety/input pin.
    lcd = LCD_ENABLED and not bool(used & lcd_pins)
    camera = CAMERA_BATTERY_ENABLED and canonical(CAMERA_BATTERY) not in used
    return lcd, camera
