"""Shared test setup."""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _private_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep `ghst shell-init` from writing or deleting the real recorder file."""
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
