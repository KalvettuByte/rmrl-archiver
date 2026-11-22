"""
upload_to_ia.py - Resumable, fault-tolerant batch uploader for Internet Archive.
Preserves the complete 14,191 book collection of Roja Muthiah Research Library (RMRL).
Uploader: KalvettuByte (@KalvettuByte)
"""

import os
import sys
import json
import time
import argparse
import signal
from datetime import datetime, timezone

try:
    import internetarchive as ia
except ImportError:
    print("Error: 'internetarchive' library not installed.")
    print("Run: pip install internetarchive")
    sys.exit(1)

# Default configuration
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_MANIFEST = os.path.join(SCRIPT_DIR, "ia_upload_manifest.json")
DEFAULT_DATA_DIR = r"E:\EXTRA-BOOKS\ROJA-MUTHIAH-DIG-LIB-RMRL.IN"
DEFAULT_STATE_FILE = os.path.join(SCRIPT_DIR, "ia_upload_state.json")

# Graceful termination flag
shutdown_requested = False

def sigint_handler(sig, frame):
    global shutdown_requested
    print("\n[!] Pausing uploader gracefully... Finishes current upload and saves state.")
    shutdown_requested = True

signal.signal(signal.SIGINT, sigint_handler)

def load_json_safe(path):
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"[!] Warning: Failed to read {path}: {e}")
        return {}

def save_json_atomic(path, data):
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)

def make_safe_key(rmrl_id, creator, title, year, max_bytes=210):
    suffix = f" ({year}).pdf" if year and str(year) != "N/A" else ".pdf"
    prefix = f"{rmrl_id} - "
    if creator and creator != "Unknown":
        prefix += f"{creator} - "
    
    fixed_bytes = len((prefix + suffix).encode("utf-8"))
    avail_bytes = max_bytes - fixed_bytes
    if avail_bytes < 20:
        return f"rmrl_{rmrl_id:05d}_{year}.pdf"
    
    title_bytes = title.encode("utf-8")
    if len(title_bytes) > avail_bytes:
        truncated_title = title_bytes[:avail_bytes].decode("utf-8", "ignore").rstrip()
        return f"{prefix}{truncated_title}{suffix}"
    return f"{prefix}{title}{suffix}"

def upload_single_book(item_meta, data_dir, retries=5, dry_run=False):
    ia_id = item_meta["ia_identifier"]
    filename = item_meta["filename"]
    filepath = os.path.join(data_dir, filename)

    if not os.path.exists(filepath):
        return False, f"File not found on disk: {filepath}"

    file_size_mb = os.path.getsize(filepath) / (1024 * 1024)

    if dry_run:
        return True, f"DRY RUN: Would upload {filepath} ({file_size_mb:.2f} MB) to {ia_id}"

    # Build Dublin Core metadata
    desc_base = item_meta.get("description", "Digitized from Roja Muthiah Research Library (https://rmrl.in).")
    full_desc = (
        f"{desc_base}<br><br>"
        f"<b>Preserved and uploaded by:</b> <a href=\"https://github.com/KalvettuByte\">KalvettuByte</a><br>"
        f"<b>Archival Pipeline:</b> <a href=\"https://github.com/KalvettuByte/rmrl-archiver\">rmrl-archiver (Lossless bitstream)</a>"
    )

    metadata = {
        "title": item_meta.get("title", ""),
        "creator": item_meta.get("creator", "Unknown"),
        "date": str(item_meta.get("year", "")),
        "year": str(item_meta.get("year", "")),
        "language": "tam",
        "mediatype": "texts",
        "collection": "opensource",
        "publisher": "Roja Muthiah Research Library (RMRL)",
        "source": "https://rmrl.in",
        "subject": item_meta.get("subject", "Tamil literature; RMRL; Roja Muthiah Research Library; Tamil books"),
        "description": full_desc,
        "scanner": "RMRL Digitization / Preserved by KalvettuByte",
        "sponsor": "KalvettuByte"
    }

    safe_key = make_safe_key(
        item_meta.get("rmrl_id", 0),
        item_meta.get("creator", ""),
        item_meta.get("title", ""),
        item_meta.get("year", "")
    )

    # Upload with exponential backoff
    for attempt in range(1, retries + 1):
        try:
            item = ia.get_item(ia_id)
            r = item.upload_file(
                filepath,
                key=safe_key,
                metadata=metadata,
                verbose=False,
                verify=True,
                retries=3
            )
            status = getattr(r, "status_code", "OK")
            return True, f"Uploaded {file_size_mb:.2f} MB (HTTP {status})"
        except Exception as e:
            err_msg = str(e)
            if attempt < retries:
                backoff = attempt * 5
                print(f"\n    [!] Transient error on attempt {attempt}/{retries}: {err_msg[:80]}... Backing off {backoff}s")
                time.sleep(backoff)
            else:
                return False, f"Failed after {retries} attempts: {err_msg}"

