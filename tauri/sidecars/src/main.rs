use anyhow::Result;
use std::path::Path;
use tokio::fs;
use tokio::fs::DirBuilder;
use tokio::runtime::Runtime;
use tokio::io::AsyncWriteExt;

fn main() -> Result<()> {

    let runtime = Runtime::new()?;
    // CARGO_MANIFEST_DIR is set by cargo at compile time and points at the
    // directory containing this binary's Cargo.toml — that's tauri/sidecars/.
    // concat! resolves both at compile time, so there is no runtime cost.
    // cache/ is gitignored; GGUF weights do not belong in the repo.
    let download_dirname = concat!(env!("CARGO_MANIFEST_DIR"), "/cache");
    let download_dir = Path::new(download_dirname);
    // for debugging
    //let url = "https://www.rust-lang.org/logos/rust-logo-512x512.png";
    // https://huggingface.co/mistralai/Ministral-3-14B-Instruct-2512-GGUF
    // https://huggingface.co/mistralai/Ministral-3-14B-Instruct-2512-GGUF/tree/main
    // https://huggingface.co/mistralai/Ministral-3-14B-Instruct-2512-GGUF/blob/main/Ministral-3-14B-Instruct-2512-Q8_0.gguf
    // https://huggingface.co/mistralai/Ministral-3-14B-Instruct-2512-GGUF/resolve/main/Ministral-3-14B-Instruct-2512-Q8_0.gguf
    let url = "https://huggingface.co/mistralai/Ministral-3-14B-Instruct-2512-GGUF/resolve/main/Ministral-3-14B-Instruct-2512-Q8_0.gguf";


    runtime.block_on(async {

        // keep cache/ around; download_file writes into it but doesn't create it
        DirBuilder::new()
            .recursive(true)
            .create(download_dir)
            .await?;

        // function::<TYPE> is turbofish syntax
        // we tell the compiler which type we want to treat the function return value as
        // in this case, since this is the last statement of our block
        // we either return (), meaning success, or an error
        Ok::<(), anyhow::Error>(())
    })?;

    runtime.block_on(async {

        download_file(url, download_dir).await?;
        Ok::<(), anyhow::Error>(())
    })?;

    Ok(())
}

async fn write_file() -> Result<(), anyhow::Error> {
    let contents = "First line.\nSecond line.\nThird line.\n";
    fs::write("my_file.txt", contents.as_bytes()).await?;
    
    Ok(())
}


async fn download_file(source: &str, destination: &Path) -> Result<(), anyhow::Error> {
    // don't think we want to create the file in a temp dir first
    // just ad a `.partial` suffix, and rename afterwards, more efficient
    // if this tempdir goes out of scope, it gets automatically deleted
    //let tmp_dir = Builder::new().prefix("example").tempdir()?;

    let client = reqwest::Client::new();
    let response = client.get(source).send().await?;

    // we are just chaining method invocations
    // the value of response is of a type that implements a method .url()
    // that return value then implements a method ... and so on and so forth
    let filename = response
        .url()
        .path_segments()
        // this block contains several closures; that's an inline function that has access to local variables
        // we can pass specific parameters to the function as well (closures don't need to have parameters)
        // the return value of the expression is the return value of the closure
        // here's what they look like:
        // |parameter1, ...| <EXPRESSION>
        .and_then(|segments| segments.last())
        .filter(|name| !name.is_empty())
        // TODO: this needs to be written more robustly
        // is there maybe something premade?
        .unwrap_or("unknown_filename");

    println!("file to download: '{}'", filename);
    // the path we'll move the finished download into
    let final_path = destination.join(filename);
    // join treats its argument as a path component, not a suffix
    // to add `.inprogress` as a suffix, we need to push onto the underlying OsString
    // before re-wrapping as a PathBuf.
    let mut os_path = final_path.clone().into_os_string();
    os_path.push(".inprogress");
    let temp_filename = std::path::PathBuf::from(os_path);
    println!("temporary file will be located under: '{:?}'", temp_filename);
    let mut output_file = tokio::fs::File::create(&temp_filename).await?;

    // ? is a shorthand for "return an  error, if doing this throws an error"
    // our function can either return success via Ok(<RETURN_VALUE>) or an error via Err(<ERROR>)
    // ? is just shorthand syntax for the Err() invocation
    let content = response.bytes().await?;
    output_file.write_all(&content).await?;

    // close the file before renaming. POSIX would be fine either way,
    // but Windows refuses to rename an open file.
    drop(output_file);

    tokio::fs::rename(&temp_filename, &final_path).await?;
    println!("renamed to '{:?}'", final_path);

    Ok(())
}