import sys
import pathlib
import unittest
import types
import tempfile
import ast
import math
import json
from array import array
import fakes
from fakes import clock, PERIOD, I2C, SMS, Voice
ROOT=pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import time
from helmet_core import SharedData
from sos_manager import SOSManager
from sos_system import SOSSystem, gcj02
from helmet_system import CommandParser
from cloud_worker import DataStorage, CloudClient, receive_controls, build_tsl
from runtime_support import Window
from crash_detector import CrashDetector
from fall_detector import FallDetector
from max30102.circular_buffer import CircularBuffer
from max30102 import MAX30102
from max30102_sensor import HeartRateDetector, VitalSignMonitor, MAX30102Sensor


class Regression(unittest.TestCase):
    def setUp(self):
        clock.ms=100000
        clock.abort_at=None
        SMS.sent=[];SMS.closed=0;SMS.success=True;SMS.hook=None
        Voice.calls=[];Voice.closed=0;Voice.hung=0

    def test_syntax_and_no_inline_cloud_credentials(self):
        for path in ROOT.rglob('*.py'):
            text=path.read_text(encoding='utf-8-sig')
            tree=ast.parse(text,str(path))
            for node in ast.walk(tree):
                if isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute) and node.func.attr in ('setProductInfo','setDK'):
                    self.assertFalse(any(isinstance(arg,ast.Constant) and isinstance(arg.value,str) for arg in node.args))

    def test_all_uart_split_points_and_noise(self):
        frame=bytes.fromhex('aa550655aa')
        for cut in range(6):
            found=[];parser=CommandParser(found.append)
            parser.feed(b'\x00noise'+frame[:cut],clock.ticks_ms())
            parser.feed(frame[cut:]+bytes.fromhex('aa550155aa'),clock.ticks_ms())
            self.assertEqual(found,[6,1])

    def test_uart_burst_bounded_and_utf8_split(self):
        found=[];p=CommandParser(found.append)
        for _ in range(1000):p.feed(bytes.fromhex('aa550155aaaa550655aa'),100)
        self.assertEqual(len(found),2000)
        self.assertEqual(len(p.text),96)
        self.assertEqual(p.state,0)
        word='关闭紧急求救'.encode('utf-8')
        for b in word:p.feed(bytes((b,)),100)
        p.poll(201)
        self.assertEqual(found[-1],'关闭紧急求救')
        p.feed(b'x'*10000,300)
        self.assertEqual(len(p.text),96)
        self.assertLessEqual(p.length,96)

    def test_sos_cancel_before_deadline_never_submits(self):
        shared=SharedData();sos=SOSSystem('123456');sos.started=True
        manager=SOSManager(shared,sos,countdown_s=30)
        shared.set_sos_active(True);manager.poll(100000)
        shared.set_sos_active(False);manager.poll(101000)
        manager.poll(140000)
        self.assertFalse(manager._active)
        self.assertIsNone(sos.pending)
        self.assertEqual(SMS.sent,[])

    def test_sos_uses_wall_elapsed_and_latest_location_under_low_memory(self):
        shared=SharedData();sos=SOSSystem('123456');sos.started=True
        points=[(120,30)]
        manager=SOSManager(shared,sos,countdown_s=30,location_provider=lambda:points[-1])
        shared.set_sos_active(True);manager.poll(100000)
        self.assertEqual(manager.state,'COUNTDOWN')
        points.append((121,31))
        manager.poll(130000)
        self.assertEqual(manager.state,'ALERTING')
        self.assertEqual(sos.location,(121,31))
        manager.poll(190001)
        self.assertFalse(shared.get_sos_active())
        self.assertEqual(manager.state,'COMPLETE')

    def test_sos_worker_without_audio_exits_and_cleans(self):
        sos=SOSSystem('123456');sos.started=True
        sos.execute_emergency((120,30))
        clock.abort_at=clock.ms+61000
        with self.assertRaises(KeyboardInterrupt):sos._worker({'running':True})
        self.assertTrue(sos.exited)
        self.assertEqual(len(SMS.sent),1)
        self.assertEqual(SMS.closed,1)
        self.assertEqual(len(Voice.calls),1)
        self.assertEqual(Voice.closed,1)

    def test_sms_false_does_not_claim_success_and_always_closes(self):
        sos=SOSSystem('123456');sos.started=True;sos.execute_emergency()
        SMS.success=False
        sos._begin(sos.generation,None)
        self.assertFalse(sos._sms_sent)
        self.assertEqual(sos.result(),'PARTIAL')
        self.assertEqual(SMS.closed,2)
        sos._cleanup_call()

    def test_cancel_during_sms_prevents_dial(self):
        sos=SOSSystem('123456');sos.started=True;sos.execute_emergency()
        token=sos.generation;SMS.hook=sos.cancel
        sos._begin(token,None)
        self.assertEqual(Voice.calls,[])
        self.assertEqual(sos.result(),'CANCELLED')
        self.assertEqual(SMS.closed,1)

    def test_coordinate_known_vector_and_boundaries(self):
        lng,lat=gcj02(116.404,39.915)
        self.assertAlmostEqual(lng,116.4102445,places=5)
        self.assertAlmostEqual(lat,39.9164043,places=5)
        self.assertEqual(gcj02(0,0),(0,0))
        with self.assertRaises(ValueError):gcj02(float('nan'),30)

    def test_crash_map_rest_impact_and_wrap_cooldown(self):
        detector=CrashDetector(100)
        self.assertGreater(detector._map_sensitivity(1),detector._map_sensitivity(100))
        for i in range(20):self.assertFalse(detector.update(0,0,9.80665,100000+i*10,True)[0])
        start=PERIOD-100
        self.assertFalse(detector.update(0,0,80,start,True)[0])
        self.assertTrue(detector.update(0,0,9.8,PERIOD-50,True)[0])
        self.assertEqual(detector.update(0,0,80,10,True)[1],'cooldown')
        self.assertFalse(detector.update(0,0,80,16000,True)[0])

    def test_fall_vector_detects_same_z_different_direction(self):
        detector=FallDetector(100)
        detector.calibrate(9.8,0,0)
        triggered=False
        for i in range(100):
            triggered |= detector.update(0,9.8,0,100000+i*20,worn=True)[0]
        self.assertTrue(triggered)
        detector.reset()
        for i in range(100):self.assertFalse(detector.update(0,9.8,0,200000+i*20,worn=False)[0])

    def test_calibration_rejects_movement_and_requires_time(self):
        detector=FallDetector()
        for i in range(100):detector.feed_calibration(5*(-1)**i,0,9.8,100000+i*10)
        self.assertFalse(detector.is_calibrated)
        for i in range(160):detector.feed_calibration(0,0,9.8,200000+i*10)
        self.assertTrue(detector.is_calibrated)

    def test_ppg_rate_register_and_full_batch_and_18bit(self):
        bus=I2C();sensor=MAX30102Sensor(bus)
        self.assertEqual(bus.reg[0x0A]&0x1C,4)
        self.assertFalse(any(reg==2 for address,reg,data in bus.writes))
        bus.fifo=[(20000+i,21000+i) for i in range(5)]
        bus.reg[4]=5;bus.reg[6]=0
        sensor.s.check()
        self.assertEqual(sensor.s.available(),5)
        self.assertEqual(sensor.s.pop_red_from_storage(),20000)
        self.assertEqual(sensor.s.fifo_bytes_to_int(bytes.fromhex('03ffff')),262143)
        with self.assertRaises(ValueError):sensor.s.set_led_mode(3)

    def test_ppg_reset_timeout_bounded(self):
        bus=I2C();bus.stuck_reset=True
        driver=MAX30102(bus)
        start=clock.ms
        with self.assertRaises(OSError):driver.soft_reset()
        self.assertLessEqual(clock.ms-start,110)

    def test_circular_fifo_overwrite_newest_and_empty(self):
        buf=CircularBuffer(2)
        for i in range(3):buf.append(i)
        self.assertEqual(buf.pop(),1)
        self.assertEqual(buf.pop_head(),2)
        with self.assertRaises(IndexError):buf.pop_head()
        self.assertEqual(len(buf.data),2)

    def test_hr_real_sample_timing_and_no_signal_expiry(self):
        for bpm in (45,60,120):
            detector=HeartRateDetector()
            for i in range(2000):
                detector.add_sample(math.sin(2*math.pi*(bpm/60)*i/100))
                value=detector.update(clock.ticks_add(100000,i*10))
            self.assertAlmostEqual(value,bpm,delta=2)
            for i in range(500):
                detector.add_sample(0)
                value=detector.update(120000+i*10)
            self.assertEqual(value,0)

    def test_vital_low_values_not_raised(self):
        monitor=VitalSignMonitor(i2c=I2C());monitor.warmup=200
        monitor.hr_det=types.SimpleNamespace(add_sample=lambda value:None,update=lambda stamp:45)
        monitor.spo2_det=types.SimpleNamespace(update=lambda *a:80)
        hr,spo2,state=monitor.update(20000,21000,100000)
        self.assertEqual((hr,spo2),(45,80))

    def test_vibration_wrap_and_fixed_ring(self):
        from sensor import VibrationSensor
        clock.ms=PERIOD-150
        sensor=VibrationSensor()
        clock.ms=PERIOD-100
        sensor._irq_handler(sensor.pin)
        clock.ms=PERIOD+50
        self.assertEqual(sensor.get_vibration_frequency(),1)
        clock.ms+=5000
        self.assertEqual(sensor.get_vibration_frequency(),0)
        for i in range(1000):clock.ms+=30;sensor._irq_handler(sensor.pin)
        self.assertEqual(sensor.count,100)
        self.assertEqual(len(sensor.history),100)
        sensor.deinit();self.assertIsNone(sensor.pin.handler)

    def test_data_staleness_equator_and_zero_speed_report(self):
        shared=SharedData()
        shared.update_gps({'latitude':0.0,'longitude':120.0,'speed_kmh':0.0})
        self.assertTrue(shared.gps_valid)
        self.assertEqual(shared.fresh_location(),(120.0,0.0))
        data=shared.get_all();self.assertEqual(build_tsl(data)[5],0)
        clock.ms+=11000;shared.expire(clock.ticks_ms())
        self.assertFalse(shared.gps_valid)
        self.assertIsNone(shared.fresh_location())

    def test_downlink_validation_atomic_mailbox_and_sensitivity100_not_sos(self):
        shared=SharedData();receive_controls(shared,{'7':100,'6':False})
        controls=[None]*20;mask=shared.consume_controls(controls)
        self.assertEqual(controls[7],100)
        self.assertFalse(shared.get_sos_active())
        self.assertEqual(shared.consume_controls(controls),0)
        for invalid in ([],{6:'maybe'},{7:float('nan')},{10:True,11:True},{999:1}):
            with self.assertRaises(ValueError):receive_controls(shared,invalid)
        self.assertEqual(shared.dirty,0)

    def test_history_bounded_confirm_and_real_time_independent(self):
        shared=SharedData();data=shared.get_all();storage=DataStorage(2)
        storage.add(data,1);storage.add(data,2);storage.add(data,3)
        self.assertEqual(storage.count(),2)
        self.assertEqual(storage.dropped,1)
        record=storage.peek();self.assertFalse(storage.confirm(record[0]+1))
        self.assertTrue(storage.confirm(record[0]))
        sent=[]
        qth=types.SimpleNamespace(state=lambda:True,sendTsl=lambda *a:True,
            sendTrans=lambda *args:sent.append(args) or False,sendOutsideLocation=lambda *a:True)
        client=CloudClient(shared,{});client.qth=qth;client.started=True
        for stamp in range(100000,220001,500):client.step(stamp,data,storage)
        self.assertEqual(len(sent),7)
        self.assertEqual(storage.count(),1)  # False return never loses the record.
        qth.sendTrans=lambda *args:True
        client.step(240001,data,storage)
        self.assertEqual(storage.count(),0)

    def test_cloud_does_not_start_again_while_sdk_reconnects(self):
        count=[]
        client=CloudClient(SharedData(),{})
        client.qth=types.SimpleNamespace(start=lambda:count.append(1) or True,state=lambda:False)
        for stamp in range(100000,200000,500):client.step(stamp,{},DataStorage())
        self.assertEqual(count,[1])

    def test_tls_fail_closed_and_return_value(self):
        fake=types.SimpleNamespace(init=lambda:True)
        sys.modules['Qth']=fake
        config={'product_key':'pk','product_secret':'ps','device_key':'dk','server':'mqtt://example:1883','cloud_tls':True}
        with self.assertRaises(OSError):CloudClient(SharedData(),config)._initialize()

    def test_config_corruption_backup_and_validation(self):
        from detector_core import ConfigManager,EventLogger
        with tempfile.TemporaryDirectory() as folder:
            path=pathlib.Path(folder)/'cfg.json'
            cfg=ConfigManager(str(path))
            cfg.set('crash_sensitivity',70)
            cfg.set('crash_sensitivity',80)
            path.write_text('{broken')
            self.assertEqual(ConfigManager(str(path)).get('crash_sensitivity'),70)
            with self.assertRaises(ValueError):cfg.set('log_size',None)
            with self.assertRaises(ValueError):cfg.set('battery_recover_threshold',10)
            log=EventLogger(path=str(pathlib.Path(folder)/'log'),max_bytes=512)
            for _ in range(100):log.add('TEST','a'*1000)
            log.add('测试','中文'*1000)
            self.assertLessEqual((pathlib.Path(folder)/'log').stat().st_size,512)
            self.assertLessEqual((pathlib.Path(folder)/'log.1').stat().st_size,512)

    def test_gnss_transient_cleanup_and_retry(self):
        import gnss
        stopped=[]
        class Device:
            def start(self):return True
            def get_location(self):raise OSError('transient')
            def stop(self):stopped.append(1)
        fakes.quectel.GNSS=Device
        gnss._next_retry=None
        with self.assertRaises(OSError):gnss.poll(clock.ticks_ms())
        self.assertFalse(gnss._started)
        self.assertEqual(stopped,[1])
        self.assertIsNone(gnss.get_full_location())
        self.assertIsNone(gnss.poll(clock.ticks_ms()))

    def test_driver_parameters_and_nonblocking_ultrasonic_timeout(self):
        from battery_sensor import BatterySensor
        from hcsr04 import HCSR04
        with self.assertRaises(ValueError):BatterySensor().read_voltage(samples=0)
        with self.assertRaises(ValueError):HCSR04('PD14','PA6',0)
        ultrasonic=HCSR04('PD14','PA6')
        before=clock.ms;ultrasonic.trigger()
        self.assertEqual(clock.ms,before)
        clock.ms+=31
        self.assertEqual(ultrasonic.poll(),(True,None))

    def test_controller_full_initialization_steps_and_cleanup(self):
        from helmet_runtime import HelmetRuntime
        shared=SharedData();sos=SOSSystem('123456');sos.started=True
        ctx={'sos':sos,'running':True}
        runtime=HelmetRuntime(shared,ctx)
        runtime.initialize()
        for i in range(600):
            clock.ms+=5
            runtime.step()
        self.assertTrue(shared.crash_ready)
        self.assertFalse(shared.fall_ready)  # No PPG contact in this hardware double.
        self.assertFalse(shared.detection_ok)
        self.assertLessEqual(ctx['max_imu_gap_ms'],30)
        shared.set_power_saving(True)
        clock.ms+=20
        runtime.step()
        self.assertIsNotNone(runtime.imu)
        self.assertTrue(shared.crash_ready)
        runtime.close()
        self.assertIsNone(runtime.imu)
        self.assertIsNone(runtime.i2c)
        self.assertIsNone(fakes.Pin('PE13').handler)
        self.assertIsNone(fakes.Pin('PA6').handler)

    def test_ppg_hardware_and_software_overflow_reset(self):
        sensor=MAX30102Sensor(I2C())
        sensor.s._i2c.reg[5]=1
        self.assertFalse(sensor.s.check())
        self.assertEqual(sensor.s.overflows,1)
        self.assertEqual(sensor.s.available(),0)
        bus=sensor.s._i2c
        for i in range(25):sensor.s.sense.red.append(20000);sensor.s.sense.IR.append(21000)
        bus.reg[4]=10;bus.reg[6]=0
        self.assertFalse(sensor.s.check())
        self.assertEqual(sensor.s.overflows,2)
        self.assertEqual(sensor.s.available(),0)

    def test_led_errors_propagate_and_unlock(self):
        from helmet_light import SmartHelmet
        helmet=SmartHelmet()
        original=fakes.machine.bitstream
        def fail(*args):raise OSError('pin failure')
        fakes.machine.bitstream=fail
        try:
            with self.assertRaises(OSError):helmet.effect_sos()
            self.assertFalse(helmet._lock)
        finally:fakes.machine.bitstream=original

    def test_missing_contact_keeps_state_error_without_network_action(self):
        shared=SharedData();sos=SOSSystem('');sos.started=True
        manager=SOSManager(shared,sos,countdown_s=1)
        shared.set_sos_active(True);manager.poll(100000);manager.poll(101000)
        self.assertEqual(manager.state,'ERROR')
        self.assertEqual(sos.result(),'CONTACT_REQUIRED')
        self.assertEqual(SMS.sent,[])

    def test_window_long_run_stays_bounded_and_stable(self):
        window=Window(20)
        for i in range(100000):window.add(10.0)
        self.assertEqual(window.count,20)
        self.assertEqual(len(window.data),20)
        self.assertAlmostEqual(window.total,200)
        self.assertAlmostEqual(window.variance(),0)

    def test_sos_deadline_wrap_and_completion_preserves_outcome(self):
        shared=SharedData();sos=SOSSystem('123456');sos.started=True
        manager=SOSManager(shared,sos,countdown_s=1,duration_s=10)
        shared.set_sos_active(True)
        manager.poll(PERIOD-500)
        manager.poll(501)
        self.assertEqual(manager.state,'ALERTING')
        sos._publish(sos.generation,'SMS_AND_DIAL_OK')
        manager.poll(10502)
        self.assertEqual(shared.sos_state,'COMPLETE')
        self.assertEqual(shared.sos_result,'SMS_AND_DIAL_OK')

    def test_audio_timeout_stops_without_wall_clock(self):
        from tts_module import TTSEngine
        events=[]
        engine=TTSEngine()
        engine.audio=types.SimpleNamespace(tts_play=lambda text:True,tts_stop=lambda:events.append('stop'))
        self.assertTrue(engine.speak('test',1))
        self.assertTrue(engine.poll(clock.ticks_ms()))
        clock.ms+=1001
        self.assertFalse(engine.poll(clock.ticks_ms()))
        self.assertEqual(events.count('stop'),2)

    def test_repeated_sos_cleanup_does_not_keep_handles(self):
        sos=SOSSystem('123456');sos.started=True
        for i in range(100):
            sos.execute_emergency()
            sos._begin(sos.generation,None)
            sos.cancel()
            sos._cleanup_call()
            self.assertIsNone(sos.voice)
            self.assertIsNone(sos.active_token)
            self.assertIsNone(sos.pending)
        self.assertEqual(SMS.closed,100)
        self.assertEqual(Voice.closed,100)

    def test_validated_tls_path_uses_documented_sdk_calls(self):
        calls=[]
        fake=types.SimpleNamespace(init=lambda:True,setBsEt=lambda mode:calls.append(('bootstrap',mode)) or True,
            setProductInfo=lambda *a:True,setDK=lambda *a:True,setServer=lambda url:calls.append(('server',url)) or True,
            setVer=lambda *a:None,setEventCb=lambda *a:None)
        sys.modules['Qth']=fake
        config={'product_key':'pk','product_secret':'ps','device_key':'dk','server':'mqtts://verified.example:8883',
            'cloud_tls':True,'tls_server_verified':True}
        CloudClient(SharedData(),config)._initialize()
        self.assertIn(('bootstrap','tls'),calls)
        self.assertIn(('server','mqtts://verified.example:8883'),calls)

    def test_network_thread_create_failure_rolls_back(self):
        import main as app
        from unittest.mock import patch
        original=app._thread.start_new_thread
        def fail(*args):raise MemoryError('no thread memory')
        app._thread.start_new_thread=fail
        try:
            ctx={'running':True,'network_exited':True}
            with patch.object(app._thread,'join',lambda *args:True,create=True):
                self.assertFalse(app.start_network(SharedData(),ctx))
            self.assertTrue(ctx['network_exited'])
        finally:app._thread.start_new_thread=original

    def test_network_entry_failure_always_acknowledges_exit(self):
        import main as app
        original=sys.modules['cloud_worker']
        def fail(*args):raise OSError('startup failed')
        sys.modules['cloud_worker']=types.SimpleNamespace(network_worker=fail)
        try:
            ctx={'running':True,'network_exited':False}
            app.network_entry(SharedData(),ctx)
            self.assertTrue(ctx['network_exited'])
            self.assertEqual(ctx['network_start_errors'],1)
        finally:sys.modules['cloud_worker']=original

    def test_pin_conflicts_disable_only_optional_devices(self):
        import board_config
        lcd,camera=board_config.feature_flags()
        self.assertFalse(lcd)
        self.assertFalse(camera)

    def test_controller_cancel_power_and_health_integration(self):
        from helmet_runtime import HelmetRuntime
        shared=SharedData();sos=SOSSystem('123456');sos.started=True
        ctx={'sos':sos,'running':True}
        runtime=HelmetRuntime(shared,ctx)
        runtime.button=fakes.Pin('PC13');runtime.button.level=0
        runtime.times['retry']=clock.ticks_ms()
        runtime.times['gc']=clock.ticks_ms()
        shared.set_sos_active(True)
        runtime.step();self.assertEqual(runtime.manager.state,'COUNTDOWN')
        runtime.button.level=1
        runtime.step();clock.ms+=40;runtime.step();clock.ms+=1510;runtime.step()
        self.assertFalse(shared.get_sos_active())
        self.assertIsNone(sos.pending)
        # Boot-at-low-battery path does not require an initial downward threshold crossing.
        shared.battery_valid=True;shared.battery=10
        runtime._power(clock.ticks_ms());clock.ms+=5100;runtime._power(clock.ticks_ms())
        self.assertTrue(shared.power_saving)
        shared.battery=90;runtime._power(clock.ticks_ms());clock.ms+=10100;runtime._power(clock.ticks_ms())
        self.assertFalse(shared.power_saving)
        ctx['input_heartbeat']=clock.ticks_add(clock.ticks_ms(),-1000)
        self.assertFalse(runtime.healthy(clock.ticks_ms()))
        runtime.close()


if __name__=='__main__':
    unittest.main(verbosity=2)
