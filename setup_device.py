"""On-board setup tools. Run only with the main application stopped."""
import time
import json
import board_config as board
from runtime_support import finite, close
from hardware_settings import save, load, curve_ok
from device_diagnostics import assert_idle, collect


def configure(**settings):
    assert_idle()
    from hardware_settings import validate, PIN_KEYS, pin_name
    existing,_ = load()
    effective = {key:getattr(board,key) for key in PIN_KEYS}
    effective.update(existing)
    effective.update(validate(settings))
    allocated = set()
    for key in ('LEFT_LED','RIGHT_LED','BUTTON','VIBRATION','BUZZER','BATTERY','LDR',
                'ULTRASONIC_TRIG','ULTRASONIC_ECHO','UART_TX','UART_RX'):
        pin = pin_name(effective[key])
        if pin in allocated:
            raise ValueError('required pin conflict; configuration not saved')
        allocated.add(pin)
    save(settings)
    return {'status':'SAVED_RESTART_REQUIRED','keys':list(settings)}


def report(probe=True):
    result = collect(probe)
    print(json.dumps(result))
    return result


def _setting(key):
    settings,_ = load()
    return settings.get(key,getattr(board,key))


def test_buzzer(mode=None, active_level=None, frequency=None):
    assert_idle()
    if board.required_conflicts():
        raise ValueError('required pin conflict')
    from buzzer import Buzzer
    buzzer = None
    try:
        buzzer = Buzzer(board.BUZZER,mode or _setting('BUZZER_MODE'),
            _setting('BUZZER_ACTIVE_LEVEL') if active_level is None else active_level,
            _setting('BUZZER_FREQUENCY') if frequency is None else frequency)
        buzzer.play_beeps(2,100,150)
        while buzzer.remaining:
            buzzer.poll(time.ticks_ms())
            time.sleep_ms(5)
        return {'status':'PATTERN_COMPLETED','audible_verified':False}
    finally:
        close(buzzer)


def configure_buzzer(mode='active', active_level=1, frequency=2000):
    return configure(BUZZER_MODE=mode,BUZZER_ACTIVE_LEVEL=active_level,BUZZER_FREQUENCY=frequency)


def calibrate_voltage(reference_voltage, camera=False, samples=20):
    assert_idle()
    if not finite(reference_voltage) or not .1 <= reference_voltage <= 30:
        raise ValueError('enter a measured reference voltage, not a nominal label')
    if type(samples) is not int or not 5 <= samples <= 64:
        raise ValueError('samples must be 5..64')
    if type(camera) is not bool:
        raise ValueError('camera must be boolean')
    if board.required_conflicts() or (camera and not board.feature_flags()[1]):
        raise ValueError('ADC pin conflict; correct wiring/profile before sampling')
    from machine import ADC, Pin
    adc = None
    prefix = 'CAMERA' if camera else 'BATTERY'
    try:
        adc = ADC(Pin(board.CAMERA_BATTERY if camera else board.BATTERY))
        total = 0
        low,high = 65535,0
        for _ in range(samples):
            raw = adc.read_u16()
            total += raw
            low,high = min(low,raw),max(high,raw)
            time.sleep_ms(5)
        mean = (total-low-high)/(samples-2)
        if not 50 < mean < 65485 or high-low > max(100,mean*.02):
            raise ValueError('ADC is at a rail or unstable; calibration not saved')
        factor = reference_voltage/(mean*3.3/65535.0)
        # Factor absorbs reference/gain error at this point; it does not infer chemistry.
        result = configure(**{prefix+'_FACTOR':factor,prefix+'_CALIBRATED':True})
        result['factor'] = factor
        result['raw'] = int(mean)
        return result
    finally:
        close(adc)


def set_charge_curve(points, camera=False):
    if type(camera) is not bool or points is None or not curve_ok(points):
        raise ValueError('provide 2..12 descending [voltage,percentage] points, from 100 to 0')
    return configure(**{('CAMERA' if camera else 'BATTERY')+'_CURVE':points})


