"""Tests for the daemon request handling."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from ghst.config import GhstConfig, ProviderConfig
from ghst.daemon import (
    GhstDaemon,
    RateLimiter,
    SessionBuffer,
    _ensure_leading_space,
    _output_has_hint,
    _read_last_output,
    _strip_code_fences,
)


class TestEnsureLeadingSpace:
    def test_adds_space_between_word_and_flag(self) -> None:
        assert _ensure_leading_space("ffmpeg", "-i input.mp4") == " -i input.mp4"

    def test_no_space_when_suggestion_starts_with_space(self) -> None:
        assert _ensure_leading_space("git", " status") == " status"

    def test_no_space_when_buffer_ends_with_space(self) -> None:
        assert _ensure_leading_space("git ", "status") == "status"

    def test_empty_suggestion(self) -> None:
        assert _ensure_leading_space("git", "") == ""

    def test_empty_buffer(self) -> None:
        assert _ensure_leading_space("", "ls") == "ls"

    def test_pipe_after_space(self) -> None:
        # Buffer ends with non-word char (space after 'foo' would be in buffer)
        assert _ensure_leading_space("grep foo ", "| wc -l") == "| wc -l"

    def test_pipe_no_space(self) -> None:
        # `|` is in the trigger list, so space added
        assert _ensure_leading_space("grep foo", "| wc -l") == " | wc -l"


class TestStripCodeFences:
    def test_plain_text_unchanged(self) -> None:
        assert _strip_code_fences("hello world") == "hello world"

    def test_strips_fenced_block(self) -> None:
        assert _strip_code_fences("```\nls -la\n```") == "ls -la"

    def test_strips_fenced_with_language(self) -> None:
        assert _strip_code_fences("```bash\nls -la\n```") == "ls -la"

    def test_strips_surrounding_whitespace(self) -> None:
        assert _strip_code_fences("  ```\nls -la\n```  ") == "ls -la"


class TestRateLimiter:
    def test_allows_under_limit(self) -> None:
        rl = RateLimiter(rpm=5)
        for _ in range(5):
            assert rl.allow() is True

    def test_blocks_over_limit(self) -> None:
        rl = RateLimiter(rpm=3)
        for _ in range(3):
            assert rl.allow() is True
        assert rl.allow() is False


class TestSessionBuffer:
    def test_add_and_format(self) -> None:
        buf = SessionBuffer()
        buf.add("git status", "M src/main.py\nM src/test.py")
        result = buf.format_for_prompt()
        assert "git status" in result
        assert "src/main.py" in result

    def test_max_entries(self) -> None:
        buf = SessionBuffer()
        for i in range(25):
            buf.add(f"cmd{i}", f"output{i}")
        assert len(buf.entries) == 20

    def test_output_truncation(self) -> None:
        buf = SessionBuffer()
        long_output = "\n".join(f"line{i}" for i in range(50))
        buf.add("long-cmd", long_output)
        entry = buf.entries[0]
        assert entry.output.count("\n") < 50

    def test_empty_buffer(self) -> None:
        buf = SessionBuffer()
        assert buf.format_for_prompt() == ""


class TestDaemonRequestHandling:
    """Test daemon request routing with mocked LLM."""

    @pytest.fixture
    def daemon(self) -> GhstDaemon:
        config = GhstConfig()
        return GhstDaemon(config)

    @pytest.mark.asyncio
    async def test_reload_config(self, daemon: GhstDaemon) -> None:
        result = await daemon.handle_request({"type": "reload_config"})
        assert result["type"] == "reload_config"

    @pytest.mark.asyncio
    async def test_unknown_type(self, daemon: GhstDaemon) -> None:
        result = await daemon.handle_request({"type": "invalid"})
        assert result["type"] == "error"

    @pytest.mark.asyncio
    async def test_empty_nl_prompt(self, daemon: GhstDaemon) -> None:
        result = await daemon.handle_request({
            "type": "nl",
            "prompt": "",
            "cwd": "/tmp",
        })
        assert result["command"] == ""

    @pytest.mark.asyncio
    async def test_empty_history_search(self, daemon: GhstDaemon) -> None:
        result = await daemon.handle_request({
            "type": "history_search",
            "query": "",
            "history": [],
        })
        assert result["results"] == []


async def test_health_reports_unreachable_server(tmp_path: Path) -> None:
    config = GhstConfig(
        provider=ProviderConfig(api_base_url="http://127.0.0.1:9/v1", api_key="x"),
        config_path=tmp_path / "config.toml",
    )
    result = await GhstDaemon(config).handle_request({"type": "health"})
    assert result["type"] == "health"
    assert result["ok"] is False
    assert result["error"] == "cannot connect"


async def test_single_instance_and_clean_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import shutil
    import tempfile

    # Unix socket paths are limited to ~104 bytes, so pytest's tmp_path is too long
    runtime = tempfile.mkdtemp(prefix="ghst", dir="/tmp")
    monkeypatch.setenv("XDG_RUNTIME_DIR", runtime)
    config = GhstConfig(config_path=tmp_path / "config.toml")
    first = GhstDaemon(config)
    running = asyncio.create_task(first.start())
    for _ in range(100):
        if config.get_pid_path().exists() or running.done():
            break
        await asyncio.sleep(0.01)
    assert not running.done(), running.exception()
    assert config.get_pid_path().read_text() == str(os.getpid())

    # A second daemon gives up and leaves the first one's files alone
    await asyncio.wait_for(GhstDaemon(config).start(), timeout=2)
    assert config.get_socket_path().exists()

    # stop() makes start() return, so the process can exit
    await first.stop()
    await asyncio.wait_for(running, timeout=2)
    assert not config.get_socket_path().exists()
    assert not config.get_pid_path().exists()
    shutil.rmtree(runtime)


async def test_nl_command_strips_markdown_fence(tmp_path: Path) -> None:
    daemon = GhstDaemon(GhstConfig(config_path=tmp_path / "config.toml"))

    async def fenced(*_args: object, **_kwargs: object) -> str:
        return "```bash\ndu -sh .\n```"

    daemon.llm.complete_with_retry = fenced  # type: ignore[method-assign]
    result = await daemon.handle_request({"type": "nl", "prompt": "disk usage"})
    assert result["command"] == "du -sh ."


class TestLastOutput:
    """Suggestions from what the last command printed (capture_output)."""

    @pytest.mark.parametrize(("status", "output", "expected"), [
        (1, "error: something broke", True),
        (0, "The most similar command is\n\tpush", True),
        (0, "found 3 vulnerabilities\nrun `npm audit fix`", True),
        (0, "file1\nfile2", False),
        (130, "^C", False),  # Ctrl+C: the user stopped it
        (1, "   ", False),
    ])
    def test_output_has_hint(self, status: int, output: str, expected: bool) -> None:
        assert _output_has_hint(status, output) is expected

    @pytest.mark.asyncio
    async def test_read_waits_for_the_right_command(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
        path = tmp_path / f"ghst-{os.getuid()}-out-1"
        path.write_text("3\nold output\n")

        async def recorder_catches_up() -> None:
            await asyncio.sleep(0.05)
            path.write_text("4\nnew output\n")

        task = asyncio.create_task(recorder_catches_up())
        assert await _read_last_output(str(path), 4) == "new output"
        await task

    @pytest.mark.asyncio
    async def test_read_only_the_recorders_files(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
        (tmp_path / "run").mkdir()
        other = tmp_path / "run" / "secrets"
        other.write_text("0\nhunter2\n")
        assert await _read_last_output(str(other), 0) == ""
        elsewhere = tmp_path / f"ghst-{os.getuid()}-out-1"  # right name, wrong folder
        elsewhere.write_text("0\nhunter2\n")
        assert await _read_last_output(str(elsewhere), 0) == ""

    @pytest.mark.asyncio
    async def test_empty_prompt_suggests_from_output(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
        path = tmp_path / f"ghst-{os.getuid()}-out-2"
        path.write_text(
            "1\ngit: 'pussh' is not a git command.\n\nThe most similar command is\n\tpush\n"
        )
        daemon = GhstDaemon(GhstConfig())
        with patch.object(
            daemon.llm, "complete", new_callable=AsyncMock, return_value="git push",
        ) as complete:
            result = await daemon.handle_request({
                "type": "complete", "buffer": "", "cwd": "/tmp", "history": ["git pussh"],
                "exit_status": 1, "last_command": "git pussh",
                "output_file": str(path), "output_seq": 1,
            })
        assert result["suggestion"] == "git push"
        assert "most similar command" in str(complete.call_args)

    @pytest.mark.asyncio
    async def test_empty_prompt_after_plain_output_asks_nothing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
        path = tmp_path / f"ghst-{os.getuid()}-out-3"
        path.write_text("1\nfile1\nfile2\n")
        daemon = GhstDaemon(GhstConfig())
        with patch.object(daemon.llm, "complete", new_callable=AsyncMock) as complete:
            result = await daemon.handle_request({
                "type": "complete", "buffer": "", "cwd": "/tmp", "history": ["ls"],
                "exit_status": 0, "last_command": "ls",
                "output_file": str(path), "output_seq": 1,
            })
        assert result["suggestion"] == ""
        complete.assert_not_called()

    @pytest.mark.asyncio
    async def test_failed_command_is_not_suggested_again(self, tmp_path: Path) -> None:
        daemon = GhstDaemon(GhstConfig())
        with patch.object(
            daemon.llm, "complete", new_callable=AsyncMock, return_value="gti status",
        ):
            result = await daemon.handle_request({
                "type": "complete", "buffer": "", "cwd": "/tmp", "history": [],
                "exit_status": 127, "last_command": "gti status",
                "last_output": "zsh: command not found: gti",
            })
        assert result["suggestion"] == ""

    @pytest.mark.asyncio
    async def test_older_request_cannot_cancel_a_newer_one(self) -> None:
        daemon = GhstDaemon(GhstConfig())
        daemon._newest_complete = 5
        with patch.object(daemon.llm, "complete", new_callable=AsyncMock) as complete:
            result = await daemon.handle_request({
                "type": "complete", "buffer": "git st", "cwd": "/tmp", "history": [],
                "_arrival": 4,
            })
        assert result["suggestion"] == ""
        complete.assert_not_called()
