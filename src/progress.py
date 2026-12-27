"""Text progress shared by the API and CLI, including quiet-period heartbeats."""

import sys
import threading
import time

HEARTBEAT_SECONDS = 5
UPDATE_SECONDS = 1


def resolve_log(log):
    """True uses the current stderr; None/False silence progress."""
    if log is True:
        return sys.stderr
    if log is None or log is False:
        return None
    if not callable(getattr(log, "write", None)) or not callable(getattr(log, "flush", None)):
        raise ValueError("log must be True, None, False or an open text stream")
    return log


def report(log, message):
    if log is not None:
        print(message, file=log, flush=True)


class Activity:
    """Report a stage immediately and keep it visible while an operation blocks.

    Percentages apply only to counted bytes, never to an estimated whole render.
    The worker is stopped before leaving the stage, including on failure/Ctrl+C.
    """

    def __init__(self, log, label):
        self.log = log
        self.label = label
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread = None

    def __enter__(self):
        self.started = self.updated = self.reported = time.monotonic()
        self.detail = ""
        report(self.log, self.label)
        if self.log is not None:
            self._thread = threading.Thread(target=self._heartbeat, daemon=True)
            self._thread.start()
        return self

    def _heartbeat(self):
        delay = HEARTBEAT_SECONDS
        while not self._stop.wait(delay):
            with self._lock:
                now = time.monotonic()
                if now - self.reported >= HEARTBEAT_SECONDS:
                    detail = f"; last update: {self.detail}" if self.detail else ""
                    report(self.log, f"Still working: {self.label} ({now - self.started:.0f}s elapsed, "
                           f"{now - self.updated:.0f}s since last update{detail})")
                    self.reported = now
                delay = max(.01, HEARTBEAT_SECONDS - (now - self.reported))

    def message(self, message):
        with self._lock:
            self.updated = self.reported = time.monotonic()
            self.detail = message
            report(self.log, message)

    def advance(self, completed, total, *, transfer=False):
        with self._lock:
            now = time.monotonic()
            self.updated = now
            if self.log is None or (completed < total and now - self.reported < UPDATE_SECONDS):
                return
            fraction = min(completed / total, 1) if total else 1
            filled = int(20 * fraction)
            bar = "#" * filled + "-" * (20 - filled)
            detail = (f"{self.label}: [{bar}] {fraction:6.1%} "
                      f"{completed / 1024**2:.2f}/{total / 1024**2:.2f} MiB")
            elapsed = now - self.started
            if transfer and completed and elapsed > 0:
                speed = completed / elapsed
                detail += f" | {speed / 1024**2:.2f} MiB/s | ETA {max(0, total - completed) / speed:.0f}s"
            self.detail = detail
            report(self.log, detail)
            self.reported = now

    def __exit__(self, exc_type, exc, traceback):
        self._stop.set()
        if self._thread is not None:
            self._thread.join()
        if exc_type is not None:
            status = "Interrupted" if issubclass(exc_type, KeyboardInterrupt) else "Failed"
            report(self.log, f"{status}: {self.label}")
        else:
            report(self.log, f"Done: {self.label} ({time.monotonic() - self.started:.1f}s)")
