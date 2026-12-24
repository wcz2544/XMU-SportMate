from datetime import datetime, timedelta
from unittest.mock import patch

from requests import ConnectionError

from backend.booking import BookingOutcomeUnknown
from backend.tasks import BEIJING, MonitorSpec, TaskScheduler, TaskSpec, TaskStore
from test_v11 import Service


def make_schedule(tmp_path, *, monitor=None):
    starts = datetime(2026, 12, 25, 7, 2, tzinfo=BEIJING)
    task = TaskSpec(
        stadium_id='1', venue_id='2', category_id='3', run_at=starts,
        target_date=starts.date(), preferred=['09:00-10:00'], backup=['10:00-11:00'],
        confirmed=True, daily=True, monitor=monitor or MonitorSpec(),
    )
    service = Service()
    scheduler = TaskScheduler(service, TaskStore(tmp_path/'tasks.db'))
    with patch('backend.tasks.time.time', return_value=starts.timestamp()-60):
        plan = scheduler.create(task)
    return starts.timestamp(), service, scheduler, plan


def tick(scheduler, stamp):
    with patch('backend.tasks.time.time', return_value=stamp):
        return scheduler.run_once()


def test_daily_retry_recovers_after_disconnect_and_stops_after_one_booking(tmp_path):
    start, service, scheduler, plan = make_schedule(tmp_path)
    provider = service.provider
    provider.rows = []
    original = service.query

    def offline(method, *args):
        raise ConnectionError('offline')

    service.query = offline
    assert tick(scheduler, start)['state'] == 'queued'
    assert tick(scheduler, start+179) is None
    service.query = original
    assert tick(scheduler, start+180)['result']['round'] == 2
    provider.rows = [
        dict(slot_token=token, time=slot, date='2026-12-25', remaining=1, price=0, area='01', status='available')
        for token, slot in [('backup', '10:00-11:00'), ('preferred', '09:00-10:00')]
    ]
    result = tick(scheduler, start+360)
    assert result['state'] == 'success'
    assert result['result']['strategy'] == 'preferred'
    assert len(provider.submissions) == 1
    assert tick(scheduler, start+540) is None
    next_run = datetime.fromtimestamp(start, BEIJING)+timedelta(days=1)
    assert scheduler.store.plans()[0]['spec']['run_at'] == next_run.isoformat()
    next_task = tick(scheduler, next_run.timestamp())
    assert next_task['id'] != result['id']
    assert next_task['spec']['target_date'] == '2026-12-26'


def test_default_window_attempts_once_then_ten_rounds(tmp_path):
    start, service, scheduler, _ = make_schedule(tmp_path)
    service.provider.rows = []
    for index in range(10):
        result = tick(scheduler, start+index*180)
        assert result['state'] == 'queued'
        assert result['result']['round'] == index+1
    assert tick(scheduler, start+1800)['state'] == 'no_match'
    assert tick(scheduler, start+1980) is None
    assert not service.provider.submissions


def test_unknown_is_terminal_and_cancel_removes_future_plan(tmp_path):
    start, service, scheduler, plan = make_schedule(tmp_path)
    provider = service.provider
    provider.rows = [dict(slot_token='fixture', time='09:00-10:00', date='2026-12-25',
                          remaining=1, price=0, area='01', status='available')]
    with patch.object(provider, 'submit_booking', side_effect=BookingOutcomeUnknown('待核对')) as submit:
        assert tick(scheduler, start)['state'] == 'unknown'
        assert tick(scheduler, start+180) is None
        submit.assert_called_once()
    provider.rows = []
    tomorrow = start+86400
    assert tick(scheduler, tomorrow)['state'] == 'queued'
    scheduler.store.cancel_plan(plan['id'], now=tomorrow+30)
    assert not scheduler.store.plans()
    assert scheduler.store.pending_count() == 0
    assert tick(scheduler, tomorrow+180) is None
