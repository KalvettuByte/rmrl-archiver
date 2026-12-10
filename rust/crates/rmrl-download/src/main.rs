mod catalog;
mod naming;
mod periodicals_translit;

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

use crate::catalog::{
    BookMeta, CLOUDFRONT_BASE, CollectionKind, parse_catalog_rsc_for, parse_config_js,
    parse_periodical_issues_rsc, parse_periodicals_index_html,
};
use crate::naming::{
    build_filename_for, build_periodical_display_title, make_safe_s3_key, scan_existing_books,
};
use crate::periodicals_translit::build_periodical_ia_identifier;

#[derive(Parser, Debug)]
#[command(name = "rmrl-download", about = "RMRL Concurrent Rust Downloader & Lossless PDF Assembler")]
struct Args {
    #[arg(long, value_enum, default_value_t = CollectionKind::Books, help = "Collection to archive")]
    collection: CollectionKind,
    #[arg(long, help = "Catalog page number to start from (default: auto-resume or 1)")]
    start_page: Option<u32>,
    #[arg(long, help = "Catalog page number to end at (defaults: books=751, colonial-records=15, madras-assembly-debates=52)")]
    end_page: Option<u32>,
    #[arg(short = 'o', long, default_value = "books", help = "Output directory for assembled PDFs")]
    output_dir: PathBuf,
    #[arg(short = 's', long, default_value = "download_state.json", help = "State JSON file path")]
    state_file: PathBuf,
    #[arg(long, help = "Catalog index snapshot path for deterministic 000001..N ordering")]
    index_file: Option<PathBuf>,
    #[arg(long, help = "Optional IA upload manifest JSON output path")]
    manifest_file: Option<PathBuf>,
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
    #[serde(default, skip_serializing_if = "Option::is_none")]
    order_index: Option<usize>,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    ia_identifier: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    collection_tag: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    date_iso: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    date_display: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    volume: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pages_spec: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    acc_no: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    place: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    publisher: String,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    subjects: Vec<String>,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    periodical_ta: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    periodical_en: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct CatalogIndexEntry {
    order_index: usize,
    page: u32,
    meta: BookMeta,
}

#[derive(Debug, Clone, Serialize)]
struct ManifestEntry {
    order_index: usize,
    rmrl_id: String,
    ia_identifier: String,
    collection_tag: String,
    filename: String,
    ia_key: String,
    title: String,
    creator: String,
    date: String,
    year: String,
    language: serde_json::Value,
    publisher: String,
    #[serde(skip_serializing_if = "String::is_empty")]
    location: String,
    #[serde(skip_serializing_if = "String::is_empty")]
    call_number: String,
    subject: String,
    description: String,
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

async fn is_ip_healthy(client: &reqwest::Client, heartbeat_url: &str) -> bool {
    match client.get(heartbeat_url).timeout(Duration::from_secs(10)).send().await {
        Ok(resp) => resp.status().as_u16() == 200 && resp.bytes().await.map(|b| !b.is_empty()).unwrap_or(false),
        Err(_) => false,
    }
}

async fn fetch_catalog_page(
    client: &reqwest::Client,
    collection: CollectionKind,
    page: u32,
    shutdown: &AtomicBool,
) -> Vec<BookMeta> {
    let url = collection.catalog_url(page);
    for attempt in 0..4 {
        if shutdown.load(Ordering::Relaxed) {
            return Vec::new();
        }
        let res = client
            .get(&url)
            .header("RSC", "1")
            .header("Next-Router-State-Tree", collection.router_state_tree())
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
                    return parse_catalog_rsc_for(collection, &text);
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
    collection: CollectionKind,
    book_id: &str,
    shutdown: &AtomicBool,
) -> Vec<String> {
    let asset_path = collection.cloudfront_asset_path(book_id);
    let config_url = format!("{CLOUDFRONT_BASE}/{asset_path}/javascript/config.js");
    for _ in 0..3 {
        if shutdown.load(Ordering::Relaxed) {
            return Vec::new();
        }
        match client.get(&config_url).timeout(Duration::from_secs(15)).send().await {
            Ok(resp) => {
                let code = resp.status().as_u16();
                if code == 429 || code == 403 {
                    if is_ip_healthy(client, collection.heartbeat_url()).await {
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
                    return parse_config_js(&asset_path, &js_text);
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
    heartbeat_url: &str,
    shutdown: &AtomicBool,
) -> Option<Vec<u8>> {
    const MAX_ATTEMPTS: u32 = 5;
    let mut last_err = String::new();
    for attempt in 0..MAX_ATTEMPTS {
        if shutdown.load(Ordering::Relaxed) {
            return None;
        }
        match client.get(url).timeout(Duration::from_secs(20)).send().await {
            Ok(resp) => {
                let code = resp.status().as_u16();
                if code == 429 || code == 403 {
                    if is_ip_healthy(client, heartbeat_url).await {
                        eprintln!("  [PAGE_ERR] {url} -> HTTP {code} (asset denied/missing)");
                        return None;
                    }
                    eprintln!("[CRITICAL ALERT] CloudFront rate limit HTTP {code} on {url}; halting cleanly.");
                    shutdown.store(true, Ordering::SeqCst);
                    return None;
                }
                if code == 404 {
                    eprintln!("  [PAGE_ERR] {url} -> HTTP 404 (not found on CloudFront)");
                    return None;
                }
                if code == 200 {
                    match resp.bytes().await {
                        Ok(bytes) if !bytes.is_empty() => return Some(bytes.to_vec()),
                        Ok(_) => last_err = "empty 200 body".to_string(),
                        Err(e) => last_err = format!("body read error: {e}"),
                    }
                } else {
                    last_err = format!("HTTP {code}");
                }
            }
            Err(e) => {
                last_err = format!("request error: {e}");
            }
        }
        if attempt + 1 < MAX_ATTEMPTS {
            let backoff_ms = 400u64 << attempt;
            tokio::time::sleep(Duration::from_millis(backoff_ms)).await;
        }
    }
    eprintln!("  [PAGE_ERR] {url} failed after {MAX_ATTEMPTS} attempts ({last_err})");
    None
}

async fn process_single_book(
    client: Arc<reqwest::Client>,
    collection: CollectionKind,
    meta: BookMeta,
    output_dir: PathBuf,
    workers: usize,
    shutdown: Arc<AtomicBool>,
) -> Result<(String, usize, f64), String> {
    let filename = build_filename_for(collection, &meta);
    let out_path = output_dir.join(&filename);
    if out_path.exists()
        && let Ok(md) = std::fs::metadata(&out_path)
        && md.len() > 1000
    {
        return Ok((filename, 0, 0.0));
    }

    let page_urls = fetch_book_manifest(&client, collection, &meta.id, &shutdown).await;
    if page_urls.is_empty() {
        return Err("NO_MANIFEST".to_string());
    }

    let total_pages = page_urls.len();
    println!("  [STREAMING] [{}] {} ({} pages)", meta.id, filename, total_pages);

    let t0 = Instant::now();
    let sem = Arc::new(Semaphore::new(workers.max(1)));
    let mut set = JoinSet::new();
    let hb = collection.heartbeat_url();
    for (idx, url) in page_urls.into_iter().enumerate() {
        let permit = sem.clone().acquire_owned().await.map_err(|e| e.to_string())?;
        let c = client.clone();
        let sd = shutdown.clone();
        set.spawn(async move {
            let _p = permit;
            let data = download_page_image(&c, &url, hb, &sd).await;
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
    let author = if !meta.author.trim().is_empty() {
        Some(meta.author.clone())
    } else if collection != CollectionKind::Books {
        Some("Roja Muthiah Research Library".to_string())
    } else {
        None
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

fn build_description(collection: CollectionKind, order_index: usize, meta: &BookMeta) -> String {
    let mut parts = vec![
        "Digitized from the Roja Muthiah Research Library (RMRL) digital archive (https://rmrl.in).".to_string(),
    ];
    if collection == CollectionKind::Periodicals && !meta.title.is_empty() {
        parts.push(format!("Periodical: {}.", meta.title));
    }
    parts.push(format!("Catalog ID: {}.", meta.id));
    if order_index > 0 {
        parts.push(format!("Archive Order: #{order_index:06}."));
    }
    if !meta.acc_no.is_empty() {
        parts.push(format!("Shelf Mark: {}.", meta.acc_no));
    }
    if !meta.place.is_empty() {
        parts.push(format!("Place: {}.", meta.place));
    }
    if !meta.publisher.is_empty() {
        parts.push(format!("Publisher: {}.", meta.publisher));
    }
    if !meta.volume.is_empty() {
        parts.push(format!("Volume: {}.", meta.volume));
    }
    if !meta.date_display.is_empty() {
        let date_label = if collection == CollectionKind::Periodicals {
            "Issue Date"
        } else {
            "Session Date"
        };
        parts.push(format!("{date_label}: {}.", meta.date_display));
    }
    if !meta.pages_spec.is_empty() {
        let label = match collection {
            CollectionKind::MadrasAssemblyDebates | CollectionKind::Periodicals => "Pages",
            _ => "Physical",
        };
        let clean_spec = meta.pages_spec.trim().trim_end_matches('.');
        parts.push(format!("{label}: {clean_spec}."));
    }
    if !meta.year.is_empty() {
        parts.push(format!("Publication Year: {}.", meta.year));
    }
    format!(
        "{}<br>Scraped from rmrl.in HTML flipbooks to pdf by <a href=\"https://github.com/KalvettuByte\">KalvettuByte</a>.",
        parts.join(" ")
    )
}

fn build_manifest_entries(collection: CollectionKind, state: &DownloadState) -> Vec<ManifestEntry> {
    let mut out = Vec::new();
    let tag = collection.collection_tag().unwrap_or("rmrl-books");
    for (id, entry) in &state.completed_books {
        let order_index = entry.order_index.unwrap_or(0);
        let ia_identifier = if !entry.ia_identifier.is_empty() {
            entry.ia_identifier.clone()
        } else if collection == CollectionKind::Periodicals && order_index > 0 {
            build_periodical_ia_identifier(
                order_index,
                &entry.periodical_en,
                &entry.volume,
                &entry.date_display,
            )
        } else if order_index > 0 {
            collection
                .ia_identifier(order_index)
                .unwrap_or_else(|| format!("rmrl_{id}"))
        } else {
            format!("rmrl_{id}")
        };

        let meta_tmp = BookMeta {
            id: id.clone(),
            title: entry.title_tam.clone(),
            author: entry.author_tam.clone(),
            year: entry.year.clone(),
            date_iso: entry.date_iso.clone(),
            date_display: entry.date_display.clone(),
            volume: entry.volume.clone(),
            pages_spec: entry.pages_spec.clone(),
            acc_no: entry.acc_no.clone(),
            place: entry.place.clone(),
            publisher: entry.publisher.clone(),
            subjects: entry.subjects.clone(),
            periodical_ta: entry.periodical_ta.clone(),
            periodical_en: entry.periodical_en.clone(),
        };

        let title = match collection {
            CollectionKind::MadrasAssemblyDebates => {
                let mut t = entry.title_tam.clone();
                if !entry.volume.is_empty() {
                    t.push_str(&format!(" - {}", entry.volume));
                }
                if !entry.date_display.is_empty() {
                    t.push_str(&format!(" ({})", entry.date_display));
                }
                t
            }
            CollectionKind::Periodicals => build_periodical_display_title(&meta_tmp),
            _ => entry.title_tam.clone(),
        };

        let (creator, language, base_subjects): (String, serde_json::Value, Vec<&str>) = match collection {
            CollectionKind::Books => (
                if entry.author_tam.is_empty() {
                    "Unknown".to_string()
                } else {
                    entry.author_tam.clone()
                },
                serde_json::json!("tam"),
                vec!["Tamil literature", "RMRL", "Roja Muthiah Research Library", "Tamil books"],
            ),
            CollectionKind::ColonialRecords => (
                "Roja Muthiah Research Library".to_string(),
                serde_json::json!(["eng", "tam"]),
                vec![
                    "rmrl-publication-colonial-record",
                    "RMRL",
                    "Roja Muthiah Research Library",
                    "Colonial Records",
                    "Official publications",
                ],
            ),
            CollectionKind::MadrasAssemblyDebates => (
                "Roja Muthiah Research Library".to_string(),
                serde_json::json!(["eng", "tam"]),
                vec![
                    "rmrl-publication-madras-assembly",
                    "RMRL",
                    "Roja Muthiah Research Library",
                    "Madras Legislative Assembly Debates",
                    "Official publications",
                ],
            ),
            CollectionKind::Periodicals => (
                "Roja Muthiah Research Library".to_string(),
                serde_json::json!(["tam", "eng"]),
                vec![
                    "rmrl-periodical",
                    "RMRL",
                    "Roja Muthiah Research Library",
                    "Tamil Periodicals",
                ],
            ),
        };

        let mut all_subjects: Vec<String> = base_subjects.into_iter().map(str::to_string).collect();
        for s in &entry.subjects {
            if !all_subjects.iter().any(|x| x == s) {
                all_subjects.push(s.clone());
            }
        }

        let publisher = if entry.publisher.is_empty() {
            "Roja Muthiah Research Library (RMRL)".to_string()
        } else {
            entry.publisher.clone()
        };
        let date = if !entry.date_iso.is_empty() {
            entry.date_iso.clone()
        } else {
            entry.year.clone()
        };

        out.push(ManifestEntry {
            order_index,
            rmrl_id: id.clone(),
            ia_identifier,
            collection_tag: tag.to_string(),
            filename: entry.filename.clone(),
            ia_key: make_safe_s3_key(&entry.filename, 200),
            title,
            creator,
            date,
            year: entry.year.clone(),
            language,
            publisher,
            location: entry.place.clone(),
            call_number: entry.acc_no.clone(),
            subject: all_subjects.join("; "),
            description: build_description(collection, order_index, &meta_tmp),
        });
    }
    out.sort_by(|a, b| {
        a.order_index
            .cmp(&b.order_index)
            .then_with(|| a.rmrl_id.cmp(&b.rmrl_id))
    });
    out
}

async fn load_or_build_catalog_index(
    client: &reqwest::Client,
    collection: CollectionKind,
    index_path: &Path,
    scan_end_page: u32,
    shutdown: &AtomicBool,
) -> Vec<CatalogIndexEntry> {
    if let Ok(bytes) = std::fs::read(index_path)
        && let Ok(existing) = serde_json::from_slice::<Vec<CatalogIndexEntry>>(&bytes)
        && !existing.is_empty()
    {
        println!(
            "  [INDEX] Loaded {} catalog entries from {}",
            existing.len(),
            index_path.display()
        );
        return existing;
    }

    let mut seen = HashSet::new();
    let mut entries = Vec::new();
    if collection == CollectionKind::Periodicals {
        println!("  [INDEX] Fetching periodicals list from https://rmrl.in/en/dl/periodicals ...");
        let index_html = match client.get("https://rmrl.in/en/dl/periodicals").send().await {
            Ok(resp) if resp.status().as_u16() == 200 => resp.text().await.unwrap_or_default(),
            Ok(resp) => {
                eprintln!("  [WARN] Periodicals index HTTP {}", resp.status().as_u16());
                String::new()
            }
            Err(e) => {
                eprintln!("  [WARN] Periodicals index error: {e}");
                String::new()
            }
        };
        let titles = parse_periodicals_index_html(&index_html);
        println!("  [INDEX] Found {} periodicals; fetching issue manifests...", titles.len());
        for (idx, tamil_title) in titles.iter().enumerate() {
            if shutdown.load(Ordering::Relaxed) {
                break;
            }
            let encoded: String = tamil_title
                .as_bytes()
                .iter()
                .map(|b| format!("%{b:02X}"))
                .collect();
            let url = format!("https://rmrl.in/en/dl/periodicals/periodical?title={encoded}");
            let mut rsc_text = String::new();
            for attempt in 0..4 {
                if shutdown.load(Ordering::Relaxed) {
                    break;
                }
                match client.get(&url).header("RSC", "1").send().await {
                    Ok(resp) if resp.status().as_u16() == 200 => {
                        rsc_text = resp.text().await.unwrap_or_default();
                        break;
                    }
                    Ok(resp) if resp.status().as_u16() == 429 || resp.status().as_u16() == 403 => {
                        eprintln!("[CRITICAL ALERT] HTTP {} on periodical {}; halting cleanly.", resp.status().as_u16(), idx + 1);
                        shutdown.store(true, Ordering::SeqCst);
                        break;
                    }
                    _ => {
                        tokio::time::sleep(Duration::from_secs(1 + attempt)).await;
                    }
                }
            }
            let issues = parse_periodical_issues_rsc(&rsc_text);
            println!("    [{:02}/{}] {} -> {} issues", idx + 1, titles.len(), tamil_title, issues.len());
            for meta in issues {
                if seen.insert(meta.id.clone()) {
                    entries.push(CatalogIndexEntry {
                        order_index: entries.len() + 1,
                        page: 1,
                        meta,
                    });
                }
            }
        }
    } else {
        println!("  [INDEX] Crawling pages 1..={scan_end_page} to lock sequential order_index (000001..N)...");
        for page in 1..=scan_end_page {
            if shutdown.load(Ordering::Relaxed) {
                break;
            }
            let items = fetch_catalog_page(client, collection, page, shutdown).await;
            if items.is_empty() {
                continue;
            }
            for meta in items {
                if seen.insert(meta.id.clone()) {
                    entries.push(CatalogIndexEntry {
                        order_index: entries.len() + 1,
                        page,
                        meta,
                    });
                }
            }
        }
    }
    if !entries.is_empty()
        && !shutdown.load(Ordering::Relaxed)
        && let Err(e) = save_json_atomic(index_path, &entries)
    {
        eprintln!("  [WARN] Failed saving catalog index {}: {e}", index_path.display());
    }
    println!("  [INDEX] Locked {} items into {}", entries.len(), index_path.display());
    entries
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
    let end_page = args.end_page.unwrap_or_else(|| args.collection.default_end_page());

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
    println!(
        "  RMRL RUST CONCURRENT ARCHIVER ({:?}) | ZERO-LOSS LOSSLESS PDF",
        args.collection
    );
    println!(
        "  Pages: {}..={} | Output: {} | Books: {} | ImgWorkers: {}",
        start_page,
        end_page,
        args.output_dir.display(),
        args.book_concurrency,
        args.workers
    );
    println!("==========================================================================================");

    let book_sem = Arc::new(Semaphore::new(args.book_concurrency.max(1)));
    let mut book_tasks = JoinSet::new();
    let mut submitted_new = 0usize;

    let queue: Vec<(u32, Option<usize>, BookMeta)> = if args.collection == CollectionKind::Books {
        Vec::new()
    } else {
        let index_path = args.index_file.clone().unwrap_or_else(|| {
            args.state_file
                .parent()
                .filter(|p| !p.as_os_str().is_empty())
                .unwrap_or_else(|| Path::new("."))
                .join("catalog_index.json")
        });
        let full_end = args.collection.default_end_page().max(end_page);
        let indexed =
            load_or_build_catalog_index(&client, args.collection, &index_path, full_end, &shutdown)
                .await;
        indexed
            .into_iter()
            .filter(|e| e.page >= start_page && e.page <= end_page)
            .map(|e| (e.page, Some(e.order_index), e.meta))
            .collect()
    };

    if args.collection == CollectionKind::Books {
        'outer: for page in start_page..=end_page {
            if shutdown.load(Ordering::Relaxed) {
                break;
            }
            println!("\n>>> SCANNING CATALOG PAGE {} OF {} <<<", page, end_page);
            let books = fetch_catalog_page(&client, args.collection, page, &shutdown).await;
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
                submitted_new += 1;
                spawn_book_task(
                    &mut book_tasks,
                    &book_sem,
                    &client,
                    args.collection,
                    page,
                    None,
                    book,
                    &args.output_dir,
                    &args.state_file,
                    args.manifest_file.as_ref(),
                    args.workers,
                    args.delay,
                    &shutdown,
                    &state,
                    &existing_on_disk,
                    &in_flight,
                    &archived_count,
                )
                .await;
            }
        }
    } else {
        for (page, order_index, book) in queue {
            if shutdown.load(Ordering::Relaxed) {
                break;
            }
            if let Some(lim) = args.limit
                && submitted_new >= lim
            {
                break;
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
            submitted_new += 1;
            spawn_book_task(
                &mut book_tasks,
                &book_sem,
                &client,
                args.collection,
                page,
                order_index,
                book,
                &args.output_dir,
                &args.state_file,
                args.manifest_file.as_ref(),
                args.workers,
                args.delay,
                &shutdown,
                &state,
                &existing_on_disk,
                &in_flight,
                &archived_count,
            )
            .await;
        }
    }

    while book_tasks.join_next().await.is_some() {}
    let final_state = state.lock().await;
    if let Err(e) = save_json_atomic(&args.state_file, &*final_state) {
        eprintln!("[WARN] Final state flush failed: {e}");
    }
    if let Some(mpath) = &args.manifest_file {
        let entries = build_manifest_entries(args.collection, &final_state);
        if let Err(e) = save_json_atomic(mpath, &entries) {
            eprintln!("[WARN] Final manifest write failed: {e}");
        } else {
            println!("Manifest saved: {} ({} entries)", mpath.display(), entries.len());
        }
    }
    println!(
        "\nDone. Newly archived: {} | Total tracked: {} | Output: {}",
        archived_count.load(Ordering::Relaxed),
        final_state.completed_books.len(),
        args.output_dir.display()
    );
}

#[allow(clippy::too_many_arguments)]
async fn spawn_book_task(
    book_tasks: &mut JoinSet<()>,
    book_sem: &Arc<Semaphore>,
    client: &Arc<reqwest::Client>,
    collection: CollectionKind,
    page: u32,
    order_index: Option<usize>,
    book: BookMeta,
    output_dir: &Path,
    state_file: &Path,
    manifest_file: Option<&PathBuf>,
    img_workers: usize,
    delay_sec: f64,
    shutdown: &Arc<AtomicBool>,
    state: &Arc<Mutex<DownloadState>>,
    existing_on_disk: &Arc<Mutex<std::collections::HashMap<String, String>>>,
    in_flight: &Arc<Mutex<HashSet<String>>>,
    archived_count: &Arc<AtomicUsize>,
) {
    let permit = book_sem.clone().acquire_owned().await.unwrap();
    let c = client.clone();
    let out_dir = output_dir.to_path_buf();
    let sd = shutdown.clone();
    let st_arc = state.clone();
    let state_path = state_file.to_path_buf();
    let manifest_path = manifest_file.cloned();
    let disk_arc = existing_on_disk.clone();
    let inf_arc = in_flight.clone();
    let cnt_arc = archived_count.clone();

    book_tasks.spawn(async move {
        let _p = permit;
        let res = process_single_book(c, collection, book.clone(), out_dir.clone(), img_workers, sd).await;
        inf_arc.lock().await.remove(&book.id);

        match res {
            Ok((filename, pages, rate)) if pages > 0 => {
                let sz = std::fs::metadata(out_dir.join(&filename)).map(|m| m.len()).unwrap_or(0);
                disk_arc.lock().await.insert(book.id.clone(), filename.clone());
                let mut st = st_arc.lock().await;
                st.current_page = page;
                let ia_identifier = order_index
                    .and_then(|idx| {
                        if collection == CollectionKind::Periodicals {
                            Some(build_periodical_ia_identifier(
                                idx,
                                &book.periodical_en,
                                &book.volume,
                                &book.date_display,
                            ))
                        } else {
                            collection.ia_identifier(idx)
                        }
                    })
                    .unwrap_or_default();
                let collection_tag = collection.collection_tag().unwrap_or("").to_string();
                st.completed_books.insert(
                    book.id.clone(),
                    CompletedEntry {
                        title_tam: book.title,
                        author_tam: book.author,
                        year: book.year,
                        filename: filename.clone(),
                        size: sz,
                        order_index,
                        ia_identifier: ia_identifier.clone(),
                        collection_tag,
                        date_iso: book.date_iso,
                        date_display: book.date_display,
                        volume: book.volume,
                        pages_spec: book.pages_spec,
                        acc_no: book.acc_no,
                        place: book.place,
                        publisher: book.publisher,
                        subjects: book.subjects,
                        periodical_ta: book.periodical_ta,
                        periodical_en: book.periodical_en,
                    },
                );
                st.total_bytes = st.completed_books.values().map(|e| e.size).sum();
                if let Err(e) = save_json_atomic(&state_path, &*st) {
                    eprintln!("  [WARN] Failed saving state: {e}");
                }
                if let Some(mpath) = &manifest_path {
                    let entries = build_manifest_entries(collection, &st);
                    if let Err(e) = save_json_atomic(mpath, &entries) {
                        eprintln!("  [WARN] Failed saving manifest: {e}");
                    }
                }
                let done_n = cnt_arc.fetch_add(1, Ordering::Relaxed) + 1;
                let ia_suffix = if ia_identifier.is_empty() {
                    String::new()
                } else {
                    format!(" | IA: {ia_identifier}")
                };
                println!(
                    "  [OK SAVED] [{}] {} ({:.2} MB, {}p [{:.1}p/s]){} | Session: {}",
                    book.id,
                    filename,
                    (sz as f64) / (1024.0 * 1024.0),
                    pages,
                    rate,
                    ia_suffix,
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
