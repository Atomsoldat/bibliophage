//! Provisioning of the external artifacts the Tauri shell
//! needs to properly start its children (applications, model weights, whatever else)

use std::path::{Path, PathBuf};

use anyhow::{Context, Result};
use serde::{Deserialize, Serialize};

use crate::download;

/// What to do with a downloaded artifact once it is verified in the cache.
enum Install {
    /// A single executable: copy into `bin/<dest_name>` and mark executable.
    Executable { dest_name: &'static str },
    /// A gzipped tarball: extract into `bin/<dest_dir>`, stripping the first
    /// path component (mirrors `tar --strip-components 1`).
    TarballStrip1 { dest_dir: &'static str },
}

/// A managed external artifact: where to fetch it, its pinned hash, and how to
/// install it once verified.
struct Artifact {
    /// Stable id; also the stamp file name (`<id>.stamp`).
    id: &'static str,
    /// Opaque version/pin marker recorded in the stamp so a pin bump forces
    /// re-acquisition even if a stale payload with a different sha is present.
    version: &'static str,
    url: &'static str,
    /// Pinned sha256 of the downloaded bytes (the tarball / the raw binary).
    sha256: &'static str,
    install: Install,
}

/// Provenance stamp written next to an installed artifact after a successful
/// verified install. The startup presence check reads this instead of hashing
/// the payload.
#[derive(Serialize, Deserialize)]
struct Stamp {
    sha256: String,
    version: String,
}

// ── Artifact definitions ────────────────────────────────────────────────
// If a release pin below is bumped, recompute the hash (or use the upstream published hash)
// for the new download and update it here.

const LLAMA_RELEASE: &str = "b13171";
fn artifacts() -> Vec<Artifact> {
    vec![
        Artifact {
            id: "llama.cpp",
            version: LLAMA_RELEASE,
            url: "https://github.com/ggml-org/llama.cpp/releases/download/b13171/llama-b13171-bin-ubuntu-cuda-13.5-x64.tar.gz",
            sha256: "1ebb1a1c3a1bd818a7f8e626ce1722c29cfec232636425f0b5ae750e0d493116",
            install: Install::TarballStrip1 {
                dest_dir: "llama.cpp",
            },
        },
        // CUDA builds ship their runtime libs in a separate cudart archive,
        // extracted into the same llama.cpp dir (same as the script's loop).
        Artifact {
            id: "llama.cpp-cudart",
            version: LLAMA_RELEASE,
            url: "https://github.com/ggml-org/llama.cpp/releases/download/b13171/cudart-llama-b13171-bin-ubuntu-cuda-13.5-x64.tar.gz",
            sha256: "857bdea2a7756053af923f8773f994c2c249dd338c67a7708a3ba7c28e5b033f",
            install: Install::TarballStrip1 {
                dest_dir: "llama.cpp",
            },
        },
        Artifact {
            id: "pg0",
            version: "v0.17.0",
            url: "https://github.com/hindsightai/pg0/releases/download/v0.17.0/pg0-linux-x86_64-gnu",
            sha256: "de01df4405f78b1ef7982279d6d6f0466f2acd66b0955af598f7feaea0b6212b",
            // tauri expects externalBin suffixed with the host tuple.
            install: Install::Executable {
                dest_name: "pg0-x86_64-unknown-linux-gnu",
            },
        },
    ]
}

// ── Paths ───────────────────────────────────────────────────────────────

/// Resolved filesystem locations for provisioning, based on
/// the configured artifact dir (resolved authoritatively by config.rs).
/// Also the source of truth for WHERE the launcher finds the installed
/// binaries (see pg0_bin / llama_server_bin).
pub struct Paths {
    cache: PathBuf,
    bin: PathBuf,
}

impl Paths {
    /// Build from the base artifact dir: downloads live in `<base>/cache`,
    /// installs in `<base>/bin`
    pub fn from_base(base: &Path) -> Self {
        Paths {
            cache: base.join("cache"),
            bin: base.join("bin"),
        }
    }

    /// Absolute path to the installed pg0 executable. The launcher spawns this
    /// directly (.command) instead of Tauri's .sidecar resolution, so it
    /// launches exactly what katamari installed.
    pub fn pg0_bin(&self) -> PathBuf {
        self.bin.join("pg0-x86_64-unknown-linux-gnu")
    }

    /// Absolute path to the installed llama-server executable inside the
    /// extracted llama.cpp bundle.
    pub fn llama_server_bin(&self) -> PathBuf {
        self.bin.join("llama.cpp").join("llama-server")
    }

    fn stamp_path(&self, id: &str) -> PathBuf {
        // Stamps live beside the cache download so they survive independently
        // of where the installed payload ends up.
        self.cache.join(format!("{id}.stamp"))
    }

    /// The downloaded file's cache path (filename taken from the URL tail,
    /// same heuristic download_file uses).
    fn cache_path_for(&self, a: &Artifact) -> PathBuf {
        let filename = a
            .url
            .rsplit('/')
            .next()
            .filter(|n| !n.is_empty())
            .unwrap_or("unknown_download");
        self.cache.join(filename)
    }
}

/// Cheap presence check: the stamp exists and records the currently pinned sha
/// for this artifact. Performs no payload hashing. A mismatch / missing installed file 
/// report "not present -> acquire".
async fn is_present(paths: &Paths, a: &Artifact) -> bool {
    let stamp_file = paths.stamp_path(a.id);
    let Ok(bytes) = tokio::fs::read(&stamp_file).await else {
        return false;
    };
    let Ok(stamp) = serde_json::from_slice::<Stamp>(&bytes) else {
        return false;
    };
    if stamp.sha256 != a.sha256 || stamp.version != a.version {
        return false;
    }
    // Stamp is current; confirm the installed payload actually exists (a stamp
    // with no payload must re-acquire). Stat only, no hashing.
    installed_payload_present(paths, a).await
}

/// Does the installed payload exist on disk? (stat only)
async fn installed_payload_present(paths: &Paths, a: &Artifact) -> bool {
    match &a.install {
        Install::Executable { dest_name } => {
            tokio::fs::try_exists(paths.bin.join(dest_name))
                .await
                .unwrap_or(false)
        }
        Install::TarballStrip1 { dest_dir } => {
            // The extracted dir existing + non-empty is our presence proxy.
            let dir = paths.bin.join(dest_dir);
            match tokio::fs::read_dir(&dir).await {
                Ok(mut entries) => entries.next_entry().await.ok().flatten().is_some(),
                Err(_) => false,
            }
        }
    }
}

/// Acquire an artifact: download + verify, run its
/// install step, then write the provenance stamp. 
async fn acquire(paths: &Paths, a: &Artifact) -> Result<()> {
    tokio::fs::create_dir_all(&paths.cache)
        .await
        .context("creating artifact cache dir")?;
    tokio::fs::create_dir_all(&paths.bin)
        .await
        .context("creating artifact bin dir")?;

    // Streaming download + fused sha256 verify + atomic rename into the cache.
    download::download_file(a.url, &paths.cache, a.sha256)
        .await
        .with_context(|| format!("downloading/verifying artifact '{}'", a.id))?;

    let downloaded = paths.cache_path_for(a);
    match &a.install {
        Install::Executable { dest_name } => {
            install_executable(&downloaded, &paths.bin.join(dest_name)).await?;
        }
        Install::TarballStrip1 { dest_dir } => {
            extract_tarball_strip1(&downloaded, &paths.bin.join(dest_dir)).await?;
        }
    }

    write_stamp(paths, a).await?;
    println!("[katamari] artifact '{}' ready", a.id);
    Ok(())
}

/// Copy a single binary into place and mark it executable (Unix).
async fn install_executable(src: &Path, dest: &Path) -> Result<()> {
    tokio::fs::copy(src, dest)
        .await
        .with_context(|| format!("copying executable to {}", dest.display()))?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let mut perms = tokio::fs::metadata(dest).await?.permissions();
        perms.set_mode(0o755);
        tokio::fs::set_permissions(dest, perms).await?;
    }
    Ok(())
}

/// Extract a .tar.gz into `dest_dir`, stripping the first path component of
/// each entry (equivalent to `tar -xzf ... --strip-components 1`). Runs on a
/// blocking thread since flate2/tar are synchronous.
async fn extract_tarball_strip1(archive: &Path, dest_dir: &Path) -> Result<()> {
    let archive = archive.to_path_buf();
    let dest_dir = dest_dir.to_path_buf();
    tokio::task::spawn_blocking(move || -> Result<()> {
        std::fs::create_dir_all(&dest_dir)
            .with_context(|| format!("creating {}", dest_dir.display()))?;
        let file = std::fs::File::open(&archive)
            .with_context(|| format!("opening {}", archive.display()))?;
        let gz = flate2::read::GzDecoder::new(file);
        let mut tar = tar::Archive::new(gz);
        for entry in tar.entries().context("reading tar entries")? {
            let mut entry = entry?;
            let path = entry.path()?.into_owned();
            // strip the first component
            let stripped: PathBuf = path.components().skip(1).collect();
            if stripped.as_os_str().is_empty() {
                continue;
            }
            let out = dest_dir.join(&stripped);
            if let Some(parent) = out.parent() {
                std::fs::create_dir_all(parent)?;
            }
            entry.unpack(&out).with_context(|| {
                format!("unpacking {} -> {}", path.display(), out.display())
            })?;
        }
        Ok(())
    })
    .await
    .context("tar extraction task panicked")?
}

async fn write_stamp(paths: &Paths, a: &Artifact) -> Result<()> {
    let stamp = Stamp {
        sha256: a.sha256.to_string(),
        version: a.version.to_string(),
    };
    let bytes = serde_json::to_vec_pretty(&stamp)?;
    tokio::fs::write(paths.stamp_path(a.id), bytes)
        .await
        .with_context(|| format!("writing stamp for '{}'", a.id))?;
    Ok(())
}

// ── Public entry point ────────────────────────────────────────────────────

/// Ensure every managed artifact is present and verified, acquiring any that
/// are not. Call once at startup, before the child processes are launched.
///
/// `base` is the artifact directory, resolved authoritatively by config.rs
/// (config::KatamariConfig::resolved_artifact_dir). Returns the resolved
/// `Paths` so the caller can launch pg0/llama from the exact locations the
/// artifacts were installed to.
pub async fn ensure_all(base: &Path) -> Result<Paths> {
    println!("[katamari] artifact dir: {}", base.display());
    let paths = Paths::from_base(base);

    for a in artifacts() {
        if is_present(&paths, &a).await {
            println!("[katamari] artifact '{}' present (skip)", a.id);
            continue;
        }
        println!("[katamari] artifact '{}' missing/outdated; acquiring", a.id);
        acquire(&paths, &a).await?;
    }
    Ok(paths)
}
