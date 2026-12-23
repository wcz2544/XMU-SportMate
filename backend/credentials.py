"""Shared credential interface, with independent OS-backed protection."""
import hashlib
import sys
from pathlib import Path

from .paths import data_directory


class ProtectedStore:
    def __init__(self, path, service):
        self.path = Path(path)
        self.keychain_account = hashlib.sha256(str(self.path.resolve()).encode()).hexdigest()
        self.keychain_service = service

    @staticmethod
    def _mac_keychain():
        from .platforms.macos.credentials import keychain
        return keychain()

    def read(self):
        try:
            if sys.platform == 'darwin':
                from .platforms.macos import credentials
                return credentials.read(self._mac_keychain(), self.keychain_service, self.keychain_account)
            if sys.platform == 'win32' and self.path.exists():
                from .platforms.windows import credentials
                return credentials.read(self.path)
        except Exception:
            return None
        return None

    def write(self, value):
        if sys.platform == 'darwin':
            from .platforms.macos import credentials
            credentials.write(self._mac_keychain(), self.keychain_service, self.keychain_account, value)
        elif sys.platform == 'win32':
            from .platforms.windows import credentials
            credentials.write(self.path, value)
        else:
            raise RuntimeError('系统凭据存储不可用')

    def clear(self):
        if sys.platform == 'darwin':
            from .platforms.macos import credentials
            credentials.clear(self._mac_keychain(), self.keychain_service, self.keychain_account)
        elif sys.platform == 'win32':
            from .platforms.windows import credentials
            credentials.clear(self.path)


class SessionStore(ProtectedStore):
    def __init__(self, path=None):
        super().__init__(path or data_directory() / 'session.bin', 'cn.sportmate.desktop.session')

    def load(self):
        return (self.read() or {}).get('sid')

    def load_uid(self):
        return (self.read() or {}).get('uid')

    def save(self, sid, uid=None):
        self.write({'sid': sid, 'uid': uid})


class PasswordStore(ProtectedStore):
    def __init__(self, path=None):
        super().__init__(path or data_directory() / 'credentials.bin', 'cn.sportmate.desktop.credentials')

    def load(self):
        data = self.read()
        if isinstance(data, dict) and all(isinstance(data.get(k), str) and data[k] for k in ('username','password','uid')):
            return data
        return None

    def save(self, username, password, uid):
        if not uid:
            raise ValueError('未确认学校账号身份')
        self.write({'username': username, 'password': password, 'uid': str(uid)})
