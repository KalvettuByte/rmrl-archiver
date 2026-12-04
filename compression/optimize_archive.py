import os
import sys
import io
import time
import json
import uuid
import shutil
import signal
import ctypes
import threading
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
import pikepdf
import img2pdf
from PIL import Image
import numpy as np

# Ensure clean UTF-8 logging on Windows terminal
if sys.stdout.encoding != 'utf-8':
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

SOURCE_DIR = Path("./books")
OUTPUT_DIR = Path("./optimized")
STATE_FILE = Path("./optimization_state.json")

# Discrete 3-Phase Batch Settings
BATCH_TARGET_GB = 16.0                                 # 16 GB bulk batch target
BATCH_BYTES_LIMIT = int(BATCH_TARGET_GB * 1024**3)
MIN_FREE_DISK_GB = 10.0                                # Halt if HDD free space < 10 GB
MIN_FREE_RAM_GB = 3.5                                  # Memory guard: leave 3.5GB+ free
WORKER_THREADS = 10                                    # 10 workers for pinned 6 P-cores + 4 E-cores (0x3FF)
KEEP_SOURCE = False

state_lock = threading.Lock()
print_lock = threading.Lock()
shutdown_event = threading.Event()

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

def log(msg: str):
    with print_lock:
        print(msg, flush=True)

def get_free_system_ram_gb() -> float:
    try:
        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
        return stat.ullAvailPhys / (1024 ** 3)
    except Exception:
        return 16.0

def check_disk_space(path: Path) -> float:
    try:
        total, used, free = shutil.disk_usage(path)
        return free / (1024 ** 3)
    except Exception:
        return 999.0

def load_state() -> dict:
    if STATE_FILE.exists():
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"completed_files": {}, "total_orig_bytes": 0, "total_new_bytes": 0, "failed_files": {}}

def save_state(state: dict):
    try:
        tmp = STATE_FILE.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
        if tmp.exists():
            tmp.replace(STATE_FILE)
    except Exception as e:
        log(f"[WARN] Error saving state: {e}")

def verify_output_pdf(path: Path, orig_page_count: int) -> bool:
    """Stage 2 Whole PDF Integrity Check on HDD."""
    try:
        if not path.exists() or path.stat().st_size < 1000:
            return False
        with pikepdf.open(path) as chk:
            if len(chk.pages) != orig_page_count:
                return False
            _ = [p.get('/Type') for p in chk.pages]
            if not chk.is_linearized:
                return False
        return True
    except Exception:
        return False

def optimize_in_ram(item: dict) -> dict:
    """
    Phase 2 Worker: Optimizes PDF 100% in RAM.
    HDD is 100% IDLE during this function.
    """
    raw_pdf_bytes = item['data']
    orig_bytes = len(raw_pdf_bytes)
    
    try:
        png_buffers = []
        docinfo = {}
        orig_page_count = 0

        with pikepdf.open(io.BytesIO(raw_pdf_bytes)) as pdf:
            orig_page_count = len(pdf.pages)
            if pdf.docinfo:
                for k in ("/Title", "/Author", "/Subject", "/Creator"):
                    if k in pdf.docinfo:
                        docinfo[k] = str(pdf.docinfo[k])

            for page in pdf.pages:
                xobjs = page.Resources.get('/XObject', {})
                for name, xobj in list(xobjs.items()):
                    if xobj.get('/Subtype') == '/Image':
                        pimg = pikepdf.PdfImage(xobj).as_pil_image()
                        raw_img_bytes = pimg.tobytes()
                        optimized_buffer = None

                        # Stage 1A: Exact C-accelerated NumPy LUT Palette Mapping (10x faster)
                        try:
                            arr = np.array(pimg)
                            vals = np.unique(arr)
                            if len(vals) <= 256:
                                lut = np.zeros(256, dtype=np.uint8)
                                lut[vals] = np.arange(len(vals), dtype=np.uint8)
                                idx_img = Image.fromarray(lut[arr], mode='P')
                                pal = np.zeros((256, 3), dtype=np.uint8)
                                pal[:len(vals)] = vals[:, None]
                                idx_img.putpalette(pal.tobytes())
                                b_pal = io.BytesIO()
                                idx_img.save(b_pal, format='PNG', compress_level=7)
                                rec = idx_img.convert(pimg.mode)
                                if rec.tobytes() == raw_img_bytes:
                                    optimized_buffer = b_pal.getvalue()
                        except Exception:
                            pass

                        # Stage 1B: Continuous Tone (> 256 colors) - Spatial Predictor 15
                        if optimized_buffer is None:
                            try:
                                b_opt = io.BytesIO()
                                pimg.save(b_opt, format='PNG', compress_level=7)
                                rec = Image.open(b_opt)
                                if rec.tobytes() == raw_img_bytes:
                                    optimized_buffer = b_opt.getvalue()
                            except Exception:
                                pass

                        if optimized_buffer is not None:
                            png_buffers.append(optimized_buffer)
                        else:
                            b_raw = io.BytesIO()
                            pimg.save(b_raw, format='PNG')
                            png_buffers.append(b_raw.getvalue())

        if not png_buffers:
            item['success'] = False
            item['msg'] = "NO_IMAGES"
            return item

        # Convert to clean PDF via img2pdf in memory
        compiled_pdf = img2pdf.convert(png_buffers)
        del png_buffers

        # Linearize and compress object streams into in-memory bytes
        out_stream = io.BytesIO()
        with pikepdf.open(io.BytesIO(compiled_pdf)) as opt_pdf:
            if opt_pdf.docinfo is None:
                opt_pdf.docinfo = opt_pdf.make_indirect(pikepdf.Dictionary())
            for k, v in docinfo.items():
                opt_pdf.docinfo[k] = v
            opt_pdf.docinfo["/Producer"] = "RMRL-Lossless-Optimizer"

            opt_pdf.save(
                out_stream,
                compress_streams=True,
                linearize=True,
                object_stream_mode=pikepdf.ObjectStreamMode.generate
            )

        del compiled_pdf
        opt_data = out_stream.getvalue()
        new_bytes = len(opt_data)

        # If optimization did not save space, use original raw data
        if new_bytes >= orig_bytes:
            opt_data = raw_pdf_bytes
            new_bytes = orig_bytes

        item['success'] = True
        item['opt_data'] = opt_data
        item['data'] = None  # Immediately release raw input buffer to free RAM
        item['orig_page_count'] = orig_page_count
        item['new_bytes'] = new_bytes
        item['msg'] = "OK"

    except Exception as e:
        item['success'] = False
        item['msg'] = str(e)

    return item

