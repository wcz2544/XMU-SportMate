import base64
import json
from datetime import datetime,timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad
from fastapi.testclient import TestClient

from backend.credentials import PasswordStore
from backend.main import create_app
from backend.power import TaskPowerGuard
from backend.service import SessionExpired, SportMate
from backend.vendor.cas_password import CasPasswordLoginClient, encrypt_cas_password
from backend.vendor.cas_client import AuthenticationUnavailable
from backend.tasks import BEIJING, TaskSpec, TaskStore, TaskScheduler


class MemorySession:
    def __init__(self, sid=None): self.sid = sid
    def load(self): return self.sid
    def save(self, sid): self.sid = sid
    def clear(self): self.sid = None


class MemoryPassword:
    def __init__(self, value=None): self.value = value
    def load(self): return self.value
    def save(self, username, password, uid):
        self.value = dict(username=username, password=password, uid=uid)
    def clear(self): self.value = None


class FixtureProvider:
    def __init__(self, sid):
        self.sid = sid
        self.api = SimpleNamespace(_uid='fixture-account')
        self.bookings = SimpleNamespace(challenge=None)
        self.submissions = 0
    def verify(self):
        if self.sid != 'fresh-session':
            raise SessionExpired('expired')
    def bind_uid(self, uid):
        if uid: self.api._uid = uid
    def close(self): pass
    def home(self): return {'categories': [], 'stadiums': []}
    def submit_booking(self, *args):
        self.submissions += 1
        raise SessionExpired('expired at submit')


class PasswordClient:
    def __init__(self, image=None, fail=False, uid='fixture-account'):
        self.image = image
        self.fail = fail
        self.uid = uid
        self.submissions = []
        self.session = Mock()
    def begin(self, account):
        self.username = account
        return self.image
    def submit(self, password, captcha=''):
        self.submissions.append((password, captcha))
        if self.fail:
            raise AuthenticationUnavailable('学校要求重新认证。')
        return {'phpsessid': 'fresh-session', 'auth_params': {'uid': self.uid}}


def test_cas_cipher_matches_school_form(monkeypatch):
    monkeypatch.setattr('backend.vendor.cas_password.secrets.choice', lambda _: 'A')
    encoded = encrypt_cas_password('test-password', '0123456789abcdef')
    text = unpad(AES.new(b'0123456789abcdef', AES.MODE_CBC, b'A'*16).decrypt(base64.b64decode(encoded)),16)
    assert text == b'A'*64 + b'test-password'


def test_official_form_and_manual_captcha(monkeypatch):
    client = CasPasswordLoginClient()
    html = """<form id="pwdFromId" action="/authserver/login">
    <input type="hidden" name="execution" value="e1s1">
    <input type="hidden" name="cllt" value="userNameLogin">
    <input type="hidden" name="_eventId" value="submit">
    <input id="pwdEncryptSalt" type="hidden" value="0123456789abcdef">
    </form><script>var captchaSwitch = "1";</script>"""
    def response(**kw): return SimpleNamespace(**kw)
    page = response(status_code=200,url=client.CAS_BASE+'/login',text=html)
    captcha = Mock(status_code=200);captcha.json.return_value={'isNeed':True}
    image = response(status_code=200,headers={'Content-Type':'image/png'},content=b'fixture-image')
    client.session = Mock()
    client.session.get.side_effect = [Mock(),page,captcha,image]
    assert client.begin('test-account') == b'fixture-image'
    client.session.post.return_value = response(status_code=302,headers={'Location': 'https://xdty.xmu.edu.cn/fixture'})
    monkeypatch.setattr(client,'_finish_login',lambda _: {'phpsessid':'fixture'})
    assert client.submit('fixture-password','ABCD')['phpsessid']=='fixture'
    sent = client.session.post.call_args.kwargs['data']
    assert sent['captcha']=='ABCD' and sent['username']=='test-account'
    assert sent['password']!='fixture-password' and 'passwordText' not in sent
    assert client.session.post.call_args.kwargs['allow_redirects'] is False


def test_password_challenge_not_saved_before_verified_and_forget():
    client = PasswordClient(image=b'fixture-image')
    creds = MemoryPassword()
    service = SportMate(MemorySession(),provider_factory=FixtureProvider,password_factory=lambda:client,password_store=creds)
    state=service.start_password('fixture-user','fixture-password',True)
    assert state['status']=='password_challenge' and not state['saved_password']
    assert creds.load() is None
    assert service.confirm_password('abcd')['saved_password']
    assert client.submissions == [('fixture-password','abcd')]
    assert service.snapshot()['status']=='connected'
    assert 'fixture-password' not in json.dumps(service.snapshot())
    assert service.forget_password()['saved_password'] is False
    assert service.snapshot()['status']=='connected'


