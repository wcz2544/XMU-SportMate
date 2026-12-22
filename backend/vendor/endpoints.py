"""Endpoint methods adapted from XMU-Fit and MIT upstream."""
from .client import ApiClient
from .models import IntervalResponse
from requests import HTTPError, ReadTimeout
from typing import Dict, Any, Optional, List
import time
import json
import hashlib
import random
import logging
logger = logging.getLogger(__name__)

def _read_json(response):
    response.raise_for_status()
    return response.json()

class XdtyApi:
    def __init__(self, client):
        self.client = client
        self._uid = None
        self._warmed_stadium = None
        self._warmed_generation = None

    def get_category_stadium(self, category_id: int = 8) -> Dict[str, Any]:
        """查询分类下的体育场馆列表 (例如健身房: category_id=8)"""
        resp = self.client.post("public/index.php/index/Stadium/getCategoryStadium", data={"category_id": category_id})
        return resp.json()

    def get_stadium_details(self, stadium_id: int) -> Dict[str, Any]:
        """获取场馆详细信息并初始化服务端 Session 的场馆上下文"""
        self._warmed_stadium = None
        self._warmed_generation = None
        generation = self.client.session_generation
        key = (stadium_id, generation)
        try:
            resp = self.client.post("public/index.php/index/Stadium/getStadiumDetails", data={"id": stadium_id}, timeout=(2, 3))
        except ReadTimeout:
            if generation == self.client.session_generation and key in getattr(self, '_known_contexts', ()):
                stamp = time.monotonic()
                self._query_warm_retry_after = {k: v for k, v in getattr(self, '_query_warm_retry_after', {}).items()
                                                if k[1] == generation and v > stamp}
                self._query_warm_retry_after[key] = stamp + 30
                logger.info('场馆详情读取超时，已初始化场馆的余量查询将在30秒内先行，提交仍需激活场馆')
            raise
        data = _read_json(resp)
        getattr(self, '_query_warm_retry_after', {}).pop(key, None)
        self._warmed_stadium = stadium_id if isinstance(data, dict) and data.get("status") == 1 else None
        self._warmed_generation = self.client.session_generation
        if self._warmed_stadium is not None:
            if not hasattr(self, '_known_contexts'):
                self._known_contexts = set()
            self._known_contexts.add((stadium_id, self.client.session_generation))
        return data

    def can_query_without_warm(self, stadium_id):
        key = (stadium_id, self.client.session_generation)
        if (key in getattr(self, '_known_contexts', ())
                and getattr(self, '_query_warm_retry_after', {}).get(key, 0) > time.monotonic()):
            return True
        if getattr(self, '_requires_context_generation', None) == self.client.session_generation:
            return self._warmed_stadium == stadium_id and self._warmed_generation == self.client.session_generation
        return (stadium_id, self.client.session_generation) in getattr(self, '_known_contexts', ())

    def warm_context(self, stadium_id: int) -> None:
        """Pre-cache UID and stadium session context while warming TLS keep-alive."""
        self.get_uid()
        if self._warmed_stadium != stadium_id or getattr(self, '_warmed_generation', None) != self.client.session_generation:
            details = self.get_stadium_details(stadium_id)
            if not isinstance(details, dict) or details.get('status') != 1:
                raise HTTPError('学校场馆会话准备暂未完成')

    def get_intervals(self, venue_id: int, stadium_id: int, category_id: int = 8, user_range: str = "[67]") -> IntervalResponse:
        """查询场馆各日期和时段空余场次与 interval_id"""
        resp = self.client.post(
            "public/index.php/stadium/interval/getInterval",
            data={
                "venue_id": venue_id,
                "stadium_id": stadium_id,
                "user_range": user_range,
                "category_id": category_id
            },
            timeout=(3, 5),
        )
        res_json = _read_json(resp)
        # 若服务端 Session 尚未初始化该场馆上下文导致“参数错误”，自动补调 getStadiumDetails 激活上下文并重试
        if isinstance(res_json, dict) and res_json.get("status") == 0 and "参数错误" in str(res_json.get("info", "")):
            key = (stadium_id, self.client.session_generation)
            getattr(self, '_query_warm_retry_after', {}).pop(key, None)
            self._requires_context_generation = self.client.session_generation
            logger.info(f"getInterval 提示参数错误，自动调用 getStadiumDetails({stadium_id}) 激活服务端会话上下文并重试...")
            self._warmed_stadium = None
            try:
                details = self.get_stadium_details(stadium_id)
                if not isinstance(details, dict) or details.get('status') != 1:
                    raise HTTPError('学校场馆会话准备暂未完成')
                data = details.get("data") if isinstance(details, dict) else None
                ur = data.get("user_range") if isinstance(data, dict) else None
                actual_user_range = ur if ur else user_range
                retry_resp = self.client.post(
                    "public/index.php/stadium/interval/getInterval",
                    data={
                        "venue_id": venue_id,
                        "stadium_id": stadium_id,
                        "user_range": actual_user_range,
                        "category_id": category_id
                    },
                    timeout=(3, 5),
                )
                return IntervalResponse.from_dict(_read_json(retry_resp))
            except Exception:
                # A rejected probe must restore strict activation even if its repair times out.
                getattr(self, '_query_warm_retry_after', {}).pop(key, None)
                logger.warning('自动激活场馆上下文暂未完成')
                raise

        return IntervalResponse.from_dict(res_json)

    def get_uid(self) -> str:
        """
        获取当前会话用户的 UID。
        若未显式指定，则尝试通过 my_subscribe 接口自动查询历史记录提取。
        """
        if self._uid:
            return self._uid
        try:
            res = self.my_subscribe(page=1)
            if isinstance(res, dict) and res.get("data") and len(res["data"]) > 0:
                uid = res["data"][0].get("uid")
                if uid:
                    self._uid = str(uid)
                    logger.info("已确认当前账号上下文")
                    return self._uid
        except Exception:
            logger.warning("自动获取用户 UID 异常")
        return self._uid or ""

    @staticmethod
    def generate_captcha_sign(r: float, t: int, uid: str) -> str:
        """
        根据前端 SignMD5 规则计算验证码拉取签名：
        1. 包含 r, t, uid 字段
        2. 按 key 字典序升序排序
        3. 拼接 key 和 value，并追加秘钥 'Lptiyu_123!%$'
        4. 计算 32 位小写 MD5
        """
        data = {"r": r, "t": t, "uid": uid}
        keys = sorted(data.keys())
        raw_str = "".join(f"{k}{data[k]}" for k in keys) + "Lptiyu_123!%$"
        return hashlib.md5(raw_str.encode("utf-8")).hexdigest()

    def choose_verify(self, stadium_id: int, venue_id: int, selected_slots: List[Dict[str, Any]], is_academy: int = 1, ids: Optional[str] = None) -> Dict[str, Any]:
        """选择场次预校验接口 (chooseVerify)"""
        # 与选场页的表单字段顺序和 JSON 编码保持一致。
        data = {
            "stadium_id": stadium_id,
            "selected": json.dumps(selected_slots, ensure_ascii=False, separators=(",", ":")),
            "venue_id": venue_id,
            "is_academy": is_academy,
        }
        if ids:
            data["ids"] = ids
        return _read_json(self.client.post(
            "public/index.php/index/stadium/chooseVerify",
            data=data
        ))

    def get_venue_config(self, stadium_id: int, venue_id: int, category_id: int = 8) -> Dict[str, Any]:
        """获取场馆预约配置 (needRemark, isCanAppoint, verify_phone 等)"""
        return _read_json(self.client.post(
            "public/index.php/index/Stadium/getVenueConfig",
            data={
                "stadium_id": stadium_id,
                "venue_id": venue_id,
                "category_id": category_id
            }, timeout=(2, 3)
        ))

    def get_captcha(self, uid: Optional[str] = None) -> bytes:
        """
        获取下单图形验证码二进制流 (带 SignMD5 防刷校验)
        接口真实地址: /public/index.php/index/index/captcha
        """
        user_uid = uid or self.get_uid()
        r = random.random()
        t = int(time.time())
        sign = self.generate_captcha_sign(r=r, t=t, uid=user_uid)
        params = {
            "r": r,
            "t": t,
            "sign": sign
        }
        resp = self.client.get("public/index.php/index/index/captcha", params=params, timeout=(3, 5))

        content_type = resp.headers.get("content-type", "")
        if "application/json" in content_type or resp.content.startswith(b"{"):
            logger.error("获取验证码服务端返回非图片数据")
            raise ValueError("验证码响应不是图片")

        return resp.content

    def add_order(
        self,
        stadium_id: int,
        venue_id: int,
        stadium_name: str,
        project_name: str,
        area_name: str,
        date: str,
        week: str,
        week_msg: str,
        interval_time: str,
        interval_id: str,
        area_id: str,
        captcha: str,
        category_id: int = 8,
        price: float = 0,
        is_academy: int = 1,
        is_vip: int = 0,
        pay_type: int = 1
    ) -> Dict[str, Any]:
        """
        提交最终预约订单 (addOrder)
        """
        data = {
            "stadium_id": stadium_id,
            "venue_id": venue_id,
            "stadium_name": stadium_name,
            "project_name": project_name,
            "is_academy": is_academy,
            "academy_name": "",
            "mark": "",
            "details[0][date]": date,
            "details[0][week]": week,
            "details[0][week_msg]": week_msg,
            "details[0][area_name]": area_name,
            "details[0][interval_time]": interval_time,
            "details[0][interval_id]": interval_id,
            "details[0][area_id]": area_id,
            "details[0][price]": price,
            "uids": "",
            "captcha": captcha,
            "category_id": category_id,
            "is_vip": is_vip,
            "pay_type": pay_type
        }
        response = self.client.post("public/index.php/index/Stadium/addOrder", data=data)
        return _read_json(response)

    def my_subscribe(self, page: int = 1) -> Dict[str, Any]:
        """查询我的预约记录 (同时作为轻量级心跳探针)"""
        resp = self.client.post("public/index.php/index/stadium/mySubscribe", data={"p": page})
        return resp.json()

    def order_details(self, order_id: int, order_num: str = "") -> Dict[str, Any]:
        """查询预约订单详情 (获取预约场地、日期、时段等详细数据)"""
        data = {"order_id": order_id, "order_num": order_num}
        referer = f"https://xdty.xmu.edu.cn/bdlp_h5_fitness_test/view/stadium/order.html?id={order_id}"
        resp = self.client.post("public/index.php/index/stadium/orderDetails", data=data, referer=referer)
        return resp.json()

