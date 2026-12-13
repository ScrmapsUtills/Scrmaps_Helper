"""Public GitHub Releases updater. Network work stays off the GUI thread."""
from __future__ import annotations
from language import tr, ENGLISH
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from core import APP_VERSION

REPOSITORY = 'ScrmapsUtills/Scrmaps_Helper'
MAX_DOWNLOAD = 2 * 1024**3


def version_tuple(value):
    if not isinstance(value, str) or not re.fullmatch(r'v?\d+\.\d+\.\d+', value):
        raise ValueError(tr('정식 버전 번호를 확인하지 못했어요.'))
    return tuple(map(int, value.lstrip('v').split('.')))


def asset_name(version, system=None, machine=None):
    version_tuple(version)
    system = system or sys.platform
    if system == 'win32':
        return f'SCRMapsHelper_Setup_{version}.exe'
    arch = machine or platform.machine()
    if system == 'darwin' and arch in {'arm64', 'x86_64'}:
        return f'SCRMapsHelper_{version}_macOS_{arch}.dmg'
    raise ValueError(tr('이 운영체제용 자동 업데이트 파일이 없어요.'))


@dataclass(frozen=True)
class Release:
    version: str
    name: str
    url: str
    size: int
    sha256: str


def parse_release(data, current=APP_VERSION, system=None, machine=None):
    if not isinstance(data, dict):
        raise ValueError(tr('업데이트 응답을 읽지 못했어요.'))
    if data.get('draft') or data.get('prerelease'):
        return None
    tag = data.get('tag_name', '')
    latest = version_tuple(tag)
    if latest <= version_tuple(current):
        return None
    version = '.'.join(map(str, latest))
    name = asset_name(version, system, machine)
    matches = [item for item in data.get('assets', []) if item.get('name') == name and item.get('state') == 'uploaded']
    if len(matches) != 1:
        raise ValueError(tr('새 버전의 설치 파일이 아직 준비되지 않았어요.'))
    item = matches[0]
    expected = f'https://github.com/{REPOSITORY}/releases/download/{tag}/{name}'
    digest = item.get('digest') or ''
    size = item.get('size')
    if item.get('browser_download_url') != expected or not re.fullmatch(r'sha256:[0-9a-f]{64}', digest):
        raise ValueError(tr('업데이트 파일의 출처 또는 검증값을 확인하지 못했어요.'))
    if type(size) is not int or not 0 < size <= MAX_DOWNLOAD:
        raise ValueError(tr('업데이트 파일 크기가 올바르지 않아요.'))
    return Release(version, name, expected, size, digest[7:])


class HTTPSRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlsplit(newurl).scheme != 'https':
            raise ValueError(tr('암호화되지 않은 업데이트 연결을 거부했어요.'))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_https(url):
    request = urllib.request.Request(url, headers={
        'User-Agent': 'SCRMapsHelper/' + APP_VERSION,
        'Accept': 'application/vnd.github+json' if url.startswith('https://api.github.com/') else 'application/octet-stream',
    })
    return urllib.request.build_opener(HTTPSRedirects()).open(request, timeout=30)


def fetch_release():
    try:
        with open_https(f'https://api.github.com/repos/{REPOSITORY}/releases/latest') as response:
            raw = response.read(2 * 1024**2 + 1)
            if len(raw) > 2 * 1024**2:
                raise ValueError(tr('업데이트 응답이 너무 커요.'))
            return parse_release(json.loads(raw))
    except urllib.error.HTTPError as exc:
        raise ValueError((f'GitHub version check failed (HTTP {exc.code}). Try again later.' if ENGLISH else f'GitHub 버전 조회 실패 (HTTP {exc.code}). 잠시 후 다시 시도해 주세요.')) from exc


def verify_download(path, release):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024**2), b''):
            digest.update(chunk)
    if Path(path).stat().st_size != release.size or digest.hexdigest() != release.sha256:
        raise ValueError(tr('설치 파일 검증에 실패했어요. 다시 다운로드해 주세요.'))


