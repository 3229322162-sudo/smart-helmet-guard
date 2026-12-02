import pathlib
import sys
import json
import types
import unittest
import fakes
ROOT=pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from helmet_core import SharedData
from helmet_runtime import HelmetRuntime
from sos_system import SOSSystem
from cloud_worker import build_tsl, receive_controls, CloudClient, DataStorage


class CloudModelMapping(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        model=json.loads((ROOT/'models/helmet_tsl.example.json').read_text(encoding='utf-8-sig'))
        cls.model=model
        cls.properties={item['id']:item for item in model['properties']}

    def setUp(self):
        fakes.clock.ms=100000
        fakes.clock.abort_at=None

    def full_data(self):
        shared=SharedData()
        shared.update_hr_spo2(72,True,98.0)
        shared.update_env(23.5,60)
        shared.update_gps({'latitude':31.2,'longitude':121.4,'speed_kmh':18.0})
        shared.battery,shared.battery_valid=85,True
        shared.camera_battery,shared.camera_valid=70,True
        shared.update_sensitivities(80,65)
        return shared

    def test_schema_has_unique_complete_ids_and_codes(self):
        self.assertEqual(set(self.properties),set(range(1,20)))
        self.assertEqual(len(self.model['properties']),19)
        self.assertEqual(len({item['code'] for item in self.model['properties']}),19)
        self.assertEqual(len({item['sort'] for item in self.model['properties']}),19)
        self.assertEqual(self.properties[19]['code'],'warning')
        self.assertEqual(self.properties[12]['code'],'double_flash')
        self.assertEqual(self.model['profile']['productKey'],'YOUR_PRODUCT_KEY')

    def test_restored_types_and_access_rights(self):
        for identifier in (7,13):
            item=self.properties[identifier]
            self.assertEqual((item['dataType'],item['subType']),('INT','RW'))
            self.assertEqual((item['specs']['min'],item['specs']['max']),('0','100'))
        self.assertEqual((self.properties[8]['dataType'],self.properties[8]['subType']),('INT','R'))
        for identifier in (10,11,12,17):
            self.assertEqual((self.properties[identifier]['dataType'],self.properties[identifier]['subType']),('BOOL','RW'))
        self.assertEqual({key for key,value in self.properties.items() if value['subType']=='RW'},
            {6,7,10,11,12,13,15,17,19})

    def test_full_upload_matches_all_model_types_and_normal_ranges(self):
        data=self.full_data().get_all()
        tsl=build_tsl(data)
        self.assertEqual(set(tsl),set(self.properties))
        for identifier,value in tsl.items():
            item=self.properties[identifier]
            dtype=item['dataType']
            if dtype=='BOOL':
                self.assertIs(type(value),bool)
            elif dtype=='INT':
                self.assertIs(type(value),int)
            elif dtype in ('DOUBLE','FLOAT'):
                self.assertIn(type(value),(int,float))
            elif dtype=='ENUM':
                self.assertIn(str(value),{spec['value'] for spec in item['specs']})
            if isinstance(item['specs'],dict):
                self.assertGreaterEqual(value,float(item['specs']['min']))
                self.assertLessEqual(value,float(item['specs']['max']))
        self.assertEqual(tsl[5],0.3)
        self.assertEqual(self.properties[5]['specs']['unit'],'km/min')

    def test_unavailable_sensor_values_are_not_fabricated(self):
        data=SharedData().get_all()
        tsl=build_tsl(data)
        for identifier in (1,2,3,4,5,8,14,16,18):
            self.assertNotIn(identifier,tsl)
        self.assertEqual(tsl[7],50)
        self.assertEqual(tsl[13],50)

    def test_sensitivity_control_updates_actual_detectors_and_telemetry(self):
        shared=SharedData()
        runtime=HelmetRuntime(shared,{'sos':SOSSystem('123456'),'running':True})
        try:
            receive_controls(shared,{'7':100,'13':0})
            runtime._inputs(fakes.clock.ticks_ms())
            self.assertEqual(runtime.crash.sensitivity,100)
            self.assertEqual(runtime.fall.sensitivity,0)
            self.assertFalse(runtime.fall.enabled)
            self.assertFalse(shared.get_sos_active())
            tsl=build_tsl(shared.get_all())
            self.assertEqual((tsl[7],tsl[13]),(100,0))
        finally:
            runtime.close()

    def test_read_requests_return_sensitivity_values(self):
        shared=SharedData();shared.update_sensitivities(75,25)
        replies=[]
        client=CloudClient(shared,{})
        client.qth=types.SimpleNamespace(state=lambda:True,ackTsl=lambda mode,payload,package:replies.append((mode,payload,package)))
        client.started=True
        now=fakes.clock.ticks_ms()
        client.last_live=client.last_history=client.last_nmea=now
        client._read([7,13,99],123)
        client.step(now,shared.get_all(),DataStorage())
        self.assertEqual(replies,[(1,{7:75,13:25},123)])

    def test_all_light_properties_roundtrip_without_id_collision(self):
        shared=SharedData()
        runtime=HelmetRuntime(shared,{'sos':SOSSystem('123456'),'running':True})
        try:
            mapping={10:1,11:2,12:3,17:6}
            for identifier,mode in mapping.items():
                receive_controls(shared,{str(identifier):True})
                runtime._inputs(fakes.clock.ticks_ms())
                self.assertEqual(shared.light_mode,mode)
                tsl=build_tsl(shared.get_all())
                self.assertEqual({key:tsl[key] for key in mapping},{key:key==identifier for key in mapping})
                receive_controls(shared,{str(identifier):False})
                runtime._inputs(fakes.clock.ticks_ms())
                self.assertEqual(shared.light_mode,0)
        finally:
            runtime.close()

    def test_invalid_sensitivity_never_enters_upload_payload(self):
        data=SharedData().get_all()
        data['crash_sensitivity']=float('nan')
        data['fall_sensitivity']=101
        tsl=build_tsl(data)
        self.assertNotIn(7,tsl)
        self.assertNotIn(13,tsl)


if __name__=='__main__':
    unittest.main(verbosity=2)
