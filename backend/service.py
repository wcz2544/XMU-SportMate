"""Local session, sports availability and single-slot reservation service."""

import hashlib
import json
import os
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from .vendor.cas_client import CasQrLoginClient, AuthenticationUnavailable
from .vendor.client import ApiClient
from .vendor.endpoints import XdtyApi
from .vendor.catalog import Catalog, CatalogError
from .booking import Bookings, BookingError
from .paths import data_directory


class ServiceError(Exception):
    pass


class SessionExpired(ServiceError):
    pass


class SessionStore:
    def __init__(self, path=None):
        self.path = Path(path or data_directory() / 'session.bin')
        # Store independent desktop profiles under distinct Keychain accounts.
        self.keychain_account = hashlib.sha256(str(self.path.resolve()).encode()).hexdigest()
        self.keychain_service = 'cn.sportmate.desktop.session'

    @staticmethod
    def _mac_keychain():
        # Explicitly select the system Keychain; never fall back to a plaintext backend.
        from keyring.backends.macOS import Keyring
        return Keyring()

    def _load_data(self):
        try:
            if sys.platform == 'darwin':
                value = self._mac_keychain().get_password(self.keychain_service, self.keychain_account)
                return json.loads(value) if value else None
            if sys.platform == 'win32' and self.path.exists():
                import win32crypt
                value = win32crypt.CryptUnprotectData(self.path.read_bytes(), None, None, None, 1)[1]
                return json.loads(value)
        except Exception:
            return None
        return None

    def load(self):
        return (self._load_data() or {}).get('sid')

    def load_uid(self):
        return (self._load_data() or {}).get('uid')

    def save(self, sid, uid=None):
        value = json.dumps({'sid': sid, 'uid': uid})
        if sys.platform == 'darwin':
            keychain = self._mac_keychain()
            # Avoid a Keychain rewrite during session restoration when nothing changed.
            if keychain.get_password(self.keychain_service, self.keychain_account) != value:
                keychain.set_password(self.keychain_service, self.keychain_account, value)
            return
        if sys.platform != 'win32':
            return
        import win32crypt
        blob = win32crypt.CryptProtectData(value.encode(), None, None, None, None, 1)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix('.tmp')
        temporary.write_bytes(blob)
        os.replace(temporary, self.path)

    def clear(self):
        if sys.platform == 'darwin':
            keychain = self._mac_keychain()
            if keychain.get_password(self.keychain_service, self.keychain_account) is not None:
                keychain.delete_password(self.keychain_service, self.keychain_account)
            return
        self.path.unlink(missing_ok=True)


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
            raise ServiceError('学校未返回有效的场次数据，请稍后重试。')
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
    def __init__(self, store=None, login_factory=CasQrLoginClient, provider_factory=SportsProvider):
        self.store = store or SessionStore()
        self.login_factory = login_factory
        self.provider_factory = provider_factory
        self.lock = threading.RLock()
        self.generation = 0
        self.provider = None
        self.qr = None
        self.status = 'signed_out'
        self.message = '请使用企业微信扫码登录厦大统一身份认证。'
        self.saved_session = bool(self.store.load())
        self.checked_at = None

    def snapshot(self):
        with self.lock:
            return dict(status=self.status, message=self.message, qr_ready=self.qr is not None,
                        saved_session=self.saved_session, checked_at=self.checked_at)

    def start_login(self):
        with self.lock:
            if self.status in ('initializing', 'waiting', 'scanned', 'verifying'):
                return self.snapshot()
            self.generation += 1
            generation = self.generation
            self.status, self.message = 'initializing', '正在向厦大认证服务申请二维码…'
            self._close_provider()
            self.qr = None
            threading.Thread(target=self._login_worker, args=(generation,), daemon=True).start()
            return self.snapshot()

    def _transition(self, generation, status, message, qr=None):
        with self.lock:
            if generation != self.generation:
                return False
            self.status, self.message, self.qr = status, message, qr
            return True

    def _activate(self, generation, sid, uid=None):
        provider = self.provider_factory(sid)
        if hasattr(provider,'bind_uid'):
            provider.bind_uid(uid)
        provider.verify()
        with self.lock:
            if generation != self.generation:
                if hasattr(provider, 'close'):
                    provider.close()
                return
            self._close_provider()
            self.provider = provider
            try:
                if isinstance(self.store,SessionStore):
                    self.store.save(sid, getattr(getattr(provider,'api',None),'_uid',None))
                else:
                    self.store.save(sid)
                self.saved_session = True
                note = '登录成功，学校会话已验证。'
            except Exception:
                note = '登录成功，凭据无法加密保存，本次运行仍可查询。'
            self.checked_at = datetime.now().astimezone().isoformat(timespec='seconds')
            self._transition(generation, 'connected', note)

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
                    self._activate(generation, result['phpsessid'], result.get('auth_params',{}).get('uid'))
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

    def restore(self):
        with self.lock:
            if self.status in ('initializing', 'waiting', 'scanned', 'verifying'):
                raise ServiceError('正在登录，请先取消当前认证。')
            sid = self.store.load()
            if not sid:
                raise ServiceError('未找到保存的登录会话。')
            self.generation += 1
            generation = self.generation
            self.status, self.message = 'verifying', '正在核对已保存的会话…'
        try:
            self._activate(generation, sid, self.store.load_uid() if hasattr(self.store,'load_uid') else None)
        except SessionExpired:
            self.logout()
            raise
        except Exception:
            self._transition(generation, 'error', '会话核对失败，请检查校园网后重试。')
        return self.snapshot()

    def logout(self):
        with self.lock:
            self.generation += 1
            self._close_provider()
            self.qr = None
            self.saved_session = False
            self.status, self.message = 'signed_out', '请使用企业微信扫码登录。'
            self.checked_at = None
            try:
                self.store.clear()
            except Exception:
                # Even if the OS denies deletion, terminate this in-memory session.
                self.saved_session = bool(self.store.load())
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
            except SessionExpired:
                self.logout()
                raise
            except CatalogError as error:
                if str(error.status) == '-1':
                    self.logout()
                    raise SessionExpired('学校登录会话已失效，请重新扫码。') from None
                raise
            except ServiceError:
                raise
            except BookingError:
                raise
            except Exception as error:
                raise ServiceError('学校接口暂不可用，请检查校园网或稍后刷新。') from None
