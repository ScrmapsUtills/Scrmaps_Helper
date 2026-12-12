"""Real embedded-browser tests against a loopback fixture, never real accounts.

Set SCRMAPS_QT_TEST=1 to opt in (requires a GUI platform or Qt offscreen).
"""
import os,sys,threading,time,tempfile,json
import unittest
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

FORM='''<!doctype html><meta charset="utf-8"><header><button>로그아웃</button></header>
<h1>Embedded browser test</h1><form><input name="code" minlength="9" maxlength="9"><p id="message"></p><button type="submit">인증 코드 등록</button></form>
<section><p>내 세이브 코드</p><code id="save">AAAAABBBB</code></section>
<script>document.querySelector('form').onsubmit=async e=>{e.preventDefault();
const r=await fetch(location.pathname,{method:'POST',body:document.querySelector('input').value});const d=await r.json();
const m=document.querySelector('#message');if(d.error){m.className='text-red-600';m.textContent=d.error;}
else{m.className='text-emerald-700';m.textContent='제출되었습니다';document.querySelector('#save').textContent=d.save;}};</script>'''
LOGIN='''<!doctype html><meta charset="utf-8"><header><a href="/login">로그인</a></header><h1>Fixture login only</h1><button id="signin" onclick="location.href='/signed-in'">Fake sign in</button>'''


