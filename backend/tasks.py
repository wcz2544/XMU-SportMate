"""Durable reservation tasks, daily plans, and local result notifications."""
from contextlib import contextmanager
from datetime import date, datetime, time as wall_time, timedelta, timezone
import json
import logging
import os
from pathlib import Path

from .paths import data_directory
from .power import TaskPowerGuard
import re
import secrets
import sqlite3
import threading
import time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from requests import RequestException

from .booking import BookingError, BookingOutcomeUnknown, BookingRejected, SlotUnavailable, digest
from .service import SchoolReadUnavailable


BEIJING=timezone(timedelta(hours=8))
GRACE_SECONDS=120
STALE_RUNNING_SECONDS=300
logger=logging.getLogger(__name__)


class TaskError(Exception):
    pass


class MonitorSpec(BaseModel):
    model_config=ConfigDict(extra='forbid')
    start_at:wall_time | None=None
    interval_minutes:int=Field(default=3,ge=1,le=60)
    rounds:int=Field(default=10,ge=1,le=60)


class TaskSpec(BaseModel):
    model_config=ConfigDict(extra='forbid')
    stadium_id:str=Field(pattern=r'^\d{1,12}$')
    venue_id:str=Field(pattern=r'^\d{1,12}$')
    category_id:str=Field(pattern=r'^\d{1,12}$')
    run_at:datetime
    target_date:date
    preferred:list[str]=Field(min_length=1,max_length=8)
    backup:list[str]=Field(default_factory=list,max_length=8)
    confirmed:Literal[True]
    monitor:MonitorSpec | None=None
    daily:bool=False

    @model_validator(mode='after')
    def validate_strategy(self):
        if self.run_at.tzinfo is None:
            raise ValueError('执行时间必须包含时区')
        self.run_at=self.run_at.astimezone(BEIJING)
        if self.daily and (not self.monitor or not 0 <= (self.target_date-self.run_at.date()).days <= 7):
            raise ValueError('每日计划需要开启捡漏，且入场日期应为执行日后的 0 至 7 天')
        if self.monitor and self.monitor.start_at is not None:
            start=datetime.combine(self.run_at.date(),self.monitor.start_at,BEIJING)
            if self.monitor.start_at.tzinfo or start <= self.run_at:
                raise ValueError('捡漏开始时间应晚于首次执行，且处于同一天')
        slots=self.preferred+self.backup
        if len(set(slots))!=len(slots):
            raise ValueError('首选与备选时段不能重复')
        for slot in slots:
            if not re.fullmatch(r'\d{2}:\d{2}-\d{2}:\d{2}',slot):
                raise ValueError('时段格式应为 HH:MM-HH:MM')
            start,end=(datetime.strptime(value,'%H:%M').time() for value in slot.split('-'))
            if end<=start or datetime.combine(self.target_date,start,BEIJING)<=self.run_at:
                raise ValueError('执行时间应早于预约场次，且结束时间应晚于开始时间')
        if self.monitor and self.first_retry() >= max(map(self.slot_start,slots)):
            raise ValueError('捡漏开始时间应早于至少一个预约场次')
        return self

    def slot_start(self, slot):
        return datetime.combine(self.target_date,wall_time.fromisoformat(slot.split('-')[0]),BEIJING).timestamp()

    def first_retry(self):
        if self.monitor.start_at is not None:
            return datetime.combine(self.run_at.date(),self.monitor.start_at,BEIJING).timestamp()
        return self.run_at.timestamp()+self.monitor.interval_minutes*60

    def deadline(self):
        if not self.monitor:
            return self.run_at.timestamp()+GRACE_SECONDS
        latest_poll=self.first_retry()+(self.monitor.rounds-1)*self.monitor.interval_minutes*60
        midnight=datetime.combine(self.run_at.date()+timedelta(days=1),wall_time.min,BEIJING).timestamp()
        return min(latest_poll+GRACE_SECONDS,midnight,max(map(self.slot_start,self.preferred+self.backup)))

    def shifted(self, days):
        delta=timedelta(days=days)
        return self.model_copy(update={'run_at':self.run_at+delta,'target_date':self.target_date+delta})