def detect_voice(baudrates=None, duration_ms=4000, save_result=True):
    assert_idle()
    if board.required_conflicts():
        raise ValueError('required pin conflict')
    rates = (115200,9600,19200,38400,57600) if baudrates is None else baudrates
    if not isinstance(rates,(tuple,list)) or not 1 <= len(rates) <= 8 or len(set(rates)) != len(rates):
        raise ValueError('provide 1..8 unique baudrates')
    for rate in rates:
        if type(rate) is not int or not 1200 <= rate <= 115200:
            raise ValueError('invalid baudrate')
    if type(duration_ms) is not int or not 100 <= duration_ms <= 10000 or type(save_result) is not bool:
        raise ValueError('invalid detection limits')
    from machine import UART
    from helmet_system import CommandParser, VOICE_MAP
    reports = []
    for rate in rates:
        evidence = [0]
        def command_received(command):
            known = (type(command) is int and 1 <= command <= 7) or (isinstance(command,str) and command in VOICE_MAP)
            if known:
                evidence[0] = min(65535,evidence[0]+1)
        parser = CommandParser(command_received,frames=_setting('VOICE_FRAMES'))
        uart = None
        item = {'baudrate':rate,'valid_commands':0,'bytes_received':0}
        try:
            print('[SU-03T] 正在监听波特率',rate,'；请重复已配置的语音指令，此处不执行动作')
            uart = UART(board.UART_ID,rate,rxbuf=256,timeout=0)
            start = time.ticks_ms()
            while time.ticks_diff(time.ticks_ms(),start) < duration_ms:
                now = time.ticks_ms()
                for _ in range(4):
                    count = uart.any()
                    if not count:
                        break
                    data = uart.read(min(64,count))
                    if data:
                        item['bytes_received'] = min(65535,item['bytes_received']+len(data))
                        parser.feed(data,now)
                parser.poll(now)
                time.sleep_ms(10)
            parser.poll(time.ticks_add(time.ticks_ms(),100))
            item['valid_commands'] = evidence[0]
        except Exception as error:
            item['error_type'] = type(error).__name__
        finally:
            close(uart)
        reports.append(item)
    candidates = [item['baudrate'] for item in reports if item['valid_commands'] >= 2 and 'error_type' not in item]
    result = {'status':'DETECTED' if len(candidates) == 1 else 'AMBIGUOUS' if candidates else 'NO_VALID_COMMANDS',
        'results':reports,'saved':False}
    if len(candidates) == 1:
        result['baudrate'] = candidates[0]
        if save_result:
            configure(UART_BAUD=candidates[0])
            result['saved'] = True
            result['restart_required'] = True
    return result


def test_ultrasonic(samples=3):
    assert_idle()
    if type(samples) is not int or not 1 <= samples <= 10 or board.required_conflicts():
        raise ValueError('invalid sample count or pin conflict')
    from hcsr04 import HCSR04
    sensor = None
    values = []
    try:
        sensor = HCSR04(board.ULTRASONIC_TRIG,board.ULTRASONIC_ECHO)
        for _ in range(samples):
            sensor.trigger()
            start = time.ticks_ms()
            while time.ticks_diff(time.ticks_ms(),start) <= 40:
                ready,value = sensor.poll()
                if ready:
                    values.append(value)
                    break
                time.sleep_ms(1)
            else:
                values.append(None)
                sensor.reset()
            time.sleep_ms(60)
        return {'status':'ECHO_RECEIVED' if any(value is not None for value in values) else 'NO_VALID_ECHO',
            'cm':values,'exact_model_verified':False}
    finally:
        close(sensor)


def _capture_frame(uart, timeout_ms):
    data = bytearray(32)
    count = 0
    start = time.ticks_ms()
    last = None
    while time.ticks_diff(time.ticks_ms(),start) < timeout_ms:
        now = time.ticks_ms()
        available = uart.any()
        if available:
            chunk = uart.read(min(64,available))
            if chunk:
                if count+len(chunk) > 32:
                    raise ValueError('voice response exceeds 32 bytes')
                for byte in chunk:
                    data[count] = byte
                    count += 1
                last = now
        elif last is not None and time.ticks_diff(now,last) >= 150:
            return bytes(memoryview(data)[:count])
        time.sleep_ms(10)
    if count:
        raise ValueError('voice response did not finish before timeout; nothing saved')
    raise ValueError('no voice response received')


