import pathlib
import sys
import tempfile
import zipfile
import json
import unittest
from unittest.mock import patch
sys.dont_write_bytecode=True
ROOT=pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.build_release import build, VERSION


class ReleaseBuild(unittest.TestCase):
    def test_archive_uses_allowlist_and_no_private_configuration(self):
        with tempfile.TemporaryDirectory() as folder:
            path=pathlib.Path(folder)/'candidate.zip'
            manifest=build(ROOT,path)
            self.assertFalse(manifest['private_config_included'])
            with zipfile.ZipFile(path) as archive:
                names=archive.namelist()
                self.assertNotIn('helmet/device_config.json',names)
                self.assertNotIn('helmet/hardware_config.json',names)
                self.assertFalse(any('.bak' in name or '__pycache__' in name or name.endswith('.zip') for name in names))
                self.assertIn('helmet/device_config.example.json',names)
                self.assertIn('helmet/tests/test_hardware_setup.py',names)
                self.assertIn('helmet/tests/test_firmware_threads.py',names)
                self.assertIn('helmet/开发板与固件兼容说明.md',names)
                self.assertIn('helmet/firmware_reference.json',names)
                self.assertFalse(any(name.lower().endswith(('.pdf','.elf')) for name in names))
                self.assertIsNone(archive.testzip())
            with self.assertRaises(ValueError):build(ROOT,path)

    def test_known_private_value_in_source_aborts_without_output(self):
        with tempfile.TemporaryDirectory() as folder:
            root=pathlib.Path(folder)
            (root/'device_config.json').write_text(json.dumps({'product_secret':'private_fixture_token'}))
            (root/'main.py').write_text("x='private_fixture_token'\n")
            path=root/'public.zip'
            with patch('tools.build_release.candidates',return_value=['main.py']):
                with self.assertRaises(ValueError):build(root,path)
            self.assertFalse(path.exists())

    def test_firmware_reference_version_and_evidence_boundaries(self):
        reference=json.loads((ROOT/'firmware_reference.json').read_text(encoding='utf-8'))
        self.assertEqual(reference['application_version'],VERSION)
        self.assertFalse(reference['hardware_tested'])
        self.assertFalse(reference['device_firmware_observed'])
        self.assertFalse(reference['binary_downloaded'])
        self.assertFalse(reference['device_flashed'])
        self.assertIsNone(reference['device_firmware_tag'])
        self.assertEqual(reference['thread_reclamation']['join_timeout_ms'],0)
        self.assertIn("Qth.setVer('"+VERSION+"')",(ROOT/'cloud_worker.py').read_text(encoding='utf-8'))
        self.assertIn(VERSION,(ROOT/'README.md').read_text(encoding='utf-8'))
        for release in reference['releases']:
            for asset in release['assets']:
                self.assertEqual(len(asset['sha256']),64)
                int(asset['sha256'],16)


if __name__=='__main__':
    unittest.main(verbosity=2)
