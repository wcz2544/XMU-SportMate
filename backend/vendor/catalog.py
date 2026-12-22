"""Official sports directory and exact free-order cancellation contracts.

Read contracts follow stadium/home.html, type-list.html, detail.html and choose.html.
Cancellation follows stadium/order.html. This module never guesses IDs or unlocks ledgers.
"""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import json
import re
from urllib.parse import urlencode


class CatalogError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def _text(value):
    return str(value)[:160] if isinstance(value, (str, int)) else ""


def _id(value):
    result = _text(value)
    if not result.isdigit() or int(result) <= 0:
        raise CatalogError("官方场馆标识无法确认")
    return result


def _data(response):
    if not isinstance(response, dict) or response.get("status") != 1 or not isinstance(response.get("data"), dict):
        raise CatalogError("官方场馆信息暂不可用，请稍后重试", response.get("status") if isinstance(response, dict) else None)
    return response["data"]


def _campus(name, location, explicit=''):
    # The catalog is authoritative; preserve newly introduced campus names.
    label=_text(explicit).strip()
    if label and not label.isdigit():
        return label.removesuffix('校区') or '其他'
    known=next((word for word in ("思明", "翔安", "漳州", "马来西亚") if word in location or word in name), None)
    if known:
        return known
    match=re.search(r'([\u4e00-\u9fff]{2,10})校区', location+' '+name)
    return match.group(1) if match else '其他'


def _stadium(row):
    name, location = _text(row.get("name")), _text(row.get("location"))
    return dict(stadium_id=_id(row.get("id")), name=name, location=location, campus=_campus(name,location,row.get('campus_name') or row.get('campus')))


class Catalog:
    def __init__(self, api):
        self.api = api

    def home(self):
        data = _data(self.api.client.post("public/index.php/index/Stadium/getStadiumList", data={}).json())
        categories = []
        for group in data.get("category", []):
            for row in group if isinstance(group, list) else [group]:
                if not isinstance(row, dict):
                    raise CatalogError("官方运动分类格式异常")
                categories.append(dict(category_id=_id(row.get("category_id")), name=_text(row.get("name"))))
        return dict(categories=categories, stadiums=[_stadium(row) for row in data.get("stadium", [])])

    def stadiums(self, category_id):
        data = _data(self.api.get_category_stadium(int(_id(category_id))))
        return [_stadium(row) for row in data.get("stadium", [])]

    def venues(self, stadium_id):
        sid = _id(stadium_id)
        data = _data(self.api.get_stadium_details(int(sid)))
        name, location = _text(data.get("name")), _text(data.get("location"))
        try:
            area_ids = [_id(value) for value in json.loads(data.get("user_range", "[]"))]
            if not area_ids:
                raise ValueError()
        except (TypeError, ValueError):
            raise CatalogError("官方场地范围无法确认") from None
        terms = " ".join(str(data.get(k) or "") for k in ("details","services"))
        paid = any(word in terms for word in ("有偿开放","收费开放","有偿使用","须付费","需要付费"))
        result = []
        for project in data.get("venue", []):
            seen = set()
            for day in project.get("list", []):
                vid = _id(day.get("venue_id"))
                if vid in seen:
                    continue
                seen.add(vid)
                result.append(dict(stadium_id=sid, venue_id=vid,
                    category_id=_id(project.get("category_id")), stadium_name=name, paid=paid,
                    project_name=_text(project.get("name")), location=location,
                    campus=_campus(name,location,data.get('campus_name') or data.get('campus')), user_range=json.dumps([int(i) for i in area_ids], separators=(",", ":"))))
        return result

    def areas(self, selection):
        result = self.api.get_intervals(int(_id(selection["venue_id"])), int(_id(selection["stadium_id"])),
                                       int(_id(selection["category_id"])), selection["user_range"])
        if result.status != 1:
            raise CatalogError("官方场地时段暂不可用")
        allowed = {str(i) for i in json.loads(selection["user_range"])}
        areas = {}
        for group in result.time_slot_list:
            for slot in group.slots:
                if slot.column_id in allowed:
                    area = areas.setdefault(slot.column_id, dict(area_id=slot.column_id, name=slot.area_name,
                                                                has_free_slots=False, times=[]))
                    if slot.price == 0 and not selection.get("paid"):
                        area["has_free_slots"] = True
                        time = getattr(group, "time_range", "")
                        if time and time not in area["times"]:
                            area["times"].append(time)
        return list(areas.values())

