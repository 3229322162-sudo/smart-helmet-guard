"""Single owner of control, sensors, button, lighting and SOS state transitions."""
import time
import gc
import board_config as board
from runtime_support import due, close
from detector_core import ConfigManager
from sos_manager import SOSManager


class HelmetRuntime:
    def __init__(self, shared, ctx):
        self.shared, self.ctx = shared, ctx
        self.cfg = ConfigManager()
        self.sos = ctx['sos']
        self.manager = SOSManager(shared,self.sos,countdown_s=self.cfg.get('sos_countdown_s'),
            duration_s=self.cfg.get('sos_duration_s'),location_provider=shared.fresh_location)
        self.closed = False
        self.i2c = self.imu = self.hr = self.battery = self.camera = None
        self.helmet = self.button = self.vibe = self.ultrasonic = self.buzzer = self.display = None
        self.environment = self.light_ready = self.uart_ready = False
        self.times = {name:None for name in ('imu','hr','env','light','road','led','lcd','gc','retry','ultrasonic','status')}
        self.errors = {name:0 for name in ('imu','hr','battery','camera','env','light','uart','led','lcd','vibe','ultrasonic','i2c','buzzer','button')}
        self.controls = [None]*20
        self.env_buffer = bytearray(7)
        self.env_pending = None
        self.button_raw = None
        self.button_changed = self.press_started = None
        self.press_handled = False
        self.vehicle_count = 0
        self.vehicle_since = self.last_near = None
        self.auto_saving = False
        self.low_since = self.recover_since = None
        self.low_warned = False
        self.last_sos_beep = self.last_sos_remaining = self.last_vehicle_voice = None
        self.brake_since = self.speed_stamp = self.previous_speed_time = None
        self.previous_speed = 0.0
        self.lcd_enabled, self.camera_enabled = board.feature_flags()
        from crash_detector import CrashDetector
        from fall_detector import FallDetector
        self.crash = CrashDetector(self.cfg.get('crash_sensitivity'))
        self.fall = FallDetector(self.cfg.get('fall_sensitivity'))
        self.shared.update_sensitivities(self.crash.sensitivity,self.fall.sensitivity)
        import helmet_system
        helmet_system.init_system_with_shared(shared)

    def _error(self, name):
        self.errors[name] = min(65535,self.errors[name]+1)
        if self.errors[name] == 1:
            print('[设备] 模块异常:',name)

    def initialize(self):
        if board.RUNTIME_OWNER not in (None,self):
            raise RuntimeError('another controller owns the peripherals')
        if board.required_conflicts():
            raise ValueError('required pin resource conflict')
        board.RUNTIME_OWNER = self
        from machine import Pin, I2C
        import helmet_system as voice
        if self.i2c is not None and self.imu is None and self.hr is None:
            close(self.i2c)
            self.i2c = None
            self.environment = False
            self.env_pending = None
        # All constructors are individually guarded, with no optional import at module load.
        for name in ('button','buzzer','helmet','vibe','ultrasonic','battery','camera','display','i2c','imu','hr','environment','light','uart'):
            try:
                if name == 'button' and self.button is None:
                    self.button = Pin(board.BUTTON,Pin.IN,Pin.PULL_DOWN)
                elif name == 'buzzer' and self.buzzer is None:
                    from buzzer import Buzzer
                    self.buzzer = Buzzer(board.BUZZER,board.BUZZER_MODE,board.BUZZER_ACTIVE_LEVEL,board.BUZZER_FREQUENCY)
                elif name == 'helmet' and self.helmet is None:
                    from helmet_light import SmartHelmet
                    self.helmet = SmartHelmet(board.LEFT_LED,board.RIGHT_LED,board.LEDS_PER_SIDE)
                elif name == 'vibe' and self.vibe is None:
                    from sensor import VibrationSensor
                    self.vibe = VibrationSensor(board.VIBRATION)
                elif name == 'ultrasonic' and self.ultrasonic is None:
                    from hcsr04 import HCSR04
                    self.ultrasonic = HCSR04(board.ULTRASONIC_TRIG,board.ULTRASONIC_ECHO)
                elif name == 'battery' and self.battery is None:
                    from battery_sensor import BatterySensor
                    self.battery = BatterySensor(board.BATTERY,board.BATTERY_FACTOR,board.BATTERY_MAX,
                        volt_min=board.BATTERY_MIN,calibrated=board.BATTERY_CALIBRATED,curve=board.BATTERY_CURVE)
                elif name == 'camera' and self.camera is None and self.camera_enabled:
                    from camera_battery import CameraBatterySensor
                    self.camera = CameraBatterySensor(board.CAMERA_BATTERY,board.CAMERA_FACTOR,board.CAMERA_MAX,
                        calibrated=board.CAMERA_CALIBRATED,curve=board.CAMERA_CURVE,volt_min=board.CAMERA_MIN)
                elif name == 'display' and self.display is None and self.lcd_enabled:
                    from display import Display
                    self.display = Display(board.SPI_ID,dc=board.LCD_DC,cs=board.LCD_CS)
                elif name == 'i2c' and self.i2c is None:
                    self.i2c = I2C(board.I2C_ID,freq=400000)
                elif name == 'imu' and self.imu is None and self.i2c:
                    from speed_tracker import SpeedTracker
                    self.imu = SpeedTracker(i2c=self.i2c)
                    self.fall.start_calibration()
                    self.crash.reset()
                elif name == 'hr' and self.hr is None and self.i2c:
                    from max30102_sensor import VitalSignMonitor
                    self.hr = VitalSignMonitor(i2c=self.i2c)
                elif name == 'environment' and not self.environment and self.i2c:
                    from aht20 import init
                    init(self.i2c)
                    self.environment = True
                elif name == 'light' and not self.light_ready:
                    import ldr
                    ldr.init(board.LDR)
                    self.light_ready = True
                elif name == 'uart' and not self.uart_ready:
                    self.uart_ready = voice.start_voice_uart(board.UART_ID,board.UART_BAUD)
            except Exception:
                key = {'helmet':'led','display':'lcd','environment':'env'}.get(name,name)
                self._error(key)
        self.times['retry'] = time.ticks_ms()

    def _inputs(self, now):
        import helmet_system as voice
        if self.uart_ready:
            try:
                voice.poll(now)
            except Exception:
                self._error('uart')
                close(voice,'cleanup')
                self.uart_ready = False
        if self.button:
            try:
                raw = self.button.value() == board.BUTTON_ACTIVE
                if raw != self.button_raw:
                    self.button_raw, self.button_changed = raw, now
                if self.button_changed is not None and time.ticks_diff(now,self.button_changed) >= 30:
                    if raw:
                        if self.press_started is None:
                            self.press_started = now
                        elif not self.press_handled and time.ticks_diff(now,self.press_started) >= 1500:
                            self.press_handled = True
                            self.shared.toggle_sos()
                    else:
                        self.press_started = None
                        self.press_handled = False
            except Exception:
                self._error('button')
                self.button = None
        mask = self.shared.consume_controls(self.controls)
        selected_light = None
        for key in (6,7,10,11,12,13,15,17,19):
            if not mask & (1 << key):
                continue
            value = self.controls[key]
            if key == 6:
                self.shared.set_sos_active(value)
            elif key == 7:
                self.crash.set_sensitivity(value)
                self.shared.update_sensitivities(self.crash.sensitivity,self.fall.sensitivity)
            elif key == 13:
                self.fall.set_sensitivity(value)
                self.shared.update_sensitivities(self.crash.sensitivity,self.fall.sensitivity)
            elif key == 15:
                self.shared.set_power_saving(value)
            elif key == 19:
                self.shared.set_car_warning_enabled(value)
            else:
                mode = {10:1,11:2,12:3,17:6}[key]
                if value:
                    selected_light = mode
                elif self.shared.get_light_mode() == mode:
                    self.shared.set_light_mode(0)
        if selected_light is not None:
            self.shared.set_light_mode(selected_light)
        self.ctx['input_heartbeat'] = time.ticks_ms()

    def _motion(self, now):
        if self.imu and due(now,self.times['imu'],10):
            if self.times['imu'] is not None:
                gap = time.ticks_diff(now,self.times['imu'])
                self.ctx['max_imu_gap_ms'] = max(self.ctx.get('max_imu_gap_ms',0),gap)
                if gap > 30:
                    self.ctx['imu_late_samples'] = min(65535,self.ctx.get('imu_late_samples',0)+1)
            self.times['imu'] = now
            try:
                ax,ay,az = self.imu.lis2dh.acceleration
                stamp = time.ticks_ms()
                # Collision detection is independent of fall calibration and power saving.
                if self.crash.update(ax,ay,az,stamp)[0]:
                    self.shared.set_sos_active(True)
                worn = self.hr.worn if self.hr else not board.REQUIRE_WEAR_FOR_FALL
                if not self.fall.is_calibrated:
                    if worn:
                        self.fall.feed_calibration(ax,ay,az,stamp)
                    else:
                        self.fall.start_calibration()
                elif self.fall.update(ax,ay,az,stamp,worn=worn)[0]:
                    self.shared.set_sos_active(True)
                self.ctx['imu_heartbeat'] = stamp
                self.shared.crash_ready = self.crash.enabled
                self.shared.fall_ready = self.fall.enabled and self.fall.is_calibrated and worn
                self.shared.detection_ok = (self.shared.crash_ready or self.shared.fall_ready) and (not self.fall.enabled or self.shared.fall_ready)
            except Exception:
                self._error('imu')
                self.shared.detection_ok = self.shared.crash_ready = self.shared.fall_ready = False
                close(self.imu)
                self.imu = None
        if self.hr and due(now,self.times['hr'],10):
            self.times['hr'] = now
            try:
                hr,spo2,worn = self.hr.poll(time.ticks_ms())
                self.shared.update_hr_spo2(hr,worn and hr > 0,spo2)
            except Exception:
                self._error('hr')
                close(self.hr)
                self.hr = None
                self.shared.hr_valid = False
        if self.vibe and due(now,self.times['road'],500):
            self.times['road'] = now
            try:
                condition,level = self.vibe.get_road_condition()
                self.shared.road_condition = condition
                self.crash.set_road_condition(condition,level)
                self.fall.set_road_condition(condition,level)
            except Exception:
                self._error('vibe')
                close(self.vibe)
                self.vibe = None
        # GNSS speed updates carry their own timestamp; never integrate |acceleration|.
        with self.shared.lock:
            valid, stamp, speed = self.shared.speed_valid,self.shared.gps_updated,self.shared.speed_kmh
        if valid and stamp != self.speed_stamp:
            if self.previous_speed_time is not None:
                dt = time.ticks_diff(stamp,self.previous_speed_time)/1000.0
                if 0.1 <= dt <= 5 and self.previous_speed > 3 and (speed-self.previous_speed)/3.6/dt < -0.8:
                    self.brake_since = now
            self.speed_stamp = self.previous_speed_time = stamp
            self.previous_speed = speed
        if not valid:
            self.previous_speed_time = None
        self.shared.brake_active = self.brake_since is not None and time.ticks_diff(now,self.brake_since) < 3000

    def _environment(self, now):
        import aht20
        if self.environment:
            try:
                if self.env_pending is not None and time.ticks_diff(now,self.env_pending) >= 85:
                    temp,rh = aht20.read(self.i2c,self.env_buffer)
                    self.shared.update_env(temp,rh)
                    self.env_pending = None
                elif self.env_pending is None and due(now,self.times['env'],2000 if not self.shared.power_saving else 10000):
                    aht20.trigger(self.i2c)
                    self.env_pending = self.times['env'] = now
            except Exception:
                self._error('env')
                self.env_pending = None
                self.shared.env_valid = False
                self.environment = False
        if self.light_ready and due(now,self.times['light'],500):
            self.times['light'] = now
            try:
                import ldr
                status,_ = ldr.light_status()
                self.shared.day_night = int(status != '黑夜')
            except Exception:
                self._error('light')
                self.shared.day_night = 0
                self.light_ready = False
                close(ldr)

    def _power(self, now):
        for name in ('battery','camera'):
            sensor = getattr(self,name)
            if sensor:
                try:
                    result = sensor.poll(now)
                    if result:
                        voltage,percent = result
                        with self.shared.lock:
                            if name == 'battery':
                                self.shared.battery_raw = sensor.last_raw
                                self.shared.battery_voltage = voltage
                                self.shared.battery_voltage_valid = sensor.calibrated
                                self.shared.battery = percent if percent is not None else 0
                                self.shared.battery_valid = percent is not None
                                self.shared.battery_updated = now
                            else:
                                self.shared.camera_raw = sensor.last_raw
                                self.shared.camera_voltage = voltage
                                self.shared.camera_voltage_valid = sensor.calibrated
                                self.shared.camera_battery = percent if percent is not None else 0
                                self.shared.camera_valid = percent is not None
                                self.shared.camera_updated = now
                except Exception:
                    self._error(name)
                    close(sensor)
                    setattr(self,name,None)
                    setattr(self.shared,'battery_valid' if name == 'battery' else 'camera_valid',False)
                    setattr(self.shared,'battery_voltage_valid' if name == 'battery' else 'camera_voltage_valid',False)
        if self.shared.battery_valid:
            percent = self.shared.battery
            if percent <= self.cfg.get('battery_low_threshold'):
                self.recover_since = None
                if self.low_since is None:
                    self.low_since = now
                elif time.ticks_diff(now,self.low_since) >= 5000:
                    self.auto_saving = True
                    if not self.low_warned:
                        self.low_warned = True
                        if self.buzzer:
                            self.buzzer.play_beeps(3,80,150)
                        if not self.shared.get_sos_active():
                            self.sos.request_speech('电量过低，请充电',3)
            elif percent >= self.cfg.get('battery_recover_threshold'):
                self.low_since = None
                if self.recover_since is None:
                    self.recover_since = now
                elif time.ticks_diff(now,self.recover_since) >= 10000:
                    self.auto_saving = self.low_warned = False
            else:
                self.low_since = self.recover_since = None
        self.shared.power_saving = self.auto_saving or self.shared.manual_power_saving

    def _distance(self, now):
        enabled = self.shared.car_warning_enabled and not self.shared.get_sos_active()
        if not enabled:
            self.vehicle_since = self.last_near = None
            self.vehicle_count = 0
            self.shared.vehicle_active = False
            if self.ultrasonic:
                self.ultrasonic.reset()
            return
        if self.ultrasonic:
            try:
                ready,distance = self.ultrasonic.poll()
                if ready:
                    if distance is None or distance >= self.cfg.get('ultrasonic_range_thresh'):
                        self.vehicle_count = 0
                    else:
                        if self.last_near is not None and time.ticks_diff(now,self.last_near) > 1000:
                            self.vehicle_count = 0
                        self.last_near = now
                        self.vehicle_count += 1
                        if self.vehicle_count >= self.cfg.get('ultrasonic_confirm_count'):
                            if self.vehicle_since is None or time.ticks_diff(now,self.vehicle_since) >= self.cfg.get('ultrasonic_cooldown_s')*1000:
                                self.vehicle_since = now
                                if self.buzzer:
                                    self.buzzer.play_beeps(2,80,120)
                                if due(now,self.last_vehicle_voice,10000):
                                    self.last_vehicle_voice = now
                                    self.sos.request_speech('后方近距，请注意',3)
                            self.vehicle_count = 0
                if due(now,self.times['ultrasonic'],500 if self.shared.power_saving else 200):
                    if self.ultrasonic.trigger():
                        self.times['ultrasonic'] = now
            except Exception:
                self._error('ultrasonic')
                close(self.ultrasonic)
                self.ultrasonic = None
                self.vehicle_count = 0
        self.shared.vehicle_active = self.vehicle_since is not None and time.ticks_diff(now,self.vehicle_since) < 3000

    def _lighting(self, now):
        if self.helmet and due(now,self.times['led'],50):
            self.times['led'] = now
            try:
                shared,helmet = self.shared,self.helmet
                helmet.set_day_night(shared.day_night)
                if shared.get_sos_active():
                    helmet.effect_sos()
                elif shared.brake_active:
                    helmet.effect_brake()
                elif shared.vehicle_active or not shared.detection_ok:
                    helmet.effect_warning()
                elif shared.light_mode == 1:
                    helmet.effect_turn_left()
                elif shared.light_mode == 2:
                    helmet.effect_turn_right()
                elif shared.light_mode == 3:
                    helmet.effect_warning()
                elif shared.light_mode == 6:
                    helmet.effect_reflector()
                elif shared.day_night == 0:
                    helmet.effect_night_reflector()
                else:
                    helmet.clear_all()
            except Exception:
                self._error('led')
                close(self.helmet,'clear_all')
                self.helmet = None
        if self.display and due(now,self.times['lcd'],10000 if self.shared.power_saving else 2000):
            self.times['lcd'] = now
            try:
                s = self.shared
                self.display.clear()
                self.display.print('Helmet ' + ('OK' if s.detection_ok else 'CHECK'),0,0)
                self.display.print('HR:{} O2:{}'.format(s.hr if s.hr_valid else '--',s.spo2 if s.hr_valid and s.spo2 else '--'),0,20)
                self.display.print('T:{} H:{}'.format(round(s.temp,1) if s.env_valid else '--',int(s.rh) if s.env_valid else '--'),0,40)
                self.display.print('Bat:{} Cam:{}'.format(s.battery if s.battery_valid else '--',s.camera_battery if s.camera_valid else '--'),0,60)
                self.display.print('SOS:{}'.format(s.sos_state),0,80)
                self.display.show()
            except Exception:
                self._error('lcd')
                close(self.display)
                self.display = None

    def step(self, now=None):
        now = time.ticks_ms() if now is None else now
        self._inputs(now)
        self.shared.expire(now)
        self.manager.poll(now)
        self._motion(time.ticks_ms())
        self._environment(time.ticks_ms())
        self._power(time.ticks_ms())
        self._distance(time.ticks_ms())
        self._lighting(time.ticks_ms())
        if self.buzzer:
            try:
                if self.shared.get_sos_active():
                    remaining = self.manager.remaining
                    if self.manager.state == 'COUNTDOWN' and remaining != self.last_sos_remaining and remaining in (30,20,10,5,4,3,2,1):
                        self.buzzer.play_beeps(1,150,1)
                    elif self.manager.state in ('ALERTING','ERROR') and due(now,self.last_sos_beep,2000):
                        self.last_sos_beep = now
                        self.buzzer.play_beeps(1,150,1)
                    self.last_sos_remaining = remaining
                elif self.last_sos_remaining is not None:
                    self.buzzer.stop()
                    self.last_sos_remaining = self.last_sos_beep = None
                self.buzzer.poll(time.ticks_ms())
            except Exception:
                self._error('buzzer')
                close(self.buzzer)
                self.buzzer = None
        # No retrying optional constructors while an emergency is active.
        if not self.shared.get_sos_active() and due(now,self.times['retry'],30000):
            self.initialize()
        if not self.shared.get_sos_active() and due(now,self.times['gc'],30000):
            self.times['gc'] = now
            start = time.ticks_ms()
            gc.collect()
            self.ctx['max_gc_ms'] = max(self.ctx.get('max_gc_ms',0),time.ticks_diff(time.ticks_ms(),start))
        if due(now,self.times['status'],30000):
            self.times['status'] = now
            print('[状态] 检测:',self.shared.detection_ok,'碰撞就绪:',self.shared.crash_ready,'摔倒就绪:',self.shared.fall_ready,'求救:',self.shared.sos_state,
                  '云端:',self.ctx.get('cloud_connected',False),'云错误:',self.ctx.get('cloud_last_error'),
                  '故障计数:',self.errors)
        free = gc.mem_free()
        self.ctx['min_free'] = min(self.ctx.get('min_free',free),free)
        self.ctx['control_heartbeat'] = time.ticks_ms()

    def healthy(self, now):
        # Feed only after a complete controller step. Modem stalls must not be hidden.
        if time.ticks_diff(now,self.ctx.get('input_heartbeat',now)) > 500 or time.ticks_diff(now,self.ctx.get('control_heartbeat',now)) > 500:
            return False
        if self.shared.get_sos_active():
            if not self.sos.started or time.ticks_diff(now,self.sos.heartbeat) > 45000:
                return False
        return True

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.manager.cancel()
        import helmet_system
        close(helmet_system,'cleanup')
        for name in ('hr','imu','vibe','ultrasonic','buzzer','display','battery','camera'):
            close(getattr(self,name))
            setattr(self,name,None)
        close(self.helmet,'clear_all')
        import ldr
        close(ldr)
        close(self.i2c)
        self.i2c = None
        if board.RUNTIME_OWNER is self:
            board.RUNTIME_OWNER = None

    def run(self):
        try:
            self.initialize()
            while self.ctx.get('running',False):
                self.step()
                time.sleep_ms(5)
        finally:
            self.close()
