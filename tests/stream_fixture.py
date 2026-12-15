"""Adapt historical output fixtures to a real pipe contract, only in tests."""
import io
import threading
import subprocess

class FixturePipe:
    def __init__(self, process):
        self.process = process
        self.buffer = None
        self.done = threading.Event()
        self.error = None
    def readline(self, limit):
        if self.buffer is None:
            try:
                out, err = self.process.output_fixture(timeout=1800)
                self.buffer = io.StringIO(out + "\n" + err)
            except Exception as exc:
                self.error = exc
                self.buffer = io.StringIO("")
            finally: self.done.set()
        return self.buffer.readline(limit)
    def close(self):
        if self.buffer: self.buffer.close()

class StreamFixture:
    @property
    def stdout(self):
        if not hasattr(self, '_pipe'): self._pipe = FixturePipe(self)
        return self._pipe
    def wait(self, timeout=None):
        if not self.stdout.done.wait(timeout): raise subprocess.TimeoutExpired('fixture', timeout)
        if self.stdout.error and self.poll() is None: raise self.stdout.error
        return self.returncode
