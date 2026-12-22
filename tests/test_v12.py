from fastapi.testclient import TestClient

from backend.main import create_app
from backend.tasks import TaskStore
from backend.config import ConfigStore
from test_v11 import setup, Service


def test_desktop_token_and_idle_shutdown(tmp_path):
    token = 'x' * 64
    calls = []
    app = create_app(Service(), ConfigStore(tmp_path/'config.json'), TaskStore(tmp_path/'tasks.sqlite3'),
                     desktop_token=token, shutdown=lambda: calls.append(True))
    with TestClient(app) as client:
        assert client.get('/api/desktop/health').status_code == 403
        assert client.get('/api/config').status_code == 403
        headers = {'X-SportMate-Desktop': token, 'X-SportMate': 'local'}
        assert client.get('/api/desktop/health', headers=headers).json()['version'] == '1.2.0'
        app.state.scheduler.execution_lock.acquire()
        try:
            assert client.post('/api/desktop/shutdown', headers=headers).status_code == 409
            assert not calls
        finally:
            app.state.scheduler.execution_lock.release()
        assert client.post('/api/desktop/shutdown', headers=headers).status_code == 200
        assert calls == [True]
        assert app.state.scheduler.stopping.is_set()


def test_idle_shutdown_prevents_claim(tmp_path):
    _, scheduler, store, spec, task = setup(tmp_path)
    assert scheduler.request_stop_if_idle()
    assert scheduler.run_once(spec.run_at.timestamp()) is None
    assert store.get(task['id'])['state'] == 'queued'
