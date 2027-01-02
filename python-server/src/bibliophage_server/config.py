from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

import platformdirs
from pydantic import Field, PostgresDsn, ValidationError, computed_field
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    TomlConfigSettingsSource,
)

logger = logging.getLogger(__name__)

# Insecure dev defaults. Pinned explicitly so the Tauri shell can start pg0
# with matching credentials; overridden via env/TOML in any real deployment.
# note, that these are not env vars
DEFAULT_DB_HOST = "localhost"
DEFAULT_DB_PORT = 5432
DEFAULT_DB_USER = "bibliophage"
DEFAULT_DB_PASSWORD = "bibliophage"
DEFAULT_DB_NAME = "bibliophage"

_CONFIG_ENV_VAR = "BIBLIOPHAGE_CONFIG"


def _discover_config_path() -> Path | None:
    """Find bibliophage.toml in the standard locations, in order.

    This mirrors the Rust shell's lookup (tauri/src/config.rs) so both
    components end up with the same file independently:
      1. per-user config dir   (~/.config/bibliophage on Linux, %APPDATA% on
                                 Windows, ~/Library/Application Support on macOS)
      2. /etc/bibliophage      (Linux only — traditional Unix literal)
      3. site config dir       (platformdirs' system-wide dir: /etc/xdg on
                                 Linux, C:\\ProgramData on Windows, /Library on
                                 macOS)
      4. walking up from this file (dev convenience: repo-root bibliophage.toml)
    """
    file_name = "bibliophage.toml"
    dirs = platformdirs.PlatformDirs("bibliophage", "lichturm")

    # 1. per-user config directory.
    candidate = Path(dirs.user_config_dir) / file_name
    if candidate.is_file():
        return candidate

    # 2. system-wide, traditional Unix literal (Linux only).
    if sys.platform.startswith("linux"):
        etc = Path("/etc/bibliophage") / file_name
        if etc.is_file():
            return etc

    # 3. system-wide, portable (platformdirs site config dir).
    site = Path(dirs.site_config_dir) / file_name
    if site.is_file():
        return site

    # 4. dev convenience: walk up from this file to the repo root.
    for parent in Path(__file__).resolve().parents:
        candidate = parent / file_name
        if candidate.is_file():
            return candidate
    return None


def _resolve_config_path(explicit: Path | str | None) -> Path | None:
    """Resolve the config file path from explicit arg, env, or discovery."""
    if explicit is not None:
        return Path(explicit).resolve()
    env_val = os.getenv(_CONFIG_ENV_VAR)
    if env_val:
        return Path(env_val).resolve()
    return _discover_config_path()


class DatabaseConfig(BaseSettings):
    """Database connection configuration.

    Either set the individual fields (host/port/user/password/name) or supply
    a full ``VECTOR_DB_URL``. When ``VECTOR_DB_URL`` is not provided, it is
    assembled from the individual fields. All fields have insecure dev
    defaults so a fresh clone boots against the bundled pg0.
    """

    host: str = Field(default=DEFAULT_DB_HOST)
    port: int = Field(default=DEFAULT_DB_PORT)
    user: str = Field(default=DEFAULT_DB_USER)
    password: str = Field(default=DEFAULT_DB_PASSWORD)
    name: str = Field(default=DEFAULT_DB_NAME)

    # Optional full override. If set, wins over the assembled URL.
    url_override: str | None = Field(default=None, alias="VECTOR_DB_URL")

    model_config = SettingsConfigDict(
        env_prefix="DATABASE__",
        case_sensitive=False,
        extra="ignore",
        populate_by_name=True,
    )

    @computed_field  # type: ignore[prop-decorator]
    @property
    def vector_db_url(self) -> PostgresDsn:
        """The psycopg connection URL (plain ``postgresql://``, no +psycopg)."""
        if self.url_override:
            return PostgresDsn(self.url_override)
        return PostgresDsn(
            f"postgresql://{self.user}:{self.password}"
            f"@{self.host}:{self.port}/{self.name}",
        )


