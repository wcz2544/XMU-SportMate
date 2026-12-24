"""FastAPI entry point for the local SportMate dashboard."""

from pathlib import Path
import os
import secrets
import sys
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response, FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, SecretStr

from .service import SportMate, SessionStore, ServiceError, SessionExpired
from .vendor.catalog import CatalogError
from .booking import BookingError
from .config import ConfigStore, ConfigError, Preferences, Favorite
from .tasks import TaskStore, TaskScheduler, TaskSpec, TaskError
from .power import desktop_power_guard


class TokenRequest(BaseModel):
    token: str = Field(min_length=8,max_length=100)


class BookingRequest(BaseModel):
    challenge: str = Field(min_length=8,max_length=100)
    code: str = Field(min_length=4,max_length=4)


class PasswordRequest(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: SecretStr = Field(min_length=1, max_length=32)
    remember: bool = False


class LoginCaptchaRequest(BaseModel):
    code: str = Field(min_length=1, max_length=10)


class FavoriteRequest(BaseModel):
    favorite: Favorite
    enabled: bool


def create_app(service=None,config_store=None,task_store=None, desktop_token=None, shutdown=None):
    service = service or SportMate(SessionStore(os.environ.get('SPORTMATE_SESSION_PATH')))
    config_store = config_store or ConfigStore()
    task_store = task_store or TaskStore()
    scheduler = TaskScheduler(service,task_store, power=desktop_power_guard() if desktop_token else None)

    @asynccontextmanager
    async def lifespan(app):
        if hasattr(service, 'start_maintenance'):
            service.start_maintenance(lambda: config_store.read().preferences.auto_restore)
        scheduler.start()
        try:
            yield
        finally:
            scheduler.stop()
            if hasattr(service, 'stop_maintenance'):
                service.stop_maintenance()

    app = FastAPI(title='XMU SportMate', version='1.4.0', docs_url=None, redoc_url=None, openapi_url=None,lifespan=lifespan)

    @app.middleware('http')
    async def local_guard(request: Request, call_next):
        host = request.headers.get('host', '').split(':')[0]
        if host not in ('127.0.0.1', 'localhost', 'testserver'):
            return JSONResponse({'detail': '仅允许本地访问'}, status_code=403)
        if desktop_token and not secrets.compare_digest(
            request.headers.get('x-sportmate-desktop', '').encode(), desktop_token.encode()
        ):
            return JSONResponse({'detail': '桌面会话校验失败'}, status_code=403)
        if request.url.path.startswith('/api/'):
            origin = request.headers.get('origin')
            if origin and origin != f'http://{request.headers["host"]}':
                return JSONResponse({'detail': '来源校验失败'}, status_code=403)
            if request.method == 'POST' and request.headers.get('x-sportmate') != 'local':
                return JSONResponse({'detail': '请求校验失败'}, status_code=403)
        response = await call_next(request)
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['X-Frame-Options'] = 'DENY'
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, error):
        if request.url.path.startswith('/api/login/password'):
            return JSONResponse({'detail': '请输入有效的账号、密码或验证码。'}, status_code=422)
        # Preserve FastAPI's standard error format for other request types.
        from fastapi.exception_handlers import request_validation_exception_handler
        return await request_validation_exception_handler(request, error)

    @app.exception_handler(SessionExpired)
    def expired(request, error):
        return JSONResponse({'detail': str(error)}, status_code=401)

    @app.exception_handler(ServiceError)
    @app.exception_handler(CatalogError)
    @app.exception_handler(BookingError)
    @app.exception_handler(ConfigError)
    @app.exception_handler(TaskError)
    def failed(request, error):
        return JSONResponse({'detail': str(error)}, status_code=503)

    if desktop_token and shutdown:
        @app.get('/api/desktop/health')
        def desktop_health():
            return {'ready': True, 'version': app.version}

        @app.post('/api/desktop/shutdown')
        def desktop_shutdown():
            if not scheduler.request_stop_if_idle():
                return JSONResponse({'detail': '预约任务正在执行，请等待结果后退出。'}, status_code=409)
            shutdown()
            return {'ok': True}

    app.state.scheduler = scheduler

    @app.get('/api/config')
    def config():
        return config_store.read()

    @app.post('/api/config/preferences')
    def preferences(request: Preferences):
        return config_store.update_preferences(request)

    @app.post('/api/config/favorite')
    def favorite(request: FavoriteRequest):
        return config_store.favorite(request.favorite,request.enabled)

    @app.post('/api/config/reset')
    def reset():
        return config_store.reset()

    monitoring_supported = bool(desktop_token and sys.platform == 'darwin')

    @app.get('/api/tasks')
    def tasks():
        return {'records':task_store.list(), 'power':scheduler.power.snapshot(),
                'monitoring_supported':monitoring_supported, 'plans':task_store.plans() if monitoring_supported else []}

    @app.post('/api/tasks/create')
    def create_task(request: TaskSpec):
        if (request.daily or request.monitor) and not monitoring_supported:
            raise TaskError('每日预约与捡漏适用于 macOS 桌面版。')
        return scheduler.create(request)

    @app.post('/api/tasks/plans/{plan_id}/cancel')
    def cancel_daily_plan(plan_id: str):
        if not monitoring_supported:
            raise TaskError('每日预约适用于 macOS 桌面版。')
        task_store.cancel_plan(plan_id)
        return {'ok':True}

    @app.post('/api/tasks/{task_id}/cancel')
    def cancel_task(task_id: str):
        return task_store.cancel(task_id)

    @app.get('/api/notifications')
    def notifications():
        return task_store.notices()

    @app.post('/api/notifications/read')
    def mark_notifications_read():
        return task_store.mark_read()

    @app.get('/api/state')
    def state():
        return service.snapshot()

    @app.post('/api/login/start')
    def login():
        return service.start_login()

    @app.get('/api/login/qr')
    def qr():
        with service.lock:
            if service.qr is None:
                return Response(status_code=404)
            image = service.qr
            mime = 'image/png' if image.startswith(b'\x89PNG') else 'image/jpeg' if image.startswith(b'\xff\xd8') else 'image/gif'
            return Response(image, media_type=mime)

    @app.post('/api/login/password/start')
    def password_login(request: PasswordRequest):
        if not request.username.strip():
            return JSONResponse({'detail': '请输入有效的学校账号。'}, status_code=422)
        return service.start_password(request.username.strip(), request.password.get_secret_value(), request.remember)

    @app.post('/api/login/password/confirm')
    def confirm_password(request: LoginCaptchaRequest):
        return service.confirm_password(request.code.strip())

    @app.get('/api/login/password/captcha')
    def password_captcha():
        with service.lock:
            if service.password_captcha is None:
                return Response(status_code=404)
            image = service.password_captcha
            mime = 'image/png' if image.startswith(b'\x89PNG') else 'image/jpeg' if image.startswith(b'\xff\xd8') else 'image/gif'
            return Response(image, media_type=mime)

    @app.post('/api/login/password/forget')
    def forget_password():
        return service.forget_password()

    @app.post('/api/login/cancel')
    def cancel_login():
        return service.cancel_login()

    @app.post('/api/login/restore')
    def restore():
        return service.restore()

    @app.post('/api/logout')
    def logout():
        return service.logout()

    @app.get('/api/catalog')
    def catalog():
        return service.query('home')

    @app.get('/api/stadiums/{category_id}')
    def stadiums(category_id: str):
        return service.query('category', category_id)

    @app.get('/api/venues/{stadium_id}')
    def venues(stadium_id: str):
        return service.query('projects', stadium_id)

    @app.get('/api/slots/{stadium_id}/{venue_id}')
    def slots(stadium_id: str, venue_id: str):
        return service.query('slots', stadium_id, venue_id)

    @app.post('/api/booking/prepare')
    def prepare(request: TokenRequest):
        return service.query('prepare_booking',request.token)

    @app.post('/api/booking/submit')
    def submit(request: BookingRequest):
        return service.query('submit_booking',request.challenge,request.code)

    @app.post('/api/booking/dismiss')
    def dismiss(request: TokenRequest):
        return service.query('dismiss_booking',request.token)

    @app.get('/api/orders')
    def orders(page: int=1):
        return service.query('orders',page)

    @app.get('/api/orders/{token}')
    def order_details(token: str):
        return service.query('order_details',token)

    @app.post('/api/orders/cancel')
    def cancel(request: TokenRequest):
        return service.query('cancel_order',request.token)

    dist = Path(__file__).resolve().parents[1] / 'frontend' / 'dist'
    if dist.is_dir():
        app.mount('/assets', StaticFiles(directory=dist / 'assets'), name='assets')

        @app.get('/')
        def index():
            return FileResponse(dist / 'index.html')
    return app


app = create_app()
