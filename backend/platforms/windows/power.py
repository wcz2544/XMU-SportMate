"""Thread-owned Windows idle-sleep assertion. Display sleep remains allowed."""
import ctypes
from ctypes import wintypes


class PowerAssertion:
    def __init__(self):
        self.set_state = ctypes.windll.kernel32.SetThreadExecutionState
        self.set_state.argtypes = [wintypes.DWORD]
        self.set_state.restype = wintypes.DWORD

    def acquire(self):
        if not self.set_state(0x80000000 | 0x00000001):
            raise OSError('Windows system sleep assertion failed')

    def release(self):
        if not self.set_state(0x80000000):
            raise OSError('Windows system sleep assertion release failed')
