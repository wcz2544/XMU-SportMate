"""Local session, sports availability and single-slot reservation service."""

import sys
import json
import threading
import time

from requests import RequestException
from datetime import datetime

from .vendor.cas_client import CasQrLoginClient, AuthenticationUnavailable
from .vendor.cas_password import CasPasswordLoginClient
from .vendor.client import ApiClient
from .vendor.endpoints import XdtyApi
from .vendor.catalog import Catalog, CatalogError
from .booking import Bookings, BookingError
from .credentials import SessionStore, PasswordStore


class ServiceError(Exception):
    pass


class SchoolReadUnavailable(ServiceError):
    pass


class SessionExpired(ServiceError):
    pass


class SportsProvider:
    def __init__(self, sid):
        self.client = ApiClient()
        self.client.set_session_token(sid)
        self.api = XdtyApi(self.client)
        self.catalog = Catalog(self.api)
        self.stadiums = {}
        self.venues = {}
        self.bookings = Bookings(self)

    def bind_uid(self, uid):
        if uid:
            self.api._uid = str(uid)

    def close(self):
        self.client.session.close()

    def verify(self):
        response = self.client.post('public/index.php/index/stadium/mySubscribe', data={'p': 1})
        response.raise_for_status()
        data = response.json()
        if data.get('status') != 1:
            raise SessionExpired('学校登录会话已失效，请重新扫码。')
        rows = data.get('data')
        if isinstance(rows,list):
            uids = {str(row['uid']) for row in rows if isinstance(row,dict) and row.get('uid')}
            if len(uids) > 1 or (self.api._uid and uids and self.api._uid not in uids):
                raise SessionExpired('学校会话身份发生变化，请重新扫码。')
            if uids:
                self.bind_uid(next(iter(uids)))

    def home(self):
        self.bookings.challenge = None
        data = self.catalog.home()
        self.stadiums.update({s['stadium_id']: s for s in data['stadiums']})
        return data

    def category(self, category_id):
        self.bookings.challenge = None
        rows = self.catalog.stadiums(category_id)
        self.stadiums.update({s['stadium_id']: s for s in rows})
        return rows

    def projects(self, stadium_id):
        self.bookings.challenge = None
        if stadium_id not in self.stadiums:
            raise ServiceError('请先从场馆目录选择场馆。')
        rows = self.catalog.venues(stadium_id)
        for row in rows:
            if row.get('campus')=='其他':
                row['campus']=self.stadiums[stadium_id]['campus']
        self.venues.update({(row['stadium_id'], row['venue_id']): row for row in rows})
        return [{k: v for k, v in row.items() if k != 'user_range'} for row in rows]

    def slots(self, stadium_id, venue_id):
        self.bookings.refresh_choices(stadium_id,venue_id)
        selection = self.venues.get((stadium_id, venue_id))
        if selection is None:
            raise ServiceError('请先从场馆详情选择项目。')
        result = self.api.get_intervals(int(venue_id), int(stadium_id), int(selection['category_id']), selection['user_range'])
        if result.status == -1:
            raise SessionExpired('学校登录会话已失效，请重新扫码。')
        if result.status != 1 or str(result.venue_id) != venue_id:
            raise SchoolReadUnavailable('学校未返回有效的场次数据，请稍后重试。')
        allowed = {str(value) for value in json.loads(selection['user_range'])}
        slots = []
        for group in result.time_slot_list:
            for raw in group.slots:
                if raw.date != group.date or raw.column_id not in allowed:
                    continue
                # 单片球场返回 select_type=0 时，需要结合名额和锁定原因判断。
                empty_court = (selection['category_id'] in ('2', '3', '9') and raw.status == 'available'
                               and raw.max_count == 1 and raw.selected == 0 and raw.select_type == 0 and not raw.lock_reason)
                available = raw.is_available or empty_court
                capacity = max(0, raw.max_count - raw.selected) if available else 0
                token = self.bookings.add_choice(selection,group,raw,available)
                slots.append(dict(slot_token=token,date=group.date, time=group.time_range, area=raw.area_name,
                                  remaining=capacity, total=raw.max_count, booked=raw.selected,
                                  price=raw.price if raw.price >= 0 else None,
                                  status='available' if available else ('full' if raw.max_count > 0 and raw.selected >= raw.max_count else 'unavailable')))
        return dict(stage='live', fetched_at=datetime.now().astimezone().isoformat(timespec='seconds'),
                    can_choose=result.is_can_choose, minimum_people=result.minimum_people, slots=slots)

    def prepare_booking(self, token):
        return self.bookings.prepare(token)

    def submit_booking(self, challenge, code):
        return self.bookings.submit(challenge,code)

    def dismiss_booking(self, challenge):
        return self.bookings.dismiss(challenge)

    def orders(self, page):
        return self.bookings.orders(page)

    def order_details(self, token):
        return self.bookings.detail(token)

    def cancel_order(self, token):
        return self.bookings.cancel(token)


