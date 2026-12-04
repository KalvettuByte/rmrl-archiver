mod catalog;
mod naming;

use std::collections::{BTreeMap, HashSet};
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::time::{Duration, Instant};

use clap::Parser;
use reqwest::header::{HeaderMap, HeaderValue, REFERER, USER_AGENT};
use rmrl_pdf::{build_pdf_from_images, save_bytes_atomic, save_json_atomic, verify_pdf_mem};
use serde::{Deserialize, Serialize};
use tokio::sync::{Mutex, Semaphore};
use tokio::task::JoinSet;

use crate::catalog::{BookMeta, CLOUDFRONT_BASE, parse_catalog_rsc, parse_config_js};
use crate::naming::{build_book_filename, scan_existing_books};

const HEARTBEAT_URL: &str = "https://d2pqb2rl3mcws3.cloudfront.net/1216/files/page/1.png";
const NEXT_ROUTER_STATE_TREE: &str = "%5B%22%22%2C%7B%22children%22%3A%5B%5B%22locale%22%2C%22en%22%2C%22d%22%5D%2C%7B%22children%22%3A%5B%22dl%22%2C%7B%22children%22%3A%5B%22books%22%2C%7B%22children%22%3A%5B%22__PAGE__%22%2C%7B%7D%5D%7D%5D%7D%5D%7D%5D%7D%2Cnull%2Cnull%2Ctrue%5D";