def test_expired_session_recovers_saved_password_once():
    cred = MemoryPassword(dict(username='fixture',password='fixture-secret',uid='fixture-account'))
    client = PasswordClient()
    service=SportMate(MemorySession('stale-session'),provider_factory=FixtureProvider,
                      password_factory=lambda:client,password_store=cred)
    service.ensure_session()
    assert service.provider.sid=='fresh-session'
    assert client.submissions==[('fixture-secret','')]
    assert service.query('home')['stadiums']==[]
    assert service.logout()['saved_password'] is False
    with pytest.raises(SessionExpired):
        service.ensure_session()


def test_automatic_challenge_and_account_mismatch_stop():
    for factory in (lambda:PasswordClient(image=b'captcha'),lambda:PasswordClient(uid='other')):
        client=factory()
        creds=MemoryPassword(dict(username='fixture',password='fixture-secret',uid='fixture-account'))
        service=SportMate(MemorySession('stale-session'),provider_factory=FixtureProvider,
                          password_store=creds,password_factory=lambda:client)
        with pytest.raises(SessionExpired):
            service.ensure_session()
        assert service.reauth_blocked and service.provider is None
        submissions=len(client.submissions)
        with pytest.raises(Exception):
            service.ensure_session()
        assert len(client.submissions)==submissions


def test_password_validation_never_echoes_invalid_secret(tmp_path):
    service=SportMate(MemorySession(),provider_factory=FixtureProvider,password_store=MemoryPassword())
    client=TestClient(create_app(service,task_store=TaskStore(tmp_path/'tasks.db')))
    password='fixture-secret-'*8
    response=client.post('/api/login/password/start',headers={'X-SportMate':'local'},json={'username':'user','password':password})
    assert response.status_code==422 and password not in response.text
    assert client.post('/api/login/password/start',json={'username':'user','password':'secret'}).status_code==403


def test_power_guard_lifecycle_and_pending_count(tmp_path):
    assertion=Mock()
    guard=TaskPowerGuard(lambda:assertion)
    store=TaskStore(tmp_path/'tasks.db')
    now=datetime.now(BEIJING)
    spec=TaskSpec(stadium_id='1',venue_id='2',category_id='3',run_at=now+timedelta(minutes=2),
                  target_date=now.date()+timedelta(days=1),preferred=['09:00-10:00'],confirmed=True)
    scope=dict(stadium_id='1',venue_id='2',category_id='3',stadium_name='测试',project_name='测试',campus='翔安')
    task=store.create(spec,scope,'fixture')
    guard.update(store.pending_count()>0)
    guard.update(True)
    assert guard.snapshot()['active'] and assertion.acquire.call_count==1
    store.cancel(task['id'])
    guard.update(store.pending_count()>0)
    assert not guard.snapshot()['active'] and assertion.release.call_count==1
    guard.update(True)
    guard.close()
    assert assertion.release.call_count==2


def test_expiration_during_write_is_never_replayed():
    client=PasswordClient()
    creds=MemoryPassword(dict(username='fixture',password='fixture-secret',uid='fixture-account'))
    service=SportMate(MemorySession('fresh-session'),provider_factory=FixtureProvider,
                      password_factory=lambda:client,password_store=creds)
    service.restore()
    original=service.provider
    with pytest.raises(SessionExpired):
        service.query('submit_booking','fixture','ABCD')
    assert original.submissions==1
    assert service.provider is not original and service.provider.submissions==0
    assert len(client.submissions)==1


def test_scheduled_task_reauthenticates_then_submits_once(tmp_path):
    from test_v11 import Provider
    old=Provider()
    old.verify=Mock(side_effect=SessionExpired('expired'))
    fresh=Provider()
    client=PasswordClient()
    creds=MemoryPassword(dict(username='fixture',password='fixture-secret',uid='fixture-account'))
    service=SportMate(MemorySession('stale-session'),provider_factory=lambda sid: fresh,
                      password_factory=lambda:client,password_store=creds)
    service.provider=old
    service.status='connected'
    scheduler=TaskScheduler(service,TaskStore(tmp_path/'tasks.sqlite3'))
    now=datetime.now(BEIJING)
    spec=TaskSpec(stadium_id='1',venue_id='2',category_id='3',run_at=now+timedelta(seconds=1),
                  target_date=now.date()+timedelta(days=1),preferred=['09:00-10:00'],confirmed=True)
    fresh.rows=[dict(slot_token='fixture',time='09:00-10:00',date=spec.target_date.isoformat(),
                     remaining=1,price=0,area='01',status='available')]
    scheduler.create(spec)
    result=scheduler.run_once(spec.run_at.timestamp())
    assert result['state']=='success'
    assert len(fresh.submissions)==1 and not old.submissions
    assert len(client.submissions)==1