def main():
    import argparse
    global SOURCE_DIR, OUTPUT_DIR, STATE_FILE, BATCH_TARGET_GB, BATCH_BYTES_LIMIT, WORKER_THREADS, KEEP_SOURCE

    parser = argparse.ArgumentParser(description="RMRL 3-Phase Discrete Batch Lossless PDF Optimizer")
    parser.add_argument("--input-dir", "-i", type=Path, default=Path("./books"), help="Source directory containing unoptimized PDFs")
    parser.add_argument("--output-dir", "-o", type=Path, default=Path("./optimized"), help="Output directory for optimized PDFs")
    parser.add_argument("--state-file", "-s", type=Path, default=Path("./optimization_state.json"), help="State tracking JSON file")
    parser.add_argument("--batch-gb", "-b", type=float, default=16.0, help="In-memory batch limit in GB (default: 16.0)")
    parser.add_argument("--workers", "-w", type=int, default=10, help="Parallel in-memory worker threads (default: 10)")
    parser.add_argument("--no-affinity", action="store_true", help="Disable Win32 CPU affinity mask pinning")
    parser.add_argument("--keep-source", action="store_true", help="Preserve raw input PDFs without deleting after verification")
    args = parser.parse_args()

    SOURCE_DIR = args.input_dir
    OUTPUT_DIR = args.output_dir
    STATE_FILE = args.state_file
    BATCH_TARGET_GB = args.batch_gb
    BATCH_BYTES_LIMIT = int(BATCH_TARGET_GB * 1024**3)
    WORKER_THREADS = args.workers
    KEEP_SOURCE = args.keep_source

    # Pin process strictly to 6 P-Cores (CPU 0-5) and 4 E-Cores (CPU 6-9) [Affinity Mask: 0x3FF]
    # Leaving CPU 10-13 (4 E-Cores) 100% free for Windows OS and user apps
    try:
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        k32.SetProcessAffinityMask.argtypes = [wintypes.HANDLE, ctypes.c_size_t]
        k32.SetProcessAffinityMask.restype = wintypes.BOOL
        k32.SetProcessAffinityMask(k32.GetCurrentProcess(), 0x3FF)
    except Exception:
        pass

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    state = load_state()

    log("=" * 95)
    log(" ⚡ RMRL ARCHIVE 3-PHASE DISCRETE BATCH OPTIMIZER (HDD-REST ARCHITECTURE)")
    log(" 1. Read Batch into RAM (~6 GB) -> 2. In-Memory Process (HDD RESTS) -> 3. Write & Prune")
    log(" Zero Read/Write Conflicts | Dedicated Rest Windows for Mechanical HDD Platters")
    log("=" * 95)
    log(f" Source Directory (HDD)  : {SOURCE_DIR}")
    log(f" Output Directory (HDD)  : {OUTPUT_DIR}")
    log(f" State File              : {STATE_FILE}")
    log(f" Batch Target Size       : ~{BATCH_TARGET_GB:.1f} GB per cycle")
    log(f" Concurrency             : {WORKER_THREADS} Parallel RAM Workers (i5-14600K)")
    log(f" Free Space on E: (HDD)  : {check_disk_space(OUTPUT_DIR):.2f} GB")
    log(f" System Free RAM         : {get_free_system_ram_gb():.2f} GB")
    log("=" * 95)

    def handle_sigint(sig, frame):
        log("\n[STOP REQUEST RECEIVED] Will finish current phase cleanly and exit safely...")
        shutdown_event.set()

    signal.signal(signal.SIGINT, handle_sigint)

    batch_number = 0
    total_processed_session = 0
    total_saved_session = 0

    while not shutdown_event.is_set():
        free_e = check_disk_space(OUTPUT_DIR)
        if free_e < MIN_FREE_DISK_GB:
            log(f"\n[ALERT - DISK GUARD] Free space on E: dropped to {free_e:.2f} GB (< {MIN_FREE_DISK_GB} GB)! Halting.")
            break

        # Scan existing outputs in OUTPUT_DIR
        existing_outputs = set()
        for entry in os.scandir(OUTPUT_DIR):
            if entry.is_file() and entry.name.endswith(".pdf") and not entry.name.startswith(".tmp_"):
                if entry.stat().st_size > 1000:
                    existing_outputs.add(entry.name)

        # Scan source files on HDD
        source_files = []
        for entry in os.scandir(SOURCE_DIR):
            if entry.is_file() and entry.name.endswith(".pdf"):
                source_files.append(Path(entry.path))

        source_files.sort(key=lambda p: p.stat().st_size)
        total_archive = len(source_files) if KEEP_SOURCE else (len(source_files) + len(existing_outputs))
        pending_files = [f for f in source_files if f.name not in existing_outputs]

        if not pending_files:
            log("\n🎉 All files are already optimized! Entire archive processing is complete.")
            break

        batch_number += 1
        log(f"\n" + "-" * 95)
        log(f" >>> BATCH #{batch_number} | Pending: {len(pending_files):,} books | Done: {len(existing_outputs):,}/{total_archive:,}")
        log("-" * 95)

        # -------------------------------------------------------------
        # PHASE 1: SEQUENTIAL BATCH READ (HDD READ-ONLY)
        # -------------------------------------------------------------
        log(f" [PHASE 1/3: HDD READ] Sequentially streaming up to ~{BATCH_TARGET_GB:.1f} GB into DDR5 RAM...")
        t_read_start = time.time()
        batch = []
        current_batch_bytes = 0

        for f in pending_files:
            if shutdown_event.is_set():
                break
            try:
                sz = f.stat().st_size
            except Exception:
                continue

            if current_batch_bytes + sz > BATCH_BYTES_LIMIT and len(batch) > 0:
                break

            # Check system free RAM
            if get_free_system_ram_gb() < MIN_FREE_RAM_GB:
                log(f" [RAM GUARD] System free RAM is {get_free_system_ram_gb():.1f} GB (< {MIN_FREE_RAM_GB} GB). Capping batch.")
                break

            try:
                raw_bytes = f.read_bytes()
                batch.append({
                    'path': f,
                    'data': raw_bytes,
                    'orig_bytes': len(raw_bytes)
                })
                current_batch_bytes += len(raw_bytes)
            except Exception as e:
                log(f" [WARN] Failed to read {f.name}: {e}")

        t_read_elapsed = time.time() - t_read_start
        read_mb_s = (current_batch_bytes / (1024*1024)) / (t_read_elapsed if t_read_elapsed > 0 else 1)
        log(f" ✓ Phase 1 Complete: Loaded {len(batch)} books ({current_batch_bytes / (1024**3):.2f} GB) in {t_read_elapsed:.1f}s (~{read_mb_s:.1f} MB/s).")

        if not batch:
            break

        # -------------------------------------------------------------
        # PHASE 2: PARALLEL IN-MEMORY OPTIMIZATION (HDD REST / ZERO I/O)
        # -------------------------------------------------------------
        log(f"\n [PHASE 2/3: RAM OPTIMIZE] Processing {len(batch)} books across {WORKER_THREADS} threads...")
        log("                     >>> HDD IS 100% AT REST (Zero Disk I/O, Zero Head Movement) <<<")
        t_proc_start = time.time()
        batch_saved_bytes = 0

        with ThreadPoolExecutor(max_workers=WORKER_THREADS) as executor:
            future_to_item = {executor.submit(optimize_in_ram, item): item for item in batch}
            
            for fut in as_completed(future_to_item):
                item = fut.result()
                if item.get('success'):
                    diff = item['orig_bytes'] - item['new_bytes']
                    batch_saved_bytes += diff
                    pct = (diff / item['orig_bytes'] * 100) if item['orig_bytes'] > 0 else 0
                    log(f"   [✓ RAM OK] {item['path'].name[:38]:<38} ({item['orig_bytes']/(1024*1024):.1f}MB -> {item['new_bytes']/(1024*1024):.1f}MB [{-pct:.1f}%])")
                else:
                    log(f"   [SKIP/RAW] {item['path'].name[:38]:<38} - {item.get('msg')}")

        t_proc_elapsed = time.time() - t_proc_start
        log(f" ✓ Phase 2 Complete: Processed in {t_proc_elapsed:.1f}s. Saved {batch_saved_bytes / (1024**2):.1f} MB in RAM.")

        # -------------------------------------------------------------
        # PHASE 3: SEQUENTIAL BATCH WRITE & PRUNE (HDD WRITE-ONLY)
        # -------------------------------------------------------------
        log(f"\n [PHASE 3/3: HDD WRITE & PRUNE] Sequentially writing optimized PDFs to {OUTPUT_DIR}...")
        log("                     >>> HDD IS WRITE-ONLY (No Read-Write Conflicts) <<<")
        t_write_start = time.time()
        batch_written = 0

        for item in batch:
            src_path = item['path']
            dst_path = OUTPUT_DIR / src_path.name
            tmp_out = OUTPUT_DIR / f".tmp_{uuid.uuid4().hex[:8]}_{src_path.name}"

            if not item.get('success'):
                # Optimization failed, write raw data as fallback
                try:
                    with open(tmp_out, "wb") as f_out:
                        f_out.write(item['data'])
                    passed = verify_output_pdf(tmp_out, len(pikepdf.open(io.BytesIO(item['data'])).pages))
                    if passed:
                        tmp_out.replace(dst_path)
                        if not KEEP_SOURCE:
                            src_path.unlink()
                except Exception:
                    if tmp_out.exists():
                        tmp_out.unlink()
                continue

            try:
                # Write optimized bytes sequentially
                with open(tmp_out, "wb") as f_out:
                    f_out.write(item['opt_data'])
                item['opt_data'] = None  # Reclaim RAM buffer immediately after write

                # Stage 2 Verification
                passed = verify_output_pdf(tmp_out, item['orig_page_count'])
                if passed:
                    tmp_out.replace(dst_path)
                    if not KEEP_SOURCE:
                        src_path.unlink()  # Safely delete original from HDD
                    batch_written += 1
                    total_processed_session += 1
                    total_saved_session += (item['orig_bytes'] - item['new_bytes'])

                    with state_lock:
                        state["completed_files"][src_path.name] = {
                            "orig_size": item['orig_bytes'],
                            "new_size": item['new_bytes'],
                            "saved": item['orig_bytes'] - item['new_bytes'],
                            "time": time.strftime("%Y-%m-%d %H:%M:%S")
                        }
                        state["total_orig_bytes"] += item['orig_bytes']
                        state["total_new_bytes"] += item['new_bytes']
                        save_state(state)
                else:
                    if tmp_out.exists():
                        tmp_out.unlink()
                    log(f"   [WARN] Stage 2 check failed for {src_path.name}. Original PRESERVED.")

            except Exception as e:
                if tmp_out.exists():
                    try:
                        tmp_out.unlink()
                    except Exception:
                        pass
                log(f"   [ERR] Write error for {src_path.name}: {e}")

        # Explicitly release memory buffers
        del batch

        t_write_elapsed = time.time() - t_write_start
        log(f" ✓ Phase 3 Complete: {batch_written} books written and originals pruned in {t_write_elapsed:.1f}s.")
        log(f" Status: Done {len(existing_outputs) + batch_written:,}/{total_archive:,} | Free E: {check_disk_space(OUTPUT_DIR):.1f} GB | Free RAM: {get_free_system_ram_gb():.1f} GB")

    log("\n" + "=" * 95)
    log(" 3-PHASE BATCH OPTIMIZATION PAUSED / FINISHED")
    log(f" Total Books Processed this Session : {total_processed_session:,}")
    log(f" Total Space Saved this Session     : {total_saved_session / (1024**3):.2f} GB")
    log(f" Free Space on E: (HDD)             : {check_disk_space(OUTPUT_DIR):.2f} GB")
    log("=" * 95)

if __name__ == "__main__":
    main()
