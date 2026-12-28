use anyhow::Result;
use sha2::{Digest, Sha256};
use std::path::Path;
use tokio::fs::DirBuilder;
use tokio::io::{AsyncReadExt, AsyncWriteExt};

// https://huggingface.co/mistralai/Ministral-3-14B-Instruct-2512-GGUF
// https://huggingface.co/mistralai/Ministral-3-14B-Instruct-2512-GGUF/tree/main
// https://huggingface.co/mistralai/Ministral-3-14B-Instruct-2512-GGUF/blob/main/Ministral-3-14B-Instruct-2512-Q8_0.gguf
// https://huggingface.co/mistralai/Ministral-3-14B-Instruct-2512-GGUF/resolve/main/Ministral-3-14B-Instruct-2512-Q8_0.gguf

// for debugging
//const URL: &str = "https://www.rust-lang.org/logos/rust-logo-512x512.png";
const URL: &str = "https://huggingface.co/mistralai/Ministral-3-14B-Instruct-2512-GGUF/resolve/main/Ministral-3-14B-Instruct-2512-Q8_0.gguf";

// for debugging with just the rust logo
//const EXPECTED_SHA256: &str = "38c08733444d8673b66e1e9e67420b462dd0e5567bea18d84da7b11d1c8cf118";
// the actual sha256sum of our model weights
const EXPECTED_SHA256: &str = "8122acc8df446039d41dd9650dabb024d3c6b8dae6eff336d28ac2bddd3bbc13";

// Embedding model weights
// https://huggingface.co/CompendiumLabs/bge-large-en-v1.5-gguf
const EMBEDDING_URL: &str = "https://huggingface.co/CompendiumLabs/bge-large-en-v1.5-gguf/resolve/main/bge-large-en-v1.5-q8_0.gguf";
const EMBEDDING_EXPECTED_SHA256: &str =
    "3475a261c0c52536503b8266ea94c6c76a3b282f0ce5d0b12452288ee7eff48a";

// We use this tauri command via the frontend
// Learn more about Tauri commands at https://tauri.app/develop/calling-rust/
#[tauri::command]
pub async fn download_model() -> Result<String, String> {
    download_pinned(URL, EXPECTED_SHA256).await
}

// Same mechanism as download_model, for the embedding GGUF.
#[tauri::command]
pub async fn download_embedding_model() -> Result<String, String> {
    download_pinned(EMBEDDING_URL, EMBEDDING_EXPECTED_SHA256).await
}

// Download one pinned model (url + expected sha256) into the shared cache dir.
async fn download_pinned(url: &str, expected_sha256: &str) -> Result<String, String> {
    // CARGO_MANIFEST_DIR resolves to `tauri/` at compile time (concat! is
    // compile-time). fetch_binaries.sh still drops its downloads into
    // tauri/sidecars/cache/, so the Rust side downloads to the same
    // directory to keep one cache; this will be reworked later.
    let download_dir = Path::new(concat!(env!("CARGO_MANIFEST_DIR"), "/sidecars/cache"));

    // keep cache/ around; download_file writes into it but doesn't create it
    DirBuilder::new()
        .recursive(true)
        .create(download_dir)
        .await
        .map_err(|e| format!("creating cache dir failed: {e}"))?;

    download_file(url, download_dir, expected_sha256)
        .await
        .map_err(|e| format!("{e}"))?;

    // best-effort filename for the success message
    let filename = url
        .rsplit('/')
        .next()
        .filter(|name| !name.is_empty())
        .unwrap_or("unknown_filename");
    Ok(format!(
        "model downloaded to {}/{}",
        download_dir.display(),
        filename
    ))
}