class InferenceConfig(BaseSettings):
    """LLM inference backend (llama.cpp, OpenAI-compatible)."""

    host: str = Field(default="127.0.0.1")
    port: int = Field(default=9931)
    # Model directory llama-server serves from (--models-dir).
    models_dir: str = Field(default="tauri/sidecars/cache")
    # Model id sent in the OpenAI "model" field. In --models-dir mode this is
    # the id llama-server reports at GET /v1/models for the served GGUF
    model_name: str = Field(default="Ministral-3-14B-Instruct-2512-Q8_0")

    temperature: float = Field(default=0.7)
    max_tokens: int = Field(default=2048)
    timeout: int = Field(default=120)

    model_config = SettingsConfigDict(
        env_prefix="INFERENCE__",
        case_sensitive=False,
        extra="ignore",
    )

    @computed_field  # type: ignore[prop-decorator]
    @property
    def base_url(self) -> str:
        """OpenAI-compatible base URL for llama-server."""
        return f"http://{self.host}:{self.port}/v1"


# Embedding vector width. Hardcoded here AND in db/schema/vectors.sql
# must match the output of the embedding model
# currently (bge-large-en-v1.5 = 1024). server.py asserts the running model matches this
# at startup. If you change the embedding model, change this, the SQL column,
# and EmbeddingConfig.model_name together.
EMBEDDING_DIMENSION = 1024


class EmbeddingConfig(BaseSettings):
    """Embedding model configuration."""

    # The served GGUF id llama-server reports for the embedding model. This is
    # the id we send in the OpenAI "model" field to /v1/embeddings; the user
    # declares which model is correct here.
    model_name: str = Field(default="bge-large-en-v1.5-q8_0")

    # Shared model-weights cache
    cache_dir: str = Field(default="tauri/sidecars/cache")

    model_config = SettingsConfigDict(
        env_prefix="EMBEDDING__",
        case_sensitive=False,
        extra="ignore",
    )


class LogConfig(BaseSettings):
    """Logging configuration."""

    log_level: str = Field(default="INFO")

    model_config = SettingsConfigDict(
        case_sensitive=False,
        extra="ignore",
    )


class HindsightStrategy(BaseSettings):
    """One Hindsight retain strategy: how a kind of document is ingested.

    ``extraction_mode`` is Hindsight's per-strategy retain mode ("verbatim"
    keeps the exact text + entity/temporal tagging; "concise" distills facts).
    ``enable_observations`` gates Hindsight's higher memory layer
    (observation/consolidation → mental models): off for canonical text we
    don't want the LLM to editorialise, on for notes where emergent synthesis
    is the point.
    """

    extraction_mode: str = Field(default="verbatim")
    enable_observations: bool = Field(default=False)

    model_config = SettingsConfigDict(extra="ignore")


# Built-in strategy set + document_type mapping. Overridable via TOML; chosen so
# a fresh config does the sensible thing: rules preserved verbatim with no LLM
# opinions, notes distilled with observations, anything unknown treated
# like canon (the conservative choice).
_DEFAULT_STRATEGIES: dict[str, dict[str, object]] = {
    "canon": {"extraction_mode": "verbatim", "enable_observations": False},
    "notes": {"extraction_mode": "concise", "enable_observations": True},
    # TODO: we might want to allow more aggressive rewriting for chats
    # but first, we  should see how storing them the way they were written forever
    # turns out
    "chat": {"extraction_mode": "concise", "enable_observations": True},
}
_DEFAULT_DOCTYPE_STRATEGIES: dict[str, str] = {
    "rules": "canon",
    "campaign_notes": "notes",
}
_DEFAULT_STRATEGY_NAME = "canon"
_DEFAULT_CHAT_STRATEGY_NAME = "chat"

# built in recall defaults.
# This makes recall abstain on low-confidence queries and bound its size, rather than
# running on Hindsight's wide-open defaults. Documented in bibliophage.toml and
# reversible by blanking the values there.
#   - reranker floor: the default reranker (hs-rerank-1) is a pointwise ONNX
#     cross-encoder whose scores are normalized 0-1, so a reranker floor is
#     valid and interpretable. (A rank-based reranker would 400 on this — switch
#     the floor to `final` via config if you change rerankers.) The 0.15 value
#     is a conservative starting point tuned empirically against the corpus;
#     raise it to abstain more aggressively.
_DEFAULT_RECALL_MIN_RERANKER = 0.15
#   - kept-hit cap: bound how many hits feed the prompt regardless of Hindsight.
# this is our dumb way of limiting the stuff ending up in the prompt
_DEFAULT_RECALL_MAX_HITS = 12