class SportMate:
    AUTHENTICATING = ('initializing', 'waiting', 'scanned', 'verifying', 'password_challenge')
    HEALTH_INTERVAL = 300
    PASSWORD_CHALLENGE_SECONDS = 180

    def __init__(self, store=None, login_factory=CasQrLoginClient, provider_factory=SportsProvider,
                 password_factory=CasPasswordLoginClient, password_store=None):
        self.store = store or SessionStore()
        self.password_store = password_store
        if self.password_store is None and isinstance(self.store, SessionStore):
            self.password_store = PasswordStore(self.store.path.with_name('credentials.bin'))
        self.login_factory = login_factory
        self.password_factory = password_factory
        self.provider_factory = provider_factory
        self.lock = threading.RLock()
        self.generation = 0
        self.provider = None
        self.qr = None
        self.password_captcha = None
        self.pending_password = None
        self.status = 'signed_out'
        self.message = '请使用账号密码或企业微信扫码登录厦大统一身份认证。'
        self.saved_session = bool(self.store.load())
        self.saved_password = bool(self._remembered())
        self.manual_logout = False
        self.checked_at = None
        self.reauth_blocked = False
        self.auto_restore_enabled = lambda: True
        self.maintenance_stop = threading.Event()
        self.maintenance_thread = None

    def _remembered(self):
        return self.password_store.load() if self.password_store else None

    def snapshot(self):
        with self.lock:
            return dict(status=self.status, message=self.message, qr_ready=self.qr is not None,
                        password_captcha_ready=self.password_captcha is not None,
                        saved_password=self.saved_password, saved_session=self.saved_session,
                        checked_at=self.checked_at, generation=self.generation)

    def _discard_pending_password(self):
        if self.pending_password:
            self.pending_password[0].session.close()
        self.pending_password = None
        self.password_captcha = None

    def _begin_auth(self, status, message):
        self.generation += 1
        self._discard_pending_password()
        self._close_provider()
        self.qr = None
        self.status, self.message = status, message
        return self.generation

    def start_login(self):
        with self.lock:
            if self.status in self.AUTHENTICATING:
                return self.snapshot()
            self.reauth_blocked = True
            self.manual_logout = True
            generation = self._begin_auth('initializing', '正在向厦大认证服务申请二维码…')
            threading.Thread(target=self._login_worker, args=(generation,), daemon=True).start()
            return self.snapshot()

    def _transition(self, generation, status, message, qr=None):
        with self.lock:
            if generation != self.generation:
                return False
            self.status, self.message, self.qr = status, message, qr
            return True

    def _activate(self, generation, sid, uid=None, expected_uid=None):
        provider = self.provider_factory(sid)
        try:
            if hasattr(provider, 'bind_uid'):
                provider.bind_uid(uid)
            provider.verify()
            verified_uid = getattr(getattr(provider, 'api', None), '_uid', None) or uid
            if expected_uid and str(verified_uid) != str(expected_uid):
                raise AuthenticationUnavailable('重新认证的学校账号与保存的账号不一致。')
            with self.lock:
                if generation != self.generation:
                    return None
                self._close_provider()
                self.manual_logout = False
                self.reauth_blocked = False
                self.provider = provider
                provider = None
                try:
                    if isinstance(self.store, SessionStore):
                        self.store.save(sid, verified_uid)
                    else:
                        self.store.save(sid)
                    self.saved_session = True
                    note = '登录成功，学校会话已验证。'
                except Exception:
                    self.saved_session = False
                    note = '登录成功，凭据无法加密保存，本次运行仍可查询。'
                remembered = self._remembered()
                if remembered and (not verified_uid or remembered['uid'] != str(verified_uid)):
                    try:
                        self.password_store.clear()
                        self.saved_password = False
                    except Exception:
                        self.reauth_blocked = True
                        note += ' 旧账号的密码未能清除，请检查系统凭据存储。'
                self.checked_at = datetime.now().astimezone().isoformat(timespec='seconds')
                self._transition(generation, 'connected', note)
                return str(verified_uid) if verified_uid else ''
        finally:
            if provider is not None and hasattr(provider, 'close'):
                provider.close()

    def _login_worker(self, generation):
        client = self.login_factory()
        try:
            _, image = client.init_qr_session()
            if not self._transition(generation, 'waiting', '使用企业微信扫描二维码并点击确认登录。', image):
                return
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline:
                time.sleep(2)
                with self.lock:
                    if generation != self.generation:
                        return
                code, _ = client.check_status()
                if code == '1':
                    if not self._transition(generation, 'verifying', '正在验证学校体育预约会话…'):
                        return
                    result = client.exchange_and_login()
                    self._activate(generation, result['phpsessid'], result.get('auth_params', {}).get('uid'))
                    return
                if code == '2':
                    self._transition(generation, 'scanned', '已扫码，请在手机点击确认。', image)
                if code == '3':
                    break
            self._transition(generation, 'expired', '二维码已过期，请重新获取。')
        except AuthenticationUnavailable as error:
            self._transition(generation, 'error', str(error))
        except Exception:
            self._transition(generation, 'error', '无法完成学校认证，请检查校园网连接或稍后重新登录。')
        finally:
            if hasattr(client, 'session'):
                client.session.close()

    def start_password(self, username, password, remember):
        with self.lock:
            if self.status in self.AUTHENTICATING:
                return self.snapshot()
            self.reauth_blocked = True
            self.manual_logout = True
            generation = self._begin_auth('verifying', '正在核对学校账号登录要求…')
        client = self.password_factory()
        retained = False
        try:
            image = client.begin(username)
            if image is not None:
                with self.lock:
                    if generation == self.generation:
                        self.pending_password = (client, username, password, remember, generation,
                                                 time.monotonic() + self.PASSWORD_CHALLENGE_SECONDS)
                        self.password_captcha = image
                        self.status, self.message = 'password_challenge', '请输入学校登录验证码。'
                        retained = True
                    return self.snapshot()
            self._submit_password(client, username, password, remember, generation)
        except AuthenticationUnavailable as error:
            self._transition(generation, 'error', str(error))
        except Exception:
            self._transition(generation, 'error', '学校账号登录失败，请检查网络或使用扫码登录。')
        finally:
            if not retained:
                client.session.close()
        return self.snapshot()

    def confirm_password(self, captcha):
        with self.lock:
            pending = self.pending_password
            if not pending or time.monotonic() >= pending[-1]:
                self._discard_pending_password()
                self._transition(self.generation, 'error', '学校登录验证码已过期，请重新登录。')
                return self.snapshot()
            client, username, password, remember, generation, _ = pending
            self.pending_password = None
            self.password_captcha = None
            self.status, self.message = 'verifying', '正在验证账号密码及验证码…'
        try:
            self._submit_password(client, username, password, remember, generation, captcha)
        except AuthenticationUnavailable as error:
            self._transition(generation, 'error', str(error))
        except Exception:
            self._transition(generation, 'error', '学校登录未完成，请重新登录。')
        finally:
            client.session.close()
        return self.snapshot()

    def _submit_password(self, client, username, password, remember, generation, captcha=''):
        result = client.submit(password, captcha)
        uid = self._activate(generation, result['phpsessid'], result.get('auth_params', {}).get('uid'))
        with self.lock:
            if uid is None or generation != self.generation or not self.password_store:
                return
            try:
                if remember:
                    self.password_store.save(username, password, uid)
                    self.saved_password = True
                    self.message += ' 已安全保存账号密码。'
                else:
                    self.password_store.clear()
                    self.saved_password = False
            except Exception:
                self.reauth_blocked = True
                self.message += ' 无法更新本机保存的密码，请检查系统凭据存储。'

    def _expire_session(self):
        self._close_provider()
        self.saved_session = False
        try:
            self.store.clear()
        except Exception:
            pass
        self.status, self.message = 'expired', '学校登录会话已失效。'

    def _recover_locked(self, use_password=True, *, report_network_error=False):
        if self.status in self.AUTHENTICATING:
            raise ServiceError('登录认证尚未完成。')
        sid = self.store.load()
        remembered = self._remembered() if use_password and not self.reauth_blocked else None
        if not sid and not remembered:
            raise ServiceError('没有可恢复的登录会话，请重新登录。')
        generation = self._begin_auth('verifying', '正在核对已保存的会话…')
        if sid:
            try:
                self._activate(generation, sid, self.store.load_uid() if hasattr(self.store, 'load_uid') else None)
                return self.snapshot()
            except SessionExpired:
                self._expire_session()
            except RequestException:
                self._transition(generation, 'error', '会话核对失败，请检查校园网后重试。')
                if report_network_error:
                    raise SchoolReadUnavailable(self.message) from None
                return self.snapshot()
            except Exception:
                self._transition(generation, 'error', '会话核对失败，请检查校园网后重试。')
                return self.snapshot()
        if remembered is None:
            self._transition(generation, 'expired', '学校会话已失效，请重新登录。')
            return self.snapshot()
        self._transition(generation, 'verifying', '学校会话已失效，正在使用已保存的账号重新认证…')
        client = self.password_factory()
        try:
            if client.begin(remembered['username']) is not None:
                raise AuthenticationUnavailable('学校要求登录验证码，请手动完成认证。')
            result = client.submit(remembered['password'])
            self._activate(generation, result['phpsessid'], result.get('auth_params', {}).get('uid'),
                           expected_uid=remembered['uid'])
        except AuthenticationUnavailable as error:
            self.reauth_blocked = True
            self._transition(generation, 'error', str(error))
        except Exception:
            self.reauth_blocked = True
            self._transition(generation, 'error', '自动重新认证未完成，请手动登录。')
        finally:
            client.session.close()
        return self.snapshot()

    def restore(self):
        with self.lock:
            # Explicit user action permits a fresh authentication attempt.
            self.reauth_blocked = False
            self.manual_logout = False
            return self._recover_locked()

    def ensure_session(self):
        """Check a session before a scheduled write; recover once if expired."""
        with self.lock:
            if self.manual_logout:
                raise SessionExpired('当前账号已主动退出，请重新登录。')
            if self.provider is not None:
                try:
                    self.provider.verify()
                    return
                except SessionExpired:
                    self._expire_session()
            if self.status in self.AUTHENTICATING:
                raise ServiceError('登录认证尚未完成。')
            self._recover_locked(use_password=self.auto_restore_enabled(),report_network_error=True)
            if self.provider is None:
                raise SessionExpired(self.message)

    def _maintain_once(self):
        with self.lock:
            if self.manual_logout or not self.auto_restore_enabled() or self.status in self.AUTHENTICATING:
                return
            # Leave signed-out users alone when no credentials are stored.
            if self.provider is None and not (self.store.load() or (not self.reauth_blocked and self._remembered())):
                return
            # A live manual booking challenge must retain its original session.
            if self.provider is not None:
                challenge = getattr(getattr(self.provider, 'bookings', None), 'challenge', None)
                if challenge and time.monotonic() - challenge[2] <= 120:
                    return
            self.ensure_session()

    def start_maintenance(self, enabled):
        self.auto_restore_enabled = enabled
        self.maintenance_stop.clear()

        def loop():
            next_check = 0.0
            while not self.maintenance_stop.is_set():
                try:
                    with self.lock:
                        if self.pending_password and time.monotonic() >= self.pending_password[-1]:
                            self._discard_pending_password()
                            self._transition(self.generation, 'error', '学校登录验证码已过期，请重新登录。')
                    if time.monotonic() >= next_check:
                        self._maintain_once()
                        next_check = time.monotonic() + self.HEALTH_INTERVAL
                except Exception:
                    next_check = time.monotonic() + self.HEALTH_INTERVAL
                self.maintenance_stop.wait(5)

        self.maintenance_thread = threading.Thread(target=loop, name='sportmate-session', daemon=True)
        self.maintenance_thread.start()

    def stop_maintenance(self):
        self.maintenance_stop.set()
        if self.maintenance_thread:
            self.maintenance_thread.join(timeout=2)
        with self.lock:
            self._discard_pending_password()

    def forget_password(self):
        with self.lock:
            if self.password_store:
                try:
                    self.password_store.clear()
                    self.saved_password = False
                except Exception:
                    raise ServiceError('无法清除保存的账号密码，请检查系统凭据存储。') from None
            self.reauth_blocked = True
            return self.snapshot()

    def cancel_login(self):
        with self.lock:
            if self.status not in self.AUTHENTICATING:
                return self.snapshot()
            self.manual_logout = True
            self.generation += 1
            self._discard_pending_password()
            self.qr = None
            self.reauth_blocked = True
            self.status, self.message = 'signed_out', '已取消登录。'
            return self.snapshot()

    def logout(self):
        with self.lock:
            self.manual_logout = True
            self.generation += 1
            self._close_provider()
            self._discard_pending_password()
            self.qr = None
            self.reauth_blocked = True
            self.saved_session = False
            self.saved_password = False
            self.status, self.message = 'signed_out', '已退出学校账号。'
            self.checked_at = None
            errors = False
            for store in (self.store, self.password_store):
                if store:
                    try:
                        store.clear()
                    except Exception:
                        errors = True
            if errors:
                self.message = '已注销当前会话，但保存的凭据未能清除，请检查系统凭据存储权限。'
            return self.snapshot()

    def _close_provider(self):
        if self.provider is not None and hasattr(self.provider, 'close'):
            self.provider.close()
        self.provider = None

    def query(self, method, *args):
        with self.lock:
            if self.provider is None:
                raise SessionExpired('请先验证学校登录会话。')
            try:
                return getattr(self.provider, method)(*args)
            except (SessionExpired, CatalogError) as error:
                if isinstance(error, CatalogError) and str(error.status) != '-1':
                    raise
                self._expire_session()
                if self.auto_restore_enabled() and not self.reauth_blocked and self._remembered():
                    self._recover_locked()
                    if self.provider is not None:
                        # Never repeat a booking or cancellation after an ambiguous write.
                        if method in ('verify', 'home', 'orders'):
                            return getattr(self.provider, method)(*args)
                        raise SessionExpired('登录已恢复，请刷新后重新操作。') from None
                raise SessionExpired(self.message) from None
            except (ServiceError, BookingError):
                raise
            except Exception:
                raise SchoolReadUnavailable('学校接口暂不可用，请检查校园网或稍后刷新。') from None