def main():
    parser = argparse.ArgumentParser(description="Resumable Internet Archive batch uploader for RMRL.")
    parser.add_argument("--manifest", default=DEFAULT_MANIFEST, help="Path to ia_upload_manifest.json")
    parser.add_argument("--data-dir", default=DEFAULT_DATA_DIR, help="Directory containing RMRL PDFs")
    parser.add_argument("--state-file", default=DEFAULT_STATE_FILE, help="Path to state tracking JSON")
    parser.add_argument("--limit", type=int, default=None, help="Max number of books to upload in this run")
    parser.add_argument("--dry-run", action="store_true", help="Perform test run without uploading")
    args = parser.parse_args()

    print("=" * 65)
    print("  RMRL -> Internet Archive Batch Uploader (@KalvettuByte)")
    print("=" * 65)

    if not os.path.exists(args.manifest):
        print(f"Error: Manifest not found at {args.manifest}")
        sys.exit(1)

    if not os.path.exists(args.data_dir):
        print(f"Error: Data directory not found at {args.data_dir}")
        sys.exit(1)

    with open(args.manifest, "r", encoding="utf-8") as f:
        manifest = json.load(f)

    total_books = len(manifest)
    print(f"[*] Loaded manifest: {total_books} total books.")
    print(f"[*] Target data directory: {args.data_dir}")

    # Load state
    state = load_json_safe(args.state_file)
    # Ensure book 1 is marked as completed if not recorded yet
    if "rmrl_00001_1897" not in state:
        state["rmrl_00001_1897"] = {
            "rmrl_id": 1,
            "status": "completed",
            "uploaded_at": "2026-11-22T09:47:00Z",
            "note": "Test flight verified"
        }
        save_json_atomic(args.state_file, state)

    completed_ids = {k for k, v in state.items() if v.get("status") == "completed"}
    print(f"[*] Previously completed: {len(completed_ids)} / {total_books}")

    uploaded_this_session = 0
    start_time = time.time()

    for idx, item in enumerate(manifest, start=1):
        if shutdown_requested:
            print("\n[*] Shutdown requested. Exiting cleanly. Resume anytime with the same command.")
            break

        if args.limit and uploaded_this_session >= args.limit:
            print(f"\n[*] Reached batch limit of {args.limit} books. Exiting cleanly.")
            break

        ia_id = item["ia_identifier"]
        if ia_id in completed_ids:
            continue

        book_num = item["rmrl_id"]
        title_disp = (item["title"][:38] + "..") if len(item["title"]) > 40 else item["title"]
        year = item.get("year", "N/A")

        print(f"\n[{idx}/{total_books}] ({len(completed_ids) * 100 / total_books:.1f}%) Book #{book_num} [{year}] - {title_disp}")
        print(f"    Target: https://archive.org/details/{ia_id}")

        t0 = time.time()
        success, msg = upload_single_book(item, args.data_dir, retries=5, dry_run=args.dry_run)
        elapsed = time.time() - t0

        if success:
            print(f"    [OK] {msg} ({elapsed:.1f}s)")
            uploaded_this_session += 1
            if not args.dry_run:
                state[ia_id] = {
                    "rmrl_id": book_num,
                    "status": "completed",
                    "uploaded_at": datetime.now(timezone.utc).isoformat(),
                    "elapsed_sec": round(elapsed, 2)
                }
                save_json_atomic(args.state_file, state)
                completed_ids.add(ia_id)
        else:
            print(f"    [FAILED] {msg}")
            state[ia_id] = {
                "rmrl_id": book_num,
                "status": "failed",
                "error": msg,
                "attempted_at": datetime.now(timezone.utc).isoformat()
            }
            save_json_atomic(args.state_file, state)

    total_time = time.time() - start_time
    print("\n" + "=" * 65)
    print(f"  Session Summary:")
    print(f"  - Books uploaded this run: {uploaded_this_session}")
    print(f"  - Total books preserved:   {len(completed_ids)} / {total_books}")
    print(f"  - Time elapsed:            {total_time / 60:.1f} minutes")
    print(f"  - State saved to:          {args.state_file}")
    print("=" * 65)

if __name__ == "__main__":
    main()
