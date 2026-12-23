"""RMRL Zero-Data-Loss Parallel PDF Optimizer (pure Python).

Reads raw PDFs strictly read-only (never deletes originals), applies lossless
Indexed palette packing + PNG Predictor 15 + object/xref stream compression,
and atomically writes optimized PDFs to `--output-dir`.
"""

from __future__ import annotations

import argparse
import os
import sys
import threading
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from compressor.pdf_engine import optimize_pdf_lossless, save_bytes_atomic, save_json_atomic


def _load_state(path: Path) -> dict:
    if path.exists():
        try:
            data = path.read_text(encoding="utf-8")
            import json

            parsed = json.loads(data)
            if isinstance(parsed, dict) and "completed_files" in parsed:
                return parsed
        except Exception:
            pass
    return {"completed_files": {}, "total_orig_bytes": 0, "total_new_bytes": 0}


def _collect_input_pdfs(input_dir: Path, output_dir: Path) -> list[Path]:
    files: list[tuple[Path, int]] = []
    for entry in os.scandir(input_dir):
        if not entry.is_file():
            continue
        name = entry.name
        if not name.endswith(".pdf") or name.startswith(".tmp_"):
            continue
        out_p = output_dir / name
        if out_p.exists() and out_p.stat().st_size > 1000:
            continue
        files.append((Path(entry.path), entry.stat().st_size))
    files.sort(key=lambda item: item[1])
    return [p for p, _ in files]


def _process_one(args_tuple: tuple[str, str, bool, bool]) -> tuple[str, dict | None, str | None]:
    src_str, out_dir_str, dry_run, linearize = args_tuple
    src_path = Path(src_str)
    out_dir = Path(out_dir_str)
    name = src_path.name
    try:
        raw = src_path.read_bytes()
        report = optimize_pdf_lossless(raw, dry_run=dry_run, linearize=linearize)
        if not dry_run:
            dst_path = out_dir / name
            save_bytes_atomic(dst_path, report.output_bytes)
            final_size = dst_path.stat().st_size
        else:
            final_size = report.new_size

        orig_size = report.orig_size
        saved = max(0, orig_size - final_size)
        return (
            name,
            {
                "orig_size": orig_size,
                "new_size": final_size,
                "saved": saved,
                "kept_original": report.kept_original,
                "images_optimized": report.images_optimized,
                "images_checked": report.images_checked,
            },
            None,
        )
    except Exception as e:
        return name, None, str(e)


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="compress_pdfs",
        description="RMRL Zero-Data-Loss Parallel PDF Optimizer (never deletes source PDFs)",
    )
    parser.add_argument(
        "-i", "--input-dir", default="books", help="Source directory containing raw PDFs (read-only)"
    )
    parser.add_argument(
        "-o", "--output-dir", default="optimized", help="Output directory for optimized PDFs"
    )
    parser.add_argument(
        "-s", "--state-file", default="optimization_state.json", help="State JSON file"
    )
    parser.add_argument(
        "-w", "--workers", type=int, default=0, help="Worker processes (0 = auto)"
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Audit candidate files without writing output files"
    )
    parser.add_argument(
        "--linearize",
        action="store_true",
        help="Also apply Fast-Web-View linearization via pikepdf",
    )
    args = parser.parse_args()

    input_dir = Path(args.input_dir).resolve()
    output_dir = Path(args.output_dir).resolve()
    state_file = Path(args.state_file)

    if input_dir == output_dir:
        print(
            "Safety error: --input-dir and --output-dir must be distinct so originals are never overwritten.",
            file=sys.stderr,
        )
        return 1

    if not input_dir.is_dir():
        print(f"Input directory does not exist: {input_dir}", file=sys.stderr)
        return 1

    if not args.dry_run:
        output_dir.mkdir(parents=True, exist_ok=True)

    pending = _collect_input_pdfs(input_dir, output_dir)
    workers = args.workers if args.workers > 0 else min(8, (os.cpu_count() or 4))

    print("=" * 90)
    print("  RMRL PYTHON ZERO-LOSS PARALLEL OPTIMIZER (SOURCE FILES READ-ONLY / NEVER DELETED)")
    print(
        f"  Input: {input_dir} | Output: {output_dir} | Pending: {len(pending)} | "
        f"Mode: {'DRY-RUN' if args.dry_run else 'OPTIMIZE'} | Workers: {workers}"
    )
    print("=" * 90)

    if not pending:
        print("No pending PDFs to optimize.")
        return 0

    state = _load_state(state_file)
    state_lock = threading.Lock()
    processed_cnt = 0
    err_cnt = 0
    t0 = time.monotonic()

    tasks = [(str(p), str(output_dir), args.dry_run, args.linearize) for p in pending]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_process_one, t) for t in tasks]
        for fut in as_completed(futures):
            name, entry, err = fut.result()
            if err is not None or entry is None:
                print(f"  [ERR] Failed optimizing {name}: {err}", file=sys.stderr)
                err_cnt += 1
                continue

            orig_u64 = entry["orig_size"]
            final_size = entry["new_size"]
            saved_u64 = entry["saved"]
            pct = (saved_u64 / orig_u64 * 100.0) if orig_u64 > 0 else 0.0
            status = "RAW_KEPT" if entry["kept_original"] else "OPTIMIZED"
            print(
                f"  [OK] {name} | {orig_u64 / (1024 * 1024):.2f} MB -> "
                f"{final_size / (1024 * 1024):.2f} MB ({pct:.1f}% saved) | "
                f"imgs {entry['images_optimized']}/{entry['images_checked']} | {status}"
            )
            if not args.dry_run:
                with state_lock:
                    state["completed_files"][name] = {
                        "orig_size": orig_u64,
                        "new_size": final_size,
                        "saved": saved_u64,
                        "kept_original": entry["kept_original"],
                    }
                    state["total_orig_bytes"] = sum(
                        v["orig_size"] for v in state["completed_files"].values()
                    )
                    state["total_new_bytes"] = sum(
                        v["new_size"] for v in state["completed_files"].values()
                    )
                    save_json_atomic(state_file, state)
            processed_cnt += 1

    total_saved = max(0, state["total_orig_bytes"] - state["total_new_bytes"])
    elapsed = time.monotonic() - t0
    print(
        f"\nFinished {processed_cnt} files ({err_cnt} errors) in {elapsed:.1f}s | "
        f"Total saved: {total_saved / (1024 * 1024):.2f} MB"
    )
    return 0 if err_cnt == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