class HindsightMinScores(BaseSettings):
    """Per-stage recall score floors, mirroring Hindsight's ``min_scores``.

    ``semantic``/``keyword`` are retrieval-arm cutoffs; ``reranker``/``final``
    are post-query per-result predicates — use the latter to make recall
    abstain on low-confidence queries. Any field left None imposes no floor.
    """

    semantic: float | None = Field(default=None)
    keyword: float | None = Field(default=None)
    reranker: float | None = Field(default=None)
    final: float | None = Field(default=None)

    model_config = SettingsConfigDict(extra="ignore")


class HindsightRerank(BaseSettings):
    """Hindsight recall ``rerank`` options. None = use the bank's config."""

    prune: bool | None = Field(default=None)
    dedup: bool | None = Field(default=None)

    model_config = SettingsConfigDict(extra="ignore")


class HindsightRecallLocal(BaseSettings):
    """bibliophage-side recall guard (NOT a Hindsight parameter).

    ``max_hits`` caps how many mapped hits the adapter keeps after recall
    returns; hindsight does not offer this out of the box 
    (it fuses arms and returns by token budget, not a post-fusion top-N). We try to transparently
    pass through hindsight's configuration otherwise, so this bit is separate.
    """

    max_hits: int | None = Field(default=_DEFAULT_RECALL_MAX_HITS)

    model_config = SettingsConfigDict(extra="ignore")


class HindsightRecallConfig(BaseSettings):
    """Recall-query controls. Pass-through fields mirror Hindsight's ``arecall``
    parameters 1:1; only fields that are set are forwarded, so an unset field
    uses Hindsight's own default. ``local`` is the bibliophage-side guard.
    """

    # Pass-through to arecall — None means "omit, let Hindsight default".
    max_tokens: int | None = Field(default=None)
    budget: str | None = Field(default=None)  # "low" | "mid" | "high"
    max_chunk_tokens: int | None = Field(default=None)
    types: list[str] | None = Field(default=None)
    prefer_observations: bool | None = Field(default=None)
    min_scores: HindsightMinScores = Field(
        # Default: a reranker floor so off-topic queries abstain.
        default_factory=lambda: HindsightMinScores(reranker=_DEFAULT_RECALL_MIN_RERANKER),
    )
    rerank: HindsightRerank = Field(default_factory=HindsightRerank)
    local: HindsightRecallLocal = Field(default_factory=HindsightRecallLocal)

    model_config = SettingsConfigDict(extra="ignore")


class HindsightConfig(BaseSettings):
    """Hindsight retrieval-sidecar configuration.

    Addresses a Hindsight sidecar by config only (no runtime discovery). When
    ``enabled`` is false the sidecar is never contacted and the server behaves
    exactly as before. ``database_url`` is the ``HINDSIGHT_API_DATABASE_URL``
    the shell hands the sidecar (a ``pg0://<name>`` marker or a libpq URL);
    the python-server only reads it to build that launch env, it never
    connects to Hindsight's Postgres directly.
    """

    enabled: bool = Field(default=False)
    host: str = Field(default="127.0.0.1")
    # Hindsight's own default port is 8888; we always pass --port explicitly.
    port: int = Field(default=8888)
    bank_id: str = Field(default="bibliophage")
    # Passed to the sidecar as HINDSIGHT_API_DATABASE_URL at launch.
    database_url: str = Field(default="pg0://hindsight")
    # When true, the chat path retrieves via Hindsight recall instead of the
    # existing pgvector search_similar. Off by default (search_similar stays
    # the degrade-safe default).
    chat_retrieval: bool = Field(default=False)

    # Named retain strategies and the document_type -> strategy map. A document
    # is mirrored under the strategy its document_type tag maps to; an
    # unrecognized/absent type falls back to default_strategy. See strategy_for.
    strategies: dict[str, HindsightStrategy] = Field(
        default_factory=lambda: {
            name: HindsightStrategy(**spec)  # type: ignore[arg-type]
            for name, spec in _DEFAULT_STRATEGIES.items()
        },
    )
    document_type_strategies: dict[str, str] = Field(
        default_factory=lambda: dict(_DEFAULT_DOCTYPE_STRATEGIES),
    )
    default_strategy: str = Field(default=_DEFAULT_STRATEGY_NAME)
    # Strategy name used when retaining chat conversation turns.
    # Names an entry in `strategies`; defaults to the dedicated "chat" strategy
    # (observations on), kept distinct from the document "notes" strategy.
    chat_strategy: str = Field(default=_DEFAULT_CHAT_STRATEGY_NAME)

    # Recall-query controls: Hindsight pass-through knobs + the local max_hits
    # guard, with shipped abstain/size defaults (tune-hindsight-recall).
    recall: HindsightRecallConfig = Field(default_factory=HindsightRecallConfig)

    def strategy_for(self, document_type: str | None) -> tuple[str, str, bool]:
        """Resolve a document_type tag value to (strategy_name, extraction_mode,
        enable_observations).

        Unknown or absent document_type falls back to default_strategy; a
        strategy name that isn't defined falls back to a conservative verbatim /
        observations-off treatment rather than failing the mirror.
        """
        name = self.document_type_strategies.get(document_type or "")
        if name is None:
            name = self.default_strategy
        strategy = self.strategies.get(name)
        if strategy is None:
            logger.warning(
                "Unsuccesfully tried to determine document strategy, falling back to conservative default"
            )
            return (name, "verbatim", False)
        return (name, strategy.extraction_mode, strategy.enable_observations)

    model_config = SettingsConfigDict(
        env_prefix="HINDSIGHT__",
        case_sensitive=False,
        extra="ignore",
    )


