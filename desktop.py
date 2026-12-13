from __future__ import annotations
from language import tr, ENGLISH
import copy,json,queue,sys,threading,time
from pathlib import Path
from PySide6.QtCore import Qt,QTimer,QUrl,QLockFile
from PySide6.QtGui import QDesktopServices,QFont,QIcon,QPixmap,QImageReader
from PySide6.QtWidgets import (QApplication,QMainWindow,QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,
 QTabWidget,QComboBox,QLineEdit,QFrame,QFileDialog,QMessageBox,QCheckBox,QPlainTextEdit,QTableWidget,QTableWidgetItem,QHeaderView,QScrollArea)
from core import NewFiles,project_slug,valid_code,valid_save_code,verified_save,write_json,IMAGE_EXTS,APP_VERSION
from paths import ROOT,DATA,default_folder
from worker import Worker
from web_gateway import fetch_maps
from browser_panel import BrowserPanel,BrowserBridge
from embedded_gateway import EmbeddedGateway
from key_sender import CodeTyper,HotkeyMonitor,make_keyboard,typing_options,TYPING_SPEEDS
from theme import STYLE
from updater import UpdateClient,launch_installer

AUTO=tr('자동 인식 · 사진에서 맵 찾기')
DEFAULTS={'dual_accounts':False,'folder':'','project':'','auto_map':True,'nickname':'','auto':True,'auto_submit_policy':1,'recursive':True,'maps':[], 'live_capture':False,'typing_enter_twice':False,'typing_speed':'slow','typing_overlay':False,'auto_update_check':True,'install_on_exit':False}

LEGACY_STYLE='''
QWidget { background:#101722; color:#e9f1fc; font-family:"Malgun Gothic","Noto Sans CJK KR"; font-size:14px; }
QLabel#brand { font-size:28px; font-weight:700; color:#67d5ed; }
QLabel#hint { color:#99aec6; font-size:12px; }
QLabel#phase { font-size:20px; font-weight:700; color:#67d5ed; }
QFrame#card { background:#182332; border:1px solid #27374b; border-radius:10px; }
QFrame#card QLabel { background:transparent; }
QPushButton { background:#243449; border:0; border-radius:6px; padding:11px 18px; }
QPushButton:hover { background:#324b65; }
QPushButton:disabled { color:#668095; background:#1b2939; }
QPushButton#primary { background:#087e99; font-weight:700; padding:13px 24px; }
QPushButton#primary:hover { background:#0999af; }
QLineEdit,QComboBox { background:#202f43; border:1px solid #384c65; border-radius:5px; padding:9px; }
QLineEdit:disabled,QComboBox:disabled { color:#9ab0c8; }
QLineEdit#code { font-family:Consolas; font-size:33px; font-weight:700; padding:15px; }
QTabWidget::pane { border:0; }
QTabBar::tab { padding:12px 22px; color:#9fb3ca; background:#101722; }
QTabBar::tab:selected { color:#67d5ed; background:#1b293b; border-bottom:2px solid #43b9d7; }
QTableWidget,QPlainTextEdit { background:#141f2e; border:1px solid #2c4059; border-radius:5px; }
QHeaderView::section { background:#243449; color:#b3c5dc; padding:9px; border:0; }
QScrollArea { border:0; }
'''


def button(text,callback,primary=False):
    item=QPushButton(text);item.clicked.connect(callback)
    if primary:item.setObjectName('primary')
    return item


def label(text='',name=None):
    item=QLabel(text);item.setWordWrap(True)
    if name:item.setObjectName(name)
    return item


def card(layout):
    frame=QFrame();frame.setObjectName('card');body=QVBoxLayout(frame);body.setContentsMargins(20,18,20,18);body.setSpacing(12);layout.addWidget(frame)
    return frame,body


