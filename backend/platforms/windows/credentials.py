"""Windows DPAPI storage for credentials owned by the current user."""
import os
import json


def read(path):
    import win32crypt
    return json.loads(win32crypt.CryptUnprotectData(path.read_bytes(), None, None, None, 1)[1])


def write(path, value):
    import win32crypt
    encrypted = win32crypt.CryptProtectData(json.dumps(value).encode(), None, None, None, None, 1)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_bytes(encrypted)
    os.replace(temporary, path)


def clear(path):
    path.unlink(missing_ok=True)
