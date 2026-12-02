"""Build a sanitized local candidate archive; never publishes to any service."""
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import tempfile
import zipfile

VERSION = 'v16.1.2'
RUNTIME_FILES = (
    'aht20.py','battery_sensor.py','board_config.py','boot.py','buzzer.py',
    'camera_battery.py','cloud_worker.py','crash_detector.py','detector_core.py',
    'device_diagnostics.py','display.py','fall_detector.py','gnss.py','hcsr04.py',
    'hardware_settings.py','helmet_core.py','helmet_light.py','helmet_runtime.py',
    'helmet_system.py','ldr.py','main.py','max30102_sensor.py','runtime_support.py',
    'sensor.py','setup_device.py','sos_manager.py','sos_system.py','speed_tracker.py',
    'tts_module.py','max30102/__init__.py','max30102/circular_buffer.py')
DOCUMENT_FILES = ('README.md','修复说明.md','程序配置与自检.md','THIRD_PARTY_NOTICES.md',
    '.gitignore','hardware_config.example.json','device_config.example.json',
    'models/helmet_tsl.example.json','云端物模型补全说明.md',
    '初版技术文档对照.md','硬件清单_参考版.md','开发板与固件兼容说明.md',
    'firmware_reference.json','licenses/README.md','licenses/MAX30102-n-elia-MIT.txt',
    'licenses/SparkFun-MIT.txt','社区投稿/智骑卫士_硬件造物计划.md',
    '社区投稿/assets/helmet-prototype-side.jpg','社区投稿/assets/helmet-prototype-inside.jpg',
    '社区投稿/assets/helmet-prototype-lights.jpg','社区投稿/assets/helmet-architecture.png',
    '社区投稿/assets/helmet-sos-flow.png','社区投稿/assets/helmet-architecture.svg',
    '社区投稿/assets/helmet-sos-flow.svg')


def candidates(root):
    paths = list(RUNTIME_FILES)+list(DOCUMENT_FILES)
    paths += ['tests/'+path.name for path in sorted((root/'tests').glob('*.py'))]
    paths += ['tools/build_release.py']
    for name in ('LICENSE','NOTICE'):
        if (root/name).is_file():
            paths.append(name)
    return paths


def build(root,output):
    root,output = Path(root).resolve(),Path(output).resolve()
    if output.suffix.lower() != '.zip' or output.exists():
        raise ValueError('output must be a new .zip file')
    if not output.parent.is_dir():
        raise ValueError('output directory does not exist')
    private = root/'device_config.json'
    secrets = {}
    if private.is_file():
        # A corrupt private file must not silently disable the known-secret scan.
        values = json.loads(private.read_text(encoding='utf-8-sig'))
        for key in ('product_key','product_secret','device_key','emergency_number'):
            value = values.get(key)
            if isinstance(value,str) and value:
                secrets[key] = value.encode('utf-8')
    contents = {}
    for name in candidates(root):
        path = root/name
        if not path.is_file():
            raise ValueError('required release file missing: '+name)
        data = path.read_bytes()
        for key,secret in secrets.items():
            if secret in data:
                raise ValueError('private field '+key+' appears in '+name)
        if path.suffix == '.py':
            ast.parse(data.decode('utf-8-sig'),filename=name)
        contents[name] = data
    manifest = {'version':VERSION,'author':'Angel',
        'license':'MIT' if contents.get('LICENSE',b'').startswith(b'MIT License') else None,
        'hardware_tested':False,
        'hardware_tested_note':'The packaging process does not test hardware; README records author-confirmed functional verification.',
        'project_license_present':(root/'LICENSE').is_file(),
        'private_config_included':False,
        'sha256':{name:hashlib.sha256(data).hexdigest() for name,data in contents.items()}}
    handle = tempfile.NamedTemporaryFile(prefix=output.stem+'-',suffix='.tmp',dir=output.parent,delete=False)
    temp = Path(handle.name)
    handle.close()
    try:
        with zipfile.ZipFile(temp,'w',zipfile.ZIP_DEFLATED) as archive:
            for name,data in contents.items():
                archive.writestr('helmet/'+name,data)
            archive.writestr('helmet/RELEASE_MANIFEST.json',json.dumps(manifest,indent=2))
        with zipfile.ZipFile(temp) as archive:
            if archive.testzip() is not None:
                raise ValueError('archive integrity verification failed')
            for name,digest in manifest['sha256'].items():
                if hashlib.sha256(archive.read('helmet/'+name)).hexdigest() != digest:
                    raise ValueError('archive content verification failed')
        os.replace(temp,output)
    finally:
        if temp.exists():
            temp.unlink()
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True,help='New local ZIP path')
    args = parser.parse_args()
    manifest = build(Path(__file__).resolve().parents[1],args.output)
    print(json.dumps({'status':'CREATED','version':VERSION,'files':len(manifest['sha256']),
        'private_config_included':False,'project_license_present':manifest['project_license_present']}))


if __name__ == '__main__':
    main()
