import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from fastapi.testclient import TestClient

from backend.main import create_app
from backend.service import SessionStore, SportMate, SportsProvider
from backend.vendor.models import IntervalResponse


class MemoryStore:
    def __init__(self): self.value = None
    def load(self): return self.value
    def save(self, value): self.value = value
    def clear(self): self.value = None


class FixtureProvider:
    def __init__(self, sid): self.sid = sid
    def verify(self): assert self.sid == 'test-session'
    def home(self): return {'categories': [{'category_id': '8', 'name': '健身房'}], 'stadiums': [{'stadium_id': '1', 'name': '测试场馆', 'campus': '翔安'}]}
    def projects(self, stadium): return [{'venue_id': '2', 'stadium_id': stadium, 'project_name': '健身房'}]
    def slots(self, stadium, venue): return {'slots': [{'remaining': 3, 'total': 10}], 'stage': 'fixture'}


def test_local_session_and_api():
    store = MemoryStore()
    service = SportMate(store, provider_factory=FixtureProvider)
    client = TestClient(create_app(service))
    assert client.get('/api/catalog').status_code == 401
    assert client.post('/api/login/start').status_code == 403
    assert client.get('/api/state', headers={'Host':'not-local.example'}).status_code == 403
    assert client.get('/api/state', headers={'Origin':'https://other.example'}).status_code == 403
    store.save('test-session')
    headers = {'X-SportMate':'local'}
    assert client.post('/api/login/restore', headers=headers).json()['status'] == 'connected'
    assert 'test-session' not in client.get('/api/state').text
    assert client.get('/api/catalog').json()['categories'][0]['name'] == '健身房'
    assert client.get('/api/venues/1').json()[0]['venue_id'] == '2'
    assert client.get('/api/slots/1/2').json()['slots'][0]['remaining'] == 3
    assert client.post('/api/logout', headers=headers).json()['status'] == 'signed_out'
    assert store.load() is None
    assert client.get('/api/slots/1/2').status_code == 401


def test_upstream_slot_parsing_and_empty_single_court():
    payload = {'status':1,'data':{'venue_id':'2','is_can_choose':1,'time_slot_list':[
        {'date':'2026-12-21','time_range':'18:00-19:00','slots':[
            {'column_id':'3','area_name':'1号场','date':'2026-12-21','interval_id':'4','price':'0','selected':0,'max_count':1,'status':'available','select_type':0},
            {'column_id':'3','area_name':'1号场','date':'2026-12-21','interval_id':'5','price':'0','selected':1,'max_count':1,'status':'available','select_type':1},
            {'column_id':'9','area_name':'无权限场','date':'2026-12-21','interval_id':'6','price':'0','selected':0,'max_count':1,'status':'available','select_type':1}]}]}}
    provider = SportsProvider('fixture-session')
    provider.venues[('1','2')] = {'category_id':'3','user_range':json.dumps([3])}
    provider.api.get_intervals = Mock(return_value=IntervalResponse.from_dict(payload))
    data = provider.slots('1','2')
    assert len(data['slots']) == 2
    assert [(s['remaining'], s['status']) for s in data['slots']] == [(1,'available'),(0,'full')]


def test_dpapi_store_roundtrip():
    import sys
    if sys.platform != 'win32': return
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / 'session.bin'
        store = SessionStore(path)
        store.save('offline-fixture-token')
        assert b'offline-fixture-token' not in path.read_bytes()
        assert store.load() == 'offline-fixture-token'
        store.clear()
        assert not path.exists()


def test_cancel_race_discards_old_login():
    store = MemoryStore()
    service = SportMate(store, provider_factory=FixtureProvider)
    generation = service.generation
    service.logout()
    service._activate(generation, 'test-session')
    assert service.snapshot()['status'] == 'signed_out'
    assert store.load() is None
