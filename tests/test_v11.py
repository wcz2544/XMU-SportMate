from datetime import datetime,timedelta
import threading
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.booking import BookingError,BookingOutcomeUnknown,SlotUnavailable
from backend.tasks import BEIJING,TaskSpec,TaskError,TaskStore,TaskScheduler
from backend.config import ConfigStore
from backend.main import create_app


class Provider:
    def __init__(self):
        self.uid='fixture-account'
        self.api=SimpleNamespace(get_uid=lambda:self.uid)
        self.bookings=SimpleNamespace(challenge=None)
        self.scope=dict(stadium_id='1',venue_id='2',category_id='3',stadium_name='测试场馆',project_name='羽毛球',campus='翔安',paid=False)
        self.venues={('1','2'):self.scope}
        self.rows=[];self.prepare_tokens=[];self.submissions=[];self.stale=set();self.code='a2bc';self.error=None;self.qualified=True

    def verify(self):pass
    def home(self):return {'stadiums':[]}
    def projects(self,stadium):return [self.scope]
    def slots(self,stadium,venue):return {'slots':self.rows,'can_choose':self.qualified,'minimum_people':0}
    def prepare_booking(self,token):
        self.prepare_tokens.append(token)
        if token in self.stale:raise SlotUnavailable('场次已变化')
        slot=next(s for s in self.rows if s['slot_token']==token)
        return {'challenge':'fixture-challenge','suggestion':self.code,'slot':{'date':slot['date'],'time':slot['time'],'area':slot['area']}}
    def submit_booking(self,challenge,code):
        self.submissions.append((challenge,code))
        if self.error:raise self.error
        return {'state':'submitted','official_confirmed':True,'message':'学校已确认提交成功，官方订单已核对。','slot':self.prepare_booking_result()}
    def prepare_booking_result(self):
        slot=next(s for s in self.rows if s['slot_token']==self.prepare_tokens[-1]);return {key:slot[key] for key in ('date','time','area')}


class Service:
    def __init__(self):self.provider=Provider();self.lock=threading.RLock();self.status='connected'
    def query(self,method,*args):return getattr(self.provider,method)(*args)
    def restore(self):raise RuntimeError('no session')


def setup(tmp_path,seconds=3):
    service=Service();store=TaskStore(tmp_path/'tasks.sqlite3');scheduler=TaskScheduler(service,store)
    run_at=datetime.now(BEIJING)+timedelta(seconds=seconds)
    spec=TaskSpec(stadium_id='1',venue_id='2',category_id='3',run_at=run_at,target_date=run_at.date()+timedelta(days=1),
                  preferred=['09:00-10:00','10:00-11:00'],backup=['12:00-13:00'],confirmed=True)
    task=scheduler.create(spec)
    provider=service.provider
    def row(token,slot,remaining=1,area='01'):
        return dict(slot_token=token,time=slot,date=spec.target_date.isoformat(),remaining=remaining,price=0,area=area,status='available' if remaining else 'full')
    provider.rows=[row('first','09:00-10:00'),row('second','10:00-11:00'),row('backup','12:00-13:00')]
    return service,scheduler,store,spec,task


def test_preferred_order_and_durable_notification(tmp_path):
    service,scheduler,store,spec,task=setup(tmp_path)
    assert scheduler.run_once(spec.run_at.timestamp()-1) is None
    completed=scheduler.run_once(spec.run_at.timestamp())
    assert completed['state']=='success' and completed['result']['strategy']=='preferred' and completed['result']['rank']==1
    assert service.provider.prepare_tokens==['first'] and len(service.provider.submissions)==1
    persisted=TaskStore(tmp_path/'tasks.sqlite3')
    assert persisted.get(task['id'])['state']=='success'
    assert persisted.notices()['unread']==1
    assert persisted.mark_read()['unread']==0
    assert scheduler.run_once(spec.run_at.timestamp()+1) is None and len(service.provider.submissions)==1


def test_backup_after_initially_full_preferred(tmp_path):
    service,scheduler,store,spec,task=setup(tmp_path)
    for row in service.provider.rows[:2]:row['remaining']=0;row['status']='full'
    result=scheduler.run_once(spec.run_at.timestamp())
    assert result['state']=='success' and result['result']['strategy']=='backup'
    assert service.provider.prepare_tokens==['backup']
    assert len(service.provider.submissions)==1


def test_pre_submit_stale_preferred_can_select_next(tmp_path):
    service,scheduler,store,spec,task=setup(tmp_path)
    service.provider.stale={'first','second'}
    result=scheduler.run_once(spec.run_at.timestamp())
    assert result['result']['strategy']=='backup'
    assert service.provider.prepare_tokens==['first','second','backup'] and len(service.provider.submissions)==1


