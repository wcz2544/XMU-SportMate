"""Single-slot booking, OCR assistance and exact official order reconciliation."""

import base64
import hashlib
import json
import os
import re
import secrets
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .paths import data_directory

from .vendor.catalog import CancelTarget, cancel, _free, verify_cancelled


class BookingError(Exception):
    pass


class SlotUnavailable(BookingError):
    """Official pre-submit refresh established that the selected slot changed."""


class BookingRejected(BookingError):
    def __init__(self, message, *, sold_out=False):
        super().__init__(message)
        self.sold_out = sold_out


class BookingOutcomeUnknown(BookingError):
    """A write may have reached the school; do not submit another candidate."""


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode()).hexdigest()


def public_text(value):
    return str(value)[:160] if isinstance(value, (str, int, float)) else ''


def official_state(header, detail=None):
    code = str((detail or {}).get('status', header.get('audit_status', '')))
    return {'1':'active','2':'ended','3':'cancelled','4':'unverified'}.get(code,'unknown')


def official_data(response):
    if not isinstance(response, dict) or response.get('status') != 1:
        raise BookingError('学校订单接口未返回有效数据，请重新核对。')
    return response.get('data')


class Journal:
    """Persist unknown outcomes before sending a write. Never automatically retry a write."""
    def __init__(self, path=None):
        default = data_directory() / 'booking.sqlite3'
        self.path = Path(path or os.environ.get('SPORTMATE_JOURNAL_PATH', default))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path) as db:
            db.execute('CREATE TABLE IF NOT EXISTS attempts (key TEXT PRIMARY KEY, state TEXT NOT NULL, order_hash TEXT)')

    def begin(self, key):
        with sqlite3.connect(self.path) as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT state FROM attempts WHERE key=?', (key,)).fetchone()
            if row and row[0] not in ('rejected','cancelled'):
                raise BookingError('该场次已有提交记录或待核对结果，请先查询官方订单。')
            db.execute('INSERT OR REPLACE INTO attempts VALUES (?, ?, NULL)', (key,'unknown'))

    def finish(self, key, state, order_id=None):
        with sqlite3.connect(self.path) as db:
            db.execute('UPDATE attempts SET state=?, order_hash=? WHERE key=?', (state,digest(str(order_id)) if order_id else None,key))

    def release_order(self, order_id):
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE attempts SET state='cancelled' WHERE order_hash=? AND state='confirmed'", (digest(str(order_id)),))


class CaptchaRecognizer:
    def __init__(self):
        self.model = None

    def recognize(self, image):
        if self.model is None:
            import ddddocr
            self.model = ddddocr.DdddOcr(show_ad=False, use_gpu=False)
        result = self.model.classification(image)
        result = result.strip().lower() if isinstance(result, str) else ''
        if not re.fullmatch(r'[a-z0-9]{4}', result):
            raise BookingError('验证码识别未取得四位有效字符，可手动输入。')
        return result


@dataclass
class SlotChoice:
    selection: dict
    group: object
    raw: object
    available: bool

    def key(self, account):
        return digest([account, self.selection['stadium_id'], self.selection['venue_id'], self.group.date,
                       self.group.time_range, self.raw.column_id, self.raw.interval_id])

    def public(self):
        return dict(stadium=self.selection['stadium_name'], project=self.selection['project_name'],
                    date=self.group.date, time=self.group.time_range, area=self.raw.area_name, price=self.raw.price)