class Window(QMainWindow):
    def __init__(self,data=DATA,base=None,quit_on_close=True):
        super().__init__()
        self.data=Path(data);self.data.mkdir(parents=True,exist_ok=True)
        self.cfg=copy.deepcopy(DEFAULTS)
        try:
            saved=json.loads((self.data/'settings.json').read_text(encoding='utf-8'))
            self.cfg.update({k:v for k,v in saved.items() if k in DEFAULTS})
            if saved.get('auto_submit_policy')!=1:self.cfg['auto']=True
            self.cfg['auto_submit_policy']=1
        except (OSError,ValueError,TypeError):pass
        if not self.cfg['folder'] or not Path(self.cfg['folder']).is_dir():self.cfg['folder']=default_folder()
        self.events=queue.Queue();self.commands=queue.Queue(maxsize=80);self.closing=threading.Event()
        self.watch_cancel=None;self.pending_cfg=None;self.pending_hash='';self.current_save=None;self.rows=[]
        self.allow_close=False
        self.quit_on_close=quit_on_close
        self.shutdown_started=False
        self.typer=CodeTyper(self.events);self.hotkeys=None
        self.updater=UpdateClient(self.events,self.data,self.closing);self.available_release=None
        self.setWindowTitle('SCRMaps Helper');self.resize(1060,840);self.setMinimumSize(900,720)
        self.setWindowIcon(QIcon(str(ROOT/'assets'/'helper.png')));self.setAcceptDrops(True)
        self.setStyleSheet(STYLE)
        outer=QWidget();body=QVBoxLayout(outer);body.setContentsMargins(28,24,28,24);body.setSpacing(18);self.setCentralWidget(outer)
        header=QHBoxLayout();header.setSpacing(14)
        logo=QLabel();logo.setFixedSize(52,52);logo.setPixmap(QPixmap(str(ROOT/'assets'/'helper.png')).scaled(52,52,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation));header.addWidget(logo)
        brand=QVBoxLayout();brand.setSpacing(3);brand.addWidget(label('SCRMaps Helper','brand'));brand.addWidget(label(tr('스크린샷으로 저장하고, F8로 간편하게 입력하세요.'),'hint'));header.addLayout(brand,1)
        header.addWidget(label('v'+APP_VERSION,'badge'));self.login_button=button(tr('앱에서 로그인'),self.login);header.addWidget(self.login_button);body.addLayout(header)
        self.update_banner=button(tr('새 버전 업데이트'),self.install_update);self.update_banner.hide();body.addWidget(self.update_banner)
        self.tabs=QTabWidget();body.addWidget(self.tabs,1)
        save_page=QWidget();save_layout=QVBoxLayout(save_page);save_layout.setContentsMargins(0,16,0,0);save_layout.setSpacing(14)
        scroll=QScrollArea();self.save_scroll=scroll;scroll.setWidgetResizable(True);scroll.setWidget(save_page);self.tabs.addTab(scroll,tr('자동 저장'))
        choices=QHBoxLayout();choices.setSpacing(16);left=QVBoxLayout();left.addWidget(label(tr('플레이할 맵'),'hint'));self.project=QComboBox();self.project.setMaxVisibleItems(12);left.addWidget(self.project);choices.addLayout(left,3)
        right=QVBoxLayout();right.addWidget(label(tr('게임 닉네임'),'hint'));self.nickname=QLineEdit(self.cfg['nickname']);self.nickname.setPlaceholderText(tr('스타에서 사용하는 닉네임'));right.addWidget(self.nickname);choices.addLayout(right,2);save_layout.addLayout(choices)
        self.set_maps(self.cfg['maps'])
        _,state=card(save_layout)
        steps=QHBoxLayout();steps.setSpacing(10);self.steps=[]
        for title in (tr('01  스크린샷 대기'),tr('02  번호 인식'),tr('03  코드 발급')):
            chip=label(title,'step');steps.addWidget(chip,1);self.steps.append(chip)
        state.addLayout(steps);self.phase=label(tr('스크린샷을 기다릴 준비가 됐어요'),'phase');self.status=label(tr('자동 저장을 시작하고 스타에서 인증번호 화면을 찍어 주세요.'),'hint');state.addWidget(self.phase);state.addWidget(self.status)
        actions=QHBoxLayout();self.watch_button=button(tr('자동 저장 시작'),self.toggle_watch,True);actions.addWidget(self.watch_button);actions.addWidget(button(tr('사진 불러오기'),self.import_image));actions.addStretch();state.addLayout(actions)
        _,result=card(save_layout);self.save_label=label(tr('세이브 코드'),'section');result.addWidget(self.save_label);self.code=QLineEdit();self.code.setReadOnly(True);self.code.setAlignment(Qt.AlignmentFlag.AlignCenter);self.code.setObjectName('code');self.code.setPlaceholderText(tr('발급된 코드가 여기에 표시됩니다'));result.addWidget(self.code)
        actions=QHBoxLayout();self.copy_button=button(tr('코드 복사'),self.copy_code,True);self.typer_button=button(tr('입력 안내'),self.open_typer);self.copy_button.setEnabled(False);self.typer_button.setEnabled(False);actions.addWidget(self.copy_button);actions.addWidget(self.typer_button);actions.addStretch();shortcut_hint = label(tr('F8 입력   ·   F9 중단'), 'badge')
        shortcut_hint.setWordWrap(False)
        actions.addWidget(shortcut_hint);result.addLayout(actions)
        row=QHBoxLayout()
        self.live_capture=QCheckBox(tr('게임 화면 자동 캡처 · 입력 창 감지 (Windows)'))
        self.live_capture.setChecked(self.cfg['live_capture'] is True)
        self.live_capture.setEnabled(sys.platform=='win32')
        result.addWidget(self.live_capture)
        self.live_capture.toggled.connect(self.persist)
        self.enter_twice=QCheckBox(tr('코드 뒤에 Enter 2회 자동 입력'));self.enter_twice.setChecked(self.cfg['typing_enter_twice'] is True);row.addWidget(self.enter_twice)
        row.addWidget(label(tr('입력 속도'),'hint'));self.typing_speed=QComboBox()
        for title,value in [(tr('보통 (글자당 0.10초)'),'normal'),(tr('느리게 (글자당 0.25초)'),'slow'),(tr('아주 느리게 (글자당 0.45초)'),'very_slow')]:self.typing_speed.addItem(title,value)
        self.typing_speed.setCurrentIndex(max(0,self.typing_speed.findData(self.cfg['typing_speed'] if self.cfg['typing_speed'] in TYPING_SPEEDS else 'slow')));row.addWidget(self.typing_speed);result.addLayout(row)
        self.confirmed_prefix=QLineEdit();self.confirmed_prefix.setPlaceholderText(tr('이어 입력: 스타 입력 칸에 실제로 남아 있는 앞부분 (처음부터는 비워 두세요)'));self.confirmed_prefix.setAcceptDrops(False)
        row=QHBoxLayout();row.addWidget(self.confirmed_prefix,1);row.addWidget(button(tr('처음부터'),self.confirmed_prefix.clear));result.addLayout(row)
        self.resume_hint=label(tr('처음부터 입력합니다. 스타 입력 칸을 비운 뒤 F8을 누르세요.'),'hint');result.addWidget(self.resume_hint)
        result.addWidget(label(tr('중간 글자가 빠졌거나 다른 글자가 섞였으면 스타 입력 칸을 지운 뒤 처음부터 입력하세요.'),'hint'))
        self.overlay_option=QCheckBox(tr('게임 위에 전송 진행 표시 (창 모드 / 테두리 없는 창)'));self.overlay_option.setChecked(self.cfg['typing_overlay'] is True);result.addWidget(self.overlay_option)
        self.typing_overlay=QLabel(tr('키 전송 대기'),self,Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowTransparentForInput | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.typing_overlay.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating);self.typing_overlay.setTextFormat(Qt.TextFormat.PlainText)
        self.typing_overlay.setStyleSheet('background:#182332;color:#e9f1fc;padding:12px;border:1px solid #67d5ed;border-radius:6px;font-size:14px;')
        self.overlay_option.toggled.connect(self.toggle_typing_overlay)
        self.enter_twice.toggled.connect(self.persist);self.typing_speed.currentIndexChanged.connect(self.persist)
        self.confirmed_prefix.textChanged.connect(self.update_resume_hint)
        self.typing_status=label(tr('F8로 코드 입력 · F9로 중단. 키 전송 수는 게임에 실제로 입력된 글자 수와 다를 수 있어요.'),'hint');result.addWidget(self.typing_status)
        self.hotkey_status=label(tr('F8/F9 감지 확인 중…'),'hint');result.addWidget(self.hotkey_status)
        _,accounts=card(save_layout)
        self.account_mode=QComboBox()
        self.account_mode.addItems([tr('계정 1개 모드'),tr('계정 2개 모드')])
        self.account_mode.setCurrentIndex(int(self.cfg.get('dual_accounts') is True))
        accounts.addWidget(self.account_mode)
        self.stash_mode=QCheckBox(tr('직업키우기 2 보관함 자동 등록 · 아이템 사진 여러 장 → 보관 후 인증 사진 1장'))
        accounts.addWidget(self.stash_mode)
        self.route_hint=label(tr('두 계정은 자동 저장 시작 시 계정 1부터 묶음별로 번갈아 제출합니다.'),'hint')
        accounts.addWidget(self.route_hint)
        self.session_id=time.monotonic_ns()
        self.stash_mode.toggled.connect(self.changed)
        self.stash_mode.toggled.connect(lambda enabled:self.route_hint.setText(
            tr('아이템 12자리 사진을 먼저 찍고 마지막에 인증 사진 30자리를 찍어 주세요.') if enabled else tr('다음 제출 · 계정 1')))
        self.account_rows=[]
        self.account_results={}
        self.account_request=0
        self.second_browser=None
        self.second_bridge=None
        self.account_kwargs={'base':base} if base else {}
        for slot in range(2):
            row=QWidget()
            controls=QHBoxLayout(row)
            controls.addWidget(button((f'Sign in to account {slot+1}' if ENGLISH else f'계정 {slot+1} 로그인'),lambda checked=False,i=slot:self.account_login(i)))
            status=label(tr('조회 전'))
            controls.addWidget(status,1)
            choose=button(tr('F8 입력에 사용'),lambda checked=False,i=slot:self.choose_account(i))
            controls.addWidget(choose)
            accounts.addWidget(row)
            self.account_rows.append((row,status,choose))
        self.load_accounts=button(tr('최신 코드 불러오기'),self.fetch_account_codes)
        accounts.addWidget(self.load_accounts)
        self.review,review=card(save_layout);self.review_label=label(tr('인식 결과 확인'),'hint');review.addWidget(self.review_label)
        self.ocr_preview=QLabel();self.ocr_preview.setAlignment(Qt.AlignmentFlag.AlignCenter);self.ocr_preview.setMaximumHeight(130);review.addWidget(self.ocr_preview)
        self.auth_candidates=QComboBox();self.auth_candidates.setToolTip(tr('실제로 인식된 후보입니다. 확대 원본과 비교한 뒤 선택하세요.'));self.auth_candidates.activated.connect(lambda index:self.auth.setText(self.auth_candidates.itemText(index)));review.addWidget(self.auth_candidates);self.auth_candidates.hide()
        row=QHBoxLayout();self.auth=QLineEdit();self.auth.setPlaceholderText(tr('인증번호'));self.review_project=QLineEdit();self.review_project.setPlaceholderText(tr('맵 주소'));row.addWidget(self.auth,2);row.addWidget(self.review_project,2);row.addWidget(button(tr('확인 후 제출'),lambda:self.manual_submit(False)));row.addWidget(button(tr('결과 확인 후 재제출'),lambda:self.manual_submit(True)));review.addLayout(row);self.review.hide()
        self.last_image=label(tr('사진을 이 창으로 끌어다 놓아도 인식할 수 있어요. 영역 지정은 필요하지 않습니다.'),'hint');save_layout.addWidget(self.last_image);save_layout.addStretch()
        kwargs={'base':base} if base else {}
        self.browser=BrowserPanel(self.data/'embedded_profile',**kwargs);self.browser.reveal.connect(self.show_browser);self.tabs.addTab(self.browser,tr('SCRMaps · 로그인'))
        history=QWidget();layout=QVBoxLayout(history);layout.addWidget(label(tr('맵·닉네임별 보관 기록')))
        self.table=QTableWidget(0,5);self.table.setHorizontalHeaderLabels([tr('시간'),tr('맵'),tr('닉네임'),tr('세이브 코드'),tr('상태')]);self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch);self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows);self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers);self.table.cellClicked.connect(self.select_history);layout.addWidget(self.table,1);layout.addWidget(button(tr('선택한 코드 보기'),lambda:self.tabs.setCurrentIndex(0)));self.tabs.addTab(history,tr('보관 기록'))
        self.table.setAlternatingRowColors(True);self.table.verticalHeader().hide();self.table.verticalHeader().setDefaultSectionSize(42);self.table.setShowGrid(False)
        settings=QWidget();layout=QVBoxLayout(settings)
        language_row = QHBoxLayout()
        language_row.addWidget(label("Language / 언어"))
        self.language_choice = QComboBox()
        self.language_choice.addItem("한국어", "ko")
        self.language_choice.addItem("English", "en")
        self.language_choice.setCurrentIndex(int(ENGLISH))
        self.language_choice.currentIndexChanged.connect(self.save_language)
        language_row.addWidget(self.language_choice)
        language_row.addWidget(label("Restart Helper to apply · 재실행 후 적용", "hint"))
        language_row.addStretch()
        layout.addLayout(language_row)
        layout.addWidget(label(tr('스크린샷 저장 폴더')));row=QHBoxLayout();self.folder=QLineEdit(self.cfg['folder']);row.addWidget(self.folder,1);self.folder_button=button(tr('변경'),self.choose_folder);row.addWidget(self.folder_button);layout.addLayout(row)
        self.auto=QCheckBox(tr('사진에서 읽은 번호를 확인 없이 바로 제출'));self.auto.setChecked(self.cfg['auto']);layout.addWidget(self.auto)
        self.recursive=QCheckBox(tr('스크린샷 하위 폴더도 확인'));self.recursive.setChecked(self.cfg['recursive']);layout.addWidget(self.recursive)
        layout.addWidget(label(tr('로그인 전 번호는 기다렸다가 로그인 완료 후 자동 처리합니다. 전송 후 결과가 불확실한 번호는 반복 제출하지 않습니다.'),'hint'))
        layout.addWidget(label(tr('이 버전에서는 앱 안에서 최초 한 번 로그인하세요. 일반 크롬·엣지 로그인은 자동으로 가져오지 않습니다.'),'hint'))
        row=QHBoxLayout();row.addWidget(button(tr('맵 목록 새로고침'),self.refresh_maps));row.addWidget(button(tr('기록 폴더 열기'),lambda:QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.data)))));row.addStretch();layout.addLayout(row)
        layout.addWidget(button(tr('키 입력 권한 확인'),self.keyboard_permissions))
        self.auto_update_check=QCheckBox(tr('프로그램 시작 시 새 버전 자동 확인'));self.auto_update_check.setChecked(self.cfg['auto_update_check'] is not False);layout.addWidget(self.auto_update_check)
        self.install_on_exit = QCheckBox(tr('새 버전 자동 다운로드 후 프로그램 종료 시 설치'))
        self.install_on_exit.setVisible(sys.platform == 'win32')
        self.install_on_exit.setChecked(sys.platform == 'win32' and self.cfg['install_on_exit'] is True)
        self.install_on_exit.setEnabled(self.auto_update_check.isChecked())
        self.auto_update_check.toggled.connect(self.install_on_exit.setEnabled)
        self.install_on_exit.toggled.connect(self.persist)
        self.install_on_exit.toggled.connect(self.prepare_automatic_update)
        self.auto_update_check.toggled.connect(self.prepare_automatic_update)
        layout.addWidget(self.install_on_exit)
        self.pending_update = None
        self.background_update = False
        self.update_status=label(tr('현재 버전 ')+APP_VERSION+tr(' · GitHub 정식 배포본에서 업데이트를 확인합니다.'),'hint');layout.addWidget(self.update_status)
        row=QHBoxLayout();self.update_check_button=button(tr('업데이트 확인'),self.check_updates);row.addWidget(self.update_check_button)
        self.update_install_button=button(tr('업데이트 설치 및 재시작'),self.install_update);self.update_install_button.setEnabled(False);row.addWidget(self.update_install_button);row.addStretch();layout.addLayout(row)
        layout.addWidget(label(tr('새 버전은 알림 후 직접 설치합니다. 설치 버튼을 누르면 다운로드·검증 후 Helper를 종료하고 설치한 뒤 다시 실행합니다.'),'hint'))
        self.auto_update_check.toggled.connect(self.persist)
        layout.addWidget(label('Helper '+APP_VERSION+tr(' · OCR과 내장 브라우저가 설치 파일에 포함됩니다.'),'hint'))
        self.logs=QPlainTextEdit();self.logs.setReadOnly(True);self.logs.setMaximumBlockCount(500);self.logs.setMinimumHeight(160);layout.addWidget(self.logs,1)
        self.settings_scroll=QScrollArea();self.settings_scroll.setWidgetResizable(True);self.settings_scroll.setWidget(settings);self.tabs.addTab(self.settings_scroll,tr('설정'))
        self.config_widgets=[self.stash_mode,self.account_mode,self.project,self.nickname,self.folder,self.folder_button,self.auto,self.recursive]
        for widget in (self.nickname,self.folder,self.code,self.auth,self.review_project,self.project):widget.setAcceptDrops(False)
        self.project.currentIndexChanged.connect(self.changed);self.nickname.textChanged.connect(self.changed)
        self.bridge=BrowserBridge(self.browser);self.gateway=EmbeddedGateway(self.bridge,self.closing,**kwargs)
        self.worker=Worker(self.events,self.commands,self.closing,self.gateway,self.cfg['nickname'])
        # Give the worker a user-data path without changing the application's
        # storage global in tests or embedding private browser data in exports.
        self.worker.data_path=self.data
        self.worker.start()
        self.command('warmup')
        self.timer=QTimer(self);self.timer.timeout.connect(self.drain);self.timer.start(50)
        self.log(tr('내장 브라우저로 로그인과 코드 발급을 처리합니다. 로그인 대기는 자동으로 이어집니다.'))
        if sys.platform in {'win32','darwin'}:QTimer.singleShot(0,self.register_hotkeys)
        else:self.hotkey_status.setText(tr('이 운영체제의 자동 입력은 지원하지 않습니다.'))
        self.account_mode.currentIndexChanged.connect(self.account_mode_changed)
        self.reset_account_results()
        self.refresh_maps()
        self.toggle_typing_overlay()
        QTimer.singleShot(3000,lambda:self.check_updates() if not self.closing.is_set() and self.auto_update_check.isChecked() else None)
        self.browser.load_started=True
        QTimer.singleShot(0,lambda:self.browser.main.load(QUrl(self.browser.base+'/')) if not self.closing.is_set() else None)

    def second_account(self):
        if self.second_browser is None:
            self.second_browser=BrowserPanel(self.data/'embedded_profile_2',profile_name='SCRMapsEmbedded2',**self.account_kwargs)
            self.tabs.addTab(self.second_browser,tr('계정 2 · 로그인'))
            self.second_browser.reveal.connect(lambda:self.tabs.setCurrentWidget(self.second_browser))
            self.second_bridge=BrowserBridge(self.second_browser)
            self.worker.second_gateway=EmbeddedGateway(self.second_bridge,self.closing,**self.account_kwargs)
        return self.second_browser

    def account_login(self,slot):
        browser=self.second_account() if slot else self.browser
        self.tabs.setCurrentWidget(browser)
        browser.login()

    def reset_account_results(self):
        self.account_request+=1
        self.next_f8_slot=0
        self.account_results.clear()
        dual=self.account_mode.currentIndex()==1
        for slot,(row,status,choose) in enumerate(self.account_rows):
            row.setVisible(slot==0 or dual)
            status.setText(tr('조회 전'))
            choose.setEnabled(False)
        self.load_accounts.setEnabled(True)
        self.load_accounts.setText(tr('두 계정 최신 코드 불러오기') if dual else tr('최신 코드 불러오기'))

    def account_mode_changed(self):
        self.session_id=time.monotonic_ns()
        self.pending_cfg=None
        self.clear_code()
        self.reset_account_results()
        if self.second_browser:
            self.tabs.setTabVisible(self.tabs.indexOf(self.second_browser),self.account_mode.currentIndex()==1)
        self.cfg['dual_accounts']=self.account_mode.currentIndex()==1
        self.persist()

    def fetch_account_codes(self):
        try:
            slug=self.selected()
            if not slug:raise ValueError(tr('조회할 맵을 먼저 선택해 주세요.'))
        except ValueError as exc:
            self.account_rows[0][1].setText(str(exc))
            return
        self.clear_code()
        self.reset_account_results()
        count=self.account_mode.currentIndex()+1
        if count==2:self.second_account()
        for _,status,_ in self.account_rows[:count]:status.setText(tr('사이트 조회 중…'))
        try:self.commands.put_nowait(('account_codes',(self.account_request,slug,count)))
        except queue.Full:
            self.reset_account_results()
            self.account_rows[0][1].setText(tr('작업이 많아요. 잠시 뒤 다시 눌러 주세요.'))
            return
        self.load_accounts.setEnabled(False)

    def account_result(self,p):
        if p['request']!=self.account_request:return
        slot=p['slot']
        _,status,choose=self.account_rows[slot]
        status.setText(p['text'])
        if p.get('code'):
            self.account_results[slot]=(p['code'],p['project'])
            choose.setEnabled(True)
            if self.account_mode.currentIndex()==0:self.choose_account(slot)
        if p['last']:self.load_accounts.setEnabled(True)

    def choose_account(self,slot):
        if slot in self.account_results:
            code,project=self.account_results[slot]
            self.next_f8_slot=slot
            self.display_save(code,project,(f'Account {slot+1}' if ENGLISH else f'계정 {slot+1}'),source='existing')

    def command(self,name,payload=None):
        try:self.commands.put_nowait((name,payload))
        except queue.Full:self.events.put(('log',{'text':tr('작업이 쌓여 있어요. 잠시 기다려 주세요.')}))

    def log(self,text):self.logs.appendPlainText(time.strftime('%H:%M:%S  ')+text)
    def selected(self):
        return self.project.currentData() or ''

    def config(self):
        cfg=copy.deepcopy(self.cfg);slug=self.selected();nick=self.nickname.text().strip()
        if not nick:raise ValueError(tr('게임 닉네임을 입력해 주세요.'))
        if self.account_mode.currentIndex()==1:self.second_account()
        if self.stash_mode.isChecked():
            if slug and slug!='class-rpg':raise ValueError(tr('보관함은 직업키우기 2를 선택해 주세요.'))
            slug='class-rpg'
        cfg.update(session=self.session_id,stash=self.stash_mode.isChecked(),dual_accounts=self.account_mode.currentIndex()==1,project=slug,auto_map=not bool(slug),nickname=nick,folder=self.folder.text().strip(),auto=self.auto.isChecked(),recursive=self.recursive.isChecked())
        return cfg

    def save_language(self):
        try:
            (self.data / "ui-language.txt").write_text(self.language_choice.currentData(), encoding="utf-8")
        except OSError as exc:
            self.language_choice.blockSignals(True)
            self.language_choice.setCurrentIndex(int(ENGLISH))
            self.language_choice.blockSignals(False)
            QMessageBox.warning(self, "Language / 언어", str(exc))

    def persist(self):
        self.cfg.update(folder=self.folder.text().strip(),nickname=self.nickname.text().strip(),auto=self.auto.isChecked(),recursive=self.recursive.isChecked())
        self.cfg.update(live_capture=self.live_capture.isChecked(),typing_enter_twice=self.enter_twice.isChecked(),typing_speed=self.typing_speed.currentData(),typing_overlay=self.overlay_option.isChecked())
        self.cfg['install_on_exit'] = self.install_on_exit.isChecked()
        self.cfg['auto_update_check']=self.auto_update_check.isChecked()
        try:self.cfg.update(project=self.selected(),auto_map=not bool(self.selected()))
        except ValueError:pass
        write_json(self.data/'settings.json',self.cfg)

    def changed(self,*_args):
        self.session_id=time.monotonic_ns()
        self.reset_account_results()
        self.pending_cfg=None;self.pending_hash='';self.auth.clear();self.review.hide();self.clear_code()
        self.command('account',self.nickname.text())

    def set_maps(self,maps):
        current = self.selected()
        if not self.project.count() and not self.cfg['auto_map']:
            try:
                current = project_slug(self.cfg['project'])
            except (ValueError, AttributeError):
                current = ''
        games = {}
        for item in maps or []:
            try:
                slug = project_slug(item['slug'])
                name = item['name'].strip()
            except (KeyError, ValueError, TypeError, AttributeError):
                continue
            if name:
                games[slug] = name
        if not games and self.project.count():
            return
        self.project.blockSignals(True)
        self.project.clear()
        self.project.addItem(AUTO, '')
        for slug, name in games.items():
            self.project.addItem(name, slug)
        if current and current not in games:
            self.project.addItem(tr('기존 선택 · ') + current, current)
        self.project.setCurrentIndex(self.project.findData(current))
        self.project.blockSignals(False)
        self.cfg['maps'] = [dict(slug=slug, name=name) for slug, name in games.items()]

    def refresh_maps(self):
        def run():
            try:self.events.put(('maps',{'maps':fetch_maps()}))
            except Exception:self.events.put(('log',{'text':tr('맵 목록을 불러오지 못했어요. 사진에서 맵 주소를 찾는 기능은 사용할 수 있어요.')}))
        threading.Thread(target=run,daemon=True).start()

    def clear_code(self):
        self.typer.stop()
        self.typer.job_id+=1
        self.current_save=None;self.code.clear();self.copy_button.setEnabled(False);self.typer_button.setEnabled(False)
        self.confirmed_prefix.clear();self.update_resume_hint();self.typing_overlay.setText(tr('코드를 선택해 주세요.\n표시는 키 전송 기준입니다. 게임 반영은 직접 확인하세요.'));self.typing_overlay.adjustSize()

    def stage(self,phase,text):
        names={'ready':tr('준비'),'watching':tr('스크린샷 대기 중'),'reading':tr('사진을 읽고 있어요'),'submitting':tr('세이브 코드를 가져오는 중'),'login':tr('로그인 대기 · 완료 후 자동 처리'),'review':tr('확인이 필요해요'),'done':tr('저장이 완료됐어요'),'stopped':tr('자동 저장 중지')}
        self.phase.setText(names.get(phase,tr('준비')));self.status.setText(text);self.review.setVisible(phase=='review')
        if phase=='review':QTimer.singleShot(0,lambda:self.save_scroll.ensureWidgetVisible(self.review))
        active={'ready':0,'watching':0,'reading':1,'submitting':2,'done':2}.get(phase,-1)
        for index,chip in enumerate(self.steps):
            chip.setProperty('active',index==active);chip.style().unpolish(chip);chip.style().polish(chip)

    def show_browser(self):self.tabs.setCurrentIndex(1)
    def login(self):
        try:self.command('login',{'project':self.selected()});self.show_browser()
        except ValueError as exc:QMessageBox.information(self,tr('맵 확인'),str(exc))

    def choose_folder(self):
        path=QFileDialog.getExistingDirectory(self,tr('스타크래프트 스크린샷 폴더'),self.folder.text())
        if path:self.folder.setText(path);self.persist()

    def toggle_watch(self):
        if self.watch_cancel:
            self.watch_cancel.set();self.watch_cancel=None;self.watch_button.setText(tr('자동 저장 시작'))
            for widget in self.config_widgets:widget.setEnabled(True)
            self.stage('stopped',tr('새 사진 감지를 중지했어요. 이미 보낸 요청은 결과를 확인합니다.'));return
        try:
            cfg=self.config()
            if not cfg['folder'] or not Path(cfg['folder']).is_dir():
                self.tabs.setCurrentIndex(3);raise ValueError(tr('설정에서 스크린샷 폴더를 한 번 선택해 주세요.'))
            watch=NewFiles(Path(cfg['folder']),cfg['recursive']);self.persist()
        except Exception as exc:QMessageBox.information(self,tr('설정 확인'),str(exc));return
        self.session_id=time.monotonic_ns()
        cfg['session']=self.session_id
        self.pending_cfg=None
        self.clear_code()
        self.reset_account_results()
        self.route_hint.setText(tr('다음 제출 · 계정 1'))
        cancel=threading.Event();self.watch_cancel=cancel
        self.watch_button.setText(tr('자동 저장 중지'))
        for widget in self.config_widgets:widget.setEnabled(False)
        self.stage('watching',tr('아이템 사진을 모두 찍고 보관 후 받은 인증 사진을 마지막에 찍어 주세요.') if cfg['stash'] else tr('스타에서 인증번호 화면을 띄우고 스크린샷 키만 눌러 주세요.'))
        def run():
            while not cancel.wait(.25) and not self.closing.is_set():
                try:
                    for job in watch.poll():self.command('image',{'path':job.path,'cfg':copy.deepcopy(cfg),'cancel':cancel})
                except Exception as exc:self.events.put(('log',{'text':str(exc)}));return
        threading.Thread(target=run,daemon=True).start()
        if sys.platform=='win32' and self.live_capture.isChecked():
            from live_capture import monitor
            threading.Thread(target=monitor,args=(self,cfg,cancel),daemon=True).start()

    def import_image(self):
        try:cfg=self.config()
        except ValueError as exc:QMessageBox.information(self,tr('닉네임'),str(exc));return
        path,_=QFileDialog.getOpenFileName(self,tr('인증번호 스크린샷'),'',tr('이미지 (*.png *.jpg *.jpeg *.bmp *.pcx *.tga *.webp)'))
        if path:self.persist();self.command('image',{'path':Path(path),'cfg':cfg,'cancel':threading.Event()})

    def drop_path(self,mime):
        if not mime.hasUrls() or len(mime.urls())!=1:return None
        url=mime.urls()[0]
        if not url.isLocalFile():return None
        path=Path(url.toLocalFile())
        return path if path.is_file() and path.suffix.lower() in IMAGE_EXTS else None

    def dragEnterEvent(self,event):
        if self.drop_path(event.mimeData()):event.acceptProposedAction()
        else:event.ignore()

    def dropEvent(self,event):
        path=self.drop_path(event.mimeData())
        if not path:event.ignore();return
        try:cfg=self.config()
        except ValueError as exc:QMessageBox.information(self,tr('닉네임'),str(exc));event.ignore();return
        self.persist();self.command('image',{'path':path,'cfg':cfg,'cancel':threading.Event()});event.acceptProposedAction()

    def manual_submit(self,retry):
        try:
            auth=valid_code(self.auth.text());cfg=copy.deepcopy(self.pending_cfg) if self.pending_cfg else self.config()
            cfg['project']=project_slug(self.review_project.text() or cfg.get('project') or self.selected())
            if retry and QMessageBox.question(self,tr('전송 결과 확인'),tr('SCRMaps 탭에서 이전 요청 결과를 확인했나요?\n이미 전송됐을 수 있는 번호를 다시 제출합니다.'))!=QMessageBox.StandardButton.Yes:return
            if cfg.get('session',self.session_id)!=self.session_id:raise ValueError(tr('저장 세션이 바뀌었어요. 사진을 다시 선택해 주세요.'))
            self.clear_code();self.command('submit',{'auth':auth,'cfg':cfg,'image_hash':self.pending_hash,'retry':retry})
        except ValueError as exc:QMessageBox.information(self,tr('번호 확인'),str(exc))

    def display_save(self,code,project,nickname,source='issued'):
        code=valid_save_code(code,project)
        self.typer.stop()
        self.typer.job_id+=1
        title=tr('사이트에 보관된 세이브 코드') if source=='existing' else tr('발급된 세이브 코드')
        self.save_project=project_slug(project)
        self.current_save=code;self.code.setText(code);self.save_label.setText(f'{title} · /{project} · {nickname}')
        self.confirmed_prefix.clear();self.update_resume_hint();self.typing_overlay.setText(tr('키 전송 대기 · F8 입력 / F9 중단\n')+code+tr('\n표시는 키 전송 기준입니다. 게임 반영은 직접 확인하세요.'));self.typing_overlay.adjustSize()
        self.code.setToolTip(code)
        self.copy_button.setEnabled(True);self.typer_button.setEnabled(True);self.stage('done',tr('사이트의 최근 코드를 읽었어요.') if source=='existing' else tr('발급된 코드를 보관했어요. 다음 스크린샷도 계속 처리합니다.'));self.tabs.setCurrentIndex(0)

    def copy_code(self):
        if self.current_save:
            QApplication.clipboard().setText(self.current_save);self.copy_button.setText(tr('복사했어요'))
            QTimer.singleShot(1300,lambda:self.copy_button.setText(tr('코드 복사')))

    def open_typer(self):
        text=tr('스타 입력 칸을 열고 한/영을 영문으로 바꾼 뒤 F8을 누르세요. Enter 2회는 체크한 경우에만 입력합니다. F9로 중단 후, 스타에 실제로 남은 앞부분을 위 칸에 적으면 나머지만 이어 입력합니다. 전송 수로는 렉이나 실제 입력 여부를 알 수 없어요.')
        if sys.platform=='darwin':text+=tr(' 맥에서 F8이 미디어 키라면 Fn(지구본)+F8을 누르세요.')
        self.typing_status.setText(text)

    def update_resume_hint(self):
        if not self.current_save:
            self.resume_hint.setText(tr('먼저 발급된 코드나 보관 기록의 코드를 선택해 주세요.'));return
        try:
            code,index=typing_options(self.current_save,self.confirmed_prefix.text())
            self.resume_hint.setText((tr('확인한 앞부분 %s자 · F8로 나머지 입력: %s') % (index,code[index:] or tr('(없음 · Enter 옵션만 적용)'))) if index else tr('처음부터 입력합니다. 스타 입력 칸을 비운 뒤 F8을 누르세요.'))
        except ValueError as exc:self.resume_hint.setText(str(exc))

    def toggle_typing_overlay(self,*_args):
        if self.overlay_option.isChecked():
            self.typing_overlay.adjustSize()
            screen=self.screen().availableGeometry()
            self.typing_overlay.move(screen.x()+20,screen.y()+20);self.typing_overlay.show()
        else:self.typing_overlay.hide()
        self.persist()

    def register_hotkeys(self):
        if self.closing.is_set():return
        try:
            keyboard=make_keyboard();self.typer.backend=keyboard
            self.hotkeys=HotkeyMonitor(self.events,keyboard);self.hotkeys.start()
        except OSError as exc:self.hotkey_status.setText(str(exc));self.log(str(exc))

    def keyboard_permissions(self):
        if self.typer.backend is None:
            self.register_hotkeys()
        if self.typer.backend is None:return
        text=self.typer.backend.request_permissions()
        if sys.platform=='win32':text=tr('F8/F9 감지 중입니다. 스타와 Helper를 같은 일반 권한으로 실행하세요. F8을 누르면 감지 시각이 표시됩니다.')
        self.hotkey_status.setText(text or tr('키보드 권한이 준비됐어요. 맥에서는 필요하면 Fn+F8을 사용하세요.'))
        self.log(self.hotkey_status.text())

    def check_updates(self):
        if self.updater.check():
            self.update_status.setText(tr('새 버전 확인 중…'));self.update_check_button.setEnabled(False);self.update_install_button.setEnabled(False);self.update_banner.setEnabled(False)

    def prepare_automatic_update(self):
        if (self.auto_update_check.isChecked() and self.install_on_exit.isChecked()
                and self.available_release and not self.pending_update and self.update_install_button.isEnabled()):
            self.background_update = True
            self.install_update()

    def install_update(self):
        if self.pending_update:
            self.background_update = False
            self.update_event(self.pending_update)
            return
        if self.available_release and self.updater.prepare(self.available_release):
            self.update_status.setText(tr('업데이트 다운로드를 시작합니다.'));self.update_install_button.setEnabled(False);self.update_check_button.setEnabled(False);self.update_banner.setEnabled(False)
        else:
            self.background_update = False

    def update_event(self,p):
        self.update_status.setText(p['text'])
        state=p['state']
        if state in {'available', 'current'}:
            self.pending_update = None
        if state == 'error':
            self.background_update = False
        if state=='available':
            self.available_release=p['release'];self.update_banner.setText(tr('새 버전 ')+self.available_release.version+tr(' · 업데이트 설치 및 재시작'));self.update_banner.show()
        elif state=='current':self.available_release=None;self.update_banner.hide()
        if state in {'available','current','error'}:
            self.update_check_button.setEnabled(True);self.update_install_button.setEnabled(self.available_release is not None);self.update_banner.setEnabled(True);self.log(p['text'])
        if state == 'available':
            self.prepare_automatic_update()
        elif state == 'downloading':
            self.update_banner.setText(p['text'])
        elif state == 'error' and self.available_release:
            self.update_banner.setText(tr('업데이트 재시도 · ') + self.available_release.version)
        if state=='ready':
            if self.background_update:
                self.background_update = False
                self.pending_update = p
                self.update_status.setText(tr('다운로드 완료 · 종료 시 자동 설치 옵션을 켜 두면 종료할 때 설치합니다.'))
                self.update_banner.setText(tr('새 버전 준비 완료 · 지금 설치 및 재시작'))
                self.update_install_button.setEnabled(True)
                self.update_banner.setEnabled(True)
                return
            try:
                # Save before starting the helper so the shutdown is reviewable and recoverable.
                self.persist()
                launch_installer(Path(p['path']),p['release'],self.data)
                self.pending_update = None
                self.close()
            except (OSError,ValueError) as exc:
                self.update_event({'state':'error','text':str(exc)})

    def hotkey_pressed(self,payload):
        if self.closing.is_set():return
        key=payload['key'];text=time.strftime('%H:%M:%S')+' · '+key+tr(' 감지')
        self.hotkey_status.setText(text);self.log(text)
        if key=='F9':self.typer.stop();return
        try:
            keyboard=self.typer.backend
            self.log(tr('입력 대상: ')+keyboard.describe_target(payload['target']))
        except OSError as exc:self.typing_status.setText(str(exc));self.log(str(exc));return
        if self.account_mode.currentIndex()==1 and self.account_results:
            slot=self.next_f8_slot
            if slot not in self.account_results:
                self.typing_status.setText((f'Waiting for account {slot+1}.' if ENGLISH else f'계정 {slot+1} 코드를 기다리는 중입니다.'))
                return
            code,slug=self.account_results[slot]
            if self.typer.thread and self.typer.thread.is_alive():return
            prefix=self.confirmed_prefix.text() if code==self.current_save else ''
            if self.typer.start(code,expected_target=payload['target'],enter_twice=self.enter_twice.isChecked(),speed=self.typing_speed.currentData(),confirmed_prefix=prefix):
                self.current_save=code
                self.code.setText(code)
                self.save_label.setText((f'Account {slot+1} · /{slug}' if ENGLISH else f'계정 {slot+1} · /{slug}'))
                self.confirmed_prefix.clear()
                self.next_f8_slot=1-slot
            return
        if self.current_save:self.typer.start(self.current_save,expected_target=payload['target'],enter_twice=self.enter_twice.isChecked(),speed=self.typing_speed.currentData(),confirmed_prefix=self.confirmed_prefix.text())
        else:
            text=tr('F8 감지됨 · 먼저 발급된 코드나 보관 기록의 코드를 선택해 주세요.')
            self.typing_status.setText(text);self.log(text)

    def select_history(self,row,_column):
        if not 0<=row<len(self.rows):return
        self.ocr_preview.clear();self.auth_candidates.clear();self.auth_candidates.hide()
        item=self.rows[row]
        if (self.account_mode.currentIndex()==1 or item['nickname'].endswith((' · 계정 1',' · 계정 2'))) and not verified_save(item):
            self.stage('review',tr('두 계정 기록은 해당 계정으로 로그인한 뒤 원본 인증 사진을 다시 불러오세요.'))
            return
        self.auth.setText(item['auth']);self.review_project.setText(item['project']);self.pending_hash=item['image_hash'];self.pending_cfg={'project':item['project'],'nickname':item['nickname']}
        if verified_save(item):self.display_save(item['save'],item['project'],item['nickname'],source='existing' if item['status']=='recovered' else 'issued')
        elif item['status'] in {'ok','recovered','check','submitting'}:
            self.clear_code();self.pending_cfg['auto']=True
            self.command('submit',{'auth':item['auth'],'cfg':self.pending_cfg,'image_hash':item['image_hash']})
        elif item['status'] in {'login','recover_login'}:self.stage('login',tr('로그인이 끝나면 이 번호를 자동으로 처리해요.'));self.show_browser()
        else:self.clear_code();self.stage('review',item['detail'] or tr('사이트의 이전 처리 결과를 확인해 주세요.'))

    def drain(self):
        try:
            while True:
                kind,p=self.events.get_nowait()
                if kind=='log':self.log(p['text'])
                elif kind=='route_hint':
                    if p['session']==self.session_id:self.route_hint.setText(p['text'])
                elif kind in {'route_pending','routed_save'}:
                    if p.get('session')!=self.session_id:continue
                    if self.account_mode.currentIndex()!=1 or self.nickname.text().strip()!=p['owner'] or self.selected() not in ('',p['project']):continue
                    slot=p['slot']
                    if any(project!=p['project'] for _,project in self.account_results.values()):
                        self.reset_account_results()
                    if kind=='route_pending':
                        self.account_results.pop(slot,None)
                        self.account_rows[slot][1].setText(tr('인증 처리 중'))
                        self.account_rows[slot][2].setEnabled(False)
                        continue
                    self.account_results[slot]=(p['code'],p['project'])
                    _,status,choose=self.account_rows[slot]
                    status.setText(p['code'])
                    choose.setEnabled(True)
                    self.stage('done',(f"Account {slot+1} is ready." if ENGLISH else f"계정 {slot+1} 코드가 준비됐어요."))
                elif kind=='account_code':self.account_result(p)
                elif kind=='update':self.update_event(p)
                elif kind=='live_prompt':
                    if (self.account_mode.currentIndex()==0 and self.watch_cancel is p['session'] and self.live_capture.isChecked()
                            and self.current_save and len(self.current_save)==p['total']
                            and getattr(self,'save_project','')=='class-rpg'):
                        self.typer.start(self.current_save,expected_target=p['target'],
                            enter_twice=self.enter_twice.isChecked(),speed=self.typing_speed.currentData(),
                            progress_reader=p['reader'])
                elif kind=='hotkey':self.hotkey_pressed(p)
                elif kind=='hotkey_state':self.hotkey_status.setText(p['text']);self.log(p['text'])
                elif kind in {'typing','typing_progress'}:
                    if 'code' in p and (p['code']!=self.current_save or p.get('job_id')!=self.typer.job_id):continue
                    self.typing_status.setText(p['text'])
                    if kind=='typing':self.log(p['text'])
                    if 'sent' in p:
                        index=p['sent'];code=p['code']
                        self.typing_overlay.setText(p['text']+tr('\n보낸 앞부분: ')+(code[:index] or tr('(없음)'))+tr('\n남은 코드: ')+(code[index:] or tr('(없음)'))+tr('\n표시는 키 전송 기준입니다. 게임 반영은 직접 확인하세요.'))
                        self.typing_overlay.adjustSize()
                elif kind=='stage':self.stage(p['phase'],p['text'])
                elif kind=='connection':self.login_button.setText(tr('로그인됨 · SCRMaps') if p['connected'] is True else tr('앱에서 로그인') if p['connected'] is False else tr('SCRMaps 열기'))
                elif kind=='browser':self.show_browser()
                elif kind=='maps':self.set_maps(p['maps']);self.persist()
                elif kind=='recognition':
                    result=p['result'];self.clear_code();self.pending_cfg=p['cfg'];self.pending_hash=p['image_hash'];self.auth.setText(result.code);self.review_project.setText(p['cfg'].get('project',''));self.review_label.setText(result.message or tr('번호와 맵을 확인해 주세요.'));self.last_image.setText((f"Latest: {Path(p['path']).name} · Code: {result.code or 'check'} · Map: {result.project or 'check'}" if ENGLISH else f"최근 사진: {Path(p['path']).name} · 번호: {result.code or '확인 필요'} · 맵: {result.project or '확인 필요'}"))
                    self.ocr_preview.clear();self.auth_candidates.clear();self.auth_candidates.addItems(result.alternatives);self.auth_candidates.setVisible(len(result.alternatives)>1)
                    if result.box:
                        image_reader=QImageReader(p['path']);image_reader.setAutoTransform(True);image=QPixmap.fromImage(image_reader.read())
                        if not image.isNull():
                            x,y,w,h=result.box;crop=image.copy(max(0,x-4),max(0,y-4),w+8,h+8)
                            self.ocr_preview.setPixmap(crop.scaled(680,120,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.FastTransformation))
                elif kind=='pending':self.pending_cfg=p['cfg'];self.pending_hash=p['image_hash'];self.auth.setText(p['auth']);self.review_project.setText(p['cfg'].get('project',''))
                elif kind=='save':self.display_save(**p)
                elif kind=='history':
                    self.rows=p['rows'];self.table.setRowCount(len(self.rows));names={'ok':tr('발급 완료'),'recovered':tr('사이트 코드 복구'),'recover_login':tr('코드 복구 · 로그인 대기'),'login':tr('로그인 대기'),'check':tr('결과 확인'),'submitting':tr('처리 확인'),'paused':tr('중지됨')}
                    for i,item in enumerate(self.rows):
                        for j,key in enumerate(['created','project','nickname','save','status']):
                            value=names.get(item[key],item[key]) if key=='status' else item[key]
                            if ENGLISH and key == 'nickname' and value.endswith((' · 계정 1', ' · 계정 2')):
                                value = value.rsplit(' · ', 1)[0] + ' · Account ' + value[-1]
                            if item['status'] in {'ok','recovered'} and not verified_save(item):
                                if key=='save':value=tr('사이트에서 다시 확인')
                                elif key=='status':value=tr('이전 버전 코드 · 재확인')
                            self.table.setItem(i,j,QTableWidgetItem(value))
                elif kind=='fatal':QMessageBox.critical(self,tr('프로그램 오류'),p['text'])
        except queue.Empty:pass

    def closeEvent(self,event):
        if self.allow_close:event.accept();return
        event.ignore()
        if self.shutdown_started:return
        if self.pending_update and self.auto_update_check.isChecked() and self.install_on_exit.isChecked():
            update = self.pending_update
            self.pending_update = None
            try:
                launch_installer(Path(update['path']), update['release'], self.data, restart=False)
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, tr('자동 업데이트 실패'), str(exc))
        self.shutdown_started=True
        self.typing_overlay.hide()
        self.closing.set();self.timer.stop()
        try:self.persist()
        except OSError as exc:self.log(tr('설정 저장 오류: ')+str(exc))
        if self.hotkeys:self.hotkeys.cancel.set()
        self.typer.stop()
        if self.watch_cancel:self.watch_cancel.set()
        if self.second_bridge:self.second_bridge.close();self.second_browser.stop_loading()
        self.bridge.close();self.browser.stop_loading();self.worker.request_stop()
        self.hide();self.shutdown_deadline=time.monotonic()+2
        def closed():
            self.allow_close=True
            self.close()
            # A hidden window does not reliably emit lastWindowClosed. Always
            # quit explicitly after the persistent browser profile is destroyed.
            if self.quit_on_close:QApplication.instance().quit()
        def finish():
            keyboard_busy=bool(self.typer.thread and self.typer.thread.is_alive())
            hotkey_busy=bool(self.hotkeys and self.hotkeys.thread and self.hotkeys.thread.is_alive())
            if (self.worker.is_alive() or keyboard_busy or hotkey_busy) and time.monotonic()<self.shutdown_deadline:
                QTimer.singleShot(20,finish);return
            if self.second_browser:self.second_browser.dispose(lambda:self.browser.dispose(closed))
            else:self.browser.dispose(closed)
        finish()


