from __future__ import annotations
from language import tr, ENGLISH
import copy, queue, threading, time
from pathlib import Path
from core import History, project_slug, sha256_file, valid_code, valid_save_code, verified_save, SAVE_RESULT_REVISION
from web_gateway import Gateway, LoginRequired, fetch_maps
from paths import DATA

class Worker(threading.Thread):
    def __init__(self, events, commands, closing, gateway=None, nickname=''):
        super().__init__(daemon=True)
        self.events, self.commands, self.closing = events, commands, closing
        self.reader = None
        self.route_session = None
        self.next_slot = 0
        self.routes = {}
        self.items = []
        self.completed_batches = set()
        self.stash_blocked = False
        self.history = None
        self.gateway = gateway or Gateway(DATA / "browser_profile")
        self.session_state = "unchecked"
        self.last_session_poll = 0
        self.waiting_login={}
        self.active_nickname=nickname.strip()

    def remember_login(self,auth,cfg,image_hash,cancel,recover=False):
        key=(cfg['project'],cfg['nickname'],auth)
        self.waiting_login[key]={'auth':auth,'cfg':copy.deepcopy(cfg),'image_hash':image_hash,'cancel':cancel,'recover':recover,'next':time.monotonic()}

    def restore_login(self):
        if not self.active_nickname:return
        for row in self.history.list():
            if row['status'] in {'login','recover_login'} and row['nickname']==self.active_nickname:
                key=(row['project'],row['nickname'],row['auth'])
                if key not in self.waiting_login:
                    self.remember_login(row['auth'],{'project':row['project'],'nickname':row['nickname'],'auto':True},row['image_hash'],threading.Event(),recover=row['status']=='recover_login')

    def resume_login(self):
        for key,job in list(self.waiting_login.items()):
            if job['cancel'].is_set():
                self.history.put(*key,'paused',image_hash=job['image_hash'])
                self.waiting_login.pop(key,None)
        if self.closing.is_set():return
        ready=self.gateway.can_resume() if hasattr(self.gateway,'can_resume') else self.gateway.peek_login() is True
        if not ready:return
        now=time.monotonic()
        for key,job in list(self.waiting_login.items()):
            if job['cfg']['nickname']!=self.active_nickname or now<job['next']:continue
            row=self.history.get(*key)
            if not row or row['status'] not in {'login','recover_login'}:
                self.waiting_login.pop(key,None);continue
            self.waiting_login.pop(key,None)
            self.log(tr('로그인이 확인되어 대기 중인 인증번호를 자동으로 처리합니다.'))
            if job.get('recover'):self.recover_previous(job['auth'],job['cfg'],job['image_hash'],job['cancel'])
            else:self.submit(job['auth'],job['cfg'],job['image_hash'],cancel=job['cancel'],resuming=True)
            return

    def emit(self, kind, **payload):
        self.events.put((kind, payload))

    def log(self, text):
        self.emit("log", text=text)

    def request_stop(self):
        self.closing.set()
        try:self.commands.put_nowait(('shutdown',None))
        except queue.Full:pass

    def run(self):
        try:
            self.history = History(getattr(self,'data_path',DATA) / "history.sqlite3")
            # A previous process may have exited during a network request. Such
            # rows are intentionally retained and are never automatically retried.
            self.emit("history", rows=self.history.list())
            self.restore_login()
            while not self.closing.is_set():
                try:
                    command, payload = self.commands.get(timeout=.25)
                except queue.Empty:
                    if time.monotonic()-self.last_session_poll>.25:
                        self.last_session_poll=time.monotonic()
                        try:
                            state=self.gateway.peek_login()
                            if state!=self.session_state:
                                self.session_state=state
                                self.emit("connection",connected=state)
                            self.resume_login()
                        except Exception:
                            pass
                    continue
                if self.closing.is_set():break
                try:
                    if command == "maps":
                        maps = fetch_maps()
                        if not maps:
                            raise ValueError(tr("목록을 읽지 못했습니다. 맵 주소를 직접 입력할 수 있습니다."))
                        self.emit("maps", maps=maps)
                        self.log((f"Loaded {len(maps)} games." if ENGLISH else f"맵 목록 {len(maps)}개를 불러왔습니다."))
                    elif command == 'warmup':
                        self.prepare_reader()
                    elif command == "login":
                        self.log(tr("전용 브라우저를 여는 중입니다…"))
                        self.gateway.open_login(payload["project"])
                        self.log(tr("브라우저에서 로그인하세요. 기존 일반 브라우저와 별도 로그인 상태를 사용합니다."))
                    elif command == "image":
                        self.process_image(**payload)
                    elif command == "submit":
                        self.submit(**payload)
                    elif command == 'account_codes':
                        request,slug,count=payload
                        for slot in range(count):
                            if self.closing.is_set():break
                            gateway=self.second_gateway if slot else self.gateway
                            try:
                                code=gateway.read_current(slug,self.closing.is_set)
                                detail=code
                            except Exception as exc:
                                code=None
                                detail=str(exc)
                            self.emit('account_code',request=request,slot=slot,project=slug,code=code,text=detail,last=slot==count-1)
                    elif command == "history":
                        self.emit("history", rows=self.history.list())
                    elif command == "close_browser":
                        self.gateway.close()
                        self.log(tr("전용 브라우저를 닫았습니다. 로그인 정보는 다음 실행에 재사용됩니다."))
                    elif command=='account':
                        self.active_nickname=str(payload).strip()
                        self.restore_login()
                except Exception as exc:
                    self.log((f"Stopped: {exc}" if ENGLISH else f"처리 중단: {exc}"))
                    self.emit("stage",phase="review",text=str(exc))
                finally:
                    self.emit("idle")
        except Exception as exc:
            self.emit("fatal", text=str(exc))
        finally:
            for key,job in self.waiting_login.items():
                if job['cancel'].is_set() and self.history:
                    self.history.put(*key,'paused',image_hash=job['image_hash'])
            self.gateway.close()
            if self.history:
                self.history.close()

    def prepare_reader(self):
        if self.reader is None:
            self.log(tr("문자 인식 엔진을 준비하는 중입니다…"))
            from recognition import Reader
            self.reader=Reader()
        return self.reader

    def process_image(self, path, cfg, cancel):
        if cancel.is_set() or self.closing.is_set():
            return
        if cfg.get('stash') and self.stash_blocked and self.route_session and self.route_session[0]==cfg.get('session'):
            self.log(tr('보관함 처리 중지 상태입니다. 확인 후 새 사진을 다시 불러오세요.'))
            return
        self.log((f"Reading screenshot: {Path(path).name}" if ENGLISH else f"스크린샷 인식 중: {Path(path).name}"))
        self.emit("stage",phase="reading",text=tr("사진에서 인증번호와 맵을 찾고 있어요…"))
        started=time.perf_counter();self.prepare_reader()
        before_hash = sha256_file(path)
        read=getattr(self.reader,'read_fast',self.reader.read) if cfg.get('auto',True) else self.reader.read
        result = read(path)
        if sha256_file(path) != before_hash:
            raise ValueError(tr("인식 중 사진이 변경되었습니다. 저장이 끝난 파일을 다시 불러오세요."))
        cfg=copy.deepcopy(cfg)
        mismatch=bool(cfg.get('project') and result.project and project_slug(cfg['project'])!=project_slug(result.project))
        if mismatch:
            result.confident=False
            result.message=(f"Selected /{cfg['project']}, but the screenshot shows /{result.project}. Check before submitting." if ENGLISH else f"선택한 맵 /{cfg['project']}와 사진의 맵 /{result.project}가 달라요. 확인 후 제출해 주세요.")
        elif not cfg.get("project"):
            cfg["project"]=project_slug(result.project) if result.project else ""
        self.emit("recognition", result=result, cfg=cfg, image_hash=before_hash, path=str(path))
        if not result.code:
            self.log(result.message)
            self.emit("stage",phase="review",text=result.message)
            return
        self.log((f"Code: {result.code} / Mean OCR score {result.score:.1%}. Check the result for accuracy." if ENGLISH else f"인식: {result.code} / OCR 평균 점수 {result.score:.1%} (정답 확률이 아닙니다)"))
        self.log((f"OCR time: {time.perf_counter()-started:.2f} s" if ENGLISH else f"번호 인식 처리: {time.perf_counter()-started:.2f}초"))
        if cancel.is_set() or self.closing.is_set():
            self.log(tr("감지가 중지되어 자동 제출하지 않았습니다."))
            return
        if cfg.get('stash') and (not result.confident or result.project!='class-rpg'):
            self.emit('stage',phase='review',text=tr('보관함 코드와 맵 주소를 확인한 뒤 제출해 주세요.'))
            return
        if cfg.get('auto',True) and cfg.get('project') and not mismatch:
            self.submit(result.code, cfg, before_hash, cancel=cancel)
        else:
            self.log(tr("확인 대기: 인증번호를 확인한 뒤 ‘이 번호 제출’을 누르세요."))
            self.emit("stage",phase="review",text=result.message or tr("인식한 번호를 확인해 주세요."))

    def recover_previous(self,auth,cfg,image_hash,cancel):
        slug,nick=project_slug(cfg['project']),cfg['nickname'].strip()
        if cancel.is_set() or self.closing.is_set():return
        self.emit('stage',phase='submitting',text=tr('사이트에 보관된 최근 세이브 코드를 읽고 있어요…'))
        try:
            code=valid_save_code(self.gateway.read_current(slug,lambda:cancel.is_set() or self.closing.is_set()),slug,auth)
        except LoginRequired as exc:
            self.history.put(slug,nick,auth,'recover_login',detail=str(exc),image_hash=image_hash)
            self.remember_login(auth,cfg,image_hash,cancel,recover=True)
            self.emit('stage',phase='login',text=tr('로그인하면 사이트에 보관된 코드를 자동으로 읽어요.'))
            self.emit('browser');self.gateway.open_login(slug)
        except Exception as exc:
            self.log(str(exc));self.emit('pending',auth=auth,cfg=cfg,image_hash=image_hash)
            self.emit('stage',phase='review',text=str(exc))
        else:
            self.history.put(slug,nick,auth,'recovered',save=code,detail='Current account latest save read from site; no new POST.',image_hash=image_hash,result_revision=SAVE_RESULT_REVISION)
            self.emit('save',code=code,project=slug,nickname=nick,source='existing')
            self.log(tr('추가 제출 없이 사이트에 보관된 최근 세이브 코드를 읽었습니다.'))
        finally:self.emit('history',rows=self.history.list())

    def begin_session(self, cfg, slug, nick):
        session = (cfg.get('session'), slug, nick, bool(cfg.get('stash')), bool(cfg.get('dual_accounts')))
        if session != self.route_session:
            self.route_session = session
            self.next_slot = 0
            self.routes.clear()
            self.items.clear()
            self.completed_batches.clear()
            self.stash_blocked = False

    def route_hint(self, cfg, text=''):
        self.emit('route_hint',session=cfg.get('session'),text=text or (f'Next submission · Account {self.next_slot+1}' if ENGLISH else f'다음 제출 · 계정 {self.next_slot+1}'))

    def stash_code(self, code, cfg, cancel):
        if self.stash_blocked:
            self.emit('stage',phase='stopped',text=tr('보관함을 확인한 뒤 자동 저장을 중지하고 다시 시작해 주세요.'))
            return
        if len(code)==12:
            if code not in self.items:self.items.append(code)
            self.route_hint(cfg,(f'Account {self.next_slot+1} · Items queued: {len(self.items)}' if ENGLISH else f'계정 {self.next_slot+1} · 아이템 {len(self.items)}개 대기'))
            self.emit('stage',phase='watching',text=tr('다음 아이템 또는 보관 후 받은 30자리 인증 사진을 찍어 주세요.'))
            return
        if code in self.completed_batches:
            self.log(tr('이미 처리한 보관함 인증 사진입니다.'))
            return
        if len(code)!=30 or not self.items:
            self.emit('stage',phase='review',text=tr('아이템 12자리 사진을 먼저 모은 뒤 새 인증 사진 30자리를 넣어 주세요.'))
            return
        slot=self.next_slot
        gateway=self.second_gateway if slot else self.gateway
        db=self.history.db
        db.execute('CREATE TABLE IF NOT EXISTS stash_uploads(owner TEXT,slot INTEGER,item TEXT,status TEXT,PRIMARY KEY(owner,slot,item))')
        owner=cfg['nickname'].strip()
        cancelled=lambda: cancel.is_set() or self.closing.is_set()
        done=0
        try:
            for item in self.items:
                if cancelled():return
                key=(owner,slot,item)
                row=db.execute('SELECT status FROM stash_uploads WHERE owner=? AND slot=? AND item=?',key).fetchone()
                if row:
                    if row[0]=='ok':continue
                    if not cfg.get('retry_stash'):raise ValueError(tr('이전 등록 결과를 보관함에서 확인하고 재제출을 선택해 주세요.'))
                self.emit('stage',phase='submitting',text=(f'Account {slot+1} · Storing item {done+1}/{len(self.items)}' if ENGLISH else f'계정 {slot+1} · 아이템 {done+1}/{len(self.items)} 등록 중'))
                def mark_sent():
                    with db:db.execute("INSERT OR REPLACE INTO stash_uploads VALUES(?,?,?,'check')",key)
                gateway.add_item(item,code,cancelled,mark_sent)
                with db:db.execute("UPDATE stash_uploads SET status='ok' WHERE owner=? AND slot=? AND item=?",key)
                done+=1
        except Exception as exc:
            self.stash_blocked=True
            self.emit('pending',auth=code,cfg=cfg,image_hash='')
            self.emit('stage',phase='review',text=(f'Account {slot+1} · Stopped after {done} items · {exc}' if ENGLISH else f'계정 {slot+1} · {done}개 등록 후 중지 · {exc}'))
            return
        self.items.clear()
        self.completed_batches.add(code)
        if cfg.get('dual_accounts'):self.next_slot=1-slot
        self.route_hint(cfg)
        self.emit('stage',phase='done',text=(f'Account {slot+1} · Items added to stash: {done}' if ENGLISH else f'계정 {slot+1} 보관함 · 새 아이템 {done}개 등록 완료'))

    def submit(self, auth, cfg, image_hash="", retry=False, cancel=None, resuming=False):
        started=time.perf_counter()
        cancel = cancel or threading.Event()
        slug, nick, auth = project_slug(cfg["project"]), cfg["nickname"].strip(), valid_code(auth)
        if not nick:
            raise ValueError(tr("게임 닉네임을 입력하세요. 닉네임은 이 프로그램의 기록 구분에 사용됩니다."))
        if cancel.is_set() or self.closing.is_set():
            if resuming:
                self.history.put(slug,nick,auth,'paused',image_hash=image_hash)
            return
        self.begin_session(cfg,slug,nick)
        if cfg.get('stash'):
            if slug!='class-rpg':raise ValueError(tr('직업키우기 2 보관함을 선택하세요.'))
            if retry and len(auth)==30:
                self.stash_blocked=False
                cfg=dict(cfg,retry_stash=True)
            self.stash_code(auth,cfg,cancel)
            return
        if cfg.get('dual_accounts'):
            if auth not in self.routes:
                previous_slot=next((i for i in (0,1) if self.history.get(slug,f'{nick} · 계정 {i+1}',auth)),None)
                self.routes[auth]=self.next_slot if previous_slot is None else previous_slot
                if previous_slot is None:self.next_slot=1-self.next_slot
            slot=self.routes[auth]
            self.route_hint(cfg)
            gateway=self.second_gateway if slot else self.gateway
            record_name=f'{nick} · 계정 {slot+1}'
            previous=self.history.get(slug,record_name,auth)
            if not verified_save(previous):
                self.emit('route_pending',session=cfg.get('session'),slot=slot,owner=nick,project=slug)
            cancelled=lambda:cancel.is_set() or self.closing.is_set()
            try:
                if verified_save(previous):
                    code=previous['save']
                elif previous and previous['status'] in {'submitting','check'}:
                    self.emit('stage',phase='review',text=(f'Check the previous result for account {slot+1} on SCRMaps.' if ENGLISH else f'계정 {slot+1}의 이전 제출 결과를 사이트에서 확인해 주세요.'))
                    return
                else:
                    self.history.put(slug,record_name,auth,'submitting',image_hash=image_hash)
                    code=valid_save_code(gateway.submit(slug,auth,cancelled),slug,auth)
                    self.history.put(slug,record_name,auth,'ok',save=code,image_hash=image_hash,result_revision=SAVE_RESULT_REVISION)
            except LoginRequired as exc:
                self.history.put(slug,record_name,auth,'login',detail=str(exc),image_hash=image_hash)
                self.emit('stage',phase='review',text=(f'Sign in to account {slot+1} and reopen the same screenshot.' if ENGLISH else f'계정 {slot+1} 로그인 후 같은 사진을 다시 불러오세요.'))
                return
            except Exception as exc:
                self.history.put(slug,record_name,auth,'check',detail=str(exc),image_hash=image_hash)
                self.emit('stage',phase='review',text=str(exc))
                return
            finally:self.emit('history',rows=self.history.list())
            self.emit('routed_save',session=cfg.get('session'),slot=slot,owner=nick,project=slug,code=code)
            return
        previous = self.history.get(slug, nick, auth)
        if not self.active_nickname:self.active_nickname=nick
        safe_resume=resuming and previous and previous['status']=='login'
        if previous and not retry and not safe_resume:
            if verified_save(previous):
                self.emit("save", code=previous["save"], project=slug, nickname=nick,source='existing' if previous['status']=='recovered' else 'issued')
                self.log(tr("이미 처리한 인증번호입니다. 보관된 세이브 코드를 표시했습니다."))
            elif previous['status']=='recover_login' or (previous['status'] in {'ok','recovered','check','submitting'} and cfg.get('auto',True) and hasattr(self.gateway,'read_current')):
                self.recover_previous(auth,cfg,image_hash,cancel)
            elif previous['status']=='login':
                self.remember_login(auth,cfg,image_hash,cancel)
                self.emit('stage',phase='login',text=tr('앱 안에서 로그인하면 대기 중인 번호를 자동으로 처리해요.'))
                self.emit('browser')
            else:
                self.log(tr("이 번호는 처리 이력이 있어 자동 재제출하지 않았습니다. 브라우저 결과 확인 후 ‘재시도’를 사용하세요."))
                self.emit("pending",auth=auth,cfg=cfg,image_hash=image_hash)
                self.emit("stage",phase="review",text=tr("이전에 처리하던 번호예요. 사이트 결과를 확인한 뒤 재시도해 주세요."))
            return
        self.history.put(slug, nick, auth, "submitting", image_hash=image_hash)
        self.log((f"Submitting verification code to /{slug}…" if ENGLISH else f"/{slug}에 인증번호를 제출하는 중입니다…"))
        self.emit("stage",phase="submitting",text=(f"Getting save code from /{slug}…" if ENGLISH else f"/{slug}에서 세이브 코드를 가져오고 있어요…"))
        try:
            code = valid_save_code(self.gateway.submit(slug, auth, lambda: cancel.is_set() or self.closing.is_set()),slug,auth)
        except LoginRequired as exc:
            self.history.put(slug, nick, auth, "login", detail=str(exc), image_hash=image_hash)
            self.remember_login(auth,cfg,image_hash,cancel)
            self.emit("pending", auth=auth, cfg=cfg, image_hash=image_hash)
            self.log(str(exc) + tr(" 로그인 완료 후 자동으로 이어서 처리합니다."))
            self.emit("connection",connected=False)
            self.emit("stage",phase="login",text=tr("앱 안에서 로그인을 완료해 주세요. 대기 중인 번호는 자동으로 처리돼요."))
            self.emit('browser')
            if hasattr(self.gateway,'open_login'):
                try:self.gateway.open_login(slug)
                except Exception as login_error:self.log(str(login_error))
        except Exception as exc:
            self.history.put(slug, nick, auth, "check", detail=str(exc), image_hash=image_hash)
            self.emit("pending", auth=auth, cfg=cfg, image_hash=image_hash)
            self.log((f"Check the result: {exc}" if ENGLISH else f"결과 확인 필요: {exc}"))
            self.emit("stage",phase="review",text=str(exc))
        else:
            existing=bool(getattr(self.gateway,'last_result_existing',False))
            self.history.put(slug, nick, auth, "recovered" if existing else "ok", save=code, image_hash=image_hash,result_revision=SAVE_RESULT_REVISION)
            self.emit("save", code=code, project=slug, nickname=nick,source='existing' if existing else 'issued')
            self.emit("connection",connected=True)
            self.log(tr("발급된 세이브 코드를 보관했습니다."))
            self.log((f"Time to issue code: {time.perf_counter()-started:.2f} s" if ENGLISH else f"사이트 발급 처리: {time.perf_counter()-started:.2f}초"))
        finally:
            self.emit("history", rows=self.history.list())

