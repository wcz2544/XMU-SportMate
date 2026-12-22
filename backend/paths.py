"""Shared application data location for desktop and web launches."""
import os
import sys
from pathlib import Path


def data_directory():
    if sys.platform == 'darwin':
        return Path.home() / 'Library' / 'Application Support' / 'XMU SportMate'
    return Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'XMU SportMate'