def learn_voice(baudrate=None, commands=(1,2,3,4,5,6,7), repeats=3, timeout_ms=5000):
    assert_idle()
    if board.required_conflicts():
        raise ValueError('required pin conflict')
    if not isinstance(commands,(list,tuple)) or not 1 <= len(commands) <= 7 or len(set(commands)) != len(commands):
        raise ValueError('provide 1..7 unique command numbers')
    if any(type(code) is not int or not 1 <= code <= 7 for code in commands):
        raise ValueError('invalid command number')
    if type(repeats) is not int or not 2 <= repeats <= 5 or type(timeout_ms) is not int or not 500 <= timeout_ms <= 10000:
        raise ValueError('invalid learning bounds')
    rate = _setting('UART_BAUD') if baudrate is None else baudrate
    if type(rate) is not int or not 1200 <= rate <= 115200:
        raise ValueError('invalid baudrate')
    from machine import UART
    from hardware_settings import voice_frames_ok
    labels = ('','左转','右转','双闪','反光','救命','关闭紧急求救','关灯')
    uart = None
    frames = {}
    try:
        uart = UART(board.UART_ID,rate,rxbuf=256,timeout=0)
        for code in commands:
            expected = None
            for repeat in range(repeats):
                # Discard only a bounded amount of stale data before asking for speech.
                for _ in range(4):
                    pending = uart.any()
                    if not pending:
                        break
                    uart.read(min(64,pending))
                if uart.any():
                    raise ValueError('UART continuously busy; stop background output first')
                print('[SU-03T] 请说:',labels[code],'重复',repeat+1,'/',repeats,'；这里只学习，不执行动作')
                packet = _capture_frame(uart,timeout_ms)
                if expected is None:
                    expected = packet
                elif packet != expected:
                    raise ValueError('voice response differs between repetitions; nothing saved')
            frames[str(code)] = expected.hex()
        if not voice_frames_ok(frames):
            raise ValueError('packets are too short, duplicate or contain each other; nothing saved')
        configure(UART_BAUD=rate,VOICE_FRAMES=frames)
        return {'status':'LEARNED_RESTART_REQUIRED','commands':list(commands),'saved':True}
    finally:
        close(uart)


def menu():
    assert_idle()
    while True:
        print('\n1 硬件自检  2 识别语音波特率  3 蜂鸣器适配  4 电压校准  5 电量曲线  6 测距自检  7 学习语音串口包  0 退出')
        try:
            choice = input('请选择: ').strip()
            if choice == '0':
                return
            if choice == '1':
                report()
            elif choice == '2':
                print(json.dumps(detect_voice()))
            elif choice == '3':
                mode = input('蜂鸣器类型 active=有源 / passive=无源: ').strip()
                level = int(input('触发电平 0=低 / 1=高: '))
                print(test_buzzer(mode,level))
                if input('听到两次短鸣并已停止吗？保存 y/n: ').strip().lower() == 'y':
                    print(configure_buzzer(mode,level))
            elif choice == '4':
                print(calibrate_voltage(float(input('电压表实测电池电压（不是标称值）: '))))
            elif choice == '5':
                text = input('按电压递减输入曲线 [[电压,100],...,[电压,0]]: ')
                if len(text) > 512:
                    raise ValueError('curve too long')
                print(set_charge_curve(json.loads(text)))
            elif choice == '6':
                print(json.dumps(test_ultrasonic()))
            elif choice == '7':
                print(json.dumps(learn_voice()))
        except (ValueError,OSError,RuntimeError,TypeError) as error:
            print('配置未完成:',str(error)[:160])


if __name__ == '__main__':
    menu()