def download(release, folder, cancel, progress=lambda *_: None):
    folder = Path(folder);folder.mkdir(parents=True, exist_ok=True)
    # A private per-download path prevents overlapping instances sharing partial files.
    part = folder / (release.name + '.' + uuid.uuid4().hex + '.part')
    destination = folder / release.name
    try:
        with open_https(release.url) as response, part.open('xb') as output:
            received = 0
            while True:
                if cancel.is_set():
                    raise ValueError(tr('업데이트 다운로드를 중단했어요.'))
                chunk = response.read(1024**2)
                if not chunk:
                    break
                received += len(chunk)
                if received > release.size:
                    raise ValueError(tr('설치 파일 크기가 예상과 달라요.'))
                output.write(chunk);progress(received, release.size)
        verify_download(part, release)
        part.replace(destination)
        return destination
    finally:
        part.unlink(missing_ok=True)


def windows_script():
    script = r'''param([int]$ParentId,[string]$Installer,[string]$Executable,[string]$ExpectedHash,[string]$Log,[int]$RestartApp)
$ErrorActionPreference = 'Stop'
try {
    'Waiting for Helper to close' | Set-Content -LiteralPath $Log -Encoding utf8
    $sha = [System.Security.Cryptography.SHA256]::Create()
    $stream = [System.IO.File]::OpenRead($Installer)
    try {
        $actual = [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-', '').ToLowerInvariant()
    } finally {
        $stream.Dispose()
        $sha.Dispose()
    }
    if ($actual -ne $ExpectedHash) { throw 'Installer checksum mismatch' }
    $appProcess = Get-Process -Id $ParentId -ErrorAction SilentlyContinue
    if ($appProcess -and -not $appProcess.WaitForExit(60000)) { throw 'Helper did not close; update cancelled' }
    $setup = Start-Process -FilePath $Installer -ArgumentList '/S' -WindowStyle Hidden -PassThru -Wait
    if ($setup.ExitCode -ne 0) { throw "Setup failed: $($setup.ExitCode)" }
    if ($RestartApp) { Start-Process -FilePath $Executable }
    'Update installed successfully' | Set-Content -LiteralPath $Log -Encoding utf8
} catch {
    $_ | Out-String | Set-Content -LiteralPath $Log -Encoding utf8
    Add-Type -AssemblyName System.Windows.Forms
    [System.Windows.Forms.MessageBox]::Show('업데이트를 완료하지 못했습니다. 기존 프로그램을 다시 실행하거나 내려받은 Setup을 실행해 주세요.','SCRMaps Helper') | Out-Null
    exit 1
}
'''


    if ENGLISH:
        return script.replace("업데이트를 완료하지 못했습니다. 기존 프로그램을 다시 실행하거나 내려받은 Setup을 실행해 주세요.", "Update failed. Reopen Helper or run the downloaded installer.")
    return script


def mac_script():
    return r'''#!/bin/sh
set -eu
parent="$1"; image="$2"; target="$3"; expected="$4"; work="$5"
exec >> "$work/install.log" 2>&1
mount="$work/mounted"
staged="${target}.update-$$"
backup="${target}.previous-$$"
cleanup() {
    /usr/bin/hdiutil detach "$mount" -quiet 2>/dev/null || true
    if [ -d "$backup" ] && [ ! -e "$target" ]; then /bin/mv "$backup" "$target"; fi
}
trap cleanup EXIT
test "$(/usr/bin/shasum -a 256 "$image" | /usr/bin/cut -d ' ' -f 1)" = "$expected"
attempt=0
while /bin/kill -0 "$parent" 2>/dev/null; do
    attempt=$((attempt + 1)); [ "$attempt" -le 60 ] || exit 1
    /bin/sleep 1
done
/bin/mkdir "$mount"
/usr/bin/hdiutil attach "$image" -readonly -nobrowse -mountpoint "$mount" -quiet
source="$mount/SCRMapsHelper.app"
test -d "$source/Contents/MacOS"
/usr/bin/codesign --verify --deep --strict "$source"
identifier=$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$source/Contents/Info.plist")
test "$identifier" = 'io.scrmapshelper.desktop'
/usr/bin/ditto "$source" "$staged"
/bin/mv "$target" "$backup"
/bin/mv "$staged" "$target"
/usr/bin/open "$target"
# Keep the previous bundle for manual recovery. No user records are removed.
'''


