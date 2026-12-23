"""Desktop-only loopback server. The parent owns the child via a stdin pipe."""
import os
import socket
import sys
import threading
import time

import uvicorn

from backend.main import create_app


def main():
    token = os.environ.pop('SPORTMATE_DESKTOP_TOKEN', '')
    if len(token) < 32:
        raise RuntimeError('Desktop launch token missing')
    server = uvicorn.Server(uvicorn.Config(
        create_app(desktop_token=token, shutdown=lambda: setattr(server, 'should_exit', True)),
        host='127.0.0.1', access_log=False, log_level='warning',
        loop='asyncio', http='h11', ws='none', lifespan='on',
    ))
    listener = socket.socket()
    listener.bind(('127.0.0.1', 0))
    listener.listen(128)

    def watch_parent():
        # EOF also covers an unexpected desktop process termination.
        sys.stdin.buffer.read()
        scheduler = server.config.app.state.scheduler
        while not scheduler.request_stop_if_idle():
            time.sleep(1)
        server.should_exit = True

    threading.Thread(target=watch_parent, daemon=True).start()
    print(f'SPORTMATE_PORT={listener.getsockname()[1]}', flush=True)
    try:
        server.run(sockets=[listener])
    finally:
        listener.close()


def check_ocr():
    # Build verification using a synthetic image, without contacting school services.
    from io import BytesIO
    from PIL import Image, ImageDraw, ImageFont
    from backend.booking import CaptchaRecognizer

    image = Image.new('RGB', (120, 42), 'white')
    ImageDraw.Draw(image).text((12, 6), 'a2b3', font=ImageFont.load_default(size=28), fill='black')
    payload = BytesIO()
    image.save(payload, format='PNG')
    assert CaptchaRecognizer().recognize(payload.getvalue()) == 'a2b3'
    print('OCR_PACKAGE_CHECK=OK')


def check_credentials():
    # Verify packaged OS storage and the CAS cipher with synthetic credentials.
    import tempfile
    from pathlib import Path
    from backend.credentials import SessionStore, PasswordStore
    from backend.vendor.cas_password import encrypt_cas_password

    if sys.platform not in ('win32', 'darwin'):
        raise RuntimeError('Native credential check requires Windows or macOS')
    with tempfile.TemporaryDirectory(prefix='sportmate-credentials-test-') as directory:
        path = Path(directory) / 'session.bin'
        store = SessionStore(path)
        password_path = Path(directory) / 'credentials.bin'
        passwords = PasswordStore(password_path)
        try:
            assert store.load() is None and passwords.load() is None
            store.save('fixture-session', 'fixture-account')
            passwords.save('fixture-user', 'fixture-password', 'fixture-account')
            assert SessionStore(path).load() == 'fixture-session'
            assert SessionStore(path).load_uid() == 'fixture-account'
            assert PasswordStore(password_path).load()['password'] == 'fixture-password'
            if sys.platform == 'darwin':
                assert not path.exists() and not password_path.exists()
            else:
                assert b'fixture-password' not in password_path.read_bytes()
            assert encrypt_cas_password('fixture-password', '0123456789abcdef') != 'fixture-password'
            store.clear()
            assert store.load() is None and passwords.load() is not None
            passwords.clear()
            assert passwords.load() is None
        finally:
            store.clear()
            passwords.clear()
    print('CREDENTIALS_PACKAGE_CHECK=OK')


def check_power():
    from backend.power import desktop_power_guard
    guard = desktop_power_guard()
    assert guard.supported
    try:
        guard.update(True)
        assert guard.active and not guard.error
        if sys.platform == 'darwin':
            import subprocess
            result = subprocess.run(['/usr/bin/pmset', '-g', 'assertions'], capture_output=True, text=True, check=True)
            assert 'XMU SportMate pending reservation task' in result.stdout
    finally:
        guard.close()
    assert not guard.active
    print('POWER_PACKAGE_CHECK=OK')


if __name__ == '__main__':
    if sys.argv[1:] in (['--check-keychain'], ['--check-credentials']):
        check_credentials()
    elif sys.argv[1:] == ['--check-power']:
        check_power()
    elif sys.argv[1:] == ['--check-ocr']:
        check_ocr()
    else:
        main()