def main():
    if sys.platform=='win32':
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('SCRMaps.Helper')
        ctypes.windll.kernel32.CreateMutexW.restype=ctypes.c_void_p
        mutex=ctypes.windll.kernel32.CreateMutexW(None,False,'Local\\SCRMapsHelper_v1')
        if ctypes.windll.kernel32.GetLastError()==183:
            ctypes.windll.user32.MessageBoxW(None,tr('이미 실행 중인 SCRMaps Helper를 사용해 주세요.'),'SCRMaps Helper',0x40);return
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app=QApplication(sys.argv);app.setQuitOnLastWindowClosed(False);app.setApplicationName('SCRMaps Helper');app.setWindowIcon(QIcon(str(ROOT/'assets'/'helper.png')))
    if sys.platform=='darwin':
        DATA.mkdir(parents=True,exist_ok=True)
        instance_lock=QLockFile(str(DATA/'instance.lock'));instance_lock.setStaleLockTime(0)
        if not instance_lock.tryLock(0):
            QMessageBox.information(None,'SCRMaps Helper',tr('이미 실행 중인 SCRMaps Helper를 사용해 주세요.'));return
    window=Window();window.show();status=app.exec()
    # Destroy Qt while its Python wrappers/runtime are still alive, rather than
    # leaving browser/application teardown to CPython interpreter finalization.
    import shiboken6
    shiboken6.delete(window);shiboken6.delete(app)
    sys.exit(status)
