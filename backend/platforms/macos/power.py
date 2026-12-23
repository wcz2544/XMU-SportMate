"""Native macOS system-idle assertion. Display sleep remains allowed."""
import ctypes


class PowerAssertion:
    def __init__(self):
        self.core = ctypes.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
        self.iokit = ctypes.CDLL('/System/Library/Frameworks/IOKit.framework/IOKit')
        self.core.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        self.core.CFStringCreateWithCString.restype = ctypes.c_void_p
        self.core.CFRelease.argtypes = [ctypes.c_void_p]
        self.core.CFRelease.restype = None
        self.iokit.IOPMAssertionCreateWithName.argtypes = [
            ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)
        ]
        self.iokit.IOPMAssertionCreateWithName.restype = ctypes.c_int
        self.iokit.IOPMAssertionRelease.argtypes = [ctypes.c_uint32]
        self.iokit.IOPMAssertionRelease.restype = ctypes.c_int
        self.assertion_id = None

    def acquire(self):
        kind = self.core.CFStringCreateWithCString(None, b'PreventUserIdleSystemSleep', 0x08000100)
        name = self.core.CFStringCreateWithCString(None, b'XMU SportMate pending reservation task', 0x08000100)
        try:
            if not kind or not name:
                raise OSError('macOS assertion string creation failed')
            assertion = ctypes.c_uint32()
            status = self.iokit.IOPMAssertionCreateWithName(kind, 255, name, ctypes.byref(assertion))
            if status:
                raise OSError('macOS system sleep assertion failed')
            self.assertion_id = assertion.value
        finally:
            if kind:
                self.core.CFRelease(kind)
            if name:
                self.core.CFRelease(name)

    def release(self):
        if self.assertion_id is not None:
            if self.iokit.IOPMAssertionRelease(self.assertion_id):
                raise OSError('macOS system sleep assertion release failed')
            self.assertion_id = None
