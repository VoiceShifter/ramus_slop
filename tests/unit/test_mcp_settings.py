"""Unit tests for persisted MCP settings (constant token + port).

The point of these settings is that an agent's client configuration is written
once: the token and port must be identical after a restart, not regenerated.
"""

from __future__ import annotations

import json
import os
import secrets
import stat

import pytest

from slop_ramus.mcp import settings


@pytest.fixture
def config_dir(tmp_path, monkeypatch):
    """Isolated config directory, with all MCP env overrides cleared."""
    target = tmp_path / "cfg"
    monkeypatch.setenv("RAMUS_MCP_CONFIG_DIR", str(target))
    for name in ("RAMUS_MCP_TOKEN", "RAMUS_MCP_PORT"):
        monkeypatch.delenv(name, raising=False)
    return target


# ---------------------------------------------------------------------------
# Location
# ---------------------------------------------------------------------------


def test_config_dir_honours_the_override(config_dir) -> None:
    assert settings.config_dir() == config_dir
    assert settings.settings_path() == config_dir / "mcp.json"


def test_missing_file_yields_defaults(config_dir) -> None:
    current = settings.load()
    assert current.token == ""
    assert current.port == settings.DEFAULT_PORT
    assert current.autostart is False
    assert current.allow_writes is False


def test_garbled_file_yields_defaults(config_dir) -> None:
    config_dir.mkdir(parents=True)
    settings.settings_path().write_text("{not json", encoding="utf-8")
    assert settings.load().port == settings.DEFAULT_PORT


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------


def test_save_and_load_round_trip(config_dir) -> None:
    sample = secrets.token_urlsafe(8)
    written = settings.McpSettings(
        token=sample, port=9123, autostart=True, allow_writes=True
    )
    assert settings.save(written) is True
    loaded = settings.load()
    assert loaded.token == sample
    assert loaded.port == 9123
    assert loaded.autostart is True
    assert loaded.allow_writes is True


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file permissions")
def test_token_file_is_owner_only(config_dir) -> None:
    settings.save(settings.McpSettings(token=secrets.token_urlsafe(8)))
    mode = stat.S_IMODE(settings.settings_path().stat().st_mode)
    assert mode == 0o600, f"token file must be 0600, got {oct(mode)}"
    dir_mode = stat.S_IMODE(config_dir.stat().st_mode)
    assert dir_mode == 0o700, f"config dir must be 0700, got {oct(dir_mode)}"


def test_invalid_port_in_file_falls_back(config_dir) -> None:
    config_dir.mkdir(parents=True)
    settings.settings_path().write_text(
        json.dumps({"token": "t", "port": 99999}), encoding="utf-8"
    )
    assert settings.load().port == settings.DEFAULT_PORT


# ---------------------------------------------------------------------------
# Constant token
# ---------------------------------------------------------------------------


def test_resolve_token_creates_then_reuses(config_dir) -> None:
    first = settings.resolve_token()
    assert first, "a token must be generated on first use"
    assert (config_dir / "mcp.json").is_file(), "it must be persisted at once"

    second = settings.resolve_token()
    assert second == first, "the token must be constant across calls"


def test_token_survives_a_fresh_process_view(config_dir) -> None:
    """Simulates a restart: only the file carries the token over."""
    first = settings.resolve_token()
    settings._last_error = ""
    reloaded = settings.load()
    assert reloaded.token == first
    assert settings.resolve_token(reloaded) == first


def test_rotate_token_changes_and_persists(config_dir) -> None:
    original = settings.resolve_token()
    rotated = settings.rotate_token()
    assert rotated != original
    assert settings.load().token == rotated
    assert settings.resolve_token() == rotated


def test_env_token_overrides_and_is_not_written(config_dir, monkeypatch) -> None:
    monkeypatch.setenv("RAMUS_MCP_TOKEN", "fixed-from-env")
    assert settings.resolve_token() == "fixed-from-env"
    assert not settings.settings_path().exists(), "env token must not be persisted"
    assert settings.token_is_persistent() is True


def test_token_is_persistent_reports_the_file_state(config_dir) -> None:
    assert settings.token_is_persistent() is False, "nothing saved yet"
    settings.resolve_token()
    settings._last_error = ""
    assert settings.token_is_persistent() is True


def test_read_only_config_dir_still_serves_a_token(config_dir) -> None:
    """A sandbox with a read-only home must not break the server, but must not
    pretend the token is stable either."""
    config_dir.parent.mkdir(parents=True, exist_ok=True)
    config_dir.mkdir(parents=True, exist_ok=True)
    config_dir.chmod(0o500)
    try:
        assert (
            settings.save(settings.McpSettings(token=secrets.token_urlsafe(8)))
            is False
        )
        assert settings.last_error(), "the failure reason must be reported"
    finally:
        config_dir.chmod(0o700)
    token = settings.resolve_token()
    assert token, "a session token is still produced"


# ---------------------------------------------------------------------------
# Port
# ---------------------------------------------------------------------------


def test_port_defaults_port_and_env_override(config_dir, monkeypatch) -> None:
    assert settings.resolve_port() == settings.DEFAULT_PORT

    settings.remember_port(9234)
    assert settings.resolve_port() == 9234

    monkeypatch.setenv("RAMUS_MCP_PORT", "9300")
    assert settings.resolve_port() == 9300


def test_invalid_port_env_falls_back(config_dir, monkeypatch) -> None:
    monkeypatch.setenv("RAMUS_MCP_PORT", "not-a-port")
    assert settings.resolve_port() == settings.DEFAULT_PORT
    monkeypatch.setenv("RAMUS_MCP_PORT", "70000")
    assert settings.resolve_port() == settings.DEFAULT_PORT


def test_remember_port_keeps_the_token(config_dir) -> None:
    token = settings.resolve_token()
    settings.remember_port(9400, allow_writes=True)
    current = settings.load()
    assert current.port == 9400
    assert current.token == token, "saving the port must not rotate the token"
    assert current.allow_writes is True


# ---------------------------------------------------------------------------
# Autostart
# ---------------------------------------------------------------------------


def test_autostart_persists(config_dir) -> None:
    assert settings.load().autostart is False
    settings.set_autostart(True)
    assert settings.load().autostart is True
    assert settings.token_is_persistent() or settings.load().token == ""


def test_autostart_does_not_touch_the_token(config_dir) -> None:
    token = settings.resolve_token()
    settings.set_autostart(True)
    assert settings.load().token == token

def test_token_origin_reports_the_source(config_dir, monkeypatch) -> None:
    assert settings.token_origin() == "none", "no token yet"

    settings.resolve_token()
    settings._last_error = ""
    assert settings.token_origin() == "file"

    monkeypatch.setenv("RAMUS_MCP_TOKEN", "forced")
    assert settings.token_origin() == "env"


def test_config_dir_writable_reflects_the_filesystem(config_dir) -> None:
    assert settings.config_dir_writable() is True

    config_dir.mkdir(parents=True, exist_ok=True)
    config_dir.chmod(0o500)
    try:
        if os.geteuid() == 0:
            pytest.skip("root bypasses directory permissions")
        assert settings.config_dir_writable() is False
    finally:
        config_dir.chmod(0o700)