class Bookings:
    def __init__(self, provider, journal_factory=Journal, recognizer=None):
        self.provider = provider
        self.api = provider.api
        self.journal_factory = journal_factory
        self.recognizer = recognizer or CaptchaRecognizer()
        self.choices = {}
        self.challenge = None
        self.order_tokens = {}
        self.order_keys = {}
        self.cancel_targets = {}
        self.cancel_unknown = set()

    def add_choice(self, selection, group, raw, available):
        token = secrets.token_urlsafe(18)
        self.choices[token] = SlotChoice(dict(selection), group, raw, available)
        return token

    def refresh_choices(self, stadium, venue):
        self.choices = {key:choice for key,choice in self.choices.items()
                        if (choice.selection['stadium_id'],choice.selection['venue_id']) != (stadium,venue)}
        # Any subsequent scene query changes the school context, invalidating a prepared challenge.
        self.challenge = None

    def _fresh_choice(self, choice):
        s, original = choice.selection, choice.raw
        self.api.warm_context(int(s['stadium_id']))
        result = self.api.get_intervals(int(s['venue_id']),int(s['stadium_id']),int(s['category_id']),s['user_range'])
        if result.status != 1 or str(result.venue_id) != s['venue_id'] or result.is_can_choose is False or result.minimum_people > 1:
            raise BookingError('学校当前未确认可选资格，或该项目需要多人同行。')
        candidates = [(group,raw) for group in result.time_slot_list for raw in group.slots
                      if group.date == choice.group.date and group.time_range == choice.group.time_range
                      and raw.date == group.date and raw.column_id == original.column_id
                      and raw.interval_id == original.interval_id and raw.area_name == original.area_name]
        if len(candidates) != 1:
            raise SlotUnavailable('场次已变化，请刷新余量。')
        group,raw = candidates[0]
        single = (s['category_id'] in ('2','3','9') and raw.status == 'available' and raw.max_count == 1
                  and raw.selected == 0 and raw.select_type == 0 and not raw.lock_reason)
        if raw.price != 0 or s.get('paid') or not (raw.is_available or single) or not raw.interval_id:
            raise SlotUnavailable('该场次不再可免费预约，请刷新余量。')
        try:
            start = datetime.fromisoformat(f'{group.date}T{group.time_range.split("-")[0]}')
        except ValueError:
            raise BookingError('场次日期或时间无法确认。') from None
        if start <= datetime.now():
            raise BookingError('该场次已开始或结束。')
        return SlotChoice(s,group,raw,True)

    def prepare(self, token):
        self.challenge = None
        choice = self.choices.get(token)
        if choice is None or not choice.available or choice.raw.price != 0:
            raise BookingError('请选择当前查询结果中的免费可用场次。')
        if not self.api.get_uid():
            raise BookingError('当前账号身份信息不完整，请重新扫码登录。')
        # Capture the newest official identities before requesting a challenge. The
        # addOrder response may omit its order ID, so reconciliation needs this baseline.
        baseline = {identity for _,identity in self._page_rows(1)}
        fresh = self._fresh_choice(choice)
        s,g,r = fresh.selection,fresh.group,fresh.raw
        selected = [dict(date=g.date,week=g.week,week_msg=g.week_name,area_name=r.area_name,
                         interval_time=g.time_range,interval_id=r.interval_id,area_id=r.column_id,price='0')]
        result = self.api.choose_verify(int(s['stadium_id']),int(s['venue_id']),selected)
        if not isinstance(result, dict) or result.get('status') != 1:
            raise BookingError('学校预约预校验未通过，请核对预约资格与场次。')
        image = self.api.get_captcha()
        if not isinstance(image,bytes) or not image or len(image) > 2_000_000:
            raise BookingError('学校未返回有效验证码图片。')
        mime = ('image/png' if image.startswith(b'\x89PNG\r\n\x1a\n') else 'image/jpeg' if image.startswith(b'\xff\xd8\xff')
                else 'image/gif' if image.startswith((b'GIF87a',b'GIF89a')) else None)
        if not mime:
            raise BookingError('验证码图片格式无法确认。')
        challenge = secrets.token_urlsafe(20)
        self.challenge = (challenge,fresh,time.monotonic(),self.api.client.session_generation,baseline)
        try:
            suggestion = self.recognizer.recognize(image)
        except Exception:
            suggestion = ''
        return dict(challenge=challenge,slot=fresh.public(),image='data:'+mime+';base64,'+base64.b64encode(image).decode('ascii'),
                    suggestion=suggestion,expires_in=120)

    def submit(self, challenge, code):
        prepared = self.challenge
        self.challenge = None
        if not prepared or prepared[0] != challenge or time.monotonic()-prepared[2] > 120 or prepared[3] != self.api.client.session_generation:
            raise BookingError('验证码或场次会话已失效，请重新选择场次。')
        if not isinstance(code,str) or not re.fullmatch(r'[A-Za-z0-9]{4}',code.strip()):
            raise BookingError('请输入四位字母或数字验证码。')
        choice = prepared[1]
        s,g,r = choice.selection,choice.group,choice.raw
        key = choice.key(self.api.get_uid())
        journal = self.journal_factory()
        journal.begin(key)
        try:
            result = self.api.add_order(stadium_id=int(s['stadium_id']),venue_id=int(s['venue_id']),stadium_name=s['stadium_name'],
                                        project_name=s['project_name'],area_name=r.area_name,date=g.date,week=g.week,week_msg=g.week_name,
                                        interval_time=g.time_range,interval_id=r.interval_id,area_id=r.column_id,captcha=code.strip(),
                                        category_id=int(s['category_id']),price=0)
        except Exception:
            raise BookingOutcomeUnknown('提交结果未知。请先查询官方订单；程序已保留防重复记录。') from None
        if not isinstance(result,dict) or result.get('status') not in (0,1,-1):
            raise BookingOutcomeUnknown('提交结果未知，请先查询官方订单。')
        if result['status'] != 1:
            journal.finish(key,'rejected')
            info = str(result.get('info',''))
            reason = next((word for word in ('验证码','名额','预约次数','限额','资格','重复','登录','时间') if word in info), '')
            sold_out=any(phrase in info for phrase in ('名额不足','名额已满','余量不足','名额已被抢完'))
            raise BookingRejected('学校拒绝本次预约'+('（'+reason+'相关）' if reason else '')+'，请核对后再操作。',
                                  sold_out=sold_out)
        payload = result.get('data')
        oid = str(payload.get('order_id') or '') if isinstance(payload,dict) else ''
        journal.finish(key,'confirmed',oid or None)
        try:
            verified = self._match_created_order(choice,prepared[4],oid)
        except Exception:
            verified = None
        if verified:
            journal.finish(key,'confirmed',verified[0])
        return dict(state='submitted',slot=choice.public(),official_confirmed=verified is not None,
                    message='学校已确认提交成功，官方订单已核对。' if verified else '学校已确认提交成功，请在我的预约核对官方订单。')

    def dismiss(self, challenge):
        if self.challenge and self.challenge[0]==challenge:
            self.challenge=None
        return {'state':'dismissed'}

    def _match_created_order(self, choice, baseline, expected_id):
        selection,group,raw=choice.selection,choice.group,choice.raw
        matches=[]
        for header,identity in self._page_rows(1):
            if expected_id and identity[0] != expected_id:
                continue
            if not expected_id and identity in baseline:
                continue
            if official_state(header) != 'active':
                continue
            data=official_data(self.api.order_details(*identity))
            if not isinstance(data,dict) or (str(data.get('order_id')),str(data.get('order_num'))) != identity:
                continue
            for detail in data.get('details',[]):
                merged={**header,**data,**detail}
                stadium_matches=(str(merged['stadium_id']) == selection['stadium_id'] if merged.get('stadium_id')
                                 else public_text(merged.get('stadium_name')) == selection['stadium_name'])
                venue_matches=(str(merged['venue_id']) == selection['venue_id'] if merged.get('venue_id')
                               else public_text(merged.get('project_name')) == selection['project_name'])
                if (stadium_matches and venue_matches and official_state(data,detail)=='active'
                        and _free(detail.get('price')) and str(detail.get('date'))==group.date
                        and str(detail.get('interval_time'))==group.time_range and str(detail.get('area_name'))==raw.area_name):
                    matches.append(identity)
        return matches[0] if len(matches)==1 else None

    def _token(self, identity):
        if identity not in self.order_keys:
            token = secrets.token_urlsafe(20)
            self.order_keys[identity] = token
            self.order_tokens[token] = identity
        return self.order_keys[identity]

    def _page_rows(self,page):
        if not 1 <= page <= 100:
            raise BookingError('订单页码超出查询范围。')
        rows = official_data(self.api.my_subscribe(page))
        if not isinstance(rows,list):
            raise BookingError('学校订单列表格式无法确认。')
        identities=[]
        for row in rows:
            if not isinstance(row,dict):
                continue
            identity=(public_text(row.get('order_id')),public_text(row.get('order_num')))
            if not identity[0].isdigit() or not identity[1]:
                continue
            if row.get('uid') and self.api._uid and str(row['uid']) != str(self.api._uid):
                raise BookingError('订单的学校账号身份不一致，请重新登录。')
            identities.append((row,identity))
        return identities

    def orders(self, page):
        rows=self._page_rows(page)
        safe = []
        for row,identity in rows:
            safe.append(dict(token=self._token(identity),date=public_text(row.get('date')),
                             time=public_text(row.get('interval_time')),venue=' / '.join(dict.fromkeys(public_text(row.get(k)) for k in ('stadium_name','project_name','area_name') if row.get(k))),
                             state=official_state(row)))
        return dict(page=page,records=safe,has_more=bool(rows))

    def detail(self, token):
        identity = self.order_tokens.get(token)
        if not identity:
            raise BookingError('请先刷新官方订单列表。')
        return self._detail(identity)

    def _detail(self, identity):
        oid,number=identity
        data=official_data(self.api.order_details(oid,number))
        if not isinstance(data,dict) or str(data.get('order_id')) != oid or str(data.get('order_num')) != number:
            raise BookingError('官方订单身份无法核对。')
        details=data.get('details')
        if not isinstance(details,list):
            raise BookingError('官方订单详情格式异常。')
        safe=[]
        for detail in details:
            d_id=public_text(detail.get('details_id'))
            state=official_state(data,detail)
            day,slot,area=(public_text(detail.get(k)) for k in ('date','interval_time','area_name'))
            target=CancelTarget(oid,number,d_id,day,slot,area)
            can_cancel=(state=='active' and str(data.get('audit_status'))=='1' and _free(data.get('price'))
                        and _free(detail.get('price')) and d_id.isdigit() and bool(day and slot and area))
            cancel_token=None
            if can_cancel and (oid,d_id) not in self.cancel_unknown:
                cancel_token=secrets.token_urlsafe(20)
                self.cancel_targets[cancel_token]=target
            safe.append(dict(date=day,time=slot,area=area,state=state,cancel_token=cancel_token,
                             price=public_text(detail.get('price'))))
        return dict(state=official_state(data),venue=' / '.join(dict.fromkeys(public_text(data.get(k)) for k in ('stadium_name','project_name') if data.get(k))),details=safe)

    def cancel(self, token):
        target=self.cancel_targets.pop(token,None)
        if not target or (target.order_id,target.details_id) in self.cancel_unknown:
            raise BookingError('取消目标无效或仍待核对，请刷新订单详情。')
        self.challenge=None
        key=(target.order_id,target.details_id)
        self.cancel_unknown.add(key)
        try:
            confirmed=cancel(self.api,target)
        except Exception:
            raise BookingError('取消结果待核对，请刷新官方订单详情。') from None
        if not confirmed:
            raise BookingError('取消结果待核对，请刷新官方订单详情。')
        self.journal_factory().release_order(target.order_id)
        return dict(state='cancelled',message='学校订单详情已确认取消。')
