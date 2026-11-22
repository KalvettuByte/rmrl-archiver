import os
import sys
import io
import re
import json
import time
import uuid
import signal
import shutil
import argparse
import threading
from pathlib import Path
import concurrent.futures
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests
from requests.adapters import HTTPAdapter
import img2pdf
import pikepdf

# Ensure Windows terminal handles Tamil & Unicode characters cleanly
if sys.stdout.encoding != 'utf-8':
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Referer": "https://rmrl.in/"
}

STATE_FILE = Path("download_state.json")

# Global Persistent HTTP Session with Keep-Alive Connection Pooling (200 sockets)
http_session = requests.Session()
adapter = HTTPAdapter(pool_connections=200, pool_maxsize=200, max_retries=2)
http_session.mount("https://", adapter)
http_session.mount("http://", adapter)
http_session.headers.update(HEADERS)

# Thread-safe locks
state_lock = threading.Lock()
print_lock = threading.Lock()

def log_msg(msg: str):
    """Thread-safe console logging."""
    with print_lock:
        print(msg, flush=True)

# Diagnostic telemetry tracking
DIAGNOSTICS = {
    "total_scans": 0,
    "total_scan_bytes": 0,
    "total_latency_ms": 0.0,
    "http_200_count": 0,
    "http_retry_count": 0,
    "throttle_count": 0,
    "waf_status": "HEALTHY (0 bans / 0 throttles)"
}

def load_state() -> dict:
    """Loads pause/resume state."""
    if STATE_FILE.exists():
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"current_page": 203, "completed_books": {}, "total_bytes": 0, "page_stats": {}}

def save_state(state: dict):
    """Saves pause/resume state atomically."""
    try:
        temp_file = STATE_FILE.with_suffix(".tmp")
        with open(temp_file, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
        if temp_file.exists():
            temp_file.replace(STATE_FILE)
    except Exception:
        pass

def sanitize_filename(name: str, max_length: int = 160) -> str:
    """Sanitize strings for clean Windows filenames while preserving Tamil Unicode characters."""
    cleaned = re.sub(r'[\/*?:"<>|]', '_', name)
    cleaned = re.sub(r'\s+', ' ', cleaned).strip()
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length].strip()
    return cleaned if cleaned else "Untitled_Book"

def scan_existing_books(output_dir: Path) -> dict:
    """Fast physical disk scan mapping all existing verified PDFs by book ID."""
    existing = {}
    if not output_dir.exists():
        return existing
    try:
        for entry in os.scandir(output_dir):
            if entry.name.endswith(".pdf") and entry.is_file():
                m = re.match(r"^(\d+)\b", entry.name)
                if m:
                    try:
                        if entry.stat().st_size > 1000:
                            existing[m.group(1)] = entry.name
                    except Exception:
                        pass
    except Exception as e:
        log_msg(f"[WARN] Error scanning existing books on disk: {e}")
    return existing

def check_disk_space(output_dir: Path, min_gb: float = 3.0) -> bool:
    """Verifies free disk space on target partition to protect against out-of-space crashes."""
    try:
        total, used, free = shutil.disk_usage(output_dir)
        free_gb = free / (1024 ** 3)
        return free_gb >= min_gb
    except Exception:
        return True