#[derive(Parser, Debug)]
#[command(name = "rmrl-download", about = "RMRL Concurrent Rust Downloader & Lossless PDF Assembler")]
struct Args {
    #[arg(long, help = "Catalog page number to start from (default: auto-resume or 1)")]
    start_page: Option<u32>,
    #[arg(long, default_value_t = 751, help = "Catalog page number to end at")]
    end_page: u32,
    #[arg(short = 'o', long, default_value = "books", help = "Output directory for assembled PDFs")]
    output_dir: PathBuf,
    #[arg(short = 's', long, default_value = "download_state.json", help = "State JSON file path")]
    state_file: PathBuf,
    #[arg(short = 'b', long, default_value_t = 4, help = "Number of books to download simultaneously")]
    book_concurrency: usize,
    #[arg(short = 'w', long, default_value_t = 8, help = "Concurrent image workers per book")]
    workers: usize,
    #[arg(long, help = "Optional max number of new books to archive in this run")]
    limit: Option<usize>,
    #[arg(long, default_value_t = 0.0, help = "Cooldown delay between books in seconds")]
    delay: f64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct CompletedEntry {
    title_tam: String,
    author_tam: String,
    year: String,
    filename: String,
    size: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct DownloadState {
    current_page: u32,
    completed_books: BTreeMap<String, CompletedEntry>,
    total_bytes: u64,
}

impl Default for DownloadState {
    fn default() -> Self {
        Self {
            current_page: 1,
            completed_books: BTreeMap::new(),
            total_bytes: 0,
        }
    }
}

fn load_state(path: &Path) -> DownloadState {
    if let Ok(bytes) = std::fs::read(path)
        && let Ok(st) = serde_json::from_slice::<DownloadState>(&bytes)
    {
        return st;
    }
    DownloadState::default()
}

fn build_http_client() -> Result<reqwest::Client, String> {
    let mut headers = HeaderMap::new();
    headers.insert(
        USER_AGENT,
        HeaderValue::from_static(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
        ),
    );
    headers.insert(REFERER, HeaderValue::from_static("https://rmrl.in/"));

    reqwest::Client::builder()
        .default_headers(headers)
        .pool_max_idle_per_host(200)
        .timeout(Duration::from_secs(25))
        .build()
        .map_err(|e| format!("failed building HTTP client: {e}"))
}

async fn is_ip_healthy(client: &reqwest::Client) -> bool {
    match client.get(HEARTBEAT_URL).timeout(Duration::from_secs(10)).send().await {
        Ok(resp) => resp.status().as_u16() == 200 && resp.bytes().await.map(|b| !b.is_empty()).unwrap_or(false),
        Err(_) => false,
    }
}

async fn fetch_catalog_page(
    client: &reqwest::Client,
    page: u32,
    shutdown: &AtomicBool,
) -> Vec<BookMeta> {
    let url = format!("https://rmrl.in/en/dl/books?page={page}");
    for attempt in 0..4 {
        if shutdown.load(Ordering::Relaxed) {
            return Vec::new();
        }
        let res = client
            .get(&url)
            .header("RSC", "1")
            .header("Next-Router-State-Tree", NEXT_ROUTER_STATE_TREE)
            .send()
            .await;

        match res {
            Ok(resp) => {
                let code = resp.status().as_u16();
                if code == 429 || code == 403 {
                    eprintln!("[CRITICAL ALERT] HTTP {code} detected on catalog page {page}; halting cleanly.");
                    shutdown.store(true, Ordering::SeqCst);
                    return Vec::new();
                }
                if code != 200 {
                    eprintln!("  [WARN] Catalog page {page} HTTP {code} (attempt {}/4)", attempt + 1);
                    tokio::time::sleep(Duration::from_secs(2)).await;
                    continue;
                }
                if let Ok(text) = resp.text().await {
                    return parse_catalog_rsc(&text);
                }
            }
            Err(e) => {
                eprintln!("  [WARN] Catalog page {page} exception: {e} (attempt {}/4)", attempt + 1);
                tokio::time::sleep(Duration::from_secs(2)).await;
            }
        }
    }
    Vec::new()
}

async fn fetch_book_manifest(
    client: &reqwest::Client,
    book_id: &str,
    shutdown: &AtomicBool,
) -> Vec<String> {
    let config_url = format!("{CLOUDFRONT_BASE}/{book_id}/javascript/config.js");
    for _ in 0..3 {
        if shutdown.load(Ordering::Relaxed) {
            return Vec::new();
        }
        match client.get(&config_url).timeout(Duration::from_secs(15)).send().await {
            Ok(resp) => {
                let code = resp.status().as_u16();
                if code == 429 || code == 403 {
                    if is_ip_healthy(client).await {
                        return Vec::new();
                    }
                    eprintln!("[CRITICAL ALERT] Real throttling HTTP {code} on {config_url}; halting cleanly.");
                    shutdown.store(true, Ordering::SeqCst);
                    return Vec::new();
                }
                if code != 200 {
                    return Vec::new();
                }
                if let Ok(js_text) = resp.text().await {
                    return parse_config_js(book_id, &js_text);
                }
            }
            Err(_) => {
                tokio::time::sleep(Duration::from_millis(500)).await;
            }
        }
    }
    Vec::new()
}

async fn download_page_image(
    client: &reqwest::Client,
    url: &str,
    shutdown: &AtomicBool,
) -> Option<Vec<u8>> {
    for _ in 0..3 {
        if shutdown.load(Ordering::Relaxed) {
            return None;
        }
        if let Ok(resp) = client.get(url).timeout(Duration::from_secs(20)).send().await {
            let code = resp.status().as_u16();
            if code == 429 || code == 403 {
                if is_ip_healthy(client).await {
                    return None;
                }
                eprintln!("[CRITICAL ALERT] CloudFront rate limit HTTP {code} on {url}; halting cleanly.");
                shutdown.store(true, Ordering::SeqCst);
                return None;
            }
            if code == 200
                && let Ok(bytes) = resp.bytes().await
                && !bytes.is_empty()
            {
                return Some(bytes.to_vec());
            }
        }
        tokio::time::sleep(Duration::from_millis(200)).await;
    }
    None
}

async fn process_single_book(
    client: Arc<reqwest::Client>,
    meta: BookMeta,
    output_dir: PathBuf,
    workers: usize,
    shutdown: Arc<AtomicBool>,
) -> Result<(String, usize, f64), String> {
    let filename = build_book_filename(&meta);
    let out_path = output_dir.join(&filename);
    if out_path.exists()
        && let Ok(md) = std::fs::metadata(&out_path)
        && md.len() > 1000
    {
        return Ok((filename, 0, 0.0));
    }

    let page_urls = fetch_book_manifest(&client, &meta.id, &shutdown).await;
    if page_urls.is_empty() {
        return Err("NO_MANIFEST".to_string());
    }

    let total_pages = page_urls.len();
    println!("  [STREAMING] [{}] {} ({} pages)", meta.id, filename, total_pages);

    let t0 = Instant::now();
    let sem = Arc::new(Semaphore::new(workers.max(1)));
    let mut set = JoinSet::new();
    for (idx, url) in page_urls.into_iter().enumerate() {
        let permit = sem.clone().acquire_owned().await.map_err(|e| e.to_string())?;
        let c = client.clone();
        let sd = shutdown.clone();
        set.spawn(async move {
            let _p = permit;
            let data = download_page_image(&c, &url, &sd).await;
            (idx, data)
        });
    }

    let mut buffers: Vec<Option<Vec<u8>>> = vec![None; total_pages];
    while let Some(res) = set.join_next().await {
        let (idx, data) = res.map_err(|e| format!("page task join error: {e}"))?;
        buffers[idx] = data;
    }

    let elapsed = t0.elapsed().as_secs_f64().max(0.01);
    let dl_rate = (total_pages as f64) / elapsed;

    let pages: Vec<Vec<u8>> = buffers
        .into_iter()
        .collect::<Option<Vec<_>>>()
        .ok_or_else(|| "INCOMPLETE_PAGES".to_string())?;

    let title = meta.title.clone();
    let author = if meta.author.trim().is_empty() {
        None
    } else {
        Some(meta.author.clone())
    };

    let pdf_bytes = tokio::task::spawn_blocking(move || {
        build_pdf_from_images(&pages, &title, author.as_deref(), "RMRL-Rust-Archiver")
    })
    .await
    .map_err(|e| format!("PDF assembly join error: {e}"))??;

    // Verify assembled PDF opens cleanly before writing to final path.
    let expected_pages = total_pages;
    let verified_bytes = tokio::task::spawn_blocking(move || -> Result<Vec<u8>, String> {
        verify_pdf_mem(&pdf_bytes, expected_pages)?;
        Ok(pdf_bytes)
    })
    .await
    .map_err(|e| format!("verify join error: {e}"))??;

    save_bytes_atomic(&out_path, &verified_bytes)?;
    Ok((filename, total_pages, dl_rate))
}

#[tokio::main]
async fn main() {
    let args = Args::parse();
    if let Err(e) = std::fs::create_dir_all(&args.output_dir) {
        eprintln!("Failed to create output directory {}: {e}", args.output_dir.display());
        std::process::exit(1);
    }

    let state = Arc::new(Mutex::new(load_state(&args.state_file)));
    let start_page = {
        let guard = state.lock().await;
        args.start_page.unwrap_or_else(|| guard.current_page.max(1))
    };

    let existing_on_disk = Arc::new(Mutex::new(scan_existing_books(&args.output_dir)));
    let in_flight = Arc::new(Mutex::new(HashSet::<String>::new()));
    let shutdown = Arc::new(AtomicBool::new(false));
    let archived_count = Arc::new(AtomicUsize::new(0));

    let sd_ctrlc = shutdown.clone();
    tokio::spawn(async move {
        if tokio::signal::ctrl_c().await.is_ok() {
            println!("\n[PAUSED] Ctrl+C received. Draining active books and flushing state...");
            sd_ctrlc.store(true, Ordering::SeqCst);
        }
    });

    let client = match build_http_client() {
        Ok(c) => Arc::new(c),
        Err(e) => {
            eprintln!("{e}");
            std::process::exit(1);
        }
    };

    println!("==========================================================================================");
    println!("  RMRL RUST CONCURRENT ARCHIVER (ZERO-LOSS LOSSLESS CONTAINER ASSEMBLY)");
    println!("  Pages: {}..={} | Output: {} | Books: {} | ImgWorkers: {}",
        start_page, args.end_page, args.output_dir.display(), args.book_concurrency, args.workers);
    println!("==========================================================================================");

    let book_sem = Arc::new(Semaphore::new(args.book_concurrency.max(1)));
    let mut book_tasks = JoinSet::new();
    let mut submitted_new = 0usize;

    'outer: for page in start_page..=args.end_page {
        if shutdown.load(Ordering::Relaxed) {
            break;
        }
        println!("\n>>> SCANNING CATALOG PAGE {} OF {} <<<", page, args.end_page);
        let books = fetch_catalog_page(&client, page, &shutdown).await;
        if books.is_empty() {
            println!("  [INFO] No books found on Page {page}.");
            continue;
        }

        for book in books {
            if shutdown.load(Ordering::Relaxed) {
                break 'outer;
            }
            if let Some(lim) = args.limit
                && submitted_new >= lim
            {
                break 'outer;
            }

            {
                let disk = existing_on_disk.lock().await;
                let st = state.lock().await;
                let mut inf = in_flight.lock().await;
                if disk.contains_key(&book.id) || st.completed_books.contains_key(&book.id) || inf.contains(&book.id) {
                    continue;
                }
                inf.insert(book.id.clone());
            }

            let permit = book_sem.clone().acquire_owned().await.unwrap();
            submitted_new += 1;
            let c = client.clone();
            let out_dir = args.output_dir.clone();
            let sd = shutdown.clone();
            let st_arc = state.clone();
            let state_path = args.state_file.clone();
            let disk_arc = existing_on_disk.clone();
            let inf_arc = in_flight.clone();
            let cnt_arc = archived_count.clone();
            let img_workers = args.workers;
            let delay_sec = args.delay;

            book_tasks.spawn(async move {
                let _p = permit;
                let res = process_single_book(c, book.clone(), out_dir.clone(), img_workers, sd).await;
                inf_arc.lock().await.remove(&book.id);

                match res {
                    Ok((filename, pages, rate)) if pages > 0 => {
                        let sz = std::fs::metadata(out_dir.join(&filename)).map(|m| m.len()).unwrap_or(0);
                        disk_arc.lock().await.insert(book.id.clone(), filename.clone());
                        let mut st = st_arc.lock().await;
                        st.current_page = page;
                        st.completed_books.insert(
                            book.id.clone(),
                            CompletedEntry {
                                title_tam: book.title,
                                author_tam: book.author,
                                year: book.year,
                                filename: filename.clone(),
                                size: sz,
                            },
                        );
                        st.total_bytes = st.completed_books.values().map(|e| e.size).sum();
                        if let Err(e) = save_json_atomic(&state_path, &*st) {
                            eprintln!("  [WARN] Failed saving state: {e}");
                        }
                        let done_n = cnt_arc.fetch_add(1, Ordering::Relaxed) + 1;
                        println!(
                            "  [OK SAVED] [{}] {} ({:.2} MB, {}p [{:.1}p/s]) | Session: {}",
                            book.id,
                            filename,
                            (sz as f64) / (1024.0 * 1024.0),
                            pages,
                            rate,
                            done_n
                        );
                    }
                    Ok(_) => {}
                    Err(err) => {
                        eprintln!("  [SKIP/ERR] [{}] {}: {}", book.id, book.title, err);
                    }
                }
                if delay_sec > 0.0 {
                    tokio::time::sleep(Duration::from_secs_f64(delay_sec)).await;
                }
            });
        }
    }

    while book_tasks.join_next().await.is_some() {}
    let final_state = state.lock().await;
    if let Err(e) = save_json_atomic(&args.state_file, &*final_state) {
        eprintln!("[WARN] Final state flush failed: {e}");
    }
    println!(
        "\nDone. Newly archived: {} | Total tracked: {} | Output: {}",
        archived_count.load(Ordering::Relaxed),
        final_state.completed_books.len(),
        args.output_dir.display()
    );
}
