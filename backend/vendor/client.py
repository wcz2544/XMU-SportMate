import requests
from typing import Optional, Dict, Any
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import logging
from contextvars import ContextVar
logger = logging.getLogger(__name__)
order_query_batch = ContextVar("order_query_batch", default=None)
import statistics


class ServerBackoff(requests.RequestException):
    """No request was sent while the shared server backoff is active."""



DEFAULT_HEADERS = {
    "user-agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/132.0.0.0 Safari/537.36 "
        "MicroMessenger/7.0.20.1781(0x6700143B) NetType/WIFI MiniProgramEnv/Windows "
        "WindowsWechat/WMPF WindowsWechat(0x63090a13) UnifiedPCWindowsWechat(0xf2541721) "
        "XWEB/19027 miniProgram/wx81a2b2fa90759cb7"
    ),
    "x-requested-with": "XMLHttpRequest",
    "origin": "https://xdty.xmu.edu.cn",
    "accept": "*/*",
    "accept-language": "zh-CN,zh;q=0.9",
    "content-type": "application/x-www-form-urlencoded; charset=UTF-8",
}


def _retry_after_seconds(value):
    """Return a safe numeric diagnostic without logging an arbitrary header."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    if value.isascii() and value.isdigit() and len(value) <= 10:
        return int(value)
    try:
        when = parsedate_to_datetime(value)
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return max(0, int((when - datetime.now(timezone.utc)).total_seconds()))
    except (TypeError, ValueError, OverflowError):
        return None

class ApiClient:
    """
    HTTP 连接客户端：
    1. 维持统一的 requests.Session、Cookie 状态与长连接
    2. 严格对齐微信小程序 H5 WebView 的 User-Agent 与 Headers
    """
    def __init__(self, base_url: str = "https://xdty.xmu.edu.cn/bdlp_h5_fitness_test"):
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()
        # 禁用系统代理干扰，直连校园网系统，防止被本地科学上网代理（Clash/V2Ray等）拦截导致 SSL EOF 异常
        self.session.trust_env = False
        self.session.headers.update(DEFAULT_HEADERS)
        self.session.cookies.set("Path", "/")
        self.session.cookies.set("login_type", "4")
        self.session.cookies.set("COOKIE_IS_APP_UI", "0")
        self.server_offset_seconds: Optional[float] = None
        self._offset_samples = []
        self._offset_at = None
        self.retry_not_before = 0.0
        self.session_generation = 0
        self._session_token = None

    def booking_offset(self):
        """HTTP Date has second precision. Use recent low-latency observations."""
        if self._offset_at is None or time.monotonic() - self._offset_at > 120:
            return 0.0
        return self.server_offset_seconds or 0.0

    def server_now(self) -> float:
        return time.time() + (self.server_offset_seconds or 0.0)

    def _update_server_offset(self, response, send_wall, recv_wall, elapsed_ms):
        if elapsed_ms >= 2000:
            return
        raw = response.headers.get("Date")
        if not isinstance(raw, str) or not raw.strip():
            return
        try:
            when = parsedate_to_datetime(raw.strip())
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            offset = when.timestamp() - (send_wall + recv_wall) / 2.0
            if abs(offset) <= 300:
                stamp = time.monotonic()
                self._offset_samples = [(at, value) for at, value in self._offset_samples if stamp - at < 120]
                if self._offset_samples and abs(offset - statistics.median(v for _, v in self._offset_samples)) > 2:
                    return
                self._offset_samples.append((stamp, offset))
                self._offset_samples = self._offset_samples[-7:]
                self.server_offset_seconds = statistics.median(v for _, v in self._offset_samples)
                self._offset_at = stamp
        except (TypeError, ValueError, OverflowError):
            return

    def set_session_token(self, phpsessid: str):
        """更新 PHPSESSID，保留服务端已设置的同值 Cookie 及其作用域。"""
        # The session credential stays in the local CookieJar.
        if phpsessid != self._session_token:
            self.session_generation += 1
            self._session_token = phpsessid
        jar = self.session.cookies
        session_cookies = [cookie for cookie in jar if cookie.name == "PHPSESSID"]
        server_cookie = next(
            (cookie for cookie in session_cookies if cookie.domain and cookie.value == phpsessid),
            None,
        )
        for cookie in session_cookies:
            if cookie is not server_cookie:
                jar.clear(cookie.domain, cookie.path, cookie.name)
        if server_cookie is None and phpsessid:
            jar.set("PHPSESSID", phpsessid, domain="xdty.xmu.edu.cn", path="/")

    def post(self, path: str, data: Optional[Dict[str, Any]] = None, referer: Optional[str] = None, timeout=10) -> requests.Response:
        url = f"{self.base_url}/{path.lstrip('/')}"
        headers = {}
        if referer:
            headers["referer"] = referer
        return self._request("POST", path, url, data=data, headers=headers, timeout=timeout)

    def get(self, path: str, params: Optional[Dict[str, Any]] = None, referer: Optional[str] = None, timeout=10) -> requests.Response:
        url = f"{self.base_url}/{path.lstrip('/')}"
        headers = {}
        if referer:
            headers["referer"] = referer
        return self._request("GET", path, url, params=params, headers=headers, timeout=timeout)

    def _request(self, method, path, url, timeout=10, **kwargs):
        if time.monotonic() < self.retry_not_before:
            raise ServerBackoff('学校服务要求等待后重试')
        started = time.perf_counter()
        send_wall = time.time()
        route = path.split("?", 1)[0]
        try:
            call = self.session.post if method == "POST" else self.session.get
            response = call(url, timeout=timeout, **kwargs)
            recv_wall = time.time()
            elapsed_ms = (time.perf_counter()-started)*1000
            self._update_server_offset(response, send_wall, recv_wall, elapsed_ms)
            # requests measures elapsed until headers arrive. Include redirect
            # hops so the remainder is not incorrectly attributed to the body.
            try:
                headers_ms = sum(item.elapsed.total_seconds() for item in [*response.history, response])*1000
                headers_text = f"{headers_ms:.1f}"
                after_headers_text = f"{max(0, elapsed_ms - headers_ms):.1f}"
            except (AttributeError, TypeError, ValueError):
                headers_text = after_headers_text = "unknown"
            retry_after = _retry_after_seconds(response.headers.get("Retry-After"))
            if response.status_code == 429 or retry_after is not None:
                self.retry_not_before = max(self.retry_not_before, time.monotonic() + (retry_after if retry_after is not None else 5))
            batch_success = (order_query_batch.get() is not None
                             and route.rsplit('/', 1)[-1].lower() in ('mysubscribe', 'orderdetails')
                             and 200 <= response.status_code < 300 and retry_after is None)
            if not batch_success:
                logger.info("HTTP method=%s path=%s status=%s elapsed_ms=%.1f headers_ms=%s after_headers_ms=%s retry_after_seconds=%s",
                            method, route, response.status_code, elapsed_ms, headers_text, after_headers_text,
                            retry_after if retry_after is not None else "unknown")
            if response.status_code == 429 or retry_after is not None:
                logger.warning("HTTP服务端退避信号 method=%s path=%s status=%s rate_limited=%s retry_after_seconds=%s",
                               method, route, response.status_code, response.status_code == 429,
                               retry_after if retry_after is not None else "unknown")
            return response
        except Exception as error:
            kind = ('connect_timeout' if isinstance(error, requests.ConnectTimeout) else
                    'read_timeout' if isinstance(error, requests.ReadTimeout) else
                    'timeout' if isinstance(error, requests.Timeout) else
                    'connection_error' if isinstance(error, requests.ConnectionError) else 'request_error')
            logger.warning("HTTP请求失败 method=%s path=%s error_kind=%s elapsed_ms=%.1f", method, route, kind, (time.perf_counter()-started)*1000)
            raise

