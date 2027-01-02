use std::path::{Path, PathBuf};

use anyhow::{Context, Result};
use clap::Parser;
use serde::Deserialize;

/// CLI arguments. We only define `--config`; clap validates strictly and
/// errors on any unknown argument. If a runtime environment (e.g. a macOS
/// bundle launch or a Tauri plugin) ever passes extra argv that clap rejects,
/// handle those explicitly here then; no blanket-ignore errors.
#[derive(Parser, Debug)]
struct Cli {
    /// Path to bibliophage.toml.
    #[arg(long)]
    config: Option<PathBuf>,

    /// Launch in dev mode: child applications that offer development
    /// conveniences (e.g. the python-server's live-reload) are started with
    /// those enabled. Presence of the flag forces dev mode on; it never forces
    /// it off, so it only ever raises the setting resolved from env/TOML.
    #[arg(long = "dev")]
    dev: bool,
}

// the derive keyword makes the rust compiler generate boilerplate for these structs
// if we did not have them, they would not be printable, deserialisable, clonable, and so on
#[derive(Debug, Deserialize, Clone)]
pub struct DatabaseConfig {
    // pg0 binds locally; host is informational on the Rust side (the Python
    // server uses it to build its connection URL), hence unread here.
    #[allow(dead_code)]
    pub host: String,
    pub port: u16,
    pub user: String,
    pub password: String,
    pub name: String,
    // if true, we assume the database (including extensions and credentials)
    // is managed externally, and we will not perform any setup
    // defaults to false to keep the bundled-pg0 simple
    #[serde(default)]
    pub external: bool,
}

#[derive(Debug, Deserialize, Clone)]
pub struct InferenceConfig {
    pub host: String,
    pub port: u16,
    pub models_dir: String,
    // The chat-model id llama-server serves; forwarded to Hindsight as its LLM
    // model when hindsight's LLM is enabled; this id is
    // authoritative and must match what llama-server serves.
    pub model_name: String,
    // Raw llama-server router preset INI; the shell writes it (almost) verbatim to a
    // file and passes it as `--models-preset`, substituting the single
    // `{models_dir}` placeholder with the absolute models directory 
    // This is where per-model launch args live (ctx-size, embeddings on/off, ...)
    pub models_preset: String,
}

// Deserialised for completeness / schema validation, but the embedding
// backend is entirely the Python server's concern; the Rust shell never
// reads these.
#[allow(dead_code)]
#[derive(Debug, Deserialize, Clone)]
pub struct EmbeddingConfig {
    pub cache_dir: String,
    pub model_name: String,
}

// Hindsight retrieval sidecar. Uses the llm provided by llama.cpp
// `#[serde(default)]` on the struct
// field in BibliophageConfig keeps an absent [hindsight] section from breaking
// the existing config shape.
#[derive(Debug, Deserialize, Clone)]
pub struct HindsightConfig {
    pub enabled: bool,
    // we don't do anything with host atm, but we will want to manage all python
    // code from tauri eventually
    #[allow(dead_code)]
    pub host: String,
    pub port: u16,
    // HINDSIGHT_API_DATABASE_URL handed to the sidecar (a pg0://<name> marker
    // or a libpq URL) — points it at a dedicated db on the shared pg0.
    pub database_url: String,
    // bank_id / extraction_mode / chat_retrieval are the Python client's
    // concern; the shell only needs them to exist in the schema, not to read
    // them, hence no fields here (serde ignores unknown keys by default).
    //
    // Optional external reranker override. Empty provider (the default) =
    // leave Hindsight on its built-in local ONNX reranker; a non-empty provider
    // makes the shell forward these as HINDSIGHT_API_RERANKER_* env at launch.
    // #[serde(default)] so an absent key is "" rather than a parse error.
    #[serde(default)]
    pub reranker_provider: String,
    #[serde(default)]
    pub reranker_model: String,
    #[serde(default)]
    pub reranker_api_base: String,
    #[serde(default)]
    pub reranker_api_key: String,
}

impl Default for HindsightConfig {
    // Mirrors the Python HindsightConfig defaults so an absent [hindsight]
    // section yields a disabled, safe sidecar config.
    fn default() -> Self {
        HindsightConfig {
            enabled: false,
            host: "127.0.0.1".to_string(),
            port: 8888,
            database_url: "pg0://hindsight".to_string(),
            reranker_provider: String::new(),
            reranker_model: String::new(),
            reranker_api_base: String::new(),
            reranker_api_key: String::new(),
        }
    }
}

#[derive(Debug, Deserialize, Clone)]
pub struct BibliophageConfig {
    pub database: DatabaseConfig,
    pub inference: InferenceConfig,
    #[allow(dead_code)]
    pub embedding: EmbeddingConfig,
    #[serde(default)]
    pub hindsight: HindsightConfig,
    #[serde(default)]
    pub dev: DevConfig,
    #[serde(default)]
    pub katamari: KatamariConfig,
}

// Artifact provisioning (katamari) settings. `artifact_dir` is where the shell
// caches and installs the external (binary / model / cat picture) artifacts it downloads
// deserialized as Option so an absent key is detectable; unset falls back to the
// per-OS default. Overridable via TOML or env, env winning
#[derive(Debug, Deserialize, Clone, Default)]
pub struct KatamariConfig {
    #[serde(default)]
    pub artifact_dir: Option<PathBuf>,
}

impl KatamariConfig {
    /// The artifact directory: the configured value, or the per-OS default.
    pub fn resolved_artifact_dir(&self) -> Result<PathBuf> {
        match &self.artifact_dir {
            Some(dir) => Ok(dir.clone()),
            None => default_artifact_dir(),
        }
    }
}

