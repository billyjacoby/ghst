"""Tests for the output recorder (ghst.pty_wrap)."""

from __future__ import annotations

import os
import pty
import select
import signal
import time
from pathlib import Path

import pytest

from ghst.pty_wrap import MARK, Recorder, clean_output


def _recorder() -> tuple[Recorder, list[tuple[int, bytes]]]:
    done: list[tuple[int, bytes]] = []
    return Recorder(lambda seq, raw: done.append((seq, raw))), done


class TestCleanOutput:
    def test_strips_colors_and_crlf(self) -> None:
        raw = b"\x1b[31merror:\x1b[0m bad thing\r\n\r\nhint: run \x1b[1mfoo\x1b[0m\r\n"
        assert clean_output(raw) == "error: bad thing\n\nhint: run foo"

    def test_progress_bar_keeps_last_draw(self) -> None:
        assert clean_output(b"  10%\r  50%\r 100% done\r\n") == " 100% done"

    def test_backspace_and_osc(self) -> None:
        assert clean_output(b"\x1b]0;title\x07abx\x08c\r\n") == "abc"

    def test_full_screen_app_is_dropped(self) -> None:
        assert clean_output(b"\x1b[?1049hlots of paint\x1b[?1049l") == ""

    def test_keeps_last_lines(self) -> None:
        raw = b"".join(f"line {i}\r\n".encode() for i in range(100))
        assert clean_output(raw, max_lines=3) == "line 97\nline 98\nline 99"


class TestRecorder:
    def test_markers_removed_and_output_captured(self) -> None:
        rec, done = _recorder()
        shown = rec.feed(b"$ ls\r\n" + MARK + b"C\x07file1\r\nfile2\r\n" + MARK + b"D;7\x07$ ")
        assert shown == b"$ ls\r\nfile1\r\nfile2\r\n$ "
        assert done == [(7, b"file1\r\nfile2\r\n")]

    def test_marker_split_across_reads(self) -> None:
        rec, done = _recorder()
        stream = MARK + b"C\x07hello\r\n" + MARK + b"D;1\x07$ "
        shown = b"".join(rec.feed(stream[i:i + 3]) for i in range(0, len(stream), 3))
        assert shown == b"hello\r\n$ "
        assert done == [(1, b"hello\r\n")]

    def test_skipped_command_reports_empty_output(self) -> None:
        rec, done = _recorder()
        rec.feed(MARK + b"S\x07vim paint" + MARK + b"D;2\x07")
        assert done == [(2, b"")]

    def test_prompt_without_a_command_writes_nothing(self) -> None:
        rec, done = _recorder()
        rec.feed(MARK + b"D;3\x07")
        assert done == []

    def test_lone_escape_is_flushed(self) -> None:
        rec, _ = _recorder()
        assert rec.feed(b"abc\x1b") == b"abc"
        assert rec.flush() == b"\x1b"

    def test_other_escapes_pass_through(self) -> None:
        rec, _ = _recorder()
        data = b"\x1b]0;title\x07\x1b[31mred\x1b[0m"
        assert rec.feed(data) == data


@pytest.mark.skipif(not Path("/bin/sh").exists(), reason="needs /bin/sh")
def test_runs_a_shell_and_writes_its_output(tmp_path: Path) -> None:
    """End to end: a shell under the recorder, printing the markers itself."""
    script = (
        r"printf '\033]6973;C\007'; echo hello; echo world;"
        r" printf '\033]6973;D;1\007'; sleep 0.3; exit 4"
    )
    pid, fd = pty.fork()
    if pid == 0:
        os.environ["XDG_RUNTIME_DIR"] = str(tmp_path)
        os.execvp("python3", [
            "python3", "-c",
            "import sys; sys.path.insert(0, sys.argv[1]); from ghst.pty_wrap import main;"
            " sys.argv = sys.argv[1:]; main()",
            str(Path(__file__).resolve().parents[1] / "src"), "/bin/sh", "-c", script,
        ])
    seen = b""
    out_text = ""
    deadline = time.time() + 5
    while time.time() < deadline:
        if select.select([fd], [], [], 0.05)[0]:
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                break
            if not chunk:
                break
            seen += chunk
        files = list(tmp_path.glob("ghst-*-out-*"))
        if files:
            out_text = files[0].read_text()
    _, status = os.waitpid(pid, 0)
    assert os.waitstatus_to_exitcode(status) == 4
    assert b"hello" in seen and b"6973" not in seen
    assert out_text == "1\nhello\nworld\n"


def test_closing_the_terminal_cleans_up(tmp_path: Path) -> None:
    """SIGHUP (the tab closed) removes the output file and ends the shell."""
    pid, fd = pty.fork()
    if pid == 0:
        os.environ["XDG_RUNTIME_DIR"] = str(tmp_path)
        os.execvp("python3", [
            "python3", "-c",
            "import sys; sys.path.insert(0, sys.argv[1]); from ghst.pty_wrap import main;"
            " sys.argv = sys.argv[1:]; main()",
            str(Path(__file__).resolve().parents[1] / "src"), "/bin/sh", "-c",
            r"printf '\033]6973;C\007hi\033]6973;D;1\007'; sleep 30",
        ])
    deadline = time.time() + 5
    while time.time() < deadline and not list(tmp_path.glob("ghst-*-out-*")):
        if select.select([fd], [], [], 0.05)[0]:
            os.read(fd, 4096)
    assert list(tmp_path.glob("ghst-*-out-*"))
    os.kill(pid, signal.SIGHUP)
    os.waitpid(pid, 0)
    os.close(fd)
    assert not list(tmp_path.glob("ghst-*-out-*"))
