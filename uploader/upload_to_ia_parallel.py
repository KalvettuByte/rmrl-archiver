"""
upload_to_ia_parallel.py - High-throughput multi-threaded Internet Archive batch uploader.
Preserves the complete 14,191 book collection of Roja Muthiah Research Library (RMRL).
Uploader: KalvettuByte (@KalvettuByte)
"""

import os
import sys
import json
import time
import argparse
import signal
import threading
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed

try:
    import internetarchive as ia
except ImportError:
    print("Error: 'internetarchive' library not installed.")
    print("Run: pip install internetarchive")
    sys.exit(1)

# Default configuration
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_MANIFEST = os.path.join(SCRIPT_DIR, "ia_upload_manifest.json")
DEFAULT_DATA_DIR = os.path.join(".", "optimized")
DEFAULT_STATE_FILE = os.path.join(SCRIPT_DIR, "ia_upload_state.json")

# Synchronization locks
state_lock = threading.Lock()
print_lock = threading.Lock()
shutdown_requested = False

def safe_print(*args, **kwargs):
    with print_lock:
        print(*args, **kwargs)
        sys.stdout.flush()

def sigint_handler(sig, frame):
    global shutdown_requested
    safe_print("\n[!] Shutdown requested. Waiting for in-flight uploads to finish cleanly...")
    shutdown_requested = True

signal.signal(signal.SIGINT, sigint_handler)

def load_json_safe(path):
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        safe_print(f"[!] Warning: Failed to read {path}: {e}")
        return {}

def save_json_atomic(path, data):
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)

def make_safe_key(rmrl_id, creator, title, year, max_bytes=200):
    suffix = f" ({year}).pdf" if year and str(year) != "N/A" else ".pdf"
    prefix = f"{rmrl_id} - "
    if creator and creator != "Unknown":
        prefix += f"{creator} - "
    
    fixed_bytes = len((prefix + suffix).encode("utf-8"))
    avail_bytes = max_bytes - fixed_bytes
    if avail_bytes < 20:
        id_slug = f"{rmrl_id:05d}" if isinstance(rmrl_id, int) else str(rmrl_id)
        return f"rmrl_{id_slug}_{year}.pdf"
    
    title_bytes = title.encode("utf-8")
    if len(title_bytes) > avail_bytes:
        truncated_title = title_bytes[:avail_bytes].decode("utf-8", "ignore").rstrip()
        return f"{prefix}{truncated_title}{suffix}"
    return f"{prefix}{title}{suffix}"

_thread_local = threading.local()


def get_ia_session():
    session = getattr(_thread_local, "ia_session", None)
    if session is None:
        acc = os.environ.get("IA_ACCESS_KEY")
        sec = os.environ.get("IA_SECRET_KEY")
        if acc and sec:
            session = ia.get_session({"s3": {"access": acc, "secret": sec}})
        else:
            session = ia.get_session()
        _thread_local.ia_session = session
    return session


def upload_single_book(item_meta, data_dir, retries=5, dry_run=False):
    ia_id = item_meta["ia_identifier"]
    filename = item_meta["filename"]
    filepath = os.path.join(data_dir, filename)

    if not os.path.exists(filepath):
        return False, f"File not found on disk: {filepath}", 0

    file_size_mb = os.path.getsize(filepath) / (1024 * 1024)

    if dry_run:
        return True, f"DRY RUN: Would upload {filepath} ({file_size_mb:.2f} MB)", file_size_mb

    desc_base = item_meta.get("description", "Digitized from Roja Muthiah Research Library (https://rmrl.in).")
    if "kalvettubyte" in desc_base.lower():
        full_desc = desc_base
    else:
        full_desc = (
            f"{desc_base}<br><br>"
            f"<b>Preserved and uploaded by:</b> <a href=\"https://github.com/KalvettuByte\">KalvettuByte</a><br>"
            f"<b>Archival Pipeline:</b> <a href=\"https://github.com/KalvettuByte/rmrl-archiver\">rmrl-archiver (Lossless bitstream)</a>"
        )

    metadata = {
        "title": item_meta.get("title", ""),
        "creator": item_meta.get("creator", "Unknown"),
        "date": str(item_meta.get("date") or item_meta.get("year", "")),
        "year": str(item_meta.get("year", "")),
        "language": item_meta.get("language", "tam"),
        "mediatype": "texts",
        "collection": "opensource",
        "contributor": "Roja Muthiah Research Library",
        "source": "https://rmrl.in",
        "subject": item_meta.get("subject", "Tamil literature; RMRL; Roja Muthiah Research Library; Tamil books"),
        "description": full_desc,
        "scanner": "RMRL Digitization / Preserved by KalvettuByte",
        "sponsor": "KalvettuByte"
    }
    if item_meta.get("publisher"):
        metadata["publisher"] = str(item_meta["publisher"])
    if item_meta.get("call_number"):
        metadata["call_number"] = str(item_meta["call_number"])
    if item_meta.get("location"):
        metadata["location"] = str(item_meta["location"])

    safe_key = item_meta.get("ia_key") or make_safe_key(
        item_meta.get("rmrl_id", 0),
        item_meta.get("creator", ""),
        item_meta.get("title", ""),
        item_meta.get("year", "")
    )

    for attempt in range(1, retries + 1):
        if shutdown_requested:
            return False, "Aborted due to shutdown request", file_size_mb
        try:
            item = get_ia_session().get_item(ia_id)
            r = item.upload_file(
                filepath,
                key=safe_key,
                metadata=metadata,
                verbose=False,
                verify=True,
                retries=3
            )
            status = getattr(r, "status_code", "OK")
            return True, f"Uploaded {file_size_mb:.2f} MB (HTTP {status})", file_size_mb
        except Exception as e:
            err_msg = str(e)
            if attempt < retries:
                backoff = attempt * 5
                safe_print(f"    [!] {ia_id} transient error (attempt {attempt}/{retries}): {err_msg[:60]}... Retrying in {backoff}s")
                time.sleep(backoff)
            else:
                return False, f"Failed after {retries} attempts: {err_msg}", file_size_mb

