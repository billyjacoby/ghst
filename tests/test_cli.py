"""Tests for ghst CLI commands."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from ghst.cli import main
from ghst.config import GhstConfig


class TestShellInit:
    """Test `ghst shell-init zsh`."""

    def test_shell_init_zsh_outputs_code(self, capsys: object) -> None:
        with patch("ghst.cli.GhstConfig.load") as mock_load:
            mock_load.return_value = GhstConfig()
            main(["shell-init", "zsh"])
            captured = capsys.readouterr()  # type: ignore[attr-defined]
            assert "__GHST_SRC_DIR" in captured.out
            assert "__GHST_SOCKET" in captured.out
            assert "ghst start" in captured.out

    @pytest.mark.parametrize(("behavior", "flag"), [
        ("complete", 0), ("accept", 1), ("nonsense", 0),
    ])
    def test_shell_init_exports_tab_behavior(
        self, capsys: pytest.CaptureFixture[str], behavior: str, flag: int,
    ) -> None:
        config = GhstConfig()
        config.ui.tab_behavior = behavior
        with patch("ghst.cli.GhstConfig.load", return_value=config):
            main(["shell-init", "zsh"])
        assert f"typeset -gi __GHST_TAB_ACCEPT={flag}" in capsys.readouterr().out

    @pytest.mark.parametrize(("color", "export"), [
        ("#767676", "__GHST_GHOST_HL=fg=#767676"),
        (" 243 ", "__GHST_GHOST_HL=fg=243"),
        ("grey; rm -rf ~", None),
    ])
    def test_shell_init_exports_ghost_highlight(
        self, capsys: pytest.CaptureFixture[str], color: str, export: str | None,
    ) -> None:
        config = GhstConfig()
        config.ui.ghost_color = color
        with patch("ghst.cli.GhstConfig.load", return_value=config):
            main(["shell-init", "zsh"])
        out = capsys.readouterr().out
        if export:
            assert f"export {export}\n" in out
        else:
            assert "export __GHST_GHOST_HL" not in out

    def test_shell_init_runs_under_recorder_only_when_asked(
        self, capsys: pytest.CaptureFixture[str], tmp_path: Path,
    ) -> None:
        recorder = tmp_path / "cache" / "ghst" / "recorder.zsh"
        config = GhstConfig()
        with patch("ghst.cli.GhstConfig.load", return_value=config):
            main(["shell-init", "zsh"])
        assert "ghst.pty_wrap" not in capsys.readouterr().out
        config.ui.capture_output = True
        with patch("ghst.cli.GhstConfig.load", return_value=config):
            main(["shell-init", "zsh"])
        out = capsys.readouterr().out
        assert "-m ghst.pty_wrap" in out
        # Before anything else, so the outer shell doesn't load ghst twice
        assert out.index("ghst.pty_wrap") < out.index("__GHST_SOCKET")
        # ...with a copy for the top of .zshrc, removed when turned off
        assert "-m ghst.pty_wrap" in recorder.read_text()
        config.ui.capture_output = False
        with patch("ghst.cli.GhstConfig.load", return_value=config):
            main(["shell-init", "zsh"])
        assert not recorder.exists()

    def test_tab_completes_by_default(self) -> None:
        assert GhstConfig().ui.tab_behavior == "complete"

    def test_shell_init_unsupported_shell(self) -> None:
        with pytest.raises(SystemExit):
            main(["shell-init", "bash"])  # type: ignore[arg-type]

    def test_no_command_shows_help(self, capsys: object) -> None:
        with pytest.raises(SystemExit) as exc_info:
            main([])
        assert exc_info.value.code == 0


class TestHelp:
    """Test `ghst help`."""

    def test_help_shows_features(self, capsys: object) -> None:
        main(["help"])
        captured = capsys.readouterr()  # type: ignore[attr-defined]
        assert "ghst provider" in captured.out
        assert "ghst login" in captured.out
        assert "Ctrl+G" in captured.out
        assert "\x1b[" not in captured.out  # no colours when not a terminal

    def test_help_specific_command(self, capsys: object) -> None:
        main(["help", "init"])
        captured = capsys.readouterr()  # type: ignore[attr-defined]
        assert "first-time setup" in captured.out.lower()

    def test_dash_h_shows_command_help(self, capsys: object) -> None:
        main(["provider", "-h"])
        captured = capsys.readouterr()  # type: ignore[attr-defined]
        assert "oMLX" in captured.out

    def test_help_settings_lists_keys(self, capsys: object) -> None:
        config = GhstConfig()
        config.provider.api_key = "secret-1234"
        with patch("ghst.cli.GhstConfig.load", return_value=config):
            main(["help", "settings"])
        out = capsys.readouterr().out  # type: ignore[attr-defined]
        for key in ("autocomplete_delay_ms", "history_source", "nl_hotkey"):
            assert key in out
        assert "secret" not in out and "…1234" in out

    def test_help_unknown_command(self, capsys: object) -> None:
        with pytest.raises(SystemExit):
            main(["help", "nonexistent"])
        captured = capsys.readouterr()  # type: ignore[attr-defined]
        assert "unknown" in captured.out.lower()


class TestSetGetReset:
    """Test config set/get/reset commands."""

    def test_get_known_key(self, capsys: object, tmp_path: Path) -> None:
        config = GhstConfig()
        config.config_path = tmp_path / "config.toml"
        with patch("ghst.cli.GhstConfig.load", return_value=config):
            main(["get", "autocomplete_delay_ms"])
        captured = capsys.readouterr()  # type: ignore[attr-defined]
        assert "100" in captured.out

    def test_get_unknown_key(self, tmp_path: Path) -> None:
        config = GhstConfig()
        config.config_path = tmp_path / "config.toml"
        with (
            patch("ghst.cli.GhstConfig.load", return_value=config),
            pytest.raises(SystemExit),
        ):
            main(["get", "nonexistent_key"])

    def test_set_and_get(self, capsys: object, tmp_path: Path) -> None:
        config = GhstConfig()
        config.config_path = tmp_path / "config.toml"
        with (
            patch("ghst.cli.GhstConfig.load", return_value=config),
            patch("ghst.cli._send_reload"),
        ):
            main(["set", "autocomplete_delay_ms", "300"])
        assert config.ui.autocomplete_delay_ms == 300

    def test_set_boolean(self, tmp_path: Path) -> None:
        config = GhstConfig()
        config.config_path = tmp_path / "config.toml"
        with (
            patch("ghst.cli.GhstConfig.load", return_value=config),
            patch("ghst.cli._send_reload"),
        ):
            main(["set", "proactive_suggestions", "false"])
        assert config.ui.proactive_suggestions is False

    def test_reset(self, capsys: object, tmp_path: Path) -> None:
        config = GhstConfig()
        config.config_path = tmp_path / "config.toml"
        config.ui.autocomplete_delay_ms = 500
        with (
            patch("ghst.cli.GhstConfig.load", return_value=config),
            patch("ghst.cli._send_reload"),
        ):
            main(["reset", "autocomplete_delay_ms"])
        assert config.ui.autocomplete_delay_ms == 100

    def test_defaults(self, capsys: object, tmp_path: Path) -> None:
        config = GhstConfig()
        config.config_path = tmp_path / "config.toml"
        with patch("ghst.cli.GhstConfig.load", return_value=config):
            main(["defaults"])
        captured = capsys.readouterr()  # type: ignore[attr-defined]
        assert "autocomplete_delay_ms" in captured.out
        assert "model" in captured.out


class TestModel:
    """Test model commands."""

    def test_model_shows_current(self, capsys: object) -> None:
        config = GhstConfig()
        with patch("ghst.cli.GhstConfig.load", return_value=config):
            main(["model"])
        captured = capsys.readouterr()  # type: ignore[attr-defined]
        assert "gpt-4o" in captured.out

    def test_model_set(self, tmp_path: Path) -> None:
        config = GhstConfig()
        config.config_path = tmp_path / "config.toml"
        with (
            patch("ghst.cli.GhstConfig.load", return_value=config),
            patch("ghst.cli._send_reload"),
        ):
            main(["model", "set", "claude-sonnet-4-5"])
        assert config.provider.model == "claude-sonnet-4-5"
        assert config.provider.autocomplete_model == "claude-sonnet-4-5"

    def test_model_set_autocomplete_only(self, tmp_path: Path) -> None:
        config = GhstConfig()
        config.config_path = tmp_path / "config.toml"
        with (
            patch("ghst.cli.GhstConfig.load", return_value=config),
            patch("ghst.cli._send_reload"),
        ):
            main(["model", "set", "--autocomplete", "gpt-4o-mini"])
        assert config.provider.autocomplete_model == "gpt-4o-mini"
        assert config.provider.model == "gpt-4o"  # unchanged


class TestProvider:
    """Test provider commands."""

    def test_provider_shows_current(self, capsys: object) -> None:
        config = GhstConfig()
        with patch("ghst.cli.GhstConfig.load", return_value=config):
            main(["provider"])
        captured = capsys.readouterr()  # type: ignore[attr-defined]
        assert "openai" in captured.out


class TestConfigWriteToml:
    """Test config TOML writing."""

    def test_write_and_reload(self, tmp_path: Path) -> None:
        config = GhstConfig()
        config.provider.name = "anthropic"
        config.provider.api_key = "sk-test"
        config.provider.model = "claude-sonnet-4-5"
        config_path = tmp_path / "config.toml"
        config.write_toml(config_path)

        # Reload and verify
        loaded = GhstConfig.load(config_path)
        assert loaded.provider.name == "anthropic"
        assert loaded.provider.api_key == "sk-test"
        assert loaded.provider.model == "claude-sonnet-4-5"

    def test_write_with_non_default_ui(self, tmp_path: Path) -> None:
        config = GhstConfig()
        config.ui.autocomplete_delay_ms = 500
        config.ui.capture_output = True
        config_path = tmp_path / "config.toml"
        config.write_toml(config_path)

        loaded = GhstConfig.load(config_path)
        assert loaded.ui.autocomplete_delay_ms == 500
        assert loaded.ui.capture_output is True
