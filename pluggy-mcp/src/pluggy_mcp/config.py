"""Configuration: item ids from config.yml, credentials from the environment.

A stdio server inherits the environment of whatever launched it, which is the MCP
client and not a shell, so `export` alone often does not reach it. A gitignored
.env fills that gap. Real environment variables always win over it.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

import yaml
from dotenv import dotenv_values

DEFAULT_MAX_ROWS = 800

_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)

# The ids shipped in config.example.yml. Copying the file without editing it is
# an easy mistake and the resulting 404s would not explain themselves.
_PLACEHOLDER_IDS = frozenset(
    {
        "00000000-0000-0000-0000-000000000000",
        "11111111-1111-1111-1111-111111111111",
    }
)

_PACKAGE_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = _PACKAGE_ROOT / "config" / "config.yml"
DEFAULT_STATEMENTS_DIR = _PACKAGE_ROOT / "statements"


class ConfigError(Exception):
    """config.yml is missing, malformed, or holds no usable item ids."""


@dataclass(frozen=True, slots=True)
class Config:
    """`items` empty means "ask Pluggy which items this application has"."""

    items: tuple[str, ...] = ()
    max_rows: int = DEFAULT_MAX_ROWS
    source: Path | None = None
    # The one directory ofx_transactions may read. Nothing else here touches
    # the filesystem, so this is the whole of that surface.
    statements_dir: Path = DEFAULT_STATEMENTS_DIR


@dataclass(frozen=True, slots=True)
class Credentials:
    client_id: str
    client_secret: str


def env_files() -> list[Path]:
    """Where a .env may live, nearest first. PLUGGY_MCP_ENV replaces both."""
    override = os.environ.get("PLUGGY_MCP_ENV")
    if override:
        return [Path(override).expanduser()]
    return [_PACKAGE_ROOT / ".env", _PACKAGE_ROOT.parent / ".env"]


def environment() -> dict[str, str]:
    """The real environment layered over any .env, never mutating os.environ."""
    merged: dict[str, str] = {}
    for path in reversed(env_files()):  # nearest file applied last, so it wins
        if path.is_file():
            merged.update({k: v for k, v in dotenv_values(path).items() if v is not None})
    merged.update(os.environ)
    return merged


def config_path() -> Path:
    override = environment().get("PLUGGY_MCP_CONFIG")
    return Path(override).expanduser() if override else DEFAULT_CONFIG_PATH


def load_config(path: Path | None = None) -> Config:
    """Read item ids and the optional row ceiling. MCP_MAX_ROWS wins over the file.

    A missing file is not an error: with no item ids the server asks Pluggy which
    items the application has.
    """
    resolved = path or config_path()
    if not resolved.exists():
        return Config(
            max_rows=_parse_max_rows(None, resolved),
            statements_dir=_parse_statements_dir(None),
        )

    try:
        raw = yaml.safe_load(resolved.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"{resolved} is not valid YAML: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"{resolved} must contain a YAML mapping")

    return Config(
        items=_parse_items(raw.get("items"), resolved),
        max_rows=_parse_max_rows(raw.get("max_rows"), resolved),
        source=resolved,
        statements_dir=_parse_statements_dir(raw.get("statements_dir")),
    )


def load_credentials(env: dict[str, str] | None = None) -> Credentials:
    """Read credentials from the environment or a .env. Never from config.yml."""
    source = env if env is not None else environment()
    client_id = (source.get("PLUGGY_CLIENT_ID") or "").strip()
    client_secret = (source.get("PLUGGY_CLIENT_SECRET") or "").strip()

    missing = [
        name
        for name, value in (
            ("PLUGGY_CLIENT_ID", client_id),
            ("PLUGGY_CLIENT_SECRET", client_secret),
        )
        if not value
    ]
    if missing:
        looked = ", ".join(str(path) for path in env_files())
        raise ConfigError(
            f"{' and '.join(missing)} not set. Export them, or put them in a .env "
            f"(looked in: {looked}). They never go in config.yml."
        )
    return Credentials(client_id=client_id, client_secret=client_secret)


def _parse_items(value: object, source: Path) -> tuple[str, ...]:
    # Absent or empty means discovery, not a mistake.
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ConfigError(f"'items:' in {source} must be a list of item ids")
    if not value:
        return ()

    items: list[str] = []
    for entry in value:
        item_id = str(entry).strip()
        if not _UUID_RE.match(item_id):
            raise ConfigError(f"{item_id!r} in {source} is not a valid item id (expected a UUID)")
        if item_id in _PLACEHOLDER_IDS:
            raise ConfigError(
                f"{item_id} is a placeholder from config.example.yml. Replace it with a real "
                "itemId from the Pluggy Dashboard under Applications -> your application -> Demo."
            )
        if item_id in items:
            raise ConfigError(f"item id {item_id} is listed twice in {source}")
        items.append(item_id)
    return tuple(items)


def _parse_statements_dir(file_value: object) -> Path:
    """Where ofx_transactions may read. PLUGGY_MCP_STATEMENTS wins over the file."""
    env_value = environment().get("PLUGGY_MCP_STATEMENTS")
    raw = env_value if env_value else file_value
    if raw is None or not str(raw).strip():
        return DEFAULT_STATEMENTS_DIR
    return Path(str(raw).strip()).expanduser()


def _parse_max_rows(file_value: object, source: Path) -> int:
    env_value = environment().get("MCP_MAX_ROWS")
    if env_value is not None:
        return _positive_int(env_value, "MCP_MAX_ROWS")
    if file_value is None:
        return DEFAULT_MAX_ROWS
    return _positive_int(file_value, f"'max_rows:' in {source}")


def _positive_int(value: object, label: str) -> int:
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{label} must be an integer, got {value!r}") from exc
    if parsed < 1:
        raise ConfigError(f"{label} must be at least 1, got {parsed}")
    return parsed
