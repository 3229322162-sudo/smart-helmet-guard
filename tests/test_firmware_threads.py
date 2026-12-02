"""Model UniKnect's explicit join ownership without creating real threads."""
import pathlib
import sys
import types
import unittest
from unittest.mock import patch
import fakes
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import main as app
import sos_system
from runtime_support import join_exited
from device_diagnostics import collect


class FakeThreads:
    def __init__(self):
        self.next_id = 0
        self.resources = {}
        self.joins = []
        self.start_error = False
        self.join_error = False

    def start_new_thread(self, entry, args):
        if self.start_error:
            raise MemoryError('thread allocation failed')
        tid = self.next_id
        self.next_id += 1
        self.resources[tid] = False
        return tid

    def join(self, tid, timeout):
        if timeout != 0:
            raise AssertionError('controller must never block in join')
        self.joins.append(tid)
        if self.join_error:
            raise OSError('temporary join failure')
        if self.resources[tid]:
            del self.resources[tid]
            return True
        return False


class FirmwareThreads(unittest.TestCase):
    def setUp(self):
        fakes.clock.ms = 100000
        fakes.clock.abort_at = None
        self.api = FakeThreads()
        self.ctx = {'running':True,'network_exited':True}
        self.sos = sos_system.SOSSystem('')
        for target in (app,sos_system):
            handle = patch.object(target,'_thread',self.api)
            handle.start()
            self.addCleanup(handle.stop)

    def start(self, kind):
        return app.start_network(None,self.ctx) if kind == 'network' else self.sos.start_worker(self.ctx)

    def tid(self, kind):
        return self.ctx.get('network_thread_id') if kind == 'network' else self.sos.thread_id

    def acknowledge(self, kind):
        if kind == 'network':
            self.ctx['network_exited'] = True
        else:
            self.sos.started,self.sos.exited = False,True

    def reap(self, kind):
        return app.reap_network(self.ctx) if kind == 'network' else self.sos.reap_worker()

    def test_both_workers_keep_zero_thread_id_and_reject_duplicate_start(self):
        for kind in ('network','sos'):
            with self.subTest(kind=kind):
                self.assertTrue(self.start(kind))
                tid = self.tid(kind)
                self.assertIsNotNone(tid)
                self.assertFalse(self.start(kind))
                self.assertFalse(self.reap(kind))
                self.assertEqual(self.tid(kind),tid)
        self.assertIn(0,self.api.resources)
        self.assertEqual(self.api.joins,[])
        self.assertEqual(len(self.api.resources),2)

    def test_exit_acknowledgement_does_not_mean_native_thread_has_returned(self):
        for kind in ('network','sos'):
            with self.subTest(kind=kind):
                self.assertTrue(self.start(kind))
                tid = self.tid(kind)
                self.acknowledge(kind)
                self.assertFalse(self.start(kind))
                self.assertEqual(self.tid(kind),tid)
                self.api.resources[tid] = True
                self.assertTrue(self.start(kind))
                self.assertNotEqual(self.tid(kind),tid)
                self.assertNotIn(tid,self.api.resources)
        self.assertEqual(len(self.api.resources),2)

    def test_join_error_retains_each_handle_until_success(self):
        for kind in ('network','sos'):
            with self.subTest(kind=kind):
                self.assertTrue(self.start(kind))
                tid = self.tid(kind)
                self.acknowledge(kind)
                self.api.resources[tid] = True
                self.api.join_error = True
                self.assertFalse(self.start(kind))
                self.assertEqual(self.tid(kind),tid)
                self.api.join_error = False
                self.assertTrue(self.reap(kind))
                self.assertIsNone(self.tid(kind))
                calls = len(self.api.joins)
                self.assertTrue(self.reap(kind))
                self.assertEqual(len(self.api.joins),calls)

    def test_missing_join_prevents_resource_leaking_thread_creation(self):
        self.api.join = None
        for kind in ('network','sos'):
            with self.subTest(kind=kind):
                self.assertFalse(self.start(kind))
                self.assertIsNone(self.tid(kind))
        self.assertEqual(self.ctx['network_thread_status'],'JOIN_UNSUPPORTED')
        self.assertEqual(self.sos.worker_status,'JOIN_UNSUPPORTED')
        self.assertEqual(self.api.resources,{})

    def test_join_disappearing_never_discards_existing_handles(self):
        for kind in ('network','sos'):
            self.assertTrue(self.start(kind))
            self.acknowledge(kind)
        self.api.join = None
        for kind in ('network','sos'):
            with self.subTest(kind=kind):
                tid = self.tid(kind)
                self.assertFalse(self.start(kind))
                self.assertEqual(self.tid(kind),tid)
        self.assertEqual(len(self.api.resources),2)

    def test_creation_failure_restores_exit_flags_without_fabricated_handle(self):
        self.api.start_error = True
        self.assertFalse(self.start('network'))
        self.assertTrue(self.ctx['network_exited'])
        self.assertIsNone(self.tid('network'))
        with self.assertRaises(MemoryError):
            self.start('sos')
        self.assertTrue(self.sos.exited)
        self.assertFalse(self.sos.started)
        self.assertIsNone(self.sos.thread_id)
        self.api.start_error = False
        self.assertTrue(self.start('network'))
        self.assertTrue(self.start('sos'))

    def test_repeated_worker_restarts_do_not_accumulate_native_resources(self):
        for _ in range(200):
            for kind in ('network','sos'):
                self.assertTrue(self.start(kind))
                self.assertLessEqual(len(self.api.resources),1)
                self.api.resources[self.tid(kind)] = True
                self.acknowledge(kind)
                self.assertTrue(self.reap(kind))
                self.assertEqual(self.api.resources,{})
        self.assertEqual(len(self.api.joins),400)

    def test_shutdown_joins_both_exited_workers_and_never_restarts(self):
        for kind in ('network','sos'):
            self.assertTrue(self.start(kind))
            self.api.resources[self.tid(kind)] = True
            self.acknowledge(kind)
        self.assertTrue(app.shutdown_workers(self.ctx,self.sos))
        self.assertEqual(self.api.resources,{})
        self.assertIsNone(self.sos.thread_id)
        self.assertIsNone(self.ctx['network_thread_id'])
        self.assertFalse(self.start('network'))
        self.assertFalse(self.start('sos'))

    def test_shutdown_is_bounded_and_retains_unreclaimed_handles(self):
        for kind in ('network','sos'):
            self.assertTrue(self.start(kind))
            self.acknowledge(kind)
        feeds = []
        before = fakes.clock.ms
        wdt = types.SimpleNamespace(feed=lambda:feeds.append(1))
        self.assertFalse(app.shutdown_workers(self.ctx,self.sos,wdt,timeout_ms=45))
        self.assertEqual(fakes.clock.ms-before,45)
        self.assertTrue(feeds)
        self.assertEqual(len(self.api.resources),2)
        self.assertIsNotNone(self.tid('network'))
        self.assertIsNotNone(self.tid('sos'))

    def test_shutdown_waits_for_live_workers_even_without_handle(self):
        self.ctx['network_exited'] = False
        self.sos.started,self.sos.exited = True,False
        self.assertFalse(app.shutdown_workers(self.ctx,self.sos,timeout_ms=20))
        self.assertFalse(self.ctx['network_exited'])
        self.assertFalse(self.sos.exited)
        self.assertEqual(self.api.joins,[])

    def test_shutdown_polls_until_both_real_exits_are_reclaimable(self):
        for kind in ('network','sos'):
            self.assertTrue(self.start(kind))
        before = fakes.clock.ms
        sleep = fakes.clock.sleep_ms
        def advance(ms):
            sleep(ms)
            for kind,delay in (('network',20),('sos',40)):
                tid = self.tid(kind)
                if tid is not None and fakes.clock.ms-before >= delay:
                    self.api.resources[tid] = True
                    self.acknowledge(kind)
        with patch.object(app.time,'sleep_ms',side_effect=advance):
            self.assertTrue(app.shutdown_workers(self.ctx,self.sos,timeout_ms=100))
        self.assertEqual(fakes.clock.ms-before,40)
        self.assertEqual(self.api.resources,{})

    def test_shutdown_timeout_handles_tick_wrap(self):
        self.assertTrue(self.start('network'))
        fakes.clock.ms = fakes.PERIOD-10
        before = fakes.clock.ms
        self.assertFalse(app.shutdown_workers(self.ctx,timeout_ms=45))
        self.assertEqual(fakes.clock.ms-before,45)
        self.assertIsNotNone(self.tid('network'))

    def test_immediate_network_exit_is_not_overwritten_by_start(self):
        def immediate(entry,args):
            tid = FakeThreads.start_new_thread(self.api,entry,args)
            self.ctx['network_exited'] = True
            self.api.resources[tid] = True
            return tid
        self.api.start_new_thread = immediate
        self.assertTrue(self.start('network'))
        self.assertTrue(self.ctx['network_exited'])
        self.assertIsNotNone(self.tid('network'))
        self.assertTrue(self.reap('network'))
        self.assertEqual(self.api.resources,{})

    def test_immediate_sos_exit_is_not_overwritten_by_start(self):
        def immediate(entry,args):
            tid = FakeThreads.start_new_thread(self.api,entry,args)
            self.sos.started,self.sos.exited = False,True
            self.api.resources[tid] = True
            return tid
        self.api.start_new_thread = immediate
        self.assertTrue(self.start('sos'))
        self.assertFalse(self.sos.started)
        self.assertTrue(self.sos.exited)
        self.assertTrue(self.reap('sos'))
        self.assertEqual(self.api.resources,{})

    def test_only_explicit_true_means_reclaimed_and_timeout_is_always_zero(self):
        for value in (False,None,0,1,'True'):
            calls = []
            api = types.SimpleNamespace(join=lambda *args:calls.append(args) or value)
            self.assertFalse(join_exited(api,42,True))
            self.assertEqual(calls,[(42,0)])
        self.assertTrue(join_exited(types.SimpleNamespace(join=lambda *args:True),42,True))

    def test_capability_report_does_not_start_threads_or_construct_hardware(self):
        def forbidden(*args,**kwargs):
            raise AssertionError('read-only capability report touched hardware')
        import device_diagnostics
        with patch.object(device_diagnostics,'_thread',self.api), \
                patch.object(fakes.machine,'PWM',forbidden,create=True), \
                patch.object(fakes.machine,'I2C',forbidden):
            report = collect(False)
        self.assertTrue(report['capabilities']['thread_join'])
        self.assertTrue(report['capabilities']['machine_pwm'])
        self.assertIn('sys_version',report['firmware'])
        self.assertIn('implementation_version',report['firmware'])
        self.assertFalse(report['firmware']['vendor_release_verified'])
        self.assertEqual(self.api.resources,{})

    def test_capability_report_handles_missing_join_and_pwm(self):
        import device_diagnostics
        with patch.object(device_diagnostics,'_thread',types.SimpleNamespace()):
            report = collect(False)
        self.assertFalse(report['capabilities']['thread_join'])
        self.assertFalse(report['capabilities']['machine_pwm'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