@pytest.mark.parametrize('error,expected',[(BookingOutcomeUnknown('提交结果未知'),'unknown'),(BookingError('学校拒绝本次预约'),'failed')])
def test_never_fall_back_after_write_attempt(tmp_path,error,expected):
    service,scheduler,store,spec,task=setup(tmp_path)
    service.provider.error=error
    result=scheduler.run_once(spec.run_at.timestamp())
    assert result['state']==expected
    assert service.provider.prepare_tokens==['first'] and len(service.provider.submissions)==1
    scheduler.run_once(spec.run_at.timestamp()+1)
    assert len(service.provider.submissions)==1


def test_no_match_and_captcha_failure(tmp_path):
    service,scheduler,store,spec,task=setup(tmp_path)
    service.provider.rows=[]
    assert scheduler.run_once(spec.run_at.timestamp())['state']=='no_match'
    assert not service.provider.submissions
    second=tmp_path/'second';second.mkdir()
    service,scheduler,store,spec,task=setup(second)
    service.provider.code=''
    assert scheduler.run_once(spec.run_at.timestamp())['state']=='failed'
    assert not service.provider.submissions


def test_account_mismatch_and_qualification_rejected(tmp_path):
    service,scheduler,store,spec,task=setup(tmp_path)
    service.provider.uid='other-account'
    result=scheduler.run_once(spec.run_at.timestamp());assert result['state']=='failed'
    assert not service.provider.submissions
    second=tmp_path/'second';second.mkdir()
    service,scheduler,store,spec,task=setup(second);service.provider.qualified=False
    assert scheduler.run_once(spec.run_at.timestamp())['state']=='failed'
    assert not service.provider.submissions


def test_duplicate_cancel_and_missed(tmp_path):
    service,scheduler,store,spec,task=setup(tmp_path)
    with pytest.raises(TaskError,match='待执行任务'):scheduler.create(spec)
    assert store.cancel(task['id'])['state']=='cancelled'
    with pytest.raises(TaskError):store.cancel(task['id'])
    replacement=scheduler.create(spec)
    assert scheduler.run_once(spec.run_at.timestamp()+121) is None
    assert store.get(replacement['id'])['state']=='missed'
    assert store.notices()['unread']==2
    assert not service.provider.submissions


def test_crash_recovery_does_not_replay_running_task(tmp_path):
    service,scheduler,store,spec,task=setup(tmp_path)
    assert store.claim(spec.run_at.timestamp())
    # A different store after process recovery observes the durable running row.
    recovered=TaskStore(tmp_path/'tasks.sqlite3')
    assert recovered.claim(spec.run_at.timestamp()+5) is None
    assert recovered.claim(spec.run_at.timestamp()+301) is None
    assert recovered.get(task['id'])['state']=='unknown'
    assert recovered.notices()['unread']==1
    assert not service.provider.submissions


def test_real_background_timer_on_simulated_provider(tmp_path):
    service,scheduler,store,spec,task=setup(tmp_path,seconds=2)
    scheduler.start()
    try:
        deadline=time.monotonic()+8
        while time.monotonic()<deadline and store.get(task['id'])['state']!='success':time.sleep(.1)
        result=store.get(task['id']);assert result['state']=='success'
        assert datetime.fromisoformat(result['started_at'])>=spec.run_at.replace(microsecond=0)
        assert len(service.provider.submissions)==1
    finally:scheduler.stop()


def test_task_api_and_local_notifications(tmp_path):
    service,scheduler,store,spec,task=setup(tmp_path)
    client=TestClient(create_app(service,ConfigStore(tmp_path/'config.json'),store))
    assert client.get('/api/tasks').json()['records'][0]['state']=='queued'
    assert 'account_hash' not in str(client.get('/api/tasks').json())
    assert client.post(f"/api/tasks/{task['id']}/cancel",json={}).status_code==403
    assert client.post(f"/api/tasks/{task['id']}/cancel",json={},headers={'X-SportMate':'local'}).json()['state']=='cancelled'
    assert client.get('/api/notifications').json()['unread']==1
    assert client.post('/api/notifications/read',json={},headers={'X-SportMate':'local'}).json()['unread']==0


def test_dismiss_only_matching_manual_challenge():
    from backend.booking import Bookings
    bookings=Bookings(SimpleNamespace(api=SimpleNamespace()))
    bookings.challenge=('manual-one',None,time.monotonic(),1,set())
    bookings.dismiss('other')
    assert bookings.challenge is not None
    bookings.dismiss('manual-one')
    assert bookings.challenge is None