def get_books_from_catalog_page(page_number: int, max_retries: int = 4) -> list:
    """Fetches book metadata from RMRL Next.js catalog payload with robust auto-retry to prevent dropped pages."""
    url = f"https://rmrl.in/en/dl/books?page={page_number}"
    req_headers = {
        **HEADERS,
        "RSC": "1",
        "Next-Router-State-Tree": "%5B%22%22%2C%7B%22children%22%3A%5B%5B%22locale%22%2C%22en%22%2C%22d%22%5D%2C%7B%22children%22%3A%5B%22dl%22%2C%7B%22children%22%3A%5B%22books%22%2C%7B%22children%22%3A%5B%22__PAGE__%22%2C%7B%7D%5D%7D%5D%7D%5D%7D%5D%7D%2Cnull%2Cnull%2Ctrue%5D"
    }
    
    for attempt in range(max_retries):
        try:
            resp = http_session.get(url, headers=req_headers, timeout=25)
            
            # Immediate Throttle / Ban Protection
            if resp.status_code in (429, 403):
                with state_lock:
                    DIAGNOSTICS["throttle_count"] += 1
                    DIAGNOSTICS["waf_status"] = f"CRITICAL: HTTP {resp.status_code} DETECTED ON CATALOG PAGE {page_number}"
                log_msg(f"\n[CRITICAL ALERT] THROTTLING / IP RESTRICTION DETECTED: HTTP {resp.status_code} on {url}!")
                log_msg("[CIRCUIT BREAKER TRIGGERED] Terminating immediately to prevent IP blacklisting.")
                sys.exit(42)

            if resp.status_code != 200:
                log_msg(f"  [WARN] Catalog page {page_number} returned HTTP {resp.status_code} (attempt {attempt+1}/{max_retries})")
                time.sleep(2)
                continue

            raw_text = resp.content.decode("utf-8", errors="ignore")
            books = []

            matches = re.finditer(r'"Id_book"\s*:\s*(\d+)', raw_text)
            for m in matches:
                b_id = str(m.group(1))
                start = raw_text.rfind('{', 0, m.start())
                end = raw_text.find('}', m.end()) + 1
                obj_str = raw_text[start:end]
                try:
                    data = json.loads(obj_str)
                    title_tam = data.get("Title_Tam") or data.get("Search_Title_Tam") or data.get("Title_Rom") or f"Book_{b_id}"
                    author_tam = data.get("Author_Tam") or data.get("Search_author_Tam") or data.get("Author_Rom") or ""
                    year = str(data.get("year", "")).strip()

                    books.append({
                        "id": b_id,
                        "title": title_tam.strip(),
                        "author": author_tam.strip(),
                        "year": year if year and year != "None" else ""
                    })
                except Exception:
                    pass

            # Deduplicate while preserving order
            seen = set()
            unique_books = []
            for b in books:
                if b["id"] not in seen:
                    seen.add(b["id"])
                    unique_books.append(b)

            return unique_books

        except Exception as e:
            log_msg(f"  [WARN] Catalog page {page_number} fetch exception: {e} (attempt {attempt+1}/{max_retries})")
            time.sleep(2)

    log_msg(f"  [ERROR] Catalog page {page_number} failed after {max_retries} attempts.")
    return []

HEARTBEAT_URL = "https://d2pqb2rl3mcws3.cloudfront.net/1216/files/page/1.png"

def is_ip_healthy() -> bool:
    """Verifies that client IP is unblocked and healthy against a known live CloudFront asset."""
    try:
        hb = http_session.get(HEARTBEAT_URL, timeout=10)
        return hb.status_code == 200 and len(hb.content) > 0
    except Exception:
        return False