@unittest.skipUnless(os.environ.get('SCRMAPS_QT_TEST')=='1','Enable SCRMAPS_QT_TEST for embedded GUI integration')
class EmbeddedBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
        QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
        cls.app=QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def pump(self,condition,timeout=12):
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            self.app.processEvents();time.sleep(.015)
            if condition():return
        self.fail('Embedded browser condition timed out')

    def setUp(self):
        # GUI fixtures must never contact the real release service.
        self.update_check_patch=patch('desktop.UpdateClient.check',return_value=False)
        self.update_check_patch.start();self.addCleanup(self.update_check_patch.stop)

    def test_two_sessions_and_code_selection(self):
        from desktop import Window
        from worker import Worker
        from embedded_gateway import EmbeddedGateway
        def read(gateway,slug,cancelled):
            return 'ABCDE2345' if gateway is window.gateway else '9G5C4BA5R'
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory,patch('desktop.fetch_maps',return_value=[]),patch.object(Worker,'prepare_reader'),patch.object(Window,'register_hotkeys'),patch.object(EmbeddedGateway,'read_current',read):
            window=Window(Path(directory),'http://127.0.0.1:9',quit_on_close=False)
            try:
                window.set_maps([dict(name='직업키우기 2',slug='class-rpg')])
                self.assertFalse(window.project.isEditable())
                window.project.setCurrentText('직업키우기 2')
                window.set_maps([dict(name='테스트',slug='test'),dict(name='직업키우기 2',slug='class-rpg')])
                self.assertEqual(window.selected(),'class-rpg')
                window.account_mode.setCurrentIndex(1)
                window.fetch_account_codes()
                self.pump(lambda:len(window.account_results)==2)
                self.assertNotEqual(window.browser.profile.persistentStoragePath(),window.second_browser.profile.persistentStoragePath())
                for slot,code in [(0,'ABCDE2345'),(1,'9G5C4BA5R')]:
                    window.choose_account(slot)
                    self.assertEqual(window.current_save,code)
                from unittest.mock import Mock
                window.next_f8_slot=0
                window.typer.backend=Mock();window.typer.backend.describe_target.return_value='StarCraft'
                with patch.object(window.typer,'start',side_effect=[False,True,True]) as start:
                    for _ in range(3):
                        window.hotkey_pressed({'key':'F8','target':(1,2)})
                    self.assertEqual([c.args[0] for c in start.call_args_list],['ABCDE2345','ABCDE2345','9G5C4BA5R'])

                window.account_mode.setCurrentIndex(0)
                self.assertFalse(window.account_results)
                self.assertIsNone(window.current_save)
            finally:
                window.close();self.pump(lambda:window.allow_close,8)

    def test_update_controls_and_ready_event(self):
        from desktop import Window
        from worker import Worker
        from updater import Release
        with tempfile.TemporaryDirectory() as directory,patch('desktop.fetch_maps',return_value=[]),patch.object(Worker,'start'),patch.object(Window,'register_hotkeys'):
            window=Window(Path(directory),'http://127.0.0.1:9',quit_on_close=False);window.show()
            try:
                self.assertTrue(window.auto_update_check.isChecked())
                self.assertFalse(window.install_on_exit.isChecked())
                release=Release('1.5.1','Setup.exe','https://github.com/example','12','a'*64)
                window.update_event({'state':'available','release':release,'text':'새 버전'})
                self.assertFalse(window.update_banner.isHidden());self.assertTrue(window.update_install_button.isEnabled())
                with patch.object(window.updater,'prepare',return_value=True) as prepare:
                    window.install_update();prepare.assert_called_once_with(release)
                self.assertFalse(window.update_install_button.isEnabled())
                window.update_event({'state':'error','text':'오프라인'});self.assertTrue(window.update_install_button.isEnabled())
                with patch('desktop.launch_installer') as launch,patch.object(window,'close') as close:
                    window.update_event({'state':'ready','release':release,'path':str(Path(directory)/'Setup.exe'),'text':'준비됨'})
                    launch.assert_called_once();close.assert_called_once()
                if sys.platform == 'win32':
                    window.update_event({'state':'current','text':'최신'})
                    window.install_on_exit.setChecked(True)
                    with patch.object(window.updater,'prepare',return_value=True) as prepare:
                        window.update_event({'state':'available','release':release,'text':'새 버전'})
                        prepare.assert_called_once_with(release)
                    with patch('desktop.launch_installer') as launch:
                        window.update_event({'state':'ready','release':release,'path':'Setup.exe','text':'준비됨'})
                        launch.assert_not_called()
                        self.assertIsNotNone(window.pending_update)
                window.auto_update_check.setChecked(False)
                self.assertFalse(json.loads((Path(directory)/'settings.json').read_text(encoding='utf-8'))['auto_update_check'])
                window.update_event({'state':'current','text':'최신'});self.assertTrue(window.update_banner.isHidden())
            finally:
                window.close();self.pump(lambda:window.allow_close,6)
            import shiboken6
            shiboken6.delete(window)
            deadline=time.monotonic()+1
            while time.monotonic()<deadline:self.app.processEvents();time.sleep(.02)

    def test_typing_options_resume_progress_and_persistence(self):
        from desktop import Window
        from worker import Worker
        from test_key_sender import FakeKeyboard
        from PySide6.QtCore import Qt
        with tempfile.TemporaryDirectory() as directory,patch('desktop.fetch_maps',return_value=[]),patch.object(Worker,'start'),patch.object(Window,'register_hotkeys'):
            data=Path(directory)
            # Old installations have no typing options: Enter must default off.
            (data/'settings.json').write_text(json.dumps({'nickname':'PlayerA'}),encoding='utf-8')
            window=Window(data,'http://127.0.0.1:9',quit_on_close=False);window.show()
            try:
                self.assertFalse(window.enter_twice.isChecked());self.assertEqual(window.typing_speed.currentData(),'slow')
                window.display_save('ABCDE2345','testmap','PlayerA')
                window.confirmed_prefix.setText('abcde');self.assertIn('2345',window.resume_hint.text())
                window.enter_twice.setChecked(True);window.typing_speed.setCurrentIndex(2)
                keyboard=FakeKeyboard();keyboard.describe_target=lambda _: 'StarCraft fixture';window.typer.backend=keyboard
                with patch.object(window.typer,'start',return_value=True) as start:
                    window.hotkey_pressed({'key':'F8','target':keyboard.target()})
                    start.assert_called_once_with('ABCDE2345',expected_target=keyboard.target(),enter_twice=True,speed='very_slow',confirmed_prefix='abcde')
                window.overlay_option.setChecked(True)
                self.assertTrue(window.typing_overlay.isVisible())
                self.assertTrue(window.typing_overlay.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus)
                payload=dict(text='키 전송 7/9',code='ABCDE2345',sent=7,total=9,enters=0,job_id=window.typer.job_id)
                window.events.put(('typing_progress',payload));window.drain()
                self.assertIn('보낸 앞부분: ABCDE23',window.typing_overlay.text());self.assertIn('남은 코드: 45',window.typing_overlay.text())
                self.assertEqual(window.confirmed_prefix.text(),'abcde')  # Never infer receipt from sent count.
                window.confirmed_prefix.setText('ABDE');self.assertIn('달라요',window.resume_hint.text())
                destination=os.environ.get('SCRMAPS_QT_CAPTURE')
                if destination:
                    path=Path(destination);path.mkdir(parents=True,exist_ok=True)
                    window.confirmed_prefix.setText('ABCDE');self.app.processEvents();window.grab().save(str(path/'typing-options.png'))
                window.display_save('ZQWMD4FFZ','testmap','PlayerA');self.assertEqual(window.confirmed_prefix.text(),'')
                window.events.put(('typing_progress',payload));window.drain();self.assertNotIn('ABCDE23',window.typing_overlay.text())
                window.persist();saved=json.loads((data/'settings.json').read_text(encoding='utf-8'))
                self.assertTrue(saved['typing_enter_twice']);self.assertEqual(saved['typing_speed'],'very_slow');self.assertTrue(saved['typing_overlay'])
                window.clear_code();self.assertIn('먼저',window.resume_hint.text())
            finally:
                window.close();self.pump(lambda:window.allow_close,6)
            second=Window(data,'http://127.0.0.1:9',quit_on_close=False)
            try:
                self.assertTrue(second.enter_twice.isChecked());self.assertEqual(second.typing_speed.currentData(),'very_slow')
                self.assertEqual(second.confirmed_prefix.text(),'')  # Prefix is specific to the current game field.
            finally:
                second.close();self.pump(lambda:second.allow_close,6)
            # Chromium may release profile files after Qt's disposed callback.
            import shiboken6
            shiboken6.delete(window);shiboken6.delete(second)
            deadline=time.monotonic()+1
            while time.monotonic()<deadline:self.app.processEvents();time.sleep(.02)

    def test_review_shows_original_crop_and_observed_candidates_without_submitting(self):
        from desktop import Window
        from recognition import Recognition
        from worker import Worker
        with tempfile.TemporaryDirectory() as directory,patch('desktop.fetch_maps',return_value=[]),patch.object(Worker,'start'):
            window=Window(Path(directory),'http://127.0.0.1:9',quit_on_close=False);window.show()
            try:
                path=Path(__file__).parent/'fixtures'/'ocr-14.png'
                result=Recognition('B8S5Z2G6R',False,.99,['B8S5Z2G6R','B855Z2G6R'],'testmap',(231,133,84,11),'3번째 글자를 확인해 주세요.',[3])
                window.events.put(('recognition',dict(result=result,cfg={'project':'testmap','nickname':'PlayerA'},image_hash='fixture',path=str(path))))
                window.events.put(('stage',dict(phase='review',text=result.message)));window.drain()
                self.app.processEvents()
                self.assertFalse(window.review.isHidden());self.assertFalse(window.ocr_preview.pixmap().isNull())
                self.assertLessEqual(window.ocr_preview.pixmap().width(),680)
                self.assertEqual(window.auth_candidates.count(),2);self.assertFalse(window.auth_candidates.isHidden())
                self.assertEqual(window.auth.text(),'B8S5Z2G6R')
                window.auth_candidates.activated.emit(1)
                self.assertEqual(window.auth.text(),'B855Z2G6R');self.assertFalse(any(c[0]=='submit' for c in list(window.commands.queue)))
            finally:
                window.close();self.pump(lambda:window.browser.disposed,6)

    def test_login_resume_duplicate_guard_and_saved_session(self):
        from desktop import Window
        from PySide6.QtCore import QUrl,QCoreApplication,QEvent
        posts=[];mode={'error':False}
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*_args):pass
            def do_GET(self):
                logged='fixture_session=yes' in self.headers.get('Cookie','')
                self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8')
                if self.path=='/signed-in':
                    self.send_header('Set-Cookie','fixture_session=yes; Path=/; HttpOnly');logged=True
                self.end_headers();self.wfile.write((FORM if logged else LOGIN).encode())
            def do_POST(self):
                value=self.rfile.read(int(self.headers.get('Content-Length','0'))).decode();posts.append(value)
                self.send_response(200);self.send_header('Content-Type','application/json');self.end_headers()
                self.wfile.write(json.dumps({'error':'fixture server rejected'} if mode['error'] else {'save':'9G5C4BA5R'}).encode())
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        base=f'http://127.0.0.1:{server.server_port}'
        with tempfile.TemporaryDirectory() as directory,patch('desktop.fetch_maps',return_value=[]):
            data=Path(directory);window=Window(data,base,quit_on_close=False);window.show()
            def capture(name):
                destination=os.environ.get('SCRMAPS_QT_CAPTURE')
                if destination:
                    path=Path(destination);path.mkdir(parents=True,exist_ok=True);self.app.processEvents();window.grab().save(str(path/(name+'.png')))
            try:
                window.nickname.setText('PlayerA')
                self.pump(lambda:window.browser.login_state is False)
                cfg={'project':'testmap','nickname':'PlayerA','auto':True}
                window.command('submit',{'auth':'ZQWMD4FFZ','cfg':cfg})
                self.pump(lambda:len(window.worker.waiting_login)==1 and window.browser.main.url().path()=='/login')
                self.assertEqual(posts,[])
                self.assertEqual(window.tabs.currentIndex(),1)
                capture('login')
                window.browser.main.page().runJavaScript("document.querySelector('#signin').click()")
                self.pump(lambda:window.code.text()=='9G5C4BA5R',20)
                self.assertEqual(posts,['ZQWMD4FFZ'])
                self.assertEqual(len(window.worker.waiting_login),0)
                capture('saved')
                # Exercise the real queue -> GUI -> sender route while the
                # window is minimized. OS detection/injection is mocked here.
                from test_key_sender import FakeKeyboard
                keyboard=FakeKeyboard();keyboard.describe_target=lambda _: 'StarCraft · fixture'
                window.typer.backend=keyboard;window.showMinimized()
                with patch.object(window.typer,'start',return_value=True) as start:
                    window.events.put(('hotkey',{'key':'F8','target':keyboard.target()}))
                    self.pump(lambda:start.called)
                    start.assert_called_once_with('9G5C4BA5R',expected_target=keyboard.target(),enter_twice=False,speed='slow',confirmed_prefix='')
                    self.assertIn('F8 감지',window.hotkey_status.text())
                with patch.object(window.typer,'stop') as stop:
                    window.events.put(('hotkey',{'key':'F9'}));self.pump(lambda:stop.called)
                    stop.assert_called_once()
                window.current_save=None
                window.events.put(('hotkey',{'key':'F8','target':keyboard.target()}))
                self.pump(lambda:'먼저 발급된 코드' in window.typing_status.text())
                window.current_save='9G5C4BA5R';window.showNormal()
                window.command('submit',{'auth':'ZQWMD4FFZ','cfg':cfg})
                self.pump(lambda:window.commands.empty())
                for _ in range(100):self.app.processEvents();time.sleep(.01)
                self.assertEqual(posts,['ZQWMD4FFZ'])
                mode['error']=True
                window.command('submit',{'auth':'ABCDE2345','cfg':cfg})
                self.pump(lambda:'fixture server rejected' in window.status.text())
                for _ in range(200):self.app.processEvents();time.sleep(.01)
                self.assertEqual(posts,['ZQWMD4FFZ','ABCDE2345'])
                self.assertEqual(len(window.worker.waiting_login),0)
                window.close();self.pump(lambda:window.allow_close)
                for _ in range(40):
                    self.app.processEvents();QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete);time.sleep(.02)
                # ForcePersistentCookies also retains the fixture's session-only
                # cookie, proving that a second app window can reuse its profile.
                mode['error']=False
                second=Window(data,base,quit_on_close=False);second.show()
                try:
                    self.pump(lambda:second.browser.login_state is True)
                    self.assertEqual(posts,['ZQWMD4FFZ','ABCDE2345'])
                finally:
                    second.close();self.pump(lambda:second.allow_close)
                    for _ in range(20):self.app.processEvents();QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete);time.sleep(.02)
            finally:
                if not window.allow_close:
                    window.close();self.pump(lambda:window.allow_close)
                server.shutdown();server.server_close()


if __name__=='__main__':unittest.main()