pub async fn download_file(
    source: &str,
    destination: &Path,
    expected_sha256: &str,
) -> Result<(), anyhow::Error> {
    // Extract the filename from the source URL directly so we can check
    // existence *before* doing any network I/O. This assumes the filename
    // is at the end of the URL path, which holds for direct HF links and
    // for typical release tarballs. If the URL redirects to a path with a
    // different filename, the existence check would be against the wrong
    // name and we'd fall through to download anyway.
    let filename = source
        .rsplit('/')
        .next()
        .filter(|name| !name.is_empty())
        // TODO: this needs to be written more robustly
        // is there maybe something premade?
        .unwrap_or("unknown_filename");

    println!("file to download: '{}'", filename);
    // the path we'll move the finished download into
    let final_path = destination.join(filename);

    // If the file already exists with the right hash, we're done.
    if tokio::fs::try_exists(&final_path).await? {
        println!(
            "validating file sha256sum of {} (this takes a while depending on file size)...",
            final_path.display()
        );
        let actual = sha256_of_file(&final_path).await?;
        let actual_hex = hex::encode(actual);
        if actual_hex == expected_sha256 {
            println!("file already present and valid: '{:?}'", final_path);
            return Ok(());
        }
        println!(
            "file exists at '{:?}' but hash mismatch (expected {}, got {}); re-downloading",
            final_path, expected_sha256, actual_hex
        );
    } else {
        println!("file does not exist at '{:?}'; downloading", final_path);
    }

    let client = reqwest::Client::new();

    let mut response = client.get(source).send().await?.error_for_status()?;
    let mut hasher = Sha256::new();

    // join treats its argument as a path component, not a suffix
    // to add `.inprogress` as a suffix, we need to push onto the underlying OsString
    // before re-wrapping as a PathBuf.
    let mut os_path = final_path.clone().into_os_string();
    os_path.push(".inprogress");
    let temp_filename = std::path::PathBuf::from(os_path);
    println!(
        "temporary file will be located under: '{:?}'",
        temp_filename
    );
    let mut output_file = tokio::fs::File::create(&temp_filename).await?;

    while let Some(chunk) = response.chunk().await? {
        hasher.update(&chunk);
        output_file.write_all(&chunk).await?;
    }
    // ? is a shorthand for "return an  error, if doing this throws an error"
    // our function can either return success via Ok(<RETURN_VALUE>) or an error via Err(<ERROR>)
    // ? is just shorthand syntax for the Err() invocation
    output_file.flush().await?;

    // actually verify, that we have downloaded the file we expected
    // we don't need to read the file from disk again, because we have continously updated
    // our hasher-thingamabob; the resulting hash is identical, no matter if it was done
    // incrementally or all at once
    let actual = hasher.finalize();
    let actual_hex = hex::encode(actual);
    if actual_hex == expected_sha256 {
        println!(
            "downloaded file has valid sha256sum: '{:?} {}'",
            final_path, actual_hex
        );
    } else {
        return Err(anyhow::anyhow!(
            "downloaded file '{:?}' has mismatching sha256sum (expected {}, got {}); check whether the upstream was modified; the file will NOT be deleted",
            final_path,
            expected_sha256,
            actual_hex
        ));
    }

    // close the file before renaming. POSIX would be fine either way,
    // but Windows refuses to rename an open file.
    drop(output_file);

    tokio::fs::rename(&temp_filename, &final_path).await?;
    println!("renamed to '{:?}'", final_path);

    Ok(())
}

// read in fixed-size chunks instead of loading
// the whole multi GB thing into memory at once
async fn sha256_of_file(path: &Path) -> Result<[u8; 32], anyhow::Error> {
    let mut file = tokio::fs::File::open(path).await?;
    let mut hasher = Sha256::new();
    let mut buf = vec![0u8; 64 * 1024]; // 64 KiB chunks
    loop {
        let n = file.read(&mut buf).await?;
        if n == 0 {
            break;
        }
        hasher.update(&buf[..n]);
    }
    Ok(hasher.finalize().into())
}

// Standalone on-disk checksum validation: hash an already-present file and
// compare it to an expected sha256. This is the explicit-revalidation
// counterpart to download_file's fused streaming verify (we don't want to invoke
// download_file() just to check whether a file is intact/correct, but download_file() validates
// inline, so it can not call this function either)
// Not yet wired to a caller 
#[allow(dead_code)]
pub async fn verify_file(path: &Path, expected_sha256: &str) -> Result<bool, anyhow::Error> {
    let actual = sha256_of_file(path).await?;
    Ok(hex::encode(actual) == expected_sha256)
}
