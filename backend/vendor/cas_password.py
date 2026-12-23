"""Official CAS username/password form, sharing the existing sports ticket exchange."""
import base64
import re
import secrets
import time
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from Crypto.Cipher import AES
from Crypto.Util.Padding import pad

from .cas_client import AuthenticationUnavailable, CasQrLoginClient


class PasswordForm(HTMLParser):
    def __init__(self):
        super().__init__()
        self.inside = False
        self.action = None
        self.fields = {}
        self.salt = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'form':
            self.inside = attrs.get('id') == 'pwdFromId'
            if self.inside:
                self.action = attrs.get('action')
        if self.inside and tag == 'input':
            if attrs.get('id') == 'pwdEncryptSalt':
                self.salt = attrs.get('value')
            if attrs.get('type') == 'hidden' and attrs.get('name'):
                self.fields[attrs['name']] = attrs.get('value', '')

    def handle_endtag(self, tag):
        if tag == 'form':
            self.inside = False


def encrypt_cas_password(password, salt):
    # Match the school's public encrypt.js: prefix 64 random characters,
    # AES-CBC with a random 16-byte IV and PKCS7. TLS protects transport.
    alphabet = 'ABCDEFGHJKMNPQRSTWXYZabcdefhijkmnprstwxyz2345678'
    key = salt.strip().encode('utf-8')
    if len(key) not in (16, 24, 32):
        raise AuthenticationUnavailable('学校密码加密参数格式已变化，请改用扫码登录。')
    prefix = ''.join(secrets.choice(alphabet) for _ in range(64))
    iv = ''.join(secrets.choice(alphabet) for _ in range(16)).encode()
    cipher = AES.new(key, AES.MODE_CBC, iv)
    return base64.b64encode(cipher.encrypt(pad((prefix + password).encode(), 16))).decode()


class CasPasswordLoginClient(CasQrLoginClient):
    def begin(self, username):
        self.username = username
        self.form = PasswordForm()
        self.captcha_required = False
        # Initialize the sports service cookie and request the real password form.
        try:
            self.session.get(self.DEFAULT_SERVICE, allow_redirects=False, timeout=8)
        except Exception:
            pass
        response = self.session.get(
            self.CAS_BASE + '/login',
            params={'skip': 'skip', 'type': 'userNameLogin', 'service': self.DEFAULT_SERVICE},
            allow_redirects=False, timeout=10
        )
        if response.status_code != 200:
            raise AuthenticationUnavailable('学校账号登录页面目前不可用。')
        self.login_page_url = response.url
        self.form.feed(response.text)
        if (not self.form.action or not self.form.salt or
                not self.form.fields.get('execution') or
                self.form.fields.get('cllt') != 'userNameLogin'):
            raise AuthenticationUnavailable('学校账号登录表单已变化，请使用扫码登录。')
        action = urljoin(self.CAS_BASE + '/login', self.form.action)
        parsed = urlsplit(action)
        if (parsed.scheme != 'https' or parsed.hostname != 'ids.xmu.edu.cn'
                or parsed.port not in (None, 443) or parsed.username or parsed.password
                or parsed.path != '/authserver/login'):
            raise AuthenticationUnavailable('学校登录表单地址校验失败。')
        self.submit_url = action.split('?', 1)[0]
        mode = re.search(r'var\s+captchaSwitch\s*=\s*["\']([^"\']+)["\']', response.text)
        captcha = self.session.get(self.CAS_BASE + '/checkNeedCaptcha.htl',
                                   params={'username': username, '_': int(time.time() * 1000)},
                                   headers={'Referer': self.login_page_url, 'X-Requested-With': 'XMLHttpRequest'},
                                   allow_redirects=False, timeout=8)
        if captcha.status_code != 200:
            raise AuthenticationUnavailable('无法核对学校登录验证码要求，请稍后重试。')
        try:
            required = captcha.json()['isNeed']
        except (ValueError, KeyError, TypeError):
            raise AuthenticationUnavailable('学校验证码接口格式已变化。') from None
        if not isinstance(required, bool):
            raise AuthenticationUnavailable('学校未明确返回登录验证码要求。')
        self.captcha_required = required
        if not required:
            return None
        if not mode or mode.group(1) != '1':
            raise AuthenticationUnavailable('学校要求额外身份验证，请通过扫码登录或学校官方页面完成认证。')
        image = self.session.get(self.CAS_BASE + '/getCaptcha.htl',
                                 params={'_': int(time.time() * 1000)},
                                 headers={'Referer': self.login_page_url},
                                 allow_redirects=False, timeout=8)
        if image.status_code != 200 or not image.headers.get('Content-Type', '').lower().startswith('image/'):
            raise AuthenticationUnavailable('学校登录验证码获取失败。')
        return image.content

    def submit(self, password, captcha=''):
        if self.captcha_required and not captcha:
            raise AuthenticationUnavailable('请输入学校登录验证码。')
        payload = dict(self.form.fields)
        payload.update(username=self.username, password=encrypt_cas_password(password, self.form.salt),
                       captcha=captcha)
        # Only the encrypted password field is posted by the school's official form.
        payload.pop('passwordText', None)
        response = self.session.post(
            self.submit_url, params={'service': self.DEFAULT_SERVICE}, data=payload,
            headers={'Origin': 'https://ids.xmu.edu.cn', 'Referer': self.login_page_url},
            allow_redirects=False, timeout=10
        )
        if response.status_code not in (301, 302, 303, 307, 308) or not response.headers.get('Location'):
            raise AuthenticationUnavailable('学校未确认账号登录，请核对密码、验证码或是否需要二次验证。')
        try:
            return self._finish_login(response.headers['Location'])
        except AuthenticationUnavailable:
            raise
        except Exception:
            raise AuthenticationUnavailable('学校登录交接未完成，可能需要额外认证，请重新登录。') from None