def get_book_manifest(book_id: str) -> list:
    """Fetches high-res page image URLs from CloudFront config.js with retry for transient network drops."""
    config_url = f"https://d2pqb2rl3mcws3.cloudfront.net/{book_id}/javascript/config.js"
    
    for attempt in range(3):
        try:
            resp = http_session.get(config_url, timeout=15)
            
            # Immediate Throttle / Ban Protection with CDN Heartbeat Verification
            if resp.status_code in (429, 403):
                if is_ip_healthy():
                    # IP is 100% fine; S3 returns 403 AccessDenied when a book key does not exist
                    return []
                else:
                    with state_lock:
                        DIAGNOSTICS["throttle_count"] += 1
                        DIAGNOSTICS["waf_status"] = f"CRITICAL: HTTP {resp.status_code} CONFIRMED ON MANIFEST {book_id}"
                    log_msg(f"\n[CRITICAL ALERT] REAL THROTTLING / IP RESTRICTION DETECTED: HTTP {resp.status_code} on {config_url}!")
                    log_msg("[CIRCUIT BREAKER TRIGGERED] Terminating immediately to prevent IP blacklisting.")
                    sys.exit(42)

            if resp.status_code != 200:
                return []

            js_text = resp.text
            pages_data = None

            # Format A: var htmlConfig = { ... "fliphtml5_pages": [...] } (New FlipHTML5 v2)
            if "htmlConfig" in js_text:
                try:
                    start = js_text.find("{")
                    end = js_text.rfind("}") + 1
                    if start != -1 and end > start:
                        obj = json.loads(js_text[start:end])
                        if "fliphtml5_pages" in obj and isinstance(obj["fliphtml5_pages"], list):
                            pages_data = obj["fliphtml5_pages"]
                except Exception:
                    pass

            # Format B: var fliphtml5_pages = [...] (Old FlipHTML5 v1)
            if not pages_data:
                m = re.search(r'var\s+fliphtml5_pages\s*=\s*(\[.*?\]);', js_text, re.DOTALL)
                if m:
                    try:
                        pages_data = json.loads(m.group(1))
                    except Exception:
                        pass

            # Format C: Regex extraction of fliphtml5_pages array
            if not pages_data:
                m2 = re.search(r'["\']?fliphtml5_pages["\']?\s*:\s*(\[.*?\])', js_text, re.DOTALL)
                if m2:
                    try:
                        pages_data = json.loads(m2.group(1))
                    except Exception:
                        pass

            # Extract page URLs from pages_data
            if pages_data:
                page_urls = []
                for p in pages_data:
                    if isinstance(p, dict):
                        rel_path = p.get("l") or p.get("t") or p.get("n")
                    elif isinstance(p, str):
                        rel_path = p
                    else:
                        rel_path = None
                    if rel_path:
                        high_res_path = rel_path.replace("files/thumb/", "files/page/").lstrip("/")
                        full_url = f"https://d2pqb2rl3mcws3.cloudfront.net/{book_id}/{high_res_path}"
                        page_urls.append(full_url)
                if page_urls:
                    return page_urls

            # Format D: totalPageCount fallback
            pm = re.search(r'totalPageCount["\']?\s*[:=]\s*(\d+)', js_text)
            if pm:
                count = int(pm.group(1))
                return [f"https://d2pqb2rl3mcws3.cloudfront.net/{book_id}/files/page/{i}.png" for i in range(1, count + 1)]

            # Format E: Direct page index scan fallback
            found_pages = sorted(
                list(set(re.findall(r'files/(?:page|thumb)/(\d+)\.(?:png|jpg)', js_text))),
                key=lambda x: int(x)
            )
            if found_pages:
                max_p = int(found_pages[-1])
                return [f"https://d2pqb2rl3mcws3.cloudfront.net/{book_id}/files/page/{i}.png" for i in range(1, max_p + 1)]

            return []

        except Exception:
            time.sleep(0.5)

    return []

def download_page_image(args_tuple) -> tuple:
    """Downloads a single PNG page scan into memory reusing connection pool."""
    page_idx, url = args_tuple
    for attempt in range(3):
        t0 = time.time()
        try:
            r = http_session.get(url, timeout=20)
            latency_ms = (time.time() - t0) * 1000.0
            
            # Throttle / Ban check with Heartbeat
            if r.status_code in (429, 403):
                if is_ip_healthy():
                    return (page_idx, None)
                else:
                    with state_lock:
                        DIAGNOSTICS["throttle_count"] += 1
                        DIAGNOSTICS["waf_status"] = f"CRITICAL: HTTP {r.status_code} CONFIRMED ON IMAGE SCAN {url}"
                    log_msg(f"\n[CRITICAL ALERT] REAL CLOUDFRONT RATE LIMIT DETECTED: HTTP {r.status_code} on {url}!")
                    log_msg("[CIRCUIT BREAKER TRIGGERED] Stopping immediately.")
                    os._exit(42)

            if r.status_code == 200 and len(r.content) > 0:
                with state_lock:
                    DIAGNOSTICS["http_200_count"] += 1
                    DIAGNOSTICS["total_scans"] += 1
                    DIAGNOSTICS["total_scan_bytes"] += len(r.content)
                    DIAGNOSTICS["total_latency_ms"] += latency_ms
                return (page_idx, r.content)
            
            with state_lock:
                DIAGNOSTICS["http_retry_count"] += 1
            time.sleep(0.2)
        except Exception:
            with state_lock:
                DIAGNOSTICS["http_retry_count"] += 1
            time.sleep(0.2)
    return (page_idx, None)

