from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.config import ConfigError,ConfigStore,Favorite,Preferences
from backend.main import create_app
from backend.service import SportMate
from backend.vendor.catalog import _campus,_stadium,Catalog


def favorite(venue='2',campus='翔安'):
    return Favorite(stadium_id='1',venue_id=venue,category_id='3',stadium_name='测试体育馆',project_name='羽毛球',campus=campus)


def test_config_roundtrip_and_independent_favorite_update(tmp_path):
    path=tmp_path/'config.json'
    store=ConfigStore(path)
    assert store.read().preferences.theme=='light'
    assert not path.exists()
    store.update_preferences(Preferences(theme='dark',default_campus='翔安',default_category='3',available_only=True,date_filter='tomorrow'))
    store.favorite(favorite(),True)
    store.favorite(favorite(),True)
    store.favorite(favorite('4','思明'),True)
    loaded=ConfigStore(path).read()
    assert loaded.preferences.theme=='dark' and loaded.preferences.default_campus=='翔安'
    assert len(loaded.favorites)==2
    store.favorite(favorite(),False)
    assert ConfigStore(path).read().favorites[0].venue_id=='4'
    assert loaded.preferences.available_only and loaded.preferences.date_filter=='tomorrow'
    store.reset()
    assert store.read().preferences==Preferences()
    assert store.read().favorites==[]


def test_invalid_configuration_and_reset(tmp_path):
    path=tmp_path/'config.json'
    path.write_text('{malformed',encoding='utf-8')
    store=ConfigStore(path)
    with pytest.raises(ConfigError):
        store.read()
    assert path.read_text(encoding='utf-8')=='{malformed'
    store.reset()
    assert store.read().preferences.theme=='light'


def test_config_api_rejects_unvalidated_and_cross_origin_requests(tmp_path):
    store=ConfigStore(tmp_path/'config.json')
    client=TestClient(create_app(SportMate(),store))
    headers={'X-SportMate':'local'}
    assert client.get('/api/config').json()['schema_version']==1
    assert client.post('/api/config/preferences',json={'theme':'invalid'},headers=headers).status_code==422
    assert client.post('/api/config/preferences',json={'theme':'dark'},headers={'X-SportMate':'local','Origin':'https://other.example'}).status_code==403
    assert client.post('/api/config/preferences',json={'theme':'dark'}).status_code==403
    assert client.post('/api/config/preferences',json={'theme':'dark','default_campus':'思明'},headers=headers).status_code==200
    assert client.post('/api/config/favorite',json={'favorite':favorite().model_dump(),'enabled':True},headers=headers).status_code==200
    assert client.get('/api/config').json()['preferences']['theme']=='dark'
    assert client.get('/api/config').json()['favorites'][0]['campus']=='翔安'
    assert client.post('/api/config/reset',json={},headers=headers).json()['favorites']==[]


def test_dynamic_campus_name_and_official_categories():
    assert _campus('翔安校区乒乓球室','')=='翔安'
    assert _campus('体育馆','厦门大学东部校区')=='厦门大学东部'
    assert _stadium({'id':9,'name':'体育馆','location':'','campus_name':'北岸校区'})['campus']=='北岸'
    from unittest.mock import Mock
    api=Mock()
    api.client.post.return_value.json.return_value={'status':1,'data':{
        'category':[[{'category_id':'11','name':'游泳'}],[{'category_id':'99','name':'新增运动'}]],
        'stadium':[{'id':1,'name':'思明校区馆','location':''},{'id':2,'name':'体育馆','location':'','campus_name':'北岸校区'}]}}
    result=Catalog(api).home()
    assert [category['name'] for category in result['categories']]==['游泳','新增运动']
    assert {row['campus'] for row in result['stadiums']}=={'北岸','思明'}