def _free(value):
    if value == "免费":
        return True
    try:
        return Decimal(str(value)) == 0
    except (InvalidOperation, ValueError):
        return False


@dataclass(frozen=True)
class CancelTarget:
    order_id: str
    order_num: str
    details_id: str
    date: str
    time: str
    area_name: str
    school_id: str = ""


def read_cancel_target(api, order, *, school_id=""):
    """Re-read the caller's official record and select exactly one free active detail."""
    if order.state != "active":
        raise CatalogError("只能取消官方确认有效的预约")
    oid, number = _id(order.order_id), _text(order.order_num)
    if not number or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", order.date) or not order.time:
        raise CatalogError("预约标识或时段不完整，请刷新官方记录")
    data = _data(api.order_details(oid, number))
    if str(data.get("order_id")) != oid or str(data.get("order_num")) != number:
        raise CatalogError("官方订单身份不一致，未取消")
    if not _free(data.get("price")) or str(data.get("audit_status")) != "1":
        raise CatalogError("仅支持取消官方确认免费的有效预约")
    candidates = [detail for detail in data.get("details", [])
                  if isinstance(detail, dict) and detail.get("date") == order.date
                  and detail.get("interval_time") == order.time
                  and _text(detail.get("area_name")) and _text(detail.get("area_name")) in order.venue.split(" / ")]
    if len(candidates) != 1:
        raise CatalogError("无法唯一对应预约场地，请刷新官方记录")
    detail = candidates[0]
    if str(detail.get("status")) != "1" or not _free(detail.get("price")):
        raise CatalogError("该场次已不可取消或费用无法确认")
    return CancelTarget(oid, number, _id(detail.get("details_id")), order.date, order.time,
                        _text(detail["area_name"]), _text(school_id))


def cancel(api, target):
    """Send one exact cancellation, then confirm its official detail. Never unlock here."""
    if not isinstance(target, CancelTarget):
        raise CatalogError("取消目标无效")
    # Recheck immediately before writing. Callers must serialize this with submissions.
    data = _data(api.order_details(target.order_id, target.order_num))
    matching = [row for row in data.get("details", []) if str(row.get("details_id")) == target.details_id
                and row.get("date") == target.date and row.get("interval_time") == target.time
                and row.get("area_name") == target.area_name]
    if (str(data.get("order_id")) != target.order_id or str(data.get("order_num")) != target.order_num
            or str(data.get("audit_status"))!="1" or not _free(data.get("price")) or len(matching) != 1
            or str(matching[0].get("status")) != "1" or not _free(matching[0].get("price"))):
        raise CatalogError("官方预约已变化，请刷新后再取消")
    payload = dict(order_id=target.order_id, order_num=target.order_num, school_id=target.school_id,
                   details_id=target.details_id)
    response = api.client.post("public/index.php/index/stadium/cancelOrder", data=payload,
        referer=api.client.base_url+"/view/stadium/order.html?"+urlencode(dict(id=target.order_id, orderNum=target.order_num))).json()
    if not isinstance(response, dict) or response.get("status") != 1:
        raise CatalogError("学校未确认取消，请刷新官方记录核对")
    confirmed = _data(api.order_details(target.order_id, target.order_num))
    return verify_cancelled(confirmed, target)


def verify_cancelled(confirmed, target):
    # A fully cancelled single-court order may have an empty detail list.
    if (str(confirmed.get("order_id")) == target.order_id
            and str(confirmed.get("order_num")) == target.order_num
            and str(confirmed.get("audit_status")) == "3"
            and confirmed.get("details") == []):
        return True
    rows = [row for row in confirmed.get("details", []) if str(row.get("details_id")) == target.details_id
            and row.get("date") == target.date and row.get("interval_time") == target.time
            and row.get("area_name") == target.area_name]
    if str(confirmed.get("order_id")) != target.order_id or str(confirmed.get("order_num")) != target.order_num or len(rows) != 1 or str(rows[0].get("status")) != "3":
        raise CatalogError("取消结果待核对，请勿重复操作")
    return True
