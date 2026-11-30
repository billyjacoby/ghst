"""Run the shell inside a pseudo-terminal and keep the last command's output.

ghst can't otherwise see what a command printed: the terminal has it, the
shell doesn't. So with ``capture_output`` on, the shell runs under this small
recorder, the way it would run under ``script(1)``. Programs still talk to a
real terminal, so colors, progress bars and full-screen apps work as before.

The shell prints two private escape sequences: ``OSC 6973;C`` just before a
command runs (``OSC 6973;S`` for one whose output isn't kept, like ssh) and
``OSC 6973;D;<n>`` when the prompt comes back (``n`` counts commands). The
recorder removes them from the stream, so the terminal never sees them, and
writes the cleaned-up tail of what came between to the file named by
``$GHST_PTY_OUT``: first line ``n``, then the output. The daemon reads that
file when it builds a suggestion.

Kept free of other ghst imports so it starts fast: every new tab runs it.
"""

from __future__ import annotations

import contextlib
import errno
import fcntl
import os
import re
import select
import signal
import sys
import termios
import tty
from collections.abc import Callable

MARK = b"\x1b]6973;"
BEL = b"\x07"
MAX_CAPTURE = 256 * 1024  # bytes of output kept per command (the tail)
MAX_LINES = 50

# Full-screen apps (vim, less, htop) draw on the alternate screen; their
# "output" is screen paint, not text worth reading
_ALT_SCREEN = (b"\x1b[?1049h", b"\x1b[?1047h", b"\x1b[?47h")
_ESCAPES = re.compile(
    r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"  # OSC (titles, links, cwd reports)
    r"|\x1bP[^\x1b]*\x1b\\"  # DCS
    r"|\x1b\[[0-?]*[ -/]*[@-~]"  # CSI (colors, cursor movement)
    r"|\x1b[()][0-9A-Za-z]"  # charset selection
    r"|\x1b[@-_]"  # other two-byte escapes
)
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def clean_output(raw: bytes, max_lines: int = MAX_LINES) -> str:
    """Turn captured terminal bytes into the plain text a person saw."""
    if any(seq in raw for seq in _ALT_SCREEN):
        return ""
    text = _ESCAPES.sub("", raw.decode("utf-8", errors="replace"))
    lines: list[str] = []
    for line in text.split("\n"):
        # A bare \r rewinds the line (progress bars): keep what was drawn last
        line = line.rstrip("\r").rsplit("\r", 1)[-1]
        while "\b" in line:
            i = line.index("\b")
            line = line[: max(i - 1, 0)] + line[i + 1 :]
        lines.append(_CONTROL.sub("", line).rstrip())
    while lines and not lines[-1]:
        lines.pop()
    while lines and not lines[0]:
        lines.pop(0)
    return "\n".join(lines[-max_lines:])


class Recorder:
    """Strip ghst's markers from the shell's output and capture each command.

    ``feed`` takes bytes from the shell and returns the bytes to show. A
    marker split across two reads is held back until the rest arrives.
    """

    def __init__(self, on_done: Callable[[int, bytes], None]) -> None:
        self.on_done = on_done
        self.pending = b""
        self.started = False
        self.capture: bytearray | None = None

    def _emit(self, out: bytearray, data: bytes) -> None:
        out += data
        if self.capture is not None:
            self.capture += data
            if len(self.capture) > 2 * MAX_CAPTURE:
                del self.capture[:-MAX_CAPTURE]

    def feed(self, data: bytes) -> bytes:
        buf = self.pending + data
        self.pending = b""
        out = bytearray()
        i = 0
        while True:
            j = buf.find(MARK, i)
            if j < 0:
                # Hold back a tail that could be the start of a marker
                keep = 0
                for k in range(min(len(MARK) - 1, len(buf) - i), 0, -1):
                    if MARK.startswith(buf[len(buf) - k :]):
                        keep = k
                        break
                self._emit(out, buf[i : len(buf) - keep])
                self.pending = buf[len(buf) - keep :]
                return bytes(out)
            self._emit(out, buf[i:j])
            end = buf.find(BEL, j)
            if end < 0:
                if len(buf) - j > 64:  # not one of ours after all
                    self._emit(out, buf[j:])
                else:
                    self.pending = buf[j:]
                return bytes(out)
            self._marker(buf[j + len(MARK) : end])
            i = end + 1

    def flush(self) -> bytes:
        """Give up waiting for the rest of a held-back marker."""
        out = bytearray()
        self._emit(out, self.pending)
        self.pending = b""
        return bytes(out)

    def _marker(self, body: bytes) -> None:
        if body in (b"C", b"S"):  # S: a command whose output isn't kept
            self.started = True
            self.capture = bytearray() if body == b"C" else None
        elif body.startswith(b"D;"):
            if self.started:
                try:
                    seq = int(body[2:])
                except ValueError:
                    seq = 0
                self.on_done(seq, bytes(self.capture[-MAX_CAPTURE:]) if self.capture else b"")
            self.started = False
            self.capture = None