def clock_text(value):
    return datetime.fromtimestamp(value,BEIJING).isoformat(timespec='seconds') if value is not None else None


class TaskStore:
    def __init__(self,path=None):
        default=data_directory()/'tasks.sqlite3'
        self.path=Path(path or os.environ.get('SPORTMATE_TASKS_PATH',default))

    @contextmanager
    def connect(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        db=sqlite3.connect(self.path,timeout=8)
        db.row_factory=sqlite3.Row
        try:
            db.executescript('''CREATE TABLE IF NOT EXISTS tasks(
                id TEXT PRIMARY KEY,spec TEXT NOT NULL,scope TEXT NOT NULL,account_hash TEXT NOT NULL,
                run_at REAL NOT NULL,created_at REAL NOT NULL,state TEXT NOT NULL,
                started_at REAL,finished_at REAL,result TEXT);
                CREATE TABLE IF NOT EXISTS notifications(
                id INTEGER PRIMARY KEY AUTOINCREMENT,task_id TEXT UNIQUE NOT NULL,
                created_at REAL NOT NULL,state TEXT NOT NULL,title TEXT NOT NULL,message TEXT NOT NULL,read INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS daily_plans(
                    id TEXT PRIMARY KEY,spec TEXT NOT NULL,scope TEXT NOT NULL,account_hash TEXT NOT NULL,
                    next_at REAL NOT NULL,created_at REAL NOT NULL);''')
            yield db
        finally:
            db.close()

    def create(self,spec,scope,account,now=None):
        now=time.time() if now is None else now
        if spec.run_at.timestamp()<=now:
            raise TaskError('任务执行时间必须晚于当前北京时间。')
        task_id=secrets.token_urlsafe(16)
        with self.connect() as db,db:
            db.execute('BEGIN IMMEDIATE')
            if spec.daily:
                plans=db.execute('SELECT spec FROM daily_plans WHERE account_hash=?',(account,)).fetchall()
                for row in plans:
                    other=TaskSpec.model_validate_json(row['spec'])
                    if (other.stadium_id,other.venue_id)==(spec.stadium_id,spec.venue_id):
                        raise TaskError('该项目已有每日计划，请先停止原计划。')
                db.execute('INSERT INTO daily_plans VALUES (?,?,?,?,?,?)',
                           (task_id,spec.model_dump_json(),json.dumps(scope,ensure_ascii=False),account,spec.run_at.timestamp(),now))
                return self._public_plan(db.execute('SELECT * FROM daily_plans WHERE id=?',(task_id,)).fetchone())
            pending=db.execute("SELECT spec FROM tasks WHERE account_hash=? AND state IN ('queued','running')",(account,)).fetchall()
            for row in pending:
                other=TaskSpec.model_validate_json(row['spec'])
                if (other.stadium_id,other.venue_id,other.target_date)==(spec.stadium_id,spec.venue_id,spec.target_date):
                    raise TaskError('该项目及日期已存在待执行任务，请先取消原任务。')
            db.execute('INSERT INTO tasks(id,spec,scope,account_hash,run_at,created_at,state) VALUES (?,?,?,?,?,?,?)',
                       (task_id,spec.model_dump_json(),json.dumps(scope,ensure_ascii=False),account,spec.run_at.timestamp(),now,'queued'))
        return self.get(task_id)

    def _public_plan(self,row):
        return dict(id=row['id'],spec=json.loads(row['spec']),scope=json.loads(row['scope']),
                    created_at=clock_text(row['created_at']))

    def plans(self):
        with self.connect() as db:
            return [self._public_plan(row) for row in db.execute('SELECT * FROM daily_plans ORDER BY created_at DESC')]

    def cancel_plan(self,plan_id,now=None):
        now=time.time() if now is None else now
        with self.connect() as db,db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('DELETE FROM daily_plans WHERE id=?',(plan_id,)).rowcount!=1:
                raise TaskError('每日计划不存在。')
            for row in db.execute('SELECT * FROM tasks WHERE state=? AND substr(id,1,?)=?',
                                  ('queued',len(plan_id)+1,plan_id+':')).fetchall():
                self._finish(db,row,'cancelled',{'message':'每日计划已停止。'},now)

    def _schedule_daily(self,db,now):
        today=datetime.fromtimestamp(now,BEIJING).date()
        for row in db.execute('SELECT * FROM daily_plans WHERE next_at<=?',(now,)).fetchall():
            spec=TaskSpec.model_validate_json(row['spec'])
            spec=spec.shifted((today-spec.run_at.date()).days)
            run_at=spec.run_at.timestamp()
            if run_at<=now<spec.deadline():
                active=db.execute("""SELECT 1 FROM tasks WHERE account_hash=?
                    AND state IN ('queued','running','success','unconfirmed','unknown')
                    AND json_extract(spec,'$.stadium_id')=? AND json_extract(spec,'$.venue_id')=?
                    AND substr(json_extract(spec,'$.target_date'),1,10)=? LIMIT 1""",
                    (row['account_hash'],spec.stadium_id,spec.venue_id,spec.target_date.isoformat())).fetchone()
                if not active:
                    db.execute('INSERT INTO tasks(id,spec,scope,account_hash,run_at,created_at,state) VALUES (?,?,?,?,?,?,?)',
                               (f"{row['id']}:{today}",spec.model_dump_json(),row['scope'],row['account_hash'],run_at,now,'queued'))
            next_spec=spec.shifted(1) if run_at<=now else spec
            db.execute('UPDATE daily_plans SET spec=?,next_at=? WHERE id=?',
                       (next_spec.model_dump_json(),next_spec.run_at.timestamp(),row['id']))

    def pending_count(self):
        with self.connect() as db:
            return db.execute("SELECT COUNT(*) FROM tasks WHERE state IN ('queued','running')").fetchone()[0]+db.execute("SELECT COUNT(*) FROM daily_plans").fetchone()[0]

    def _public(self,row):
        return dict(id=row['id'],spec=json.loads(row['spec']),scope=json.loads(row['scope']),state=row['state'],next_at=clock_text(row['run_at']),
                    created_at=clock_text(row['created_at']),started_at=clock_text(row['started_at']),finished_at=clock_text(row['finished_at']),
                    result=json.loads(row['result']) if row['result'] else None)

    def get(self,task_id):
        with self.connect() as db:
            row=db.execute('SELECT * FROM tasks WHERE id=?',(task_id,)).fetchone()
            if not row:
                raise TaskError('任务不存在。')
            return self._public(row)

    def list(self):
        with self.connect() as db:
            return [self._public(row) for row in db.execute('SELECT * FROM tasks ORDER BY created_at DESC LIMIT 200')]

    def _finish(self,db,row,state,result,now):
        changed=db.execute('UPDATE tasks SET state=?,result=?,finished_at=? WHERE id=? AND state=?',
                           (state,json.dumps(result,ensure_ascii=False),now,row['id'],row['state'])).rowcount
        if changed!=1:
            raise TaskError('任务状态发生变化，请刷新。')
        scope=json.loads(row['scope'])
        titles={'success':'预约成功','unconfirmed':'预约待官方核对','no_match':'未找到符合条件的场次','failed':'预约任务失败',
                'unknown':'提交结果待核对','cancelled':'任务已取消','missed':'任务错过执行时间'}
        detail=f"{scope['stadium_name']} · {scope['project_name']}。{result.get('message','')}"
        if result.get('slot'):
            slot=result['slot'];detail+=f" {slot['date']} {slot['time']} · {slot['area']}。"
        db.execute('INSERT INTO notifications(task_id,created_at,state,title,message) VALUES (?,?,?,?,?)',
                   (row['id'],now,state,titles.get(state,'预约任务结束'),detail))

    def claim(self,now):
        with self.connect() as db,db:
            db.execute('BEGIN IMMEDIATE')
            for row in db.execute('SELECT * FROM tasks WHERE state=? AND started_at<?',('running',now-STALE_RUNNING_SECONDS)).fetchall():
                self._finish(db,row,'unknown',{'message':'执行中断，先核对官方订单。任务不会自动重复提交。'},now)
            if db.execute("SELECT 1 FROM tasks WHERE state='running' LIMIT 1").fetchone():
                return None
            self._schedule_daily(db,now)
            row=db.execute("SELECT * FROM tasks WHERE state='queued' AND run_at<=? ORDER BY run_at,created_at LIMIT 1",(now,)).fetchone()
            if not row:
                return None
            spec=TaskSpec.model_validate_json(row['spec'])
            if now>spec.deadline() or (spec.monitor and now>=max(map(spec.slot_start,spec.preferred+spec.backup))):
                self._finish(db,row,'missed',{'message':'后台超过允许的执行时间，任务已结束。'},now)
                return None
            db.execute("UPDATE tasks SET state='running',started_at=? WHERE id=? AND state='queued'",(now,row['id']))
            public=self._public(row)
            return dict(**public,account_hash=row['account_hash'])

    def defer(self,task_id,due,round_number,message):
        with self.connect() as db,db:
            db.execute('BEGIN IMMEDIATE')
            plan_id,separator,_=task_id.partition(':')
            if separator and not db.execute('SELECT 1 FROM daily_plans WHERE id=?',(plan_id,)).fetchone():
                row=db.execute("SELECT * FROM tasks WHERE id=? AND state='running'",(task_id,)).fetchone()
                self._finish(db,row,'cancelled',{'message':'每日计划已停止。'},time.time())
                return
            db.execute("UPDATE tasks SET run_at=?,result=?,state='queued' WHERE id=? AND state='running'",
                       (due,json.dumps({'round':round_number,'message':message},ensure_ascii=False),task_id))

    def finish(self,task_id,state,result,now=None):
        now=time.time() if now is None else now
        with self.connect() as db,db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute("SELECT * FROM tasks WHERE id=? AND state='running'",(task_id,)).fetchone()
            if not row:
                raise TaskError('任务执行状态已变化，请核对结果。')
            self._finish(db,row,state,result,now)

    def cancel(self,task_id,now=None):
        now=time.time() if now is None else now
        with self.connect() as db,db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute("SELECT * FROM tasks WHERE id=? AND state='queued'",(task_id,)).fetchone()
            if not row:
                raise TaskError('仅能取消尚未执行的任务；已提交的订单请在我的预约中处理。')
            self._finish(db,row,'cancelled',{'message':'用户取消待执行任务。'},now)
        return self.get(task_id)

    def notices(self):
        with self.connect() as db:
            rows=db.execute('SELECT * FROM notifications ORDER BY id DESC LIMIT 200').fetchall()
            unread=db.execute('SELECT COUNT(*) FROM notifications WHERE read=0').fetchone()[0]
            return dict(unread=unread,records=[dict(id=r['id'],task_id=r['task_id'],created_at=clock_text(r['created_at']),
                state=r['state'],title=r['title'],message=r['message'],read=bool(r['read'])) for r in rows])

    def mark_read(self):
        with self.connect() as db,db:
            db.execute('UPDATE notifications SET read=1 WHERE read=0')
        return self.notices()


def ordered_candidates(slots,spec,now=None):
    # A preference is a time range, with a deterministic free court within that time.
    for tier,times in (('preferred',spec.preferred),('backup',spec.backup)):
        for rank,slot_time in enumerate(times,1):
            if now is not None and spec.slot_start(slot_time)<=now:
                continue
            choices=[row for row in slots if row['date']==spec.target_date.isoformat() and row['time']==slot_time
                     and row['price']==0 and row['remaining']>0 and row['status']=='available']
            if choices:
                yield tier,rank,sorted(choices,key=lambda row:str(row['area']))[0]


class TaskScheduler:
    def __init__(self,service,store=None,power=None):
        self.service=service
        self.store=store or TaskStore()
        self.stopping=threading.Event()
        self.thread=None
        self.execution_lock=threading.Lock()
        self.power = power or TaskPowerGuard()

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.stopping.clear()
        self.thread=threading.Thread(target=self._loop,name='sportmate-reservations',daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(timeout=12)

    def request_stop_if_idle(self):
        # Claiming and executing must be atomic with respect to desktop shutdown.
        if not self.execution_lock.acquire(blocking=False):
            return False
        try:
            self.stopping.set()
            return True
        finally:
            self.execution_lock.release()

    def _loop(self):
        try:
            while not self.stopping.is_set():
                try:
                    self.power.update(self.store.pending_count() > 0)
                    self.run_once()
                    self.power.update(self.store.pending_count() > 0)
                except Exception as error:
                    # A claimed task remains durably running and is marked unknown on recovery.
                    logger.warning('预约任务调度异常 type=%s',type(error).__name__)
                self.stopping.wait(1)
        finally:
            self.power.close()

    def create(self,spec):
        with self.service.lock:
            provider=self.service.provider
            if not provider:
                raise TaskError('请登录学校账号并选择场馆项目后创建任务。')
            # Use the official selection associated with the verified account.
            scope=provider.venues.get((spec.stadium_id,spec.venue_id))
            if not scope or scope['category_id']!=spec.category_id or scope.get('paid'):
                raise TaskError('请先查询官方免费运动项目，再创建预约任务。')
            uid=provider.api.get_uid()
            if not uid:
                raise TaskError('学校账号无法确认，请重新登录。')
            public={key:scope[key] for key in ('stadium_id','venue_id','category_id','stadium_name','project_name','campus')}
            return self.store.create(spec,public,digest(str(uid)))

    def run_once(self,now=None):
        with self.execution_lock:
            if self.stopping.is_set():
                return None
            return self._run_once(now)

    def _run_once(self,now=None):
        now=time.time() if now is None else now
        task=self.store.claim(now)
        if not task:
            return None
        try:
            state,result=self.execute(task)
        except Exception:
            state,result='unknown',{'message':'任务执行出现异常，请核对官方订单。未自动重复提交。'}
        spec=TaskSpec.model_validate(task['spec'])
        if spec.monitor and state in ('no_match','retry'):
            previous_round=(task['result'] or {}).get('round',0)
            interval=spec.monitor.interval_minutes*60
            first_retry=spec.first_retry()
            elapsed_round=int((max(now,time.time())-first_retry)//interval)+1
            next_round=max(previous_round+1,elapsed_round+1)
            next_due=first_retry+(next_round-1)*interval
            if next_round<=spec.monitor.rounds and next_due<spec.deadline():
                self.store.defer(task['id'],next_due,next_round,result['message'])
                return self.store.get(task['id'])
            state='no_match' if state=='no_match' else 'failed'
            result={'message':f"捡漏已结束。{result['message']}"}
        self.store.finish(task['id'],state,result)
        return self.store.get(task['id'])

    def execute(self,task):
        spec=TaskSpec.model_validate(task['spec'])
        with self.service.lock:
            if time.time()>spec.deadline():
                return 'missed',{'message':'等待其他操作时超过执行窗口。'}
            provider=self.service.provider
            if provider is not None:
                prepared=provider.bookings.challenge
                if prepared and time.monotonic()-prepared[2]<=120:
                    return 'failed',{'message':'有手动预约验证码正在确认，本次任务未执行。'}
            if hasattr(self.service, 'ensure_session'):
                try:
                    self.service.ensure_session()
                except (RequestException,SchoolReadUnavailable):
                    return ('retry' if spec.monitor else 'failed'),{'message':'暂时无法连接学校，请检查网络。'}
                except Exception:
                    return 'failed',{'message':'无法恢复学校登录，请重新认证。'}
                provider=self.service.provider
            elif provider is None:
                if self.service.status in ('initializing','waiting','scanned','verifying'):
                    return 'failed',{'message':'登录认证尚未完成。'}
                try:
                    self.service.restore()
                except Exception:
                    return 'failed',{'message':'无法恢复学校登录，请重新扫码。'}
                provider=self.service.provider
            if provider is None:
                return 'failed',{'message':'学校账号尚未登录。'}
            prepared=provider.bookings.challenge
            if prepared and time.monotonic()-prepared[2]<=120:
                return 'failed',{'message':'有手动预约验证码正在确认，本次任务未执行。'}
            try:
                if not hasattr(self.service, 'ensure_session'):
                    self.service.query('verify')
                uid=provider.api.get_uid()
                if not uid or digest(str(uid))!=task['account_hash']:
                    return 'failed',{'message':'当前学校账号与任务创建账号不一致。'}
                self.service.query('home')
                projects=self.service.query('projects',spec.stadium_id)
                scope=next((p for p in projects if p['venue_id']==spec.venue_id and p['category_id']==spec.category_id),None)
                if not scope or scope.get('paid'):
                    return 'failed',{'message':'官方项目已变化或不再免费预约。'}
                inventory=self.service.query('slots',spec.stadium_id,spec.venue_id)
                if self.service.provider is not provider:
                    return 'failed',{'message':'预约准备期间登录会话发生变化，请重新创建任务。'}
                if inventory['can_choose'] is False or inventory['minimum_people']>1:
                    return 'failed',{'message':'学校未确认单人预约资格。'}
            except (RequestException,SchoolReadUnavailable):
                return ('retry' if spec.monitor else 'failed'),{'message':'学校场馆查询暂不可用。'}
            except Exception:
                return 'failed',{'message':'学校会话或场馆查询失败，本次任务未提交预约。'}
            for tier,rank,slot in ordered_candidates(inventory['slots'],spec,time.time() if spec.monitor else None):
                if time.time()>spec.deadline():
                    return 'missed',{'message':'场次检查超出执行窗口，未提交预约。'}
                try:
                    challenge=provider.prepare_booking(slot['slot_token'])
                except SlotUnavailable:
                    continue
                except (RequestException,SchoolReadUnavailable):
                    return ('retry' if spec.monitor else 'failed'),{'message':'预约准备时学校接口暂不可用。'}
                except Exception:
                    return 'failed',{'message':'学校预约预校验未通过，本次任务未提交预约。'}
                code=challenge.get('suggestion','')
                if not re.fullmatch(r'[A-Za-z0-9]{4}',code):
                    provider.bookings.challenge=None
                    return ('retry' if spec.monitor else 'failed'),{'message':'验证码识别失败，本轮未提交预约。'}
                if spec.monitor and (time.time()>spec.deadline() or time.time()>=spec.slot_start(slot['time'])):
                    provider.bookings.challenge=None
                    continue
                # Only a single final submission is attempted. Any rejection or
                # uncertain outcome stops the task rather than moving to another slot.
                try:
                    result=provider.submit_booking(challenge['challenge'],code)
                except BookingOutcomeUnknown as error:
                    return 'unknown',{'message':str(error),'strategy':tier,'rank':rank,'slot':challenge['slot']}
                except BookingRejected as error:
                    if spec.monitor and error.sold_out:
                        return 'no_match',{'message':'提交时名额已被约走。'}
                    return 'failed',{'message':str(error),'strategy':tier,'rank':rank,'slot':challenge['slot']}
                except BookingError as error:
                    return 'failed',{'message':str(error),'strategy':tier,'rank':rank,'slot':challenge['slot']}
                except Exception:
                    return 'unknown',{'message':'提交阶段出现异常，请核对官方订单。','strategy':tier,'rank':rank,'slot':challenge['slot']}
                return ('success' if result.get('official_confirmed') else 'unconfirmed'),dict(result,strategy=tier,rank=rank)
            return 'no_match',{'message':'首选和备选时段均没有符合条件的免费可用场次。'}
