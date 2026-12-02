"""Read-only, redacted diagnostics. No SMS, dialing, GPIO search or cloud login."""
import sys
import gc
import os
import json
import _thread
import board_config as board
from runtime_support import close


def assert_idle():
    if board.RUNTIME_OWNER is not None:
        raise RuntimeError('stop the application before hardware setup')


def inspect_i2c(bus):
    addresses = bus.scan()
    result = {'bus':board.I2C_ID,'addresses':addresses[:128]}
    if 0x57 in addresses:
        try:
            part_id = bus.readfrom_mem(0x57,0xFF,1)[0]
            result['ppg'] = {'status':'COMPATIBLE_FAMILY' if part_id == 0x15 else 'ID_MISMATCH','part_id':part_id}
        except Exception:
            result['ppg'] = {'status':'READ_ERROR'}
    else:
        result['ppg'] = {'status':'NOT_DETECTED'}
    result['imu'] = {'status':'NOT_DETECTED'}
    for address in (0x18,0x19):
        if address in addresses:
            try:
                part_id = bus.readfrom_mem(address,0x0F,1)[0]
                if part_id == 0x33:
                    result['imu'] = {'status':'COMPATIBLE_ID','address':address,'part_id':part_id}
                    break
            except Exception:
                result['imu'] = {'status':'READ_ERROR'}
    result['environment'] = {'status':'ADDRESS_PRESENT_UNVERIFIED' if 0x38 in addresses else 'NOT_DETECTED'}
    return result


def collect(probe=False):
    lcd,camera = board.feature_flags()
    result = {'schema':1,'hardware_config_status':board.HARDWARE_CONFIG_STATUS,
        'required_pin_conflicts':board.required_conflicts(),
        'optional':{'lcd_enabled':lcd,'camera_adc_enabled':camera},
        'battery':{'nominal_v':board.BATTERY_NOMINAL,'divider_calibrated':board.BATTERY_CALIBRATED,
            'charge_curve_configured':board.BATTERY_CURVE is not None},
        'buzzer':{'mode':board.BUZZER_MODE,'active_level':board.BUZZER_ACTIVE_LEVEL,
            'frequency':board.BUZZER_FREQUENCY,'audible_verified':False},
        'voice':{'uart_id':board.UART_ID,'baudrate':board.UART_BAUD,'protocol_verified':False,
            'packet_map_configured':board.VOICE_FRAMES is not None},
        'implementation':sys.implementation.name,
        'capabilities':{'thread_join':callable(getattr(_thread,'join',None))},
        'runtime_active':board.RUNTIME_OWNER is not None}
    try:
        import machine
        result['capabilities']['machine_pwm'] = callable(getattr(machine,'PWM',None))
    except ImportError:
        result['capabilities']['machine_pwm'] = False
    if hasattr(gc,'mem_free'):
        result['gc_free_bytes'] = gc.mem_free()
    try:
        info = os.uname()
        result['firmware'] = {'release':str(info.release)[:128],'machine':str(info.machine)[:128]}
    except (AttributeError,OSError):
        result['firmware'] = {'status':'UNAVAILABLE'}
    result['firmware']['sys_version'] = str(sys.version)[:256]
    result['firmware']['implementation_version'] = str(getattr(sys.implementation,'version','UNAVAILABLE'))[:128]
    result['firmware']['vendor_release_verified'] = False
    if probe:
        assert_idle()
        if result['required_pin_conflicts']:
            result['i2c'] = {'status':'PIN_CONFLICT_BLOCKED'}
        else:
            bus = None
            try:
                from machine import I2C
                bus = I2C(board.I2C_ID,freq=400000)
                result['i2c'] = inspect_i2c(bus)
            except Exception as error:
                result['i2c'] = {'status':'ERROR','error_type':type(error).__name__}
            finally:
                close(bus)
    return result


def runtime_report(runtime):
    result = collect(False)
    shared = runtime.shared
    result['modules'] = {key:getattr(runtime,key) is not None for key in
        ('imu','hr','battery','camera','buzzer','ultrasonic','display')}
    result['validity'] = {'crash_ready':shared.crash_ready,'fall_ready':shared.fall_ready,
        'hr_valid':shared.hr_valid,'battery_percent_valid':shared.battery_valid,
        'battery_voltage_valid':shared.battery_voltage_valid}
    result['errors'] = runtime.errors.copy()
    result['metrics'] = {key:runtime.ctx.get(key) for key in
        ('min_free','max_step_ms','max_imu_gap_ms','imu_late_samples','max_gc_ms')}
    sos = runtime.ctx.get('sos')
    result['workers'] = {'network_exited':runtime.ctx.get('network_exited',True),
        'network_join_pending':runtime.ctx.get('network_thread_id') is not None,
        'network_status':runtime.ctx.get('network_thread_status','NOT_STARTED'),
        'sos_exited':sos.exited if sos else True,
        'sos_join_pending':sos.thread_id is not None if sos else False,
        'sos_status':sos.worker_status if sos else 'NOT_STARTED'}
    return result


def show(probe=False):
    report = collect(probe)
    print(json.dumps(report))
    return report