def out_path() -> str:
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
    return os.path.join(runtime_dir, f"ghst-{os.getuid()}-out-{os.getpid()}")


def write_output(path: str, seq: int, raw: bytes, max_lines: int) -> None:
    """Replace the output file in one step, readable only by this user."""
    text = f"{seq}\n{clean_output(raw, max_lines)}\n"
    tmp = f"{path}.{os.urandom(4).hex()}"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", errors="replace") as f:
            f.write(text)
        os.replace(tmp, path)
    except OSError:
        with contextlib.suppress(OSError):
            os.unlink(tmp)


def _write_all(fd: int, data: bytes) -> None:
    while data:
        try:
            n = os.write(fd, data)
        except InterruptedError:
            continue
        data = data[n:]


def _copy_winsize(src: int, dst: int) -> None:
    with contextlib.suppress(OSError):
        size = fcntl.ioctl(src, termios.TIOCGWINSZ, b"\0" * 8)
        fcntl.ioctl(dst, termios.TIOCSWINSZ, size)


def run(argv: list[str]) -> int:
    path = out_path()
    max_lines = int(os.environ.get("GHST_PTY_LINES") or MAX_LINES)
    attrs = termios.tcgetattr(0)

    pid, master = os.forkpty()
    if pid == 0:
        try:
            termios.tcsetattr(0, termios.TCSANOW, attrs)
            os.environ["GHST_PTY_OUT"] = path
            os.environ["GHST_PTY_TTY"] = os.ttyname(0)
            os.execvp(argv[0], argv)
        finally:
            os._exit(127)

    _copy_winsize(0, master)
    signal.signal(signal.SIGWINCH, lambda *_: _copy_winsize(0, master))
    recorder = Recorder(lambda seq, raw: write_output(path, seq, raw, max_lines))
    to_shell = b""
    stdin_open = True
    tty.setraw(0, termios.TCSANOW)  # TCSAFLUSH would drop keys typed during startup
    os.set_blocking(master, False)
    # Closing the tab sends SIGHUP: still run the cleanup below
    for sig in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(sig, lambda signum, _frame: sys.exit(128 + signum))
    try:
        while True:
            rlist = [master] + ([0] if stdin_open and len(to_shell) < 65536 else [])
            wlist = [master] if to_shell else []
            timeout = 0.05 if recorder.pending else None
            try:
                readable, writable, _ = select.select(rlist, wlist, [], timeout)
            except InterruptedError:
                continue
            if not readable and not writable and recorder.pending:
                _write_all(1, recorder.flush())
            if master in readable:
                try:
                    data = os.read(master, 65536)
                except BlockingIOError:
                    data = None
                except OSError as e:  # EIO: the shell exited
                    if e.errno != errno.EIO:
                        raise
                    break
                if data == b"":
                    break
                if data:
                    _write_all(1, recorder.feed(data))
            if 0 in readable:
                data = os.read(0, 65536)
                if data:
                    to_shell += data
                else:
                    stdin_open = False
            if master in writable and to_shell:
                try:
                    n = os.write(master, to_shell)
                    to_shell = to_shell[n:]
                except BlockingIOError:
                    pass
    except OSError as e:  # the terminal went away
        if e.errno not in (errno.EIO, errno.EBADF, errno.ENXIO):
            raise
    finally:
        with contextlib.suppress(OSError, termios.error):
            termios.tcsetattr(0, termios.TCSADRAIN, attrs)
        with contextlib.suppress(OSError):
            os.unlink(path)
        os.close(master)  # a shell still running gets SIGHUP, as from a terminal
    _, status = os.waitpid(pid, 0)
    return os.waitstatus_to_exitcode(status) if os.WIFEXITED(status) else 1


def main() -> None:
    argv = sys.argv[1:] or [os.environ.get("SHELL") or "/bin/zsh"]
    if argv[0] == "--":
        argv = argv[1:]
    if os.isatty(0) and os.isatty(1):
        with contextlib.suppress(Exception):  # never leave the user without a shell
            sys.exit(run(argv))
    os.execvp(argv[0], argv)


if __name__ == "__main__":
    main()
