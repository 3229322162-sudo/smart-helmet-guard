import sys
import pathlib
import unittest
import tempfile
import os
import json
from unittest.mock import patch
import fakes
ROOT=pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import board_config as board
import hardware_settings as settings
import setup_device as setup
from device_diagnostics import collect, runtime_report
from buzzer import Buzzer
from battery_sensor import BatterySensor
from helmet_core import SharedData
from helmet_runtime import HelmetRuntime
from sos_system import SOSSystem


class HardwareSetup(unittest.TestCase):
    def setUp(self):
        self.old_cwd=os.getcwd()
        self.folder=tempfile.TemporaryDirectory()
        os.chdir(self.folder.name)
        self.owner=board.RUNTIME_OWNER
        board.RUNTIME_OWNER=None
        fakes.clock.ms=100000
        fakes.clock.abort_at=None

    def tearDown(self):
        board.RUNTIME_OWNER=self.owner
        os.chdir(self.old_cwd)
        self.folder.cleanup()

    def test_hardware_validation_and_pin_normalization(self):
        self.assertEqual(settings.validate({'BUZZER':'a5'})['BUZZER'],'PA5')
        for data in ({'UNKNOWN':1},{'BATTERY_CALIBRATED':1},{'BUZZER_ACTIVE_LEVEL':True},
            {'UART_BAUD':0},{'LEFT_LED':'PA16'},{'BATTERY_FACTOR':float('nan')},
            {'BATTERY_MIN':14,'BATTERY_MAX':12},{'BUZZER_MODE':'auto'}):
            with self.assertRaises(ValueError):settings.validate(data)

    def test_charge_curve_strictly_descends_and_has_endpoints(self):
        for curve in ([],[[13,90],[10,0]],[[13,100],[14,0]],[[13,100],[10,100]],[[13,100],[10,float('nan')]]):
            self.assertFalse(settings.curve_ok(curve))
        self.assertTrue(settings.curve_ok([[13,100],[11,50],[10,0]]))

    def test_hardware_save_merge_and_corrupt_primary_fallback(self):
        settings.save({'UART_BAUD':9600})
        settings.save({'BUZZER_ACTIVE_LEVEL':0})
        pathlib.Path('hardware_config.json').write_text('{bad')
        data,status=settings.load()
        self.assertEqual(status,'BACKUP')
        self.assertEqual(data,{'UART_BAUD':9600})
        settings.save({'BUZZER_MODE':'passive'})
        self.assertEqual(settings.load()[0],{'UART_BAUD':9600,'BUZZER_MODE':'passive'})
        self.assertEqual(json.loads(pathlib.Path('hardware_config.json.bak').read_text()),{'UART_BAUD':9600})

    def test_failed_commit_restores_good_primary(self):
        settings.save({'UART_BAUD':9600})
        rename=settings.os.rename
        def fail_once(source,target):
            if source.endswith('.tmp'):
                raise OSError('simulated rename failure')
            return rename(source,target)
        with patch.object(settings.os,'rename',side_effect=fail_once):
            with self.assertRaises(OSError):settings.save({'UART_BAUD':115200})
        self.assertEqual(settings.load(),({'UART_BAUD':9600},'CONFIGURED'))

    def test_active_low_buzzer_starts_stops_and_cleans_inactive(self):
        buzzer=Buzzer('PA5',active_level=0)
        self.assertEqual(buzzer.pin.value(),1)
        buzzer.play_beeps(1,20,20)
        buzzer.poll(fakes.clock.ticks_ms())
        self.assertEqual(buzzer.pin.value(),0)
        buzzer.play_beeps(0,20)
        self.assertEqual(buzzer.pin.value(),1)
        buzzer.deinit()
        buzzer.deinit()
        self.assertEqual(buzzer.pin.value(),1)

    def test_passive_pwm_duty_and_cleanup(self):
        class PWM:
            def __init__(self,pin,freq,duty_u16):
                self.frequency=freq;self.duty=duty_u16;self.closed=False
            def duty_u16(self,value):self.duty=value
            def deinit(self):self.closed=True
        with patch.object(fakes.machine,'PWM',PWM,create=True):
            buzzer=Buzzer('PA5',mode='passive',active_level=0,frequency=2000)
            pwm=buzzer.pwm
            self.assertEqual(pwm.duty,65535)
            buzzer.on();self.assertEqual(pwm.duty,32768)
            buzzer.off();self.assertEqual(pwm.duty,65535)
            buzzer.deinit();self.assertTrue(pwm.closed)

    def test_passive_without_pwm_does_not_pretend_to_sound(self):
        self.assertFalse(hasattr(fakes.machine,'PWM'))
        with self.assertRaises(OSError):Buzzer('PA5',mode='passive')
        self.assertEqual(fakes.Pin('PA5').value(),0)

    def test_unknown_battery_has_no_fake_percentage(self):
        sensor=BatterySensor()
        self.assertIsNone(sensor.get_percent(12))
        self.assertIsNone(sensor.get_percent(15))
        result=None
        for _ in range(10):
            fakes.clock.ms+=20
            result=sensor.poll(fakes.clock.ticks_ms())
        self.assertIsNotNone(result)
        self.assertIsNone(result[1])
        self.assertEqual(sensor.last_raw,47000)

    def test_calibrated_voltage_requires_explicit_curve_for_percent(self):
        sensor=BatterySensor(calibrated=True)
        self.assertIsNone(sensor.get_percent(12))
        sensor=BatterySensor(calibrated=True,curve=[[13,100],[11,50],[10,0]])
        self.assertEqual(sensor.get_percent(12),75)
        self.assertEqual(sensor.get_percent(0),0)
        self.assertEqual(sensor.get_percent(15),100)
        from camera_battery import CameraBatterySensor
        camera=CameraBatterySensor(volt_min=2.5)
        self.assertEqual(camera.volt_min,2.5)
        self.assertEqual(camera.volts[-1],2.5)

    def test_reference_calibration_saves_measured_scale_only(self):
        result=setup.calibrate_voltage(11.8)
        data,status=settings.load()
        self.assertEqual(status,'CONFIGURED')
        self.assertTrue(data['BATTERY_CALIBRATED'])
        self.assertAlmostEqual(data['BATTERY_FACTOR']*47000*3.3/65535,11.8)
        self.assertNotIn('BATTERY_CURVE',data)
        self.assertTrue(result['status'].startswith('SAVED'))
        with self.assertRaises(ValueError):setup.calibrate_voltage(float('nan'))

    def test_rail_calibration_not_saved(self):
        class RailADC:
            def __init__(self,pin):pass
            def read_u16(self):return 65535
        with patch.object(fakes.machine,'ADC',RailADC):
            with self.assertRaises(ValueError):setup.calibrate_voltage(12)
        self.assertFalse(pathlib.Path('hardware_config.json').exists())

    def test_setup_guard_prevents_duplicate_ownership(self):
        board.RUNTIME_OWNER=object()
        for action in (lambda:setup.configure(UART_BAUD=9600),lambda:setup.report(),
            lambda:setup.detect_voice(duration_ms=100),lambda:setup.test_buzzer(),
            lambda:setup.test_ultrasonic(),lambda:setup.calibrate_voltage(12)):
            with self.assertRaises(RuntimeError):action()
        self.assertFalse(pathlib.Path('hardware_config.json').exists())

    def test_report_redacts_identity_and_does_not_claim_exact_models(self):
        report=collect(probe=True)
        encoded=json.dumps(report)
        self.assertIn('COMPATIBLE_FAMILY',encoded)
        self.assertEqual(report['i2c']['environment']['status'],'ADDRESS_PRESENT_UNVERIFIED')
        self.assertFalse(report['battery']['divider_calibrated'])
        self.assertFalse(report['buzzer']['audible_verified'])
        for private in ('product_secret','device_key','emergency_number','latitude','longitude'):
            self.assertNotIn(private,encoded)

    def test_conflicting_pin_updates_are_rejected_before_saving(self):
        with self.assertRaises(ValueError):setup.configure(BUZZER=board.ULTRASONIC_TRIG)
        self.assertFalse(pathlib.Path('hardware_config.json').exists())

    def test_core_pin_conflict_prevents_initialization(self):
        original=board.BUZZER
        board.BUZZER=board.ULTRASONIC_TRIG
        try:
            self.assertTrue(board.required_conflicts())
            runtime=HelmetRuntime(SharedData(),{'sos':SOSSystem('123456'),'running':True})
            with self.assertRaises(ValueError):runtime.initialize()
            self.assertIsNone(board.RUNTIME_OWNER)
        finally:board.BUZZER=original

    def test_voice_unique_evidence_saved_without_executing_sos(self):
        import helmet_system
        shared=SharedData();helmet_system.init_system_with_shared(shared)
        closed=[]
        class UART(fakes.UART):
            def __init__(self,uart_id,rate,**kwargs):
                super().__init__()
                self.rate=rate
                if rate==9600:self.data.extend(bytes.fromhex('aa550555aaaa550655aa'))
            def deinit(self):closed.append(self.rate)
        with patch.object(fakes.machine,'UART',UART):
            result=setup.detect_voice([115200,9600],duration_ms=100)
        self.assertEqual(result['status'],'DETECTED')
        self.assertTrue(result['saved'])
        self.assertEqual(settings.load()[0]['UART_BAUD'],9600)
        self.assertFalse(shared.get_sos_active())
        self.assertEqual(closed,[115200,9600])

    def test_voice_no_evidence_keeps_existing_configuration(self):
        settings.save({'UART_BAUD':57600})
        result=setup.detect_voice([9600,115200],duration_ms=100)
        self.assertEqual(result['status'],'NO_VALID_COMMANDS')
        self.assertEqual(settings.load()[0]['UART_BAUD'],57600)

    def test_voice_ambiguous_does_not_guess(self):
        class UART(fakes.UART):
            def __init__(self,*args,**kwargs):
                super().__init__();self.data.extend(bytes.fromhex('aa550155aaaa550255aa'))
        with patch.object(fakes.machine,'UART',UART):
            result=setup.detect_voice([9600,115200],duration_ms=100)
        self.assertEqual(result['status'],'AMBIGUOUS')
        self.assertFalse(result['saved'])
        self.assertFalse(pathlib.Path('hardware_config.json').exists())

    def test_runtime_unknown_battery_does_not_trigger_auto_saving(self):
        shared=SharedData();sos=SOSSystem('123456')
        runtime=HelmetRuntime(shared,{'sos':sos,'running':True})
        runtime.battery=BatterySensor()
        for _ in range(100):
            fakes.clock.ms+=100
            runtime._power(fakes.clock.ticks_ms())
        self.assertFalse(shared.battery_valid)
        self.assertFalse(shared.battery_voltage_valid)
        self.assertIsNotNone(shared.battery_raw)
        self.assertFalse(shared.power_saving)
        self.assertFalse(runtime_report(runtime)['validity']['battery_percent_valid'])
        runtime.close()

    def test_learned_frames_handle_noise_splits_and_concatenation(self):
        from helmet_system import CommandParser
        found=[]
        frames={'1':'f101010d','5':'f105050d','6':'f106060d'}
        parser=CommandParser(found.append,frames=frames)
        stream=bytes.fromhex('00f101010df105050df106060d')
        for byte in stream:parser.feed(bytes((byte,)),100000)
        self.assertEqual(found,[1,5,6])
        self.assertEqual(len(parser.match_buffer),32)
        parser.feed(bytes.fromhex('f105'),100000)
        parser.poll(100101)
        parser.feed(bytes.fromhex('050d'),100102)
        self.assertEqual(found,[1,5,6])

    def test_custom_packet_configuration_rejects_ambiguous_frames(self):
        for frames in ({'1':'01'},{'1':'f101','2':'f101'},{'1':'f101','2':'00f10100'},
            {'8':'f101'},{'1':'nothex'},{'1':'f101',1:'aa11'}):
            with self.assertRaises(ValueError):settings.validate({'VOICE_FRAMES':frames})
        self.assertEqual(settings.validate({'VOICE_FRAMES':{1:'F101'}})['VOICE_FRAMES'],{'1':'f101'})

    def test_voice_learning_saves_only_repeatable_distinct_packets(self):
        import helmet_system
        shared=SharedData();helmet_system.init_system_with_shared(shared)
        samples=[bytes.fromhex('f101010d')]*3+[bytes.fromhex('f105050d')]*3
        with patch.object(setup,'_capture_frame',side_effect=samples):
            result=setup.learn_voice(commands=(1,5))
        self.assertTrue(result['saved'])
        data,status=settings.load()
        self.assertEqual(data['VOICE_FRAMES'],{'1':'f101010d','5':'f105050d'})
        self.assertFalse(shared.get_sos_active())

    def test_unstable_voice_learning_keeps_old_configuration(self):
        settings.save({'UART_BAUD':9600})
        with patch.object(setup,'_capture_frame',side_effect=[bytes.fromhex('f101'),bytes.fromhex('f102')]):
            with self.assertRaises(ValueError):setup.learn_voice(commands=(1,))
        self.assertEqual(settings.load()[0],{'UART_BAUD':9600})

    def test_capture_frame_timeout_and_length_are_bounded(self):
        start=fakes.clock.ms
        with self.assertRaises(ValueError):setup._capture_frame(fakes.UART(),500)
        self.assertEqual(fakes.clock.ms-start,500)
        uart=fakes.UART();uart.data.extend(b'a'*33)
        with self.assertRaises(ValueError):setup._capture_frame(uart,500)

    def test_ultrasonic_probe_is_bounded_and_model_unverified(self):
        start=fakes.clock.ms
        result=setup.test_ultrasonic(2)
        self.assertEqual(result['status'],'NO_VALID_ECHO')
        self.assertFalse(result['exact_model_verified'])
        self.assertLess(fakes.clock.ms-start,250)
        self.assertIsNone(fakes.Pin(board.ULTRASONIC_ECHO).handler)


if __name__=='__main__':
    unittest.main(verbosity=2)
