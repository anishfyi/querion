"""A small `expect`: runs a program in a pseudo-terminal and answers it as a person would."""

from __future__ import annotations

import os
import pty
import re
import select
import signal
import time

_CODES = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b[()][A-Z0-9]|\x1b[=>]|\r")


class Terminal:
    def __init__(self, words: list[str], env: dict[str, str], cwd: str, *, columns: int = 100) -> None:
        self.raw, self.seen, self.status = "", 0, None
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            signal.signal(signal.SIGINT, signal.default_int_handler)    # ignored when the tests run in the background
            signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGINT})
            os.chdir(cwd)
            os.execvpe(words[0], words, {**env, "TERM": "xterm-256color", "COLUMNS": str(columns), "LINES": "50"})  # noqa: S606

    @property
    def text(self) -> str:
        return _CODES.sub("", self.raw)

    def _more(self, seconds: float) -> bool:
        if not select.select([self.fd], [], [], seconds)[0]:
            return False
        try:
            part = os.read(self.fd, 65536)
        except OSError:  # Linux says so when the program has ended
            return False
        self.raw += part.decode("utf-8", "replace")
        return bool(part)

    def wait(self, words: str, seconds: float = 30) -> str:
        """Wait for these words after what was seen before, then for the prompt."""
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            at = self.text.find(words, self.seen)
            if at >= 0:
                found = self.text[self.seen : at + len(words)]
                self.seen = at + len(words)
                return found
            if not self._more(0.2) and self._over():
                break
        raise AssertionError(f"{words!r} didn't come. The end of the terminal:\n{self.text[-1500:]}")

    def answer(self, question: str, reply: str, seconds: float = 30) -> str:
        shown = self.wait(question, seconds) + self.wait("> ", seconds)
        os.write(self.fd, f"{reply}\n".encode())
        return shown

    def stop(self) -> int:
        """Press Ctrl+C, and again after a while when nothing happened, as a person would. A key that comes in the moment
        before the program listens can get lost."""
        for _ in range(6):
            os.write(self.fd, b"\x03")
            until = time.monotonic() + 5
            while not self._over() and time.monotonic() < until:
                self._more(0.1)
            if self._over():
                break
        return self.end()

    def _over(self) -> bool:
        if self.status is None:                 # os.waitid would look without taking, but macOS has it only from Python 3.13
            pid, status = os.waitpid(self.pid, os.WNOHANG)
            self.status = status if pid else None
        return self.status is not None

    def end(self, seconds: float = 30) -> int:
        """Read to the end and return the exit code."""
        until = time.monotonic() + seconds
        while not self._over() and time.monotonic() < until:
            self._more(0.1)
        while self._more(0.05):
            pass
        if not self._over():
            os.kill(self.pid, signal.SIGKILL)
            self.status = os.waitpid(self.pid, 0)[1]
        os.close(self.fd)
        return os.waitstatus_to_exitcode(self.status)
