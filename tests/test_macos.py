from pathlib import Path
from unittest.mock import Mock

from backend import paths, service
from backend.service import SessionStore


class FixtureKeychain:
    def __init__(self):
        self.items = {}

    def get_password(self, service_name, account):
        return self.items.get((service_name, account))

    def set_password(self, service_name, account, value):
        self.items[service_name, account] = value

    def delete_password(self, service_name, account):
        del self.items[service_name, account]


def test_macos_paths_and_secure_session(tmp_path, monkeypatch):
    keychain = FixtureKeychain()
    monkeypatch.setattr(service.SessionStore, '_mac_keychain', staticmethod(lambda: keychain))
    with monkeypatch.context() as ctx:
        ctx.setattr(paths.sys, 'platform', 'darwin')
        ctx.setattr(Path, 'home', classmethod(lambda cls: tmp_path))
        expected = tmp_path / 'Library' / 'Application Support' / 'XMU SportMate'
        assert paths.data_directory() == expected
        store = SessionStore()
        assert store.path == expected/'session.bin'
        assert store.load() is None
        store.save('fixture-session', 'fixture-account')
        restored = SessionStore()
        assert restored.load() == 'fixture-session'
        assert restored.load_uid() == 'fixture-account'
        assert not store.path.exists()
        other = SessionStore(tmp_path/'other'/'session.bin')
        assert other.load() is None
        other.save('other-session', 'other-account')
        assert len(keychain.items) == 2
        restored.clear()
        assert store.load() is None
        assert other.load() == 'other-session'
        restored.clear()


def test_keychain_denied_has_no_plaintext_fallback(tmp_path, monkeypatch):
    keychain = Mock()
    keychain.get_password.side_effect = RuntimeError('keychain locked')
    monkeypatch.setattr(service.SessionStore, '_mac_keychain', staticmethod(lambda: keychain))
    with monkeypatch.context() as ctx:
        ctx.setattr(service.sys, 'platform', 'darwin')
        store = SessionStore(tmp_path/'session.bin')
        assert store.load() is None
        try:
            store.save('fixture-session')
        except RuntimeError:
            pass
        else:
            raise AssertionError('Keychain failure must be reported')
        assert not store.path.exists()
