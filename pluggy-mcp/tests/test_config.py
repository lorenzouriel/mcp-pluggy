"""config.yml holds item ids; credentials come from the environment."""

from __future__ import annotations

import re
import tempfile
from pathlib import Path

import pytest

from pluggy_mcp import config as config_module
from pluggy_mcp.config import (
    DEFAULT_MAX_ROWS,
    ConfigError,
    load_config,
    load_credentials,
)

ITEM_A = "9f0d2a3e-1111-4b5c-8d7e-6f5a4b3c2d1e"
ITEM_B = "2b7c4d5e-6f70-4a81-9b2c-3d4e5f607182"


def write(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "config.yml"
    path.write_text(body, encoding="utf-8")
    return path


def test_loads_item_ids(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, f"items:\n  - {ITEM_A}\n  - {ITEM_B}\n"))

    assert config.items == (ITEM_A, ITEM_B)
    assert config.max_rows == DEFAULT_MAX_ROWS


def test_a_missing_file_means_discover(tmp_path: Path) -> None:
    """No config is a valid setup now: the server asks Pluggy for its items."""
    config = load_config(tmp_path / "absent.yml")

    assert config.items == ()
    assert config.max_rows == DEFAULT_MAX_ROWS
    assert config.source is None


@pytest.mark.parametrize("body", ["items:\n", "items: []\n", "max_rows: 900\n"])
def test_no_item_ids_means_discover(tmp_path: Path, body: str) -> None:
    config = load_config(write(tmp_path, body))

    assert config.items == ()


def test_placeholder_ids_are_rejected(tmp_path: Path) -> None:
    """Copying the example without editing it would otherwise 404 unhelpfully."""
    path = write(tmp_path, "items:\n  - 00000000-0000-0000-0000-000000000000\n")

    with pytest.raises(ConfigError, match="placeholder"):
        load_config(path)


@pytest.mark.parametrize(
    "body, expected",
    [
        ("items:\n  - not-a-uuid\n", "not a valid item id"),
        (f"items:\n  - {ITEM_A}\n  - {ITEM_A}\n", "listed twice"),
        ("items: 42\n", "must be a list"),
        ("- just\n- a\n- list\n", "YAML mapping"),
    ],
)
def test_malformed_config_is_rejected(tmp_path: Path, body: str, expected: str) -> None:
    with pytest.raises(ConfigError, match=expected):
        load_config(write(tmp_path, body))


def test_max_rows_can_be_set_in_the_file(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, f"items:\n  - {ITEM_A}\nmax_rows: 1200\n"))

    assert config.max_rows == 1200


def test_env_overrides_the_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MCP_MAX_ROWS", "250")
    config = load_config(write(tmp_path, f"items:\n  - {ITEM_A}\nmax_rows: 1200\n"))

    assert config.max_rows == 250


@pytest.mark.parametrize("value", ["0", "-5", "many"])
def test_invalid_max_rows_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("MCP_MAX_ROWS", value)

    with pytest.raises(ConfigError, match="MCP_MAX_ROWS"):
        load_config(write(tmp_path, f"items:\n  - {ITEM_A}\n"))


def test_credentials_come_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PLUGGY_CLIENT_ID", "an-id")
    monkeypatch.setenv("PLUGGY_CLIENT_SECRET", " a-secret ")
    creds = load_credentials()

    assert creds.client_id == "an-id"
    assert creds.client_secret == "a-secret"


def test_missing_credentials_name_both_variables() -> None:
    with pytest.raises(ConfigError) as excinfo:
        load_credentials({})

    message = str(excinfo.value)
    assert "PLUGGY_CLIENT_ID" in message
    assert "PLUGGY_CLIENT_SECRET" in message


EXAMPLE_CONFIG = Path(__file__).resolve().parents[1] / "config" / "config.example.yml"


def test_the_example_config_exists() -> None:
    """Guards the rest of these: load_config on a missing path returns an empty
    Config, which is exactly what the next test asserts, so without this the
    test below passes while testing nothing at all."""
    assert EXAMPLE_CONFIG.is_file(), f"{EXAMPLE_CONFIG} is missing"


def test_the_example_config_parses_and_means_discover() -> None:
    """Copied as-is it must work, not fail: every id in it is commented out."""
    config = load_config(EXAMPLE_CONFIG)

    assert config.items == ()
    assert config.max_rows == DEFAULT_MAX_ROWS