def launch_installer(path, release, data_folder, restart=True):
    """Start an independent OS helper; caller closes Qt gracefully afterwards."""
    verify_download(path, release)
    work = Path(data_folder) / 'updates' / ('install-' + uuid.uuid4().hex)
    work.mkdir(parents=True)
    executable = Path(sys.executable).resolve()
    if sys.platform == 'win32':
        if executable.name.lower() != 'scrmapshelper.exe' or not (executable.parent / '.scrmaps-payload').is_file():
            raise ValueError(tr('설치된 Helper에서 업데이트하세요. 내려받은 Setup을 직접 실행해도 됩니다.'))
        script = work / 'install.ps1';script.write_text(windows_script(), encoding='utf-8-sig')
        powershell = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
        log = work / 'install.log'
        # Let Windows PowerShell resolve its own built-in modules even when
        # Helper was launched from a different PowerShell installation.
        environment = os.environ.copy()
        environment.pop('PSModulePath', None)
        with (work / 'startup.log').open('wb') as output:
            process = subprocess.Popen(
                [str(powershell), '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                 '-WindowStyle', 'Hidden', '-File', str(script), '-ParentId', str(os.getpid()),
                 '-Installer', str(path), '-Executable', str(executable), '-ExpectedHash', release.sha256,
                 '-Log', str(log), '-RestartApp', str(int(restart))],
                cwd=work, env=environment, stdout=output, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW, close_fds=True)
        deadline = time.monotonic() + 5
        while not log.exists():
            if process.poll() is not None:
                raise OSError((f'Could not start updater · {work / "startup.log"}' if ENGLISH else f'설치 도우미 실행 실패 · {work / "startup.log"}'))
            if time.monotonic() >= deadline:
                process.terminate()
                raise OSError((f'Updater timed out · Installer: {path}' if ENGLISH else f'설치 도우미 시작 시간 초과 · 설치 파일: {path}'))
            time.sleep(.05)
    elif sys.platform == 'darwin':
        target = executable.parents[2]
        if target.suffix != '.app' or '/Volumes/' in str(target) or 'AppTranslocation' in str(target) or not os.access(target.parent, os.W_OK):
            raise ValueError(tr('앱을 쓰기 가능한 Applications 폴더로 옮겨 실행한 뒤 업데이트하세요. DMG를 직접 열어 설치할 수도 있어요.'))
        script = work/'install.sh';script.write_text(mac_script(), encoding='utf-8')
        subprocess.Popen(['/bin/sh', str(script), str(os.getpid()), str(path), str(target), release.sha256, str(work)], start_new_session=True, close_fds=True)
    else:
        raise ValueError(tr('이 운영체제에서는 설치 파일을 직접 실행해 주세요.'))


class UpdateClient:
    def __init__(self, events, data, closing):
        self.events, self.data, self.closing = events, Path(data), closing
        self.busy = False
        self.lock = threading.Lock()

    def _start(self, work):
        with self.lock:
            if self.busy or self.closing.is_set():return False
            self.busy = True
        def run():
            try:result = work()
            except Exception as exc:
                result = {'state':'error','text':tr('업데이트를 완료하지 못했어요: ')+str(exc)}
            finally:
                with self.lock:self.busy = False
            if not self.closing.is_set():
                self.events.put(('update', result))
        threading.Thread(target=run, daemon=True, name='Update').start();return True

    def check(self):
        def work():
            release = fetch_release()
            return {'state':'available' if release else 'current', 'release':release,
                'text':(f'Version {release.version} is available.' if ENGLISH else f'새 버전 {release.version}을 설치할 수 있어요.') if release else tr('현재 설치된 버전이 최신입니다.')}
        return self._start(work)

    def prepare(self, release):
        def work():
            last = [-1]
            def progress(received, total):
                percent = received * 100 // total
                if percent != last[0]:
                    last[0] = percent;self.events.put(('update', {'state':'downloading','text':(f'Downloading update · {percent}%' if ENGLISH else f'업데이트 다운로드 중 · {percent}%')}))
            path = download(release, self.data/'updates'/release.version, self.closing, progress)
            return {'state':'ready','release':release,'path':str(path),'text':tr('설치 파일 검증 완료 · 업데이트를 준비합니다.')}
        return self._start(work)
