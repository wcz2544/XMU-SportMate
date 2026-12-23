"""Shared policy: own the idle-sleep assertion only while tasks are pending."""
import sys
import time


class TaskPowerGuard:
    def __init__(self, factory=None):
        self.factory = factory
        self.assertion = None
        self.active = False
        self.error = False
        self.last_failure = 0.0

    @property
    def supported(self):
        return self.factory is not None

    def update(self, needed):
        if not self.supported or needed == self.active:
            if not needed:
                self.error = False
            return
        if self.error and time.monotonic() - self.last_failure < 20:
            return
        try:
            if needed:
                if self.assertion is None:
                    self.assertion = self.factory()
                self.assertion.acquire()
            else:
                self.assertion.release()
            self.active = needed
            self.error = False
        except Exception:
            self.error = True
            self.last_failure = time.monotonic()

    def close(self):
        # Always attempt a final release, including after an earlier release error.
        if self.active:
            try:
                self.assertion.release()
                self.active = False
                self.error = False
            except Exception:
                self.error = True

    def snapshot(self):
        return dict(supported=self.supported, active=self.active, error=self.error)


def desktop_power_guard():
    if sys.platform == 'win32':
        from .platforms.windows.power import PowerAssertion
    elif sys.platform == 'darwin':
        from .platforms.macos.power import PowerAssertion
    else:
        return TaskPowerGuard()
    return TaskPowerGuard(PowerAssertion)
