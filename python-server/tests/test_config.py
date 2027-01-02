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

import bibliophage_server.config as config_mod
from bibliophage_server.config import (
    DEFAULT_DB_PASSWORD,
    EmbeddingConfig,
    HindsightConfig,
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
        "HINDSIGHT__ENABLED",
        "HINDSIGHT__PORT",
        "HINDSIGHT__CHAT_RETRIEVAL",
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


# ---- task 1.1: [hindsight] sidecar config section -------------------------


@pytest.mark.unit
def test_hindsight_defaults_when_section_absent(tmp_path) -> None:
    # With no [hindsight] section, the sidecar is OFF and all fields carry
    # safe defaults (so a fresh clone behaves exactly as today). Use a toml
    # that has no [hindsight] table rather than config_path=None, which would
    # discover the repo's own bibliophage.toml (whose [hindsight] may be
    # enabled during local dev).
    toml = tmp_path / "bibliophage.toml"
    toml.write_text('[database]\nhost = "localhost"\n')
    settings = build_settings(config_path=toml)
    hs = settings.hindsight
    assert hs.enabled is False
    assert hs.chat_retrieval is False
    # Default strategy treats unknown content conservatively (verbatim, no
    # observation synthesis).
    assert hs.strategy_for(None)[1] == "verbatim"
    assert hs.strategy_for(None)[2] is False


@pytest.mark.unit
def test_hindsight_strategy_for_resolves_document_type() -> None:
    hs = HindsightConfig()
    # canon ("rules"): verbatim text, NO observation/consolidation.
    _name, mode, obs = hs.strategy_for("rules")
    assert mode == "verbatim"
    assert obs is False
    # notes ("campaign_notes"): concise distillation WITH observations.
    _name, mode, obs = hs.strategy_for("campaign_notes")
    assert mode == "concise"
    assert obs is True
    # unknown / absent -> default strategy (conservative: verbatim, obs off).
    for unknown in ("something_else", None, ""):
        _name, mode, obs = hs.strategy_for(unknown)
        assert mode == "verbatim"
        assert obs is False


@pytest.mark.unit
def test_hindsight_has_expected_fields() -> None:
    # The contract: enabled, host, port, bank_id, database_url, chat_retrieval,
    # the strategy map, document-type map, and default strategy.
    fields = HindsightConfig.model_fields
    for name in (
        "enabled",
        "host",
        "port",
        "bank_id",
        "database_url",
        "chat_retrieval",
        "strategies",
        "document_type_strategies",
        "default_strategy",
    ):
        assert name in fields, f"HindsightConfig missing field {name!r}"


@pytest.mark.unit
def test_hindsight_parses_from_toml(tmp_path) -> None:
    toml = tmp_path / "bibliophage.toml"
    toml.write_text(
        "[hindsight]\n"
        "enabled = true\n"
        'host = "127.0.0.1"\n'
        "port = 8888\n"
        'bank_id = "bibliophage"\n'
        'database_url = "pg0://hindsight"\n'
        "chat_retrieval = true\n",
    )
    settings = build_settings(config_path=toml)
    hs = settings.hindsight
    assert hs.enabled is True
    assert hs.host == "127.0.0.1"
    assert hs.port == 8888
    assert hs.bank_id == "bibliophage"
    assert hs.database_url == "pg0://hindsight"
    assert hs.chat_retrieval is True


@pytest.mark.unit
def test_hindsight_strategy_map_overridable_from_toml(tmp_path) -> None:
    # A project can redefine which document_type maps to which strategy, and
    # what each strategy does, without code changes.
    toml = tmp_path / "bibliophage.toml"
    toml.write_text(
        "[hindsight]\n"
        "enabled = true\n"
        'default_strategy = "canon"\n'
        "\n"
        "[hindsight.strategies.canon]\n"
        'extraction_mode = "verbatim"\n'
        "enable_observations = false\n"
        "\n"
        "[hindsight.strategies.lore]\n"
        'extraction_mode = "concise"\n'
        "enable_observations = true\n"
        "\n"
        "[hindsight.document_type_strategies]\n"
        'errata = "canon"\n'
        'session_log = "lore"\n',
    )
    hs = build_settings(config_path=toml).hindsight
    _n, mode, obs = hs.strategy_for("session_log")
    assert mode == "concise"
    assert obs is True
    _n, mode, obs = hs.strategy_for("errata")
    assert mode == "verbatim"
    assert obs is False


@pytest.mark.unit
def test_hindsight_env_prefix_is_hindsight(monkeypatch) -> None:
    monkeypatch.setenv("HINDSIGHT__PORT", "9999")
    hs = HindsightConfig()
    assert hs.port == 9999


# ---- task 10.4: dedicated chat-memory strategy ----------------------------


@pytest.mark.unit
def test_hindsight_has_chat_strategy_field() -> None:
    # A dedicated chat-memory strategy name lets chat turns be tuned
    # independently of the document "notes" strategy.
    assert "chat_strategy" in HindsightConfig.model_fields


@pytest.mark.unit
def test_hindsight_chat_strategy_resolves_observations_on() -> None:
    # The chat strategy is a real configured strategy (so ensure_bank sends it)
    # and, by default, runs with observations ON so conversation memory feeds
    # Hindsight's memory layer.
    hs = HindsightConfig()
    name = hs.chat_strategy
    assert name in hs.strategies, "chat_strategy must name a configured strategy"
    strat = hs.strategies[name]
    assert strat.enable_observations is True


@pytest.mark.unit
def test_hindsight_chat_strategy_is_distinct_from_notes() -> None:
    # Dedicated chat strategy: chat turns are NOT forced to share the document
    # "notes" strategy, so either can be tuned without affecting the other.
    hs = HindsightConfig()
    assert hs.chat_strategy != "notes"


@pytest.mark.unit
def test_hindsight_chat_strategy_overridable_from_toml(tmp_path) -> None:
    toml = tmp_path / "bibliophage.toml"
    toml.write_text(
        "[hindsight]\n"
        "enabled = true\n"
        'chat_strategy = "banter"\n'
        "\n"
        "[hindsight.strategies.banter]\n"
        'extraction_mode = "concise"\n'
        "enable_observations = true\n",
    )
    hs = build_settings(config_path=toml).hindsight
    assert hs.chat_strategy == "banter"
    assert hs.strategies["banter"].enable_observations is True


# ---- tune-hindsight-recall: [hindsight.recall] pass-through + local cap -----


@pytest.mark.unit
def test_hindsight_recall_defaults_are_sensible() -> None:
    # Ships non-empty defaults: a score floor (abstain on low-confidence) and a
    # kept-hit cap, rather than wide-open recall.
    hs = HindsightConfig()
    assert hs.recall is not None
    # A score floor is set by default on one of the post-query stages.
    floored = (
        hs.recall.min_scores.final is not None
        or hs.recall.min_scores.reranker is not None
    )
    assert floored, "a default score floor should ship"
    # A default kept-hit cap bounds recall size.
    assert hs.recall.local.max_hits is not None
    assert hs.recall.local.max_hits > 0


@pytest.mark.unit
def test_hindsight_recall_passthrough_parses_from_toml(tmp_path) -> None:
    toml = tmp_path / "bibliophage.toml"
    toml.write_text(
        "[hindsight]\n"
        "enabled = true\n"
        "\n"
        "[hindsight.recall]\n"
        "max_tokens = 2048\n"
        'budget = "low"\n'
        "max_chunk_tokens = 1024\n"
        "\n"
        "[hindsight.recall.min_scores]\n"
        "final = 0.4\n"
        "\n"
        "[hindsight.recall.rerank]\n"
        "prune = true\n"
        "\n"
        "[hindsight.recall.local]\n"
        "max_hits = 7\n",
    )
    r = build_settings(config_path=toml).hindsight.recall
    assert r.max_tokens == 2048
    assert r.budget == "low"
    assert r.max_chunk_tokens == 1024
    assert r.min_scores.final == 0.4
    assert r.rerank.prune is True
    assert r.local.max_hits == 7


@pytest.mark.unit
def test_hindsight_recall_unset_passthrough_is_none() -> None:
    # Fields the user does not set stay None so the client omits them and
    # Hindsight's own defaults apply.
    hs = HindsightConfig()
    assert hs.recall.max_tokens is None
    assert hs.recall.budget is None
    assert hs.recall.types is None
    # min_scores stages the default didn't set remain None.
    assert hs.recall.min_scores.semantic is None
    assert hs.recall.min_scores.keyword is None
