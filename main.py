"""Boot entry: 3 Python threads including the controller; no delayed helper threads."""
import time
import gc
import _thread
from runtime_support import join_exited


def network_entry(shared, ctx):
    try:
        from cloud_worker import network_worker
        network_worker(shared,ctx)
    except Exception:
        ctx['network_start_errors'] = min(65535,ctx.get('network_start_errors',0)+1)
    finally:
        ctx['network_exited'] = True


def reap_network(ctx):
    if not join_exited(_thread,ctx.get('network_thread_id'),ctx.get('network_exited',True)):
        return False
    ctx['network_thread_id'] = None
    return True


def start_network(shared, ctx):
    if not ctx.get('running',True) or not reap_network(ctx):
        return False
    if not callable(getattr(_thread,'join',None)):
        ctx['network_thread_status'] = 'JOIN_UNSUPPORTED'
        return False
    ctx['network_exited'] = False
    ctx['network_thread_status'] = 'STARTED'
    try:
        ctx['network_thread_id'] = _thread.start_new_thread(network_entry,(shared,ctx))
        return True
    except Exception:
        ctx['network_exited'] = True
        ctx['network_thread_status'] = 'START_FAILED'
        return False


def shutdown_workers(ctx, sos=None, wdt=None, timeout_ms=5000):
    ctx['running'] = False
    if sos:
        sos.cancel()
    started = time.ticks_ms()
    while True:
        network_done = reap_network(ctx)
        sos_done = sos.reap_worker() if sos else True
        if network_done and sos_done:
            return True
        remaining = timeout_ms-time.ticks_diff(time.ticks_ms(),started)
        if remaining <= 0:
            return False
        if wdt:
            wdt.feed()
        time.sleep_ms(min(20,remaining))


def main():
    runtime = sos = wdt = None
    ctx = {'running':True,'network_exited':True,'network_thread_id':None}
    try:
        from machine import WDT
        wdt = WDT(timeout=8000)
        from detector_core import load_device_config
        try:
            config = load_device_config()
        except (ValueError,OSError,TypeError):
            config = {'emergency_number':'', 'cloud_enabled':False}
            print('[配置] 联系人或云端配置无效；保留本地检测和声光告警')
        ctx['config'] = config
        from helmet_core import SharedData
        from sos_system import SOSSystem
        from helmet_runtime import HelmetRuntime
        shared = SharedData()
        sos = SOSSystem(config['emergency_number'],coordinate_system=config.get('gnss_coordinate_system','WGS84'))
        ctx['sos'] = sos
        runtime = HelmetRuntime(shared,ctx)
        runtime.initialize()
        import board_config as board
        print('[配置] 硬件配置状态:',board.HARDWARE_CONFIG_STATUS)
        if not board.BATTERY_CALIBRATED or board.BATTERY_CURVE is None:
            print('[电池] 12V仅为标称信息；电压/电量校准待确认，未知电量不参与自动省电')
        wdt.feed()
        try:
            if not sos.start_worker(ctx):
                print('[SOS] worker unavailable:',sos.worker_status)
        except Exception:
            print('[求救] 通信线程启动失败，将重试；声光告警仍可用')
        if not start_network(shared,ctx):
            print('[网络] 启动失败，事故检测继续运行:',ctx.get('network_thread_status'))
        last_worker_retry = last_network_retry = time.ticks_ms()
        print('[系统] 本地控制启动；检测状态由传感器首次读取确认')
        if not runtime.lcd_enabled:
            print('[接线] LCD 与已用引脚冲突，未初始化；请核对 board_config.py')
        if not runtime.camera_enabled:
            print('[接线] 摄像头电池 ADC 与串口预留引脚冲突，未初始化')
        gc.collect()
        while ctx['running']:
            start = time.ticks_ms()
            runtime.step(start)
            now = time.ticks_ms()
            if sos.exited and time.ticks_diff(now,last_worker_retry) >= 5000:
                last_worker_retry = now
                try:
                    sos.start_worker(ctx)
                except Exception:
                    pass
            if ctx['network_exited'] and time.ticks_diff(now,last_network_retry) >= 30000:
                last_network_retry = now
                start_network(shared,ctx)
            ctx['max_step_ms'] = max(ctx.get('max_step_ms',0),time.ticks_diff(now,start))
            if runtime.healthy(now):
                wdt.feed()
            time.sleep_ms(5)
    except KeyboardInterrupt:
        print('[系统] 收到停止指令')
    except Exception as error:
        print('[系统] 控制异常:',type(error).__name__)
    finally:
        ctx['running'] = False
        if runtime:
            runtime.close()
        if not shutdown_workers(ctx,sos,wdt):
            print('[threads] shutdown timed out; unreclaimed thread handles retained')
        if wdt:
            print('[系统] 已停止本地控制；硬件看门狗将复位，维护时请使用安全模式')


if __name__ == '__main__':
    main()
