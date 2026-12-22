from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from backend.booking import BookingError, Bookings, Journal
from backend.vendor.models import SlotItem, TimeSlotGroup, IntervalResponse


def fixture(tmp_path):
    day=(date.today()+timedelta(days=1)).isoformat()
    raw=SlotItem('3',day,'05','4',0.0,0,1,'available',0)
    group=TimeSlotGroup('09:00-10:00','09:00','10:00',day,'2','周二',[raw])
    api=Mock()
    api.client=SimpleNamespace(session_generation=1)
    api.get_uid.return_value='fixture-account'
    api.my_subscribe.return_value={'status':1,'data':[]}
    api.get_intervals.return_value=IntervalResponse(1,'','2',[],[group],True)
    api.choose_verify.return_value={'status':1}
    api.get_captcha.return_value=b'\x89PNG\r\n\x1a\nfixture'
    api.add_order.return_value={'status':1,'data':{'order_id':'27'}}
    recognizer=Mock()
    recognizer.recognize.return_value='a2b3'
    service=Bookings(SimpleNamespace(api=api),lambda:Journal(tmp_path/'journal.db'),recognizer)
    selection=dict(stadium_id='1',venue_id='2',category_id='3',user_range='[3]',stadium_name='测试场馆',project_name='测试项目',paid=False)
    token=service.add_choice(selection,group,raw,True)
    return service,api,token,day


def test_prepare_submit_once_and_persisted_duplicate_guard(tmp_path):
    service,api,token,day=fixture(tmp_path)
    prepared=service.prepare(token)
    assert prepared['suggestion']=='a2b3'
    assert api.add_order.call_count==0
    result=service.submit(prepared['challenge'],'a2b3')
    assert result['state']=='submitted'
    assert api.add_order.call_count==1
    assert api.add_order.call_args.kwargs['price']==0
    with pytest.raises(BookingError):
        service.submit(prepared['challenge'],'a2b3')
    again=service.prepare(token)
    with pytest.raises(BookingError,match='已有提交记录'):
        service.submit(again['challenge'],'a2b3')
    assert api.add_order.call_count==1


def test_uncertain_outcome_is_not_retried(tmp_path):
    service,api,token,day=fixture(tmp_path)
    prepared=service.prepare(token)
    api.add_order.side_effect=TimeoutError()
    with pytest.raises(BookingError,match='提交结果未知'):
        service.submit(prepared['challenge'],'a2b3')
    prepared=service.prepare(token)
    with pytest.raises(BookingError,match='已有提交记录'):
        service.submit(prepared['challenge'],'a2b3')
    assert api.add_order.call_count==1


def test_stale_selection_and_rejected_eligibility(tmp_path):
    service,api,token,day=fixture(tmp_path)
    api.choose_verify.return_value={'status':0}
    with pytest.raises(BookingError,match='预校验未通过'):
        service.prepare(token)
    assert api.get_captcha.call_count==0
    assert api.add_order.call_count==0
    api.choose_verify.return_value={'status':1}
    prepared=service.prepare(token)
    service.refresh_choices('1','2')
    with pytest.raises(BookingError,match='会话已失效'):
        service.submit(prepared['challenge'],'a2b3')


def test_exact_order_cancel_and_official_verification(tmp_path):
    service,api,token,day=fixture(tmp_path)
    header={'order_id':'27','order_num':'fixture-number','audit_status':1,'price':'免费','stadium_name':'测试场馆'}
    detail={'details_id':'28','date':day,'interval_time':'09:00-10:00','area_name':'05','status':1,'price':'0'}
    active={'status':1,'data':{**header,'details':[detail]}}
    cancelled={'status':1,'data':{**header,'audit_status':3,'details':[]}}
    api.my_subscribe.return_value={'status':1,'data':[header]}
    api.order_details.side_effect=[active,active,cancelled,cancelled]
    api.client=Mock()
    api.client.base_url='https://example.invalid'
    api.client.post.return_value.json.return_value={'status':1}
    orders=service.orders(1)
    assert 'fixture-number' not in str(orders)
    order_token=orders['records'][0]['token']
    data=service.detail(order_token)
    cancel_token=data['details'][0]['cancel_token']
    assert cancel_token
    result=service.cancel(cancel_token)
    assert result['state']=='cancelled'
    assert api.client.post.call_count==1
    assert api.client.post.call_args.kwargs['data']['details_id']=='28'
    assert service.detail(order_token)['state']=='cancelled'
    with pytest.raises(BookingError):
        service.cancel(cancel_token)


def test_paid_detail_never_offers_cancel(tmp_path):
    service,api,token,day=fixture(tmp_path)
    header={'order_id':'27','order_num':'fixture-number','audit_status':1,'price':'10'}
    detail={'details_id':'28','date':day,'interval_time':'09:00-10:00','area_name':'05','status':1,'price':'10'}
    api.my_subscribe.return_value={'status':1,'data':[header]}
    api.order_details.return_value={'status':1,'data':{**header,'details':[detail]}}
    data=service.detail(service.orders(1)['records'][0]['token'])
    assert data['details'][0]['cancel_token'] is None


def test_confirm_success_without_returned_id_then_release_after_cancel(tmp_path):
    service,api,token,day=fixture(tmp_path)
    header={'order_id':'27','order_num':'fixture-number','audit_status':1,'price':'免费',
            'stadium_name':'测试场馆','project_name':'测试项目'}
    detail={'details_id':'28','date':day,'interval_time':'09:00-10:00','area_name':'05','status':1,'price':'0'}
    active={'status':1,'data':{**header,'details':[detail]}}
    cancelled={'status':1,'data':{**header,'audit_status':3,'details':[]}}
    api.my_subscribe.side_effect=[{'status':1,'data':[]},{'status':1,'data':[header]},{'status':1,'data':[header]}]
    api.add_order.return_value={'status':1}
    api.order_details.side_effect=[active,active,active,cancelled]
    api.client=Mock()
    api.client.session_generation=1
    api.client.base_url='https://example.invalid'
    api.client.post.return_value.json.return_value={'status':1}
    prepared=service.prepare(token)
    assert service.submit(prepared['challenge'],'a2b3')['official_confirmed']
    order_token=service.orders(1)['records'][0]['token']
    ctoken=service.detail(order_token)['details'][0]['cancel_token']
    assert service.cancel(ctoken)['state']=='cancelled'
    import sqlite3
    with sqlite3.connect(tmp_path/'journal.db') as db:
        assert db.execute('SELECT state FROM attempts').fetchone()[0]=='cancelled'