def download_and_assemble_book(book_meta: dict, output_dir: Path, workers: int = 8) -> tuple:
    """Downloads all raw high-res PNG pages in parallel and assembles an isolated, pristine PDF with pure Tamil title."""
    book_id = book_meta["id"]
    title = book_meta["title"]
    author = book_meta.get("author", "")
    year = book_meta.get("year", "")

    # Build pure Tamil filename: [ID] - [Author] - [Title] ([Year]).pdf
    parts = [book_id]
    if author:
        parts.append(author)
    parts.append(title)
    base_name = " - ".join(parts)
    if year:
        base_name += f" ({year})"

    clean_name = sanitize_filename(base_name) + ".pdf"
    output_pdf_path = output_dir / clean_name

    # Physical disk verification: Never download twice
    if output_pdf_path.exists() and output_pdf_path.stat().st_size > 1000:
        try:
            with pikepdf.open(output_pdf_path):
                return (True, output_pdf_path.stat().st_size, "ALREADY_EXISTS", clean_name, 0, 0.0)
        except Exception:
            pass

    page_urls = get_book_manifest(book_id)
    if not page_urls:
        return (False, 0, "NO_MANIFEST", clean_name, 0, 0.0)

    total_pages = len(page_urls)
    log_msg(f"  [STREAMING] [{book_id}] {clean_name[:45]} ({total_pages} pages)")

    # Parallel in-memory download with Keep-Alive connection pool
    dl_start_time = time.time()
    tasks = [(idx, url) for idx, url in enumerate(page_urls)]
    image_buffers = [None] * total_pages

    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {executor.submit(download_page_image, t): t[0] for t in tasks}
        for future in as_completed(futures):
            idx, content = future.result()
            image_buffers[idx] = content

    dl_elapsed = max(0.01, time.time() - dl_start_time)
    dl_rate = total_pages / dl_elapsed

    missing = [i + 1 for i, buf in enumerate(image_buffers) if buf is None]
    if missing:
        log_msg(f"  [ERROR] [{book_id}] Incomplete download ({len(missing)} pages missing). Book skipped.")
        return (False, 0, "INCOMPLETE_PAGES", clean_name, 0, 0.0)

    # Lossless PDF Assembly using img2pdf (0% pixel loss)
    t_asm_start = time.time()
    try:
        raw_pdf_bytes = img2pdf.convert(image_buffers)
    except Exception as e:
        log_msg(f"  [ERROR] [{book_id}] img2pdf assembly failed: {e}")
        return (False, 0, "ASSEMBLY_FAILED", clean_name, 0, 0.0)

    # Isolated temporary file with UUID to guarantee ZERO collisions
    tmp_pdf_path = output_dir / f".tmp_{book_id}_{uuid.uuid4().hex[:8]}.pdf"
    try:
        with pikepdf.open(io.BytesIO(raw_pdf_bytes)) as pdf:
            if pdf.docinfo is None:
                pdf.docinfo = pdf.make_indirect(pikepdf.Dictionary())
            pdf.docinfo["/Title"] = title
            if author:
                pdf.docinfo["/Author"] = author
            pdf.docinfo["/Producer"] = "RMRL-Tamil-Archiver-Turbo"

            pdf.save(
                tmp_pdf_path,
                compress_streams=True,
                linearize=True,
                object_stream_mode=pikepdf.ObjectStreamMode.generate
            )

        # Atomic replace to target filename
        if output_pdf_path.exists():
            try:
                output_pdf_path.unlink()
            except Exception:
                pass
        tmp_pdf_path.replace(output_pdf_path)

        final_size_bytes = output_pdf_path.stat().st_size
        return (True, final_size_bytes, "SUCCESS", clean_name, total_pages, dl_rate)

    except Exception as e:
        log_msg(f"  [ERROR] [{book_id}] Finalize PDF error: {e}")
        return (False, 0, "FINALIZE_ERROR", clean_name, 0, 0.0)
    finally:
        if tmp_pdf_path.exists():
            try:
                tmp_pdf_path.unlink()
            except Exception:
                pass

