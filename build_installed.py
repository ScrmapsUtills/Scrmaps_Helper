"""Build Setup from a verified, already-installed offline Windows runtime."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import shutil
import subprocess
from build_offline import MODULES, ROOT, digest, sources_zip, write_manifest
from core import APP_VERSION


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--installed',type=Path,required=True)
    parser.add_argument('--makensis',type=Path,required=True)
    args=parser.parse_args()
    installed=args.installed.resolve()
    manifest=json.loads((installed/'payload-manifest.json').read_text(encoding='utf-8-sig'))
    # Check the exact known payload before reusing vendor executables and DLLs.
    for entry in manifest['files']:
        path=(installed/entry['path']).resolve()
        if not path.is_relative_to(installed):raise ValueError('Unsafe installed manifest path')
        if not path.is_file() or path.stat().st_size!=entry['bytes'] or digest(path)!=entry['sha256']:
            raise ValueError('Installed payload verification failed: '+entry['path'])
    stage=ROOT/'build-installed'/'payload'
    if stage.exists():raise ValueError('Use an empty build-installed/payload directory')
    stage.mkdir(parents=True)
    # Never copy the user's AppData settings, browser profile, or history.
    for entry in manifest['files']:
        relative=Path(entry['path']);target=stage/relative
        target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(installed/relative,target)
    for module in MODULES:shutil.copy2(ROOT/module,stage/'app'/module)
    sources_zip(stage/'SCRMapsHelper_Source.zip')
    # Self-test the staged launcher in place, before packaging its runtime.
    report=ROOT/'build-installed'/'offline-smoke-Windows.json'
    subprocess.run([str(stage/'SCRMapsHelper.exe'),'--self-test',str(report)],check=True,timeout=120)
    if not json.loads(report.read_text(encoding='utf-8')).get('ok'):raise ValueError('Staged offline test failed')
    write_manifest(stage)
    output=ROOT/'release'/'windows'/f'SCRMapsHelper_Setup_{APP_VERSION}.exe'
    output.parent.mkdir(parents=True,exist_ok=True)
    subprocess.run([str(args.makensis.resolve()),'/V3','/INPUTCHARSET','UTF8','/DPAYLOAD='+str(stage),'/DOUTPUT='+str(output),str(ROOT/'installer.nsi')],check=True,cwd=ROOT)
    (output.parent/'SHA256SUMS-Windows.txt').write_text(digest(output)+'  '+output.name+'\n',encoding='ascii')
    shutil.copy2(stage/'SCRMapsHelper_Source.zip',output.parent/'SCRMapsHelper_Source.zip')
    print('Created:',output,flush=True)


if __name__=='__main__':main()