/// The per-OS default artifact directory, used when `[katamari].artifact_dir`
/// is unset. Determined via the same `directories` crate and identity triple
/// the config-file discovery uses, so both agree on the application identity
fn default_artifact_dir() -> Result<PathBuf> {
    let dirs = directories::ProjectDirs::from("de", "lichturm", "bibliophage")
        .context("could not determine a per-OS cache directory for artifacts")?;
    Ok(dirs.cache_dir().join("katamari"))
}

// Development-mode switch. When `mode` is true, child applications that offer
// development conveniences are launched with them enabled (e.g. the
// python-server sidecar gets granian's --reload). Resolution precedence is
// handled in `load()`: --dev flag > env > [dev] in TOML > default false.
#[derive(Debug, Deserialize, Clone)]
#[derive(Default)]
pub struct DevConfig {
    #[serde(default)]
    pub mode: bool,
}


/// Try to discover the config file in several default locations, in order:
/// 1. per-user config dir — `~/.config/bibliophage/bibliophage.toml` on Linux,
///    `%APPDATA%\bibliophage\...` on Windows, `~/Library/Application
///    Support/bibliophage/...` on macOS (resolved via the `directories` crate,
///    so each OS gets its own correct location).
/// 2. system-wide: the literal `/etc/bibliophage/bibliophage.toml` on Linux
///    (traditional Unix location), plus the totally-agreed-upon standard-standard-standard
///    locations like (Windows `C:\ProgramData\...`, macOS `/Library/Application Support/...`,
///    and on Linux `/etc/xdg/bibliophage/...`).
///    we hardcode this, because  the rust side does not have these directories
///    but python has gets this info from the platformdirs package
/// 3. walking up from `start` looking for `bibliophage.toml`,
///    this exists for development purposes
///
/// The Python server performs the SAME lookup independently via the
/// `platformdirs` package, so both components (hopefully :-) ) agree on the same file
fn discover(start: &Path) -> Option<PathBuf> {
    const FILE_NAME: &str = "bibliophage.toml";

    // per-user config directory.
    if let Some(dirs) = directories::ProjectDirs::from("de", "lichturm", "bibliophage") {
        let candidate = dirs.config_dir().join(FILE_NAME);
        if candidate.is_file() {
            return Some(candidate);
        }
    }

    // system-wide, traditional Unix literal (Linux only
    #[cfg(target_os = "linux")]
    {
        let etc = PathBuf::from("/etc/bibliophage").join(FILE_NAME);
        if etc.is_file() {
            return Some(etc);
        }
    }

    // we reproduce the system-wide paths, that the platformdirs python package
    // returns, so tauri and the python-server agree on these; the directories crate
    // seems to not have this concept

    #[cfg(target_os = "windows")]
    if let Some(pd) = std::env::var_os("ProgramData") {
        let candidate = PathBuf::from(pd).join("bibliophage").join(FILE_NAME);
        if candidate.is_file() {
            return Some(candidate);
        }
    }
    #[cfg(target_os = "macos")]
    {
        let candidate = PathBuf::from("/Library/Application Support/bibliophage").join(FILE_NAME);
        if candidate.is_file() {
            return Some(candidate);
        }
    }
    #[cfg(target_os = "linux")]
    {
        let candidate = PathBuf::from("/etc/xdg/bibliophage").join(FILE_NAME);
        if candidate.is_file() {
            return Some(candidate);
        }
    }

    // dev convenience: walk up from the current directory to the repo root.
    let mut dir = Some(start);
    while let Some(d) = dir {
        let candidate = d.join(FILE_NAME);
        if candidate.is_file() {
            return Some(candidate);
        }
        dir = d.parent();
    }
    None
}

/// Resolve the config file path: CLI `--config`, then env, then discovery.
fn resolve_config_path(cli_config: Option<PathBuf>) -> Option<PathBuf> {
    if let Some(p) = cli_config {
        return Some(p);
    }
    if let Ok(env_val) = std::env::var("BIBLIOPHAGE_CONFIG")
        && !env_val.is_empty() {
            return Some(PathBuf::from(env_val));
        }
    let cwd = std::env::current_dir().ok()?;
    discover(&cwd)
}

// Load the configuration.
pub fn load() -> Result<BibliophageConfig> {
    // Parse argv once; we need both --config (for path resolution) and --dev
    // (the dev-mode override applied after deserialization).
    let cli = Cli::parse();

    let path = resolve_config_path(cli.config)
        .context("could not locate bibliophage.toml (pass --config or set BIBLIOPHAGE_CONFIG)")?;
    let path = path
        .canonicalize()
        .with_context(|| format!("config file not found: {}", path.display()))?;

    // Log which config file we discovered and are about to use,
    //so the two components' choices can be compared
    println!("[config] Using config file: {}", path.display());

    let settings = config::Config::builder()
        .add_source(config::File::from(path.as_path()))
        .add_source(config::Environment::with_prefix("BIBLIOPHAGE").separator("__"))
        .build()
        .context("failed to read bibliophage.toml")?;

    let mut cfg: BibliophageConfig = settings
        .try_deserialize()
        .context("bibliophage.toml is missing required fields or has the wrong shape")?;

    // Dev-mode precedence: the --dev flag only ever raises the setting (it
    // forces dev on but never off), so it wins over whatever env/TOML
    // resolved into cfg.dev.mode above. Absent flag leaves that value intact.
    if cli.dev {
        cfg.dev.mode = true;
    }

    Ok(cfg)
}