class Settings(BaseSettings):
    """Application settings aggregated from the shared TOML + environment."""

    database: DatabaseConfig = Field(default_factory=DatabaseConfig)
    inference: InferenceConfig = Field(default_factory=InferenceConfig)
    embedding: EmbeddingConfig = Field(default_factory=EmbeddingConfig)
    log: LogConfig = Field(default_factory=LogConfig)
    hindsight: HindsightConfig = Field(default_factory=HindsightConfig)

    # This delimiter is what pydantic will but between path elements
    # so abc.def in TOML will be equivalent to ABC__DEF in this scheme
    model_config = SettingsConfigDict(
        env_nested_delimiter="__",
        case_sensitive=False,
        extra="ignore",
    )

    def warn_if_insecure(self) -> None:
        if self.database.password == DEFAULT_DB_PASSWORD:
            logger.warning(
                "SECURITY: using the INSECURE DEFAULT database password "
                "(%r). Override [database].password or DATABASE__PASSWORD "
                "before any non-development deployment.",
                DEFAULT_DB_PASSWORD,
            )


def _toml_source_for(
    settings_cls: type[BaseSettings],
    toml_path: Path | None,
) -> list[PydanticBaseSettingsSource]:
    if toml_path is not None and toml_path.is_file():
        return [TomlConfigSettingsSource(settings_cls, toml_file=toml_path)]
    return []


def build_settings(config_path: Path | str | None) -> Settings:
    """Construct Settings from the shared TOML + environment overrides.

    Environment variables take precedence over the TOML file
    """
    toml_path = _resolve_config_path(config_path)
    if toml_path is not None:
        logger.info("Using config file: %s", toml_path)
    else:
        logger.info(
            "No bibliophage.toml found; using built-in defaults and environment",
        )

    class _Settings(Settings):
        @classmethod
        def settings_customise_sources(
            cls,
            settings_cls: type[BaseSettings],
            init_settings: PydanticBaseSettingsSource,
            env_settings: PydanticBaseSettingsSource,
            dotenv_settings: PydanticBaseSettingsSource,
            file_secret_settings: PydanticBaseSettingsSource,
        ) -> tuple[PydanticBaseSettingsSource, ...]:
            # Precedence: init > env > TOML. (No .env dotenv source — removed.)
            return (
                init_settings,
                env_settings,
                *_toml_source_for(settings_cls, toml_path),
            )

    return _Settings()


def load_settings_or_exit(config_path: Path | str | None = None) -> Settings:
    """Build settings, exiting with a one-line message on invalid config.
    Prevents ugly pydantic stacktraces
    """
    try:
        settings = build_settings(config_path)
    except ValidationError as exc:
        errors = exc.errors()
        first = errors[0] if errors else {}
        loc = ".".join(str(p) for p in first.get("loc", ())) or "config"
        msg = first.get("msg", "invalid value")
        print(
            f"error: invalid configuration ({loc}): {msg}. "
            f"Check bibliophage.toml or the corresponding environment variable.",
            file=sys.stderr,
        )
        raise SystemExit(2) from None
    settings.warn_if_insecure()
    return settings


## singleton ############################################################
_settings: Settings | None = None


def get_settings() -> Settings:
    """Get application settings (singleton).

    This is what other modules use. It caches the instance so
    loading/validation happens once. On invalid config it exits tidily rather
    than raising a traceback.
    """
    global _settings
    if _settings is None:
        _settings = load_settings_or_exit()
    return _settings