def worker_task(item_meta, data_dir, state_file, state, completed_ids, total_books, idx, dry_run=False):
    if shutdown_requested:
        return None

    ia_id = item_meta["ia_identifier"]
    book_num = item_meta["rmrl_id"]
    title_disp = (item_meta["title"][:35] + "..") if len(item_meta["title"]) > 37 else item_meta["title"]
    year = item_meta.get("year", "N/A")

    safe_print(f"[*] Starting #{book_num} [{year}] ({title_disp}) -> https://archive.org/details/{ia_id}")

    t0 = time.time()
    success, msg, size_mb = upload_single_book(item_meta, data_dir, retries=5, dry_run=dry_run)
    elapsed = time.time() - t0

    with state_lock:
        if success:
            speed_mbps = (size_mb / elapsed) if elapsed > 0 else 0
            safe_print(f"    [OK] #{book_num} done: {msg} in {elapsed:.1f}s ({speed_mbps:.2f} MB/s) | Total done: {len(completed_ids) + 1}/{total_books}")
            if not dry_run:
                state[ia_id] = {
                    "rmrl_id": book_num,
                    "status": "completed",
                    "uploaded_at": datetime.now(timezone.utc).isoformat(),
                    "elapsed_sec": round(elapsed, 2),
                    "size_mb": round(size_mb, 2)
                }
                save_json_atomic(state_file, state)
                completed_ids.add(ia_id)
            return True
        else:
            safe_print(f"    [FAILED] #{book_num}: {msg}")
            if not dry_run:
                state[ia_id] = {
                    "rmrl_id": book_num,
                    "status": "failed",
                    "error": msg,
                    "attempted_at": datetime.now(timezone.utc).isoformat()
                }
                save_json_atomic(state_file, state)
            return False

def main():
    parser = argparse.ArgumentParser(description="Multi-threaded parallel Internet Archive batch uploader for RMRL.")
    parser.add_argument("--manifest", default=DEFAULT_MANIFEST, help="Path to ia_upload_manifest.json")
    parser.add_argument("--data-dir", default=DEFAULT_DATA_DIR, help="Directory containing RMRL PDFs")
    parser.add_argument("--state-file", default=DEFAULT_STATE_FILE, help="Path to state tracking JSON")
    parser.add_argument("--workers", type=int, default=4, help="Number of concurrent upload workers (default: 4)")
    parser.add_argument("--limit", type=int, default=None, help="Max number of books to upload in this run")
    parser.add_argument("--reverse", action="store_true", help="Upload books in reverse order (from book 14191 backwards)")
    parser.add_argument("--dry-run", action="store_true", help="Perform test run without uploading")
    args = parser.parse_args()

    safe_print("=" * 70)
    safe_print(f"  RMRL -> Internet Archive Multi-Threaded Uploader ({args.workers} Parallel Workers)")
    safe_print("=" * 70)

    if not os.path.exists(args.manifest):
        safe_print(f"Error: Manifest not found at {args.manifest}")
        sys.exit(1)

    if not os.path.exists(args.data_dir):
        safe_print(f"Error: Data directory not found at {args.data_dir}")
        sys.exit(1)

    with open(args.manifest, "r", encoding="utf-8") as f:
        manifest = json.load(f)

    total_books = len(manifest)
    state = load_json_safe(args.state_file)
    completed_ids = {k for k, v in state.items() if v.get("status") == "completed"}

    if total_books == 0:
        safe_print("[*] Manifest is empty; nothing to upload.")
        return

    safe_print(f"[*] Manifest: {total_books} total books.")
    safe_print(f"[*] Target directory: {args.data_dir}")
    safe_print(f"[*] Previously completed: {len(completed_ids)} / {total_books} ({(len(completed_ids)*100/total_books):.1f}%)")
    safe_print(f"[*] Worker pool: {args.workers} concurrent connections\n")

    # Filter pending items
    pending_items = []
    for idx, item in enumerate(manifest, start=1):
        ia_id = item["ia_identifier"]
        if ia_id not in completed_ids:
            pending_items.append((idx, item))

    if args.reverse:
        pending_items = list(reversed(pending_items))
        safe_print("[*] Direction: REVERSE (starting from newest/tail books backwards).")

    if args.limit:
        pending_items = pending_items[:args.limit]
        safe_print(f"[*] Batch limited to next {len(pending_items)} pending books.")

    start_time = time.time()
    uploaded_this_session = 0

    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = {}
        for idx, item in pending_items:
            if shutdown_requested:
                break
            fut = executor.submit(
                worker_task, item, args.data_dir, args.state_file,
                state, completed_ids, total_books, idx, dry_run=args.dry_run
            )
            futures[fut] = item["rmrl_id"]

        for fut in as_completed(futures):
            res = fut.result()
            if res:
                uploaded_this_session += 1

    total_time = time.time() - start_time
    safe_print("\n" + "=" * 70)
    safe_print(f"  Session Summary:")
    safe_print(f"  - Uploaded this session: {uploaded_this_session}")
    safe_print(f"  - Total preserved:       {len(completed_ids)} / {total_books}")
    safe_print(f"  - Total time:            {total_time / 60:.1f} minutes")
    safe_print(f"  - Average speed:         {(total_time / uploaded_this_session):.1f}s per book" if uploaded_this_session > 0 else "")
    safe_print("=" * 70)

if __name__ == "__main__":
    main()
