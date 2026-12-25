import os
import sys
import io
import time
import json
import queue
import uuid
import signal
import ctypes
import gc
import threading
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
import pikepdf

# Ensure clean UTF-8 logging on Windows terminal
if sys.stdout.encoding != 'utf-8':
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

MANIFEST_FILE = Path("./ia_upload_manifest.json")
STATE_FILE = Path("./metadata_embed_state.json")
OPTIMIZED_DIR = Path("./optimized")
OUTPUT_DIR = None

# 10 GB Batch Target Settings
BATCH_TARGET_GB = 10.0
BATCH_BYTES_LIMIT = int(BATCH_TARGET_GB * 1024**3)
MIN_FREE_RAM_GB = 4.0
WORKER_THREADS = 10
LINEARIZE_OUTPUT = False

class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ('dwLength', ctypes.c_ulong),
        ('dwMemoryLoad', ctypes.c_ulong),
        ('ullTotalPhys', ctypes.c_ulonglong),
        ('ullAvailPhys', ctypes.c_ulonglong),
        ('ullTotalPageFile', ctypes.c_ulonglong),
        ('ullAvailPageFile', ctypes.c_ulonglong),
        ('ullTotalVirtual', ctypes.c_ulonglong),
        ('ullAvailVirtual', ctypes.c_ulonglong),
        ('sullAvailExtendedVirtual', ctypes.c_ulonglong)
    ]

def get_free_system_ram_gb() -> float:
    try:
        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
        return stat.ullAvailPhys / (1024 ** 3)
    except Exception:
        return 16.0

def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"completed": {}, "failed": {}}

def save_state(state: dict):
    try:
        tmp = STATE_FILE.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
        if tmp.exists():
            tmp.replace(STATE_FILE)
    except Exception as e:
        print(f"[WARN] Failed to save state: {e}", flush=True)

def process_item_in_ram(item: dict) -> dict:
    """Processes metadata in RAM, immediately frees raw input buffer, and verifies result."""
    try:
        raw_bytes = item['raw_data']
        with pikepdf.open(io.BytesIO(raw_bytes)) as pdf:
            orig_pages = len(pdf.pages)
            item['orig_pages'] = orig_pages

            yr = str(item.get('year', '')).strip()
            dt = str(item.get('date', '')).strip() or yr
            custom_creator = str(item.get('creator', '')).strip()
            raw_lang = item.get('language')
            if isinstance(raw_lang, list):
                langs = [str(x).strip() for x in raw_lang if str(x).strip()]
            elif isinstance(raw_lang, str) and raw_lang.strip():
                langs = [x.strip() for x in raw_lang.split(';') if x.strip()]
            else:
                langs = ['tam']

            raw_subj = item.get('subject')
            if isinstance(raw_subj, list):
                subjects = [str(x).strip() for x in raw_subj if str(x).strip()]
            elif isinstance(raw_subj, str) and raw_subj.strip():
                subjects = [x.strip() for x in raw_subj.split(';') if x.strip()]
            else:
                subjects = ['Tamil literature', 'Roja Muthiah Research Library', 'RMRL Digital Archive']

            with pdf.open_metadata(set_pikepdf_as_editor=False) as meta:
                meta['dc:title'] = str(item['title'])
                if custom_creator:
                    meta['dc:creator'] = [custom_creator]
                elif 'dc:creator' in meta:
                    del meta['dc:creator']  # Author strictly blank when omitted (v1 Books)
                if dt:
                    meta['dc:date'] = [dt]
                if yr.isdigit():
                    meta['xmp:CreateDate'] = f"{yr}-01-01T00:00:00Z"
                meta['pdf:Producer'] = "Roja Muthiah Research Library (RMRL)"
                meta['dc:description'] = str(item['description'])
                pub_val = str(item.get('publisher') or '').strip()
                if pub_val:
                    meta['dc:publisher'] = [pub_val]
                elif 'dc:publisher' in meta:
                    del meta['dc:publisher']
                meta['dc:subject'] = subjects
                meta['dc:language'] = langs
                meta['dc:identifier'] = str(item['ia_identifier'])

            if custom_creator:
                pdf.docinfo['/Author'] = custom_creator
            elif '/Author' in pdf.docinfo:
                del pdf.docinfo['/Author']
            pdf.docinfo['/Title'] = str(item['title'])

            out_buf = io.BytesIO()
            if LINEARIZE_OUTPUT:
                pdf.save(
                    out_buf,
                    recompress_flate=False,
                    linearize=True,
                    object_stream_mode=pikepdf.ObjectStreamMode.generate,
                )
            else:
                pdf.save(out_buf, recompress_flate=False, object_stream_mode=pikepdf.ObjectStreamMode.preserve)
            opt_data = out_buf.getvalue()

        # Discard raw input buffer in RAM immediately as completed
        item['raw_data'] = None
        del raw_bytes

        # Verify modified output in RAM
        with pikepdf.open(io.BytesIO(opt_data)) as chk:
            author_ok = bool(chk.docinfo.get('/Author')) if custom_creator else ('/Author' not in chk.docinfo)
            lin_ok = (not LINEARIZE_OUTPUT) or chk.is_linearized
            if len(chk.pages) == orig_pages and author_ok and chk.docinfo.get('/Title') and lin_ok:
                item['opt_data'] = opt_data
                item['success'] = True
            else:
                item['success'] = False
                item['err'] = "RAM verification check failed"

    except Exception as e:
        item['raw_data'] = None
        item['success'] = False
        item['err'] = str(e)

    return item