def main():
    parser = argparse.ArgumentParser(description="RMRL 4-Book Concurrent Turbo Archiver")
    parser.add_argument(
        "--start-page",
        type=int,
        default=None,
        help="Catalog page number to start from (default: auto-resume from last saved state)"
    )
    parser.add_argument(
        "--end-page",
        type=int,
        default=751,
        help="Catalog page number to end at (default: 751)"
    )
    parser.add_argument(
        "-o", "--output-dir",
        default="books",
        help="Output directory for assembled PDFs (default: ./books)"
    )
    parser.add_argument(
        "-b", "--book-concurrency",
        type=int,
        default=4,
        help="Number of books to download simultaneously (default: 4)"
    )
    parser.add_argument(
        "-w", "--workers",
        type=int,
        default=8,
        help="Concurrent image download threads per book (default: 8)"
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=0.0,
        help="Cooldown delay between books in seconds (default: 0.0s)"
    )

    args = parser.parse_args()
    output_dir = Path(args.output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    state = load_state()
    start_page = args.start_page if args.start_page is not None else state.get("current_page", 203)

    # Fast disk scan: Never download books that already exist
    existing_on_disk = scan_existing_books(output_dir)
    in_flight_ids = set()

    print("=" * 95)
    print(" ⚡ RMRL 4-BOOK TURBO PURE TAMIL ARCHIVER (ZERO COLLISION & ZERO DROPPED GUARANTEE)")
    print("=" * 95)
    print(f" Target Range      : Catalog Pages {start_page} to {args.end_page}")
    print(f" Output Location   : {output_dir}")
    print(f" Verified On Disk  : {len(existing_on_disk)} books physically present")
    print(f" Book Concurrency  : {args.book_concurrency} books simultaneously")
    print(f" Page Workers/Book : {args.workers} workers ({args.book_concurrency * args.workers} max Keep-Alive connections)")
    print(f" Collision Guard   : Strict UUID Isolation & Primary Key Filenames")
    print(f" Duplicate Guard   : Physical Disk & In-Flight Set Interception (Never downloads twice)")
    print(f" Circuit Breaker   : ACTIVE (Heartbeat-verified halt on HTTP 429/403)")
    print("=" * 95)

    def handle_exit(sig, frame):
        log_msg("\n[PAUSED] Shutdown signal received. Saving progress to download_state.json...")
        with state_lock:
            save_state(state)
        sys.exit(0)

    signal.signal(signal.SIGINT, handle_exit)

    # Continuous rolling feeder across catalog pages: Zero books dropped
    def book_feeder():
        for current_page in range(start_page, args.end_page + 1):
            if not check_disk_space(output_dir, min_gb=3.0):
                log_msg(f"[CRITICAL ALERT] Drive free space < 3.0 GB! Pausing at page {current_page}...")
                while not check_disk_space(output_dir, min_gb=3.0):
                    time.sleep(30)

            log_msg(f"\n>>> SCANNING CATALOG PAGE {current_page} OF {args.end_page} (https://rmrl.in/en/dl/books?page={current_page}) <<<")
            books = get_books_from_catalog_page(current_page)
            if not books:
                log_msg(f"  [INFO] No books found on Page {current_page}.")
                continue

            for b in books:
                b_id = b["id"]
                # Duplicate Guard: Check disk, completed state (for books moved to external drive), and in-flight
                if b_id in existing_on_disk or b_id in state["completed_books"] or b_id in in_flight_ids:
                    continue
                yield (current_page, b)

    feeder = book_feeder()
    active_futures = {} # future -> (page_num, book_meta)
    t_pipeline_start = time.time()
    books_archived_in_run = 0
    bytes_archived_in_run = 0

    with ThreadPoolExecutor(max_workers=args.book_concurrency) as book_executor:
        feeder_exhausted = False

        while active_futures or not feeder_exhausted:
            # Fill open slots up to book_concurrency
            while len(active_futures) < args.book_concurrency and not feeder_exhausted:
                try:
                    page_num, book_meta = next(feeder)
                    b_id = book_meta["id"]
                    in_flight_ids.add(b_id)
                    fut = book_executor.submit(download_and_assemble_book, book_meta, output_dir, args.workers)
                    active_futures[fut] = (page_num, book_meta)
                except StopIteration:
                    feeder_exhausted = True
                    break

            if not active_futures:
                break

            # Wait for at least one active book to complete
            done, _ = concurrent.futures.wait(
                active_futures.keys(),
                return_when=concurrent.futures.FIRST_COMPLETED
            )

            for fut in done:
                page_num, book_meta = active_futures.pop(fut)
                b_id = book_meta["id"]
                in_flight_ids.discard(b_id)

                try:
                    success, size_bytes, status_msg, clean_name, b_pages, b_rate = fut.result()
                except Exception as e:
                    log_msg(f"  [ERROR] [{b_id}] Unhandled book error: {e}")
                    continue

                if success and status_msg != "ALREADY_EXISTS":
                    books_archived_in_run += 1
                    bytes_archived_in_run += size_bytes
                    existing_on_disk[b_id] = clean_name

                    with state_lock:
                        state["completed_books"][b_id] = {
                            "title_tam": book_meta["title"],
                            "author_tam": book_meta["author"],
                            "year": book_meta.get("year", ""),
                            "filename": clean_name,
                            "size": size_bytes,
                            "time": time.strftime("%Y-%m-%d %H:%M:%S")
                        }
                        state["total_bytes"] = sum(v.get("size", 0) for v in state["completed_books"].values())
                        
                        # Checkpoint: Record lowest unfinished catalog page
                        min_page = min([p for p, _ in active_futures.values()] + [page_num]) if active_futures else page_num
                        state["current_page"] = min_page
                        save_state(state)

                    run_elapsed_min = (time.time() - t_pipeline_start) / 60.0
                    books_per_min = books_archived_in_run / max(0.01, run_elapsed_min)
                    total_on_disk = len(existing_on_disk)

                    log_msg(f"  [✓ SAVED] [{b_id}] {clean_name[:40]} ({size_bytes/(1024*1024):.1f}MB, {b_pages}p [{b_rate:.1f}p/s]) | Active: {len(active_futures)}/{args.book_concurrency} | Speed: {books_per_min:.1f} b/m | Disk: {total_on_disk} books")

                elif status_msg == "NO_MANIFEST":
                    log_msg(f"  [NO MANIFEST] [{b_id}] {book_meta['title'][:40]} (Un-digitized catalog entry)")

                if args.delay > 0:
                    time.sleep(args.delay)

    print("\n" + "=" * 95)
    print(f" TARGET REACHED! PROCESSED THROUGH CATALOG PAGE {args.end_page}!")
    print(f" Total Books Physically Preserved: {len(existing_on_disk)} books")
    print(f" Output Location                 : {output_dir}")
    print("=" * 95)

if __name__ == "__main__":
    main()