def test_the_example_config_ships_no_live_item_id() -> None:
    """A real UUID left in the template would read one person's bank data."""
    body = EXAMPLE_CONFIG.read_text(encoding="utf-8")
    uncommented = [
        line for line in body.splitlines() if line.strip() and not line.lstrip().startswith("#")
    ]

    assert uncommented == [], f"uncommented lines in the template: {uncommented}"


def test_the_example_configs_own_placeholders_are_rejected() -> None:
    """The ids in the template must be the ones load_config refuses, or copying
    the file without editing it fails as an unexplained 404 instead."""
    body = EXAMPLE_CONFIG.read_text(encoding="utf-8")
    found = re.findall(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", body)

    assert found, "the template shows no example ids at all"
    for item_id in found:
        with pytest.raises(ConfigError, match="placeholder"):
            load_config(write(Path(tempfile.mkdtemp()), f"items:\n  - {item_id}\n"))


def test_the_example_config_keeps_credentials_out() -> None:
    body = EXAMPLE_CONFIG.read_text(encoding="utf-8")
    uncommented = "\n".join(
        line for line in body.splitlines() if not line.lstrip().startswith("#")
    )

    assert "PLUGGY_CLIENT_SECRET" not in uncommented
    assert "client_secret" not in uncommented.lower()


def test_credentials_can_come_from_a_dotenv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A stdio server rarely inherits a shell's exports, so .env is the usual path."""
    env = tmp_path / ".env"
    env.write_text("PLUGGY_CLIENT_ID=from-file\nPLUGGY_CLIENT_SECRET=secret-from-file\n")
    monkeypatch.setenv("PLUGGY_MCP_ENV", str(env))

    creds = load_credentials()

    assert creds.client_id == "from-file"
    assert creds.client_secret == "secret-from-file"


def test_a_real_export_beats_the_dotenv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env = tmp_path / ".env"
    env.write_text("PLUGGY_CLIENT_ID=from-file\nPLUGGY_CLIENT_SECRET=from-file\n")
    monkeypatch.setenv("PLUGGY_MCP_ENV", str(env))
    monkeypatch.setenv("PLUGGY_CLIENT_ID", "from-export")

    creds = load_credentials()

    assert creds.client_id == "from-export"
    assert creds.client_secret == "from-file"


def test_the_nearer_dotenv_wins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """pluggy-mcp/.env takes precedence over the repo root .env."""
    root = tmp_path
    package = tmp_path / "pluggy-mcp"
    package.mkdir()
    (root / ".env").write_text("PLUGGY_CLIENT_ID=root\nPLUGGY_CLIENT_SECRET=root-secret\n")
    (package / ".env").write_text("PLUGGY_CLIENT_ID=package\n")

    monkeypatch.delenv("PLUGGY_MCP_ENV", raising=False)
    monkeypatch.setattr(config_module, "_PACKAGE_ROOT", package)

    creds = load_credentials()

    assert creds.client_id == "package"
    # Only set in the root file, so it still comes through.
    assert creds.client_secret == "root-secret"


def test_both_dotenv_locations_are_named_when_credentials_are_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    package = tmp_path / "pluggy-mcp"
    package.mkdir()
    monkeypatch.delenv("PLUGGY_MCP_ENV", raising=False)
    monkeypatch.setattr(config_module, "_PACKAGE_ROOT", package)

    with pytest.raises(ConfigError) as excinfo:
        load_credentials()

    message = str(excinfo.value)
    assert str(package / ".env") in message
    assert str(tmp_path / ".env") in message
    assert "never go in config.yml" in message


def test_max_rows_can_come_from_a_dotenv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env = tmp_path / ".env"
    env.write_text("MCP_MAX_ROWS=333\n")
    monkeypatch.setenv("PLUGGY_MCP_ENV", str(env))

    config = load_config(write(tmp_path, f"items:\n  - {ITEM_A}\n"))

    assert config.max_rows == 333


def test_loading_a_dotenv_does_not_mutate_the_process_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Otherwise the secret leaks into every subprocess the server ever spawns."""
    import os

    env = tmp_path / ".env"
    env.write_text("PLUGGY_CLIENT_ID=from-file\nPLUGGY_CLIENT_SECRET=from-file\n")
    monkeypatch.setenv("PLUGGY_MCP_ENV", str(env))

    load_credentials()

    assert "PLUGGY_CLIENT_SECRET" not in os.environ