def run_stream_pipeline(manifest, state, total_items, shutdown_fn):
    """Overlapped cross-drive pipeline: F: reader -> CPU worker pool -> E: writer."""
    state.setdefault("completed", {})
    state.setdefault("failed", {})
    completed_set = set(state["completed"].keys())
    failed_set = set(state["failed"].keys())
    pending_items = [item for item in manifest if item["filename"] not in completed_set and item["filename"] not in failed_set]
    print("=" * 95, flush=True)
    print(" ⚡ STREAMING OVERLAPPED PIPELINE (READER + CPU POOL + WRITER SIMULTANEOUSLY)", flush=True)
    print(f" Source: {OPTIMIZED_DIR} -> Dest: {OUTPUT_DIR}", flush=True)
    print(f" Pending: {len(pending_items):,} / {total_items:,} | Workers: {WORKER_THREADS} | Linearize: {LINEARIZE_OUTPUT}", flush=True)
    print("=" * 95, flush=True)
    if not pending_items:
        return 0

    read_q: queue.Queue = queue.Queue(maxsize=48)
    write_q: queue.Queue = queue.Queue(maxsize=64)
    inflight_bytes = 0
    inflight_lock = threading.Lock()
    max_inflight_bytes = int(min(BATCH_BYTES_LIMIT, 6.0 * 1024**3))
    sentinel = object()

    def reader_loop():
        nonlocal inflight_bytes
        for item in pending_items:
            if shutdown_fn():
                break
            fn = item["filename"]
            src_path = OPTIMIZED_DIR / fn
            if not src_path.exists():
                continue
            try:
                sz = src_path.stat().st_size
            except Exception:
                continue
            while not shutdown_fn():
                with inflight_lock:
                    if inflight_bytes + sz <= max_inflight_bytes or inflight_bytes == 0:
                        inflight_bytes += sz
                        break
                time.sleep(0.02)
            if shutdown_fn():
                break
            try:
                raw_bytes = src_path.read_bytes()
                item_copy = dict(item)
                item_copy["raw_data"] = raw_bytes
                item_copy["orig_bytes"] = len(raw_bytes)
                read_q.put(item_copy)
            except Exception as e:
                with inflight_lock:
                    inflight_bytes = max(0, inflight_bytes - sz)
                print(f" [WARN] Failed reading {fn}: {e}", flush=True)
        for _ in range(WORKER_THREADS):
            read_q.put(sentinel)

    def worker_loop():
        while True:
            item = read_q.get()
            if item is sentinel:
                read_q.task_done()
                break
            res = process_item_in_ram(item)
            write_q.put(res)
            read_q.task_done()

    t_start = time.time()
    written_session = 0
    written_bytes = 0

    reader_t = threading.Thread(target=reader_loop, daemon=True)
    worker_ts = [threading.Thread(target=worker_loop, daemon=True) for _ in range(WORKER_THREADS)]
    reader_t.start()
    for wt in worker_ts:
        wt.start()

    def monitor_workers():
        for wt in worker_ts:
            wt.join()
        write_q.put(sentinel)

    mon_t = threading.Thread(target=monitor_workers, daemon=True)
    mon_t.start()

    while True:
        item = write_q.get()
        if item is sentinel:
            write_q.task_done()
            break
        orig_b = item.get("orig_bytes", 0)
        fn = item["filename"]
        try:
            if not item.get("success"):
                print(f"   [ERR] RAM process failed for {fn}: {item.get('err')}", flush=True)
                continue
            dest_path = OUTPUT_DIR / fn
            tmp_out = dest_path.with_name(f".tmp_meta_{uuid.uuid4().hex[:6]}_{dest_path.name}")
            try:
                opt_data = item["opt_data"]
                with open(tmp_out, "wb") as f_out:
                    f_out.write(opt_data)
                item["opt_data"] = None
                del opt_data

                with pikepdf.open(tmp_out) as chk:
                    assert len(chk.pages) == item["orig_pages"], "Page count mismatch"
                    custom_creator = str(item.get("creator", "")).strip()
                    if custom_creator:
                        assert chk.docinfo.get("/Author"), "Missing Author"
                    else:
                        assert "/Author" not in chk.docinfo, "Author present"
                    assert chk.docinfo.get("/Title"), "Missing title"
                    if LINEARIZE_OUTPUT:
                        assert chk.is_linearized, "Not linearized"

                tmp_out.replace(dest_path)
                state["completed"][fn] = {
                    "rmrl_id": item["rmrl_id"],
                    "linearized": LINEARIZE_OUTPUT,
                    "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                }
                written_session += 1
                written_bytes += orig_b
                if written_session % 50 == 0:
                    save_state(state)
                if written_session % 100 == 0:
                    el = max(0.1, time.time() - t_start)
                    mb_s = (written_bytes / (1024 * 1024)) / el
                    print(
                        f" [STREAM] Done: {len(state['completed']):,}/{total_items:,} (+{written_session:,} session, "
                        f"{written_bytes/(1024**3):.2f} GB) | {mb_s:.1f} MB/s | Free RAM: {get_free_system_ram_gb():.1f} GB",
                        flush=True,
                    )
            except Exception as e:
                if tmp_out.exists():
                    try:
                        tmp_out.unlink()
                    except Exception:
                        pass
                print(f"   [ERR] Write/Verify failed for {fn}: {e}.", flush=True)
        finally:
            with inflight_lock:
                inflight_bytes = max(0, inflight_bytes - orig_b)
            write_q.task_done()

    reader_t.join()
    mon_t.join()
    save_state(state)
    el = max(0.1, time.time() - t_start)
    print(f"\n ✓ Stream complete: {written_session:,} books ({written_bytes/(1024**3):.2f} GB) in {el:.1f}s (~{(written_bytes/(1024*1024))/el:.1f} MB/s).", flush=True)
    return written_session


def main():
    import argparse
    global MANIFEST_FILE, STATE_FILE, OPTIMIZED_DIR, OUTPUT_DIR, BATCH_TARGET_GB, BATCH_BYTES_LIMIT, WORKER_THREADS, LINEARIZE_OUTPUT

    parser = argparse.ArgumentParser(description="RMRL 10 GB Discrete Batch Metadata Embedder")
    parser.add_argument("--books-dir", "-b", type=Path, default=Path("./optimized"), help="Directory of PDFs to read from")
    parser.add_argument("--output-dir", "-o", type=Path, default=None, help="Optional separate output directory (defaults to --books-dir)")
    parser.add_argument("--manifest", "-m", type=Path, default=Path("./ia_upload_manifest.json"), help="Manifest JSON path")
    parser.add_argument("--state-file", "-s", type=Path, default=Path("./metadata_embed_state.json"), help="State file path")
    parser.add_argument("--batch-gb", type=float, default=10.0, help="In-memory batch limit in GB (default: 10.0)")
    parser.add_argument("--workers", "-w", type=int, default=10, help="Parallel worker threads (default: 10)")
    parser.add_argument("--linearize", action="store_true", help="Also linearize (Fast Web View) in the same pass")
    parser.add_argument("--stream", action="store_true", help="Overlap read/CPU/write across separate drives (--output-dir required)")
    parser.add_argument("--cpu-affinity-mask", type=lambda x: int(x, 0), default=None, help="Optional Windows CPU affinity bitmask (e.g. 0x3FF)")
    args = parser.parse_args()

    OPTIMIZED_DIR = args.books_dir
    OUTPUT_DIR = args.output_dir if args.output_dir is not None else args.books_dir
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    MANIFEST_FILE = args.manifest
    STATE_FILE = args.state_file
    BATCH_TARGET_GB = args.batch_gb
    BATCH_BYTES_LIMIT = int(BATCH_TARGET_GB * 1024**3)
    WORKER_THREADS = args.workers
    LINEARIZE_OUTPUT = args.linearize

    if args.cpu_affinity_mask is not None and os.name == "nt":
        try:
            from ctypes import wintypes
            k32 = ctypes.windll.kernel32
            k32.SetProcessAffinityMask.argtypes = [wintypes.HANDLE, ctypes.c_size_t]
            k32.SetProcessAffinityMask.restype = wintypes.BOOL
            k32.SetProcessAffinityMask(k32.GetCurrentProcess(), args.cpu_affinity_mask)
        except Exception:
            pass

    if not MANIFEST_FILE.exists():
        print(f"[ERR] Manifest file {MANIFEST_FILE} not found!", flush=True)
        return

    with open(MANIFEST_FILE, "r", encoding="utf-8") as f:
        manifest = json.load(f)

    state = load_state()
    total_items = len(manifest)

    print("=" * 95, flush=True)
    print(" 🚀 10 GB 3-PHASE DISCRETE BATCH METADATA EMBEDDER (HDD-REST & RAM PURGE)", flush=True)
    print(" 1. Stream 10GB into RAM -> 2. In-Memory Process & Discard Input (HDD RESTS) -> 3. Write Back", flush=True)
    print("=" * 95, flush=True)
    print(f" Total Archive Scope : {total_items:,} books", flush=True)
    print(f" Already Completed   : {len(state.get('completed', {})):,} books", flush=True)
    print(f" Target Batch Size   : ~{BATCH_TARGET_GB:.1f} GB per cycle", flush=True)
    print(f" Concurrency         : {WORKER_THREADS} Parallel Workers", flush=True)
    print(f" System Free RAM     : {get_free_system_ram_gb():.2f} GB", flush=True)
    print("=" * 95, flush=True)

    shutdown = False
    def handle_sigint(sig, frame):
        nonlocal shutdown
        print("\n[STOP REQUEST RECEIVED] Will finish current phase cleanly and exit safely...", flush=True)
        shutdown = True

    signal.signal(signal.SIGINT, handle_sigint)

    if args.stream:
        if OUTPUT_DIR.resolve() == OPTIMIZED_DIR.resolve():
            print("Error: --stream requires distinct --output-dir so read and write do not contend.", file=sys.stderr)
            sys.exit(1)
        total_session_completed = run_stream_pipeline(manifest, state, total_items, lambda: shutdown)
        save_state(state)
        print("\n" + "=" * 95, flush=True)
        print(" 🏁 METADATA EMBEDDING STREAM PIPELINE FINISHED / PAUSED", flush=True)
        print(f" Books Processed this Session : {total_session_completed:,}", flush=True)
        print(f" Total Completed Overall       : {len(state.get('completed', {})):,} / {total_items:,}", flush=True)
        print("=" * 95, flush=True)
        return

    batch_number = 0
    total_session_completed = 0

    while not shutdown:
        completed_set = set(state.get("completed", {}).keys())
        pending_items = [item for item in manifest if item["filename"] not in completed_set]

        if not pending_items:
            print(f"\n🎉 All {total_items:,} items have their metadata embedded! Processing complete.", flush=True)
            break

        batch_number += 1
        print("\n" + "-" * 95, flush=True)
        print(f" >>> BATCH #{batch_number} | Pending: {len(pending_items):,} books | Done: {len(completed_set):,}/{total_items:,}", flush=True)
        print("-" * 95, flush=True)

        # -------------------------------------------------------------
        # PHASE 1: SEQUENTIAL BATCH READ (HDD READ-ONLY)
        # -------------------------------------------------------------
        print(f" [PHASE 1/3: HDD READ] Sequentially streaming up to ~{BATCH_TARGET_GB:.1f} GB into DDR5 RAM...", flush=True)
        t_read_start = time.time()
        batch = []
        current_batch_bytes = 0

        for item in pending_items:
            if shutdown:
                break

            fn = item["filename"]
            local_path = OPTIMIZED_DIR / fn

            if not local_path.exists():
                continue

            try:
                sz = local_path.stat().st_size
            except Exception:
                continue

            if current_batch_bytes + sz > BATCH_BYTES_LIMIT and len(batch) > 0:
                break

            if get_free_system_ram_gb() < MIN_FREE_RAM_GB:
                print(f" [RAM GUARD] Free RAM at {get_free_system_ram_gb():.1f} GB. Capping batch.", flush=True)
                break

            try:
                raw_bytes = local_path.read_bytes()
                item_copy = dict(item)
                item_copy['raw_data'] = raw_bytes
                item_copy['orig_bytes'] = len(raw_bytes)
                batch.append(item_copy)
                current_batch_bytes += len(raw_bytes)
            except Exception as e:
                print(f" [WARN] Failed reading {fn}: {e}", flush=True)

        t_read_elapsed = time.time() - t_read_start
        read_mb_s = (current_batch_bytes / (1024 * 1024)) / (t_read_elapsed if t_read_elapsed > 0 else 1)
        print(f" ✓ Phase 1 Complete: Loaded {len(batch)} books ({current_batch_bytes / (1024**3):.2f} GB) in {t_read_elapsed:.1f}s (~{read_mb_s:.1f} MB/s).", flush=True)

        if not batch:
            break

        # -------------------------------------------------------------
        # PHASE 2: IN-MEMORY PROCESS & DISCARD INPUT (HDD REST / ZERO I/O)
        # -------------------------------------------------------------
        print(f"\n [PHASE 2/3: RAM EMBED & PURGE] Processing {len(batch)} books across {WORKER_THREADS} threads...", flush=True)
        print("                     >>> HDD IS 100% AT REST (Zero Disk I/O, Zero Head Movement) <<<", flush=True)
        t_proc_start = time.time()
        processed_count = 0

        with ThreadPoolExecutor(max_workers=WORKER_THREADS) as executor:
            future_to_item = {executor.submit(process_item_in_ram, item): item for item in batch}
            for fut in as_completed(future_to_item):
                res = fut.result()
                if res.get('success'):
                    processed_count += 1
                else:
                    print(f"   [ERR] RAM process failed for {res['filename']}: {res.get('err')}", flush=True)

        t_proc_elapsed = time.time() - t_proc_start
        rate_ram = processed_count / t_proc_elapsed if t_proc_elapsed > 0 else 1
        print(f" ✓ Phase 2 Complete: Processed & purged inputs for {processed_count}/{len(batch)} books in {t_proc_elapsed:.1f}s (~{rate_ram:.1f} books/s).", flush=True)

        # -------------------------------------------------------------
        # PHASE 3: SEQUENTIAL BATCH WRITE & ATOMIC REPLACE (HDD WRITE-ONLY)
        # -------------------------------------------------------------
        print(f"\n [PHASE 3/3: WRITE & ATOMIC REPLACE] Sequentially saving verified PDFs to {OUTPUT_DIR}...", flush=True)
        print("                     >>> HDD IS WRITE-ONLY (No Read-Write Conflicts) <<<", flush=True)
        t_write_start = time.time()
        batch_written = 0

        for item in batch:
            if not item.get('success'):
                continue

            fn = item["filename"]
            local_path = OUTPUT_DIR / fn
            tmp_out = local_path.with_name(f".tmp_meta_{uuid.uuid4().hex[:6]}_{local_path.name}")

            try:
                opt_data = item['opt_data']
                with open(tmp_out, "wb") as f_out:
                    f_out.write(opt_data)

                # Free output buffer in RAM immediately after writing
                item['opt_data'] = None
                del opt_data

                # On-disk verification check
                expected_author = str(item.get('creator', '')).strip()
                with pikepdf.open(tmp_out) as chk:
                    assert len(chk.pages) == item['orig_pages'], "Page count mismatch"
                    if expected_author:
                        assert chk.docinfo.get('/Author'), "Missing author"
                    else:
                        assert '/Author' not in chk.docinfo, "Author present"
                    assert chk.docinfo.get('/Title'), "Missing title"

                # Atomic in-place replacement
                tmp_out.replace(local_path)
                state["completed"][fn] = {
                    "rmrl_id": item["rmrl_id"],
                    "linearized": LINEARIZE_OUTPUT,
                    "time": time.strftime("%Y-%m-%d %H:%M:%S")
                }
                batch_written += 1
                total_session_completed += 1

            except Exception as e:
                if tmp_out.exists():
                    try:
                        tmp_out.unlink()
                    except Exception:
                        pass
                print(f"   [ERR] Write/Verify failed for {fn}: {e}. Original preserved.", flush=True)

        save_state(state)
        del batch
        gc.collect()

        t_write_elapsed = time.time() - t_write_start
        write_mb_s = (current_batch_bytes / (1024 * 1024)) / (t_write_elapsed if t_write_elapsed > 0 else 1)
        total_cycle = t_read_elapsed + t_proc_elapsed + t_write_elapsed
        cycle_rate = batch_written / total_cycle if total_cycle > 0 else 1

        print(f" ✓ Phase 3 Complete: {batch_written} books written and verified in {t_write_elapsed:.1f}s (~{write_mb_s:.1f} MB/s).", flush=True)
        print(f" Cycle Summary: {batch_written} books in {total_cycle:.1f}s (~{cycle_rate:.1f} books/s) | Free RAM: {get_free_system_ram_gb():.1f} GB", flush=True)
        if batch_written == 0:
            print("[WARN] Zero items written in batch; halting batch loop cleanly.", flush=True)
            break

    save_state(state)
    print("\n" + "=" * 95, flush=True)
    print(" 🏁 METADATA EMBEDDING BATCH PIPELINE FINISHED / PAUSED", flush=True)
    print(f" Books Processed this Session : {total_session_completed:,}", flush=True)
    print(f" Total Completed Overall       : {len(state.get('completed', {})):,} / {total_items:,}", flush=True)
    print("=" * 95, flush=True)

if __name__ == "__main__":
    main()
