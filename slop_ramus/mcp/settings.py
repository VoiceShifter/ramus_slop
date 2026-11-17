"""Persisted MCP settings: a constant bearer token and port.

The point is that an agent's client configuration is written once and keeps
working, so the token and port must survive app restarts instead of being
regenerated on every enable.

Storage is a small JSON file in the user's config directory, written 0600 in a
0700 directory (a bearer token is a credential). Location resolution:

    RAMUS_MCP_CONFIG_DIR   explicit directory (used by tests)
    %APPDATA%\\slop_ramus   Windows
    ~/Library/Application Support/slop_ramus   macOS
    $XDG_CONFIG_HOME/slop_ramus (default ~/.config/slop_ramus)   Linux

Overrides that are never written to disk:
    RAMUS_MCP_TOKEN   forces a token (useful in a read-only home or CI)
    RAMUS_MCP_PORT    forces the port

If the config directory cannot be written (read-only home, sandbox), the token
still resolves for the session but :func:`token_is_persistent` reports False so
the UI can say so instead of pretending.
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

DEFAULT_PORT = 8765
APP_DIR_NAME = "slop_ramus"
SETTINGS_FILE = "mcp.json"

# Environment variable names (identifiers only - no secret values here).
_ENV = {
    "token": "RAMUS_MCP_TOKEN",
    "port": "RAMUS_MCP_PORT",
    "dir": "RAMUS_MCP_CONFIG_DIR",
}

# Set by save() when the last write failed, for the UI to report honestly.
_last_error: str = ""


def config_dir() -> Path:
    """Directory holding the persisted MCP settings."""
    explicit = os.environ.get(_ENV["dir"])
    if explicit:
        return Path(explicit).expanduser()
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA")
        if base:
            return Path(base) / APP_DIR_NAME
    elif sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_DIR_NAME
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / APP_DIR_NAME


def settings_path() -> Path:
    return config_dir() / SETTINGS_FILE


def last_error() -> str:
    """Why the last save failed, or '' when it succeeded."""
    return _last_error


@dataclass(slots=True)
class McpSettings:
    """Everything needed for a stable agent configuration."""

    token: str = ""
    port: int = DEFAULT_PORT
    autostart: bool = False
    allow_writes: bool = False

    def to_dict(self) -> dict[str, object]:
        return {
            "token": self.token,
            "port": self.port,
            "autostart": self.autostart,
            "allow_writes": self.allow_writes,
        }

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> McpSettings:
        port = data.get("port", DEFAULT_PORT)
        try:
            port = int(port)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            port = DEFAULT_PORT
        return cls(
            token=str(data.get("token") or ""),
            port=port if 0 <= port <= 65535 else DEFAULT_PORT,
            autostart=bool(data.get("autostart", False)),
            allow_writes=bool(data.get("allow_writes", False)),
        )


def load() -> McpSettings:
    """Read the persisted settings (missing/garbled file -> defaults)."""
    path = settings_path()
    try:
        with path.open(encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return McpSettings()
    if not isinstance(data, dict):
        return McpSettings()
    return McpSettings.from_dict(data)


def save(settings: McpSettings) -> bool:
    """Persist settings atomically with owner-only permissions."""
    global _last_error
    _last_error = ""
    directory = config_dir()
    try:
        # Tighten permissions only on a directory we create ourselves: chmod-ing
        # an existing one would silently widen a deliberately restricted path
        # (and turn a read-only config dir writable).
        if not directory.exists():
            directory.mkdir(parents=True, mode=0o700)
            with contextlib.suppress(OSError):
                directory.chmod(0o700)
        else:
            directory.mkdir(parents=True, exist_ok=True)
        handle, tmp_name = tempfile.mkstemp(
            dir=str(directory), prefix=".mcp-", suffix=".tmp"
        )
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump(settings.to_dict(), stream, indent=2)
                stream.write("\n")
            os.replace(tmp_name, settings_path())
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp_name)
            raise
        with contextlib.suppress(OSError):
            settings_path().chmod(0o600)
        return True
    except OSError as error:
        # Read-only home or sandbox: the session still works, but the token
        # will not survive a restart. Reported through last_error().
        _last_error = str(error)
        return False


def new_token() -> str:
    return secrets.token_urlsafe(32)


def resolve_token(settings: McpSettings | None = None) -> str:
    """The bearer token to use: env override, else persisted, else a new one.

    A freshly created token is written back so it stays constant from then on.
    """
    forced = os.environ.get(_ENV["token"])
    if forced:
        return forced
    current = settings or load()
    if current.token:
        return current.token
    current.token = new_token()
    save(current)
    return current.token


def rotate_token() -> str:
    """Generate and persist a brand-new token (invalidates old client configs)."""
    current = load()
    current.token = new_token()
    save(current)
    return current.token


def token_origin() -> str:
    """Where the current token comes from: "env", "file" or "none"."""
    if os.environ.get(_ENV["token"]):
        return "env"
    return "file" if load().token else "none"


def config_dir_writable() -> bool:
    """Probe whether the settings file can actually be written right now."""
    if os.environ.get(_ENV["dir"]):
        pass
    directory = config_dir()
    try:
        directory.mkdir(parents=True, exist_ok=True)
        handle, probe = tempfile.mkstemp(dir=str(directory), prefix=".probe-")
        os.close(handle)
        os.unlink(probe)
        return True
    except OSError:
        return False


def token_is_persistent() -> bool:
    """True when a token can be reused after a restart."""
    if os.environ.get(_ENV["token"]):
        return True  # stable by construction, just not from our file
    return bool(load().token) and not _last_error


def resolve_port(settings: McpSettings | None = None) -> int:
    """Port to bind: env override, else the persisted one."""
    forced = os.environ.get(_ENV["port"])
    if forced:
        try:
            value = int(forced)
        except ValueError:
            value = DEFAULT_PORT
        if 0 <= value <= 65535:
            return value
    current = settings or load()
    return current.port


def remember_port(port: int, allow_writes: bool = False) -> McpSettings:
    """Persist the port that actually bound (0 resolves to a real port)."""
    current = load()
    current.port = port
    current.allow_writes = allow_writes
    save(current)
    return current


def set_autostart(enabled: bool) -> McpSettings:
    current = load()
    current.autostart = enabled
    save(current)
    return current
