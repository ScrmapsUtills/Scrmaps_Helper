import hashlib
import io
import json
from pathlib import Path
import queue
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import updater


def release_data(version='1.5.4',system='win32',machine=None,payload=b'installer bytes'):
    name=updater.asset_name(version,system,machine)
    return dict(tag_name='v'+version,draft=False,prerelease=False,assets=[dict(name=name,state='uploaded',size=len(payload),
        digest='sha256:'+hashlib.sha256(payload).hexdigest(),browser_download_url=f'https://github.com/{updater.REPOSITORY}/releases/download/v{version}/{name}')])


def parse(data, **kwargs):
    return updater.parse_release(data, system=kwargs.pop('system', 'win32'), **kwargs)


class UpdateTests(unittest.TestCase):
    def test_numeric_version_order_and_no_downgrade(self):
        self.assertGreater(updater.version_tuple('1.10.0'),updater.version_tuple('1.9.9'))
        self.assertIsNone(parse(release_data('1.5.0')))
        self.assertIsNone(parse(release_data('1.4.9')))
        for version in ['1.5.1-beta','v1.5','1.5.1/../../bad','latest',None]:
            with self.assertRaises(ValueError):updater.version_tuple(version)

    def test_exact_platform_asset_and_sha256(self):
        for system,machine in [('win32','AMD64'),('darwin','arm64'),('darwin','x86_64')]:
            data=release_data(system=system,machine=machine)
            release=parse(data,system=system,machine=machine)
            self.assertEqual(release.name,data['assets'][0]['name'])
            self.assertEqual(len(release.sha256),64)
        with self.assertRaises(ValueError):updater.asset_name('1.5.1','darwin','unknown')

    def test_draft_prerelease_missing_and_duplicate_asset(self):
        for flag in ['draft','prerelease']:
            data=release_data();data[flag]=True;self.assertIsNone(parse(data))
        for assets in [[],release_data()['assets']*2]:
            data=release_data();data['assets']=assets
            with self.assertRaises(ValueError):parse(data)

    def test_malicious_download_metadata_is_rejected(self):
        for field,value in [('browser_download_url','http://github.com/bad.exe'),('browser_download_url','https://evil.example/setup.exe'),
                            ('digest',None),('digest','sha256:abc'),('size',-1),('size',updater.MAX_DOWNLOAD+1),('size',True)]:
            with self.subTest(field=field,value=value):
                data=release_data();data['assets'][0][field]=value
                with self.assertRaises(ValueError):parse(data)

    def test_download_checks_length_hash_and_preserves_previous_on_failure(self):
        payload=b'installer bytes';release=parse(release_data(payload=payload))
        with tempfile.TemporaryDirectory() as folder:
            destination=Path(folder)/release.name;destination.write_bytes(b'previous verified file')
            for corrupt in [b'bad',b'x'*len(payload),payload+b'extra']:
                with patch('updater.open_https',return_value=io.BytesIO(corrupt)):
                    with self.assertRaises(ValueError):updater.download(release,folder,threading.Event())
                self.assertEqual(destination.read_bytes(),b'previous verified file');self.assertEqual(list(Path(folder).glob('*.part')),[])
            progress=[]
            with patch('updater.open_https',return_value=io.BytesIO(payload)):
                self.assertEqual(updater.download(release,folder,threading.Event(),lambda a,b:progress.append((a,b))),destination)
            self.assertEqual(destination.read_bytes(),payload);self.assertEqual(progress,[(len(payload),len(payload))])

    def test_cancel_leaves_no_partial_installer(self):
        release=parse(release_data());cancel=threading.Event();cancel.set()
        with tempfile.TemporaryDirectory() as folder,patch('updater.open_https',return_value=io.BytesIO(b'installer bytes')):
            with self.assertRaisesRegex(ValueError,'중단'):updater.download(release,folder,cancel)
            self.assertEqual(list(Path(folder).iterdir()),[])

    def test_redirect_may_not_downgrade_to_http(self):
        handler=updater.HTTPSRedirects()
        with self.assertRaises(ValueError):handler.redirect_request(None,None,302,'',{},'http://example.org/a')

    def test_one_background_operation_and_shutdown_cancellation(self):
        entered=threading.Event();finish=threading.Event();events=queue.Queue();closing=threading.Event()
        def fetch():entered.set();finish.wait(2);return None
        with tempfile.TemporaryDirectory() as folder,patch('updater.fetch_release',side_effect=fetch):
            client=updater.UpdateClient(events,folder,closing);self.assertTrue(client.check());self.assertTrue(entered.wait(1))
            self.assertFalse(client.check());finish.set();self.assertEqual(events.get(timeout=2)[1]['state'],'current')
            closing.set();self.assertFalse(client.check())

    def test_install_rechecks_download_before_launch(self):
        release=parse(release_data())
        with tempfile.TemporaryDirectory() as folder,patch('updater.subprocess.Popen') as launch:
            path=Path(folder)/release.name;path.write_bytes(b'tampered')
            with self.assertRaises(ValueError):updater.launch_installer(path,release,folder)
            launch.assert_not_called()

    def test_source_run_never_attempts_automatic_installation(self):
        release=parse(release_data())
        with tempfile.TemporaryDirectory() as folder,patch('updater.subprocess.Popen') as launch,patch('updater.sys.platform','win32'):
            path=Path(folder)/release.name;path.write_bytes(b'installer bytes')
            with self.assertRaisesRegex(ValueError,'설치된 Helper'):updater.launch_installer(path,release,folder)
            launch.assert_not_called()


if __name__=='__main__':unittest.main()
