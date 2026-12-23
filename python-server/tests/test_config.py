"""Unit tests for config.py — unified TOML config, InferenceConfig, DB defaults.

These tests exercise the configuration layer in isolation. They cover:
- loading the shared bibliophage.toml via TomlConfigSettingsSource
- the renamed InferenceConfig with INFERENCE_ prefix + /v1 base URL
- database code defaults, assembled VECTOR_DB_URL, tidy fail-fast
- the insecure-default-password warning
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

import config as config_mod
from config import (
    DEFAULT_DB_PASSWORD,
    EmbeddingConfig,
    InferenceConfig,
    build_settings,
    load_settings_or_exit,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
TOML_PATH = REPO_ROOT / "bibliophage.toml"


@pytest.fixture(autouse=True)
def _clear_env(monkeypatch) -> None:
    """Keep tests hermetic: strip any backend env vars that could leak in."""
    for var in (
        "VECTOR_DB_URL",
        "BIBLIOPHAGE_CONFIG",
        "INFERENCE__HOST",
        "INFERENCE__PORT",
        "DATABASE__PASSWORD",
    ):
        monkeypatch.delenv(var, raising=False)
    # reset the singleton between tests
    config_mod._settings = None


# ---- task 2.1: unified TOML loading ---------------------------------------


@pytest.mark.unit
def test_loads_database_and_inference_from_toml() -> None:
    settings = build_settings(config_path=TOML_PATH)
    assert settings.database.host == "localhost"
    assert settings.inference.port == 9931


# ---- task 2.2: InferenceConfig ---------------------------------------------


@pytest.mark.unit
def test_inference_default_port_is_9931() -> None:
    inf = InferenceConfig()
    assert inf.port == 9931


# ---- EmbeddingConfig: configured GGUF id, no device knob -------------------


@pytest.mark.unit
def test_embedding_default_model_is_served_gguf_id() -> None:
    emb = EmbeddingConfig()
    assert emb.model_name == "bge-large-en-v1.5-q8_0"


@pytest.mark.unit
def test_embedding_has_no_device_field() -> None:
    # The torch device probe is gone; embeddings come from llama-server.
    assert "embedding_device" not in EmbeddingConfig.model_fields


@pytest.mark.unit
def test_inference_base_url_ends_with_v1() -> None:
    inf = InferenceConfig(host="127.0.0.1", port=9931)
    assert inf.base_url.endswith("/v1")
    assert inf.base_url == "http://127.0.0.1:9931/v1"


@pytest.mark.unit
def test_inference_env_prefix_is_inference(monkeypatch) -> None:
    monkeypatch.setenv("INFERENCE__PORT", "1234")
    inf = InferenceConfig()
    assert inf.port == 1234


# ---- task 2.3: DB defaults + assembled URL + tidy fail-fast ----------------


@pytest.mark.unit
def test_database_defaults_when_nothing_set() -> None:
    settings = build_settings(config_path=None)
    assert settings.database.host == "localhost"
    assert settings.database.port == 5432
    assert settings.database.user == "bibliophage"
    assert settings.database.name == "bibliophage"


@pytest.mark.unit
def test_vector_db_url_assembled_from_fields() -> None:
    settings = build_settings(config_path=None)
    url = str(settings.database.vector_db_url)
    assert url.startswith("postgresql://")
    assert "bibliophage" in url
    assert ":5432" in url
    assert "+psycopg" not in url  # psycopg wants plain postgresql://


@pytest.mark.unit
def test_load_settings_or_exit_tidy_on_invalid(monkeypatch, capsys) -> None:
    # An invalid port (non-numeric) must produce a clean SystemExit with a
    # one-line message, not a pydantic traceback.
    monkeypatch.setenv("DATABASE__PORT", "not-a-port")
    with pytest.raises(SystemExit) as excinfo:
        load_settings_or_exit(config_path=None)
    assert excinfo.value.code != 0
    err = capsys.readouterr().err
    assert "Traceback" not in err
    assert "config" in err.lower() or "database" in err.lower()


# ---- task 2.4: insecure-default-password warning ---------------------------


@pytest.mark.unit
def test_warns_on_insecure_default_password(caplog) -> None:
    with caplog.at_level(logging.WARNING):
        settings = build_settings(config_path=None)
        settings.warn_if_insecure()
    assert settings.database.password == DEFAULT_DB_PASSWORD
    assert any("insecure" in r.message.lower() for r in caplog.records)


@pytest.mark.unit
def test_no_warning_on_custom_password(caplog, monkeypatch) -> None:
    monkeypatch.setenv("DATABASE__PASSWORD", "s3cret-not-default")
    with caplog.at_level(logging.WARNING):
        settings = build_settings(config_path=None)
        settings.warn_if_insecure()
    assert settings.database.password == "s3cret-not-default"
    assert not any("insecure" in r.message.lower() for r in caplog.records)
