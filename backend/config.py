"""Atomic local preferences, kept separately from authentication credentials."""
import os
import threading
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Preferences(BaseModel):
    model_config = ConfigDict(extra='forbid')
    theme: Literal['light', 'dark', 'system'] = 'light'
    default_campus: str = Field(default='', max_length=30)
    default_category: str = Field(default='', pattern=r'^\d{0,12}$')
    date_filter: Literal['all','today','tomorrow'] = 'all'
    available_only: bool = False
    auto_restore: bool = False


class Favorite(BaseModel):
    model_config = ConfigDict(extra='forbid')
    stadium_id: str = Field(pattern=r'^\d{1,12}$')
    venue_id: str = Field(pattern=r'^\d{1,12}$')
    category_id: str = Field(pattern=r'^\d{1,12}$')
    stadium_name: str = Field(min_length=1,max_length=160)
    project_name: str = Field(min_length=1,max_length=160)
    campus: str = Field(min_length=1,max_length=30)

    def key(self):
        return self.stadium_id,self.venue_id


class LocalConfig(BaseModel):
    model_config = ConfigDict(extra='forbid')
    schema_version: Literal[1] = 1
    preferences: Preferences = Field(default_factory=Preferences)
    favorites: list[Favorite] = Field(default_factory=list,max_length=60)


class ConfigError(Exception):
    pass


class ConfigStore:
    def __init__(self, location=None):
        default=Path(os.environ.get('LOCALAPPDATA',Path.home()))/'XMU SportMate'/'config.json'
        self.path=Path(location or os.environ.get('SPORTMATE_CONFIG_PATH',default))
        self.lock=threading.RLock()

    def _read(self):
        try:
            return LocalConfig.model_validate_json(self.path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            return LocalConfig()
        except (OSError,ValueError):
            raise ConfigError('本地配置无法读取。可恢复默认配置，学校登录会话不受影响。') from None

    def _write(self,config):
        temporary=self.path.with_suffix('.tmp')
        try:
            self.path.parent.mkdir(parents=True,exist_ok=True)
            temporary.write_text(config.model_dump_json(indent=2),encoding='utf-8')
            os.replace(temporary,self.path)
        except OSError:
            raise ConfigError('保存配置失败，请检查本地目录写入权限。') from None
        return config

    def read(self):
        with self.lock:
            return self._read()

    def update_preferences(self,preferences):
        with self.lock:
            config=self._read()
            config.preferences=preferences
            return self._write(config)

    def favorite(self,entry,enabled):
        with self.lock:
            config=self._read()
            config.favorites=[item for item in config.favorites if item.key()!=entry.key()]
            if enabled:
                if len(config.favorites)>=60:
                    raise ConfigError('已达到 60 个收藏上限。')
                config.favorites.append(entry)
            return self._write(config)

    def reset(self):
        with self.lock:
            return self._write(LocalConfig())
