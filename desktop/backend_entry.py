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


def check_keychain():
    # Use a unique account in the OS Keychain, with synthetic data only.
    import tempfile
    from pathlib import Path
    from backend.service import SessionStore

    if sys.platform != 'darwin':
        raise RuntimeError('macOS Keychain check requires macOS')
    with tempfile.TemporaryDirectory(prefix='sportmate-keychain-test-') as directory:
        path = Path(directory) / 'session.bin'
        store = SessionStore(path)
        try:
            assert store.load() is None
            store.save('fixture-session', 'fixture-account')
            restored = SessionStore(path)
            assert restored.load() == 'fixture-session'
            assert restored.load_uid() == 'fixture-account'
            assert not path.exists()
            restored.clear()
            assert store.load() is None
        finally:
            store.clear()
    print('KEYCHAIN_PACKAGE_CHECK=OK')


if __name__ == '__main__':
    if sys.argv[1:] == ['--check-keychain']:
        check_keychain()
    elif sys.argv[1:] == ['--check-ocr']:
        check_ocr()
    else:
        main()
