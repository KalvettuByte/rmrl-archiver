import argparse
import json
import os
import signal
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import pikepdf

if sys.stdout.encoding != "utf-8":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def load_state(path: Path) -> dict:
    """Load persisted linearization state JSON if present."""
    if path.exists():
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"completed_files": {}}


def save_state_atomic(path: Path, state: dict) -> None:
    """Atomically write linearization state JSON via sibling temp file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    tmp.replace(path)


def collect_pending(input_dir: Path, output_dir: Path, in_place: bool = False, completed: dict | None = None) -> list[Path]:
    """Return input PDFs that still need linearization."""
    pending: list[Path] = []
    done_map = completed or {}
    for entry in os.scandir(input_dir):
        if not entry.is_file():
            continue
        name = entry.name
        if not name.endswith(".pdf") or name.startswith(".tmp_"):
            continue
        if in_place:
            if name in done_map:
                continue
        else:
            dst = output_dir / name
            if dst.exists() and dst.stat().st_size > 1000:
                continue
        pending.append(Path(entry.path))
    pending.sort(key=lambda p: p.stat().st_size)
    return pending


def linearize_single_pdf(src_path: Path, dst_path: Path, dry_run: bool) -> dict:
    """Linearize a single PDF for Fast Web View without re-encoding image streams."""
    orig_size = src_path.stat().st_size
    if dry_run:
        with pikepdf.open(src_path) as chk:
            return {
                "filename": src_path.name,
                "orig_size": orig_size,
                "new_size": orig_size,
                "pages": len(chk.pages),
                "already_linearized": chk.is_linearized,
                "linearized": True,
            }

    tmp_out = dst_path.with_name(f".tmp_lin_{uuid.uuid4().hex[:8]}_{dst_path.name}")
    try:
        with pikepdf.open(src_path) as pdf:
            orig_pages = len(pdf.pages)
            pdf.save(
                tmp_out,
                recompress_flate=False,
                linearize=True,
                object_stream_mode=pikepdf.ObjectStreamMode.generate,
            )

        with pikepdf.open(tmp_out) as verify:
            if len(verify.pages) != orig_pages:
                raise RuntimeError(f"page count mismatch: {len(verify.pages)} != {orig_pages}")
            if not verify.is_linearized:
                raise RuntimeError("output PDF is not linearized")

        new_size = tmp_out.stat().st_size
        tmp_out.replace(dst_path)
        return {
            "filename": src_path.name,
            "orig_size": orig_size,
            "new_size": new_size,
            "pages": orig_pages,
            "already_linearized": False,
            "linearized": True,
        }
    except Exception:
        if tmp_out.exists():
            try:
                tmp_out.unlink()
            except Exception:
                pass
        raise


def main() -> None:
    parser = argparse.ArgumentParser(
        description="RMRL Standalone Fast-Web-View PDF Linearizer (source directory read-only)"
    )
    parser.add_argument(
        "-i", "--input-dir", type=Path, required=True, help="Source directory of PDFs (read-only)"
    )
    parser.add_argument(
        "-o", "--output-dir", type=Path, required=True, help="Distinct output directory for linearized PDFs"
    )
    parser.add_argument(
        "-s", "--state-file", type=Path, default=Path("linearize_state.json"), help="State JSON file path"
    )
    parser.add_argument(
        "-w", "--workers", type=int, default=8, help="Parallel worker threads (default: 8)"
    )
    parser.add_argument(
        "--in-place", action="store_true", help="Allow --input-dir == --output-dir using atomic temp replacement"
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Inspect files and Fast-Web-View status without writing"
    )
    args = parser.parse_args()

    src_resolved = args.input_dir.resolve()
    dst_resolved = args.output_dir.resolve()
    if src_resolved == dst_resolved and not args.in_place:
        print("Error: --input-dir and --output-dir must be distinct unless --in-place is set.", file=sys.stderr)
        sys.exit(1)
    if not src_resolved.is_dir():
        print(f"Error: input directory not found: {src_resolved}", file=sys.stderr)
        sys.exit(1)

    dst_resolved.mkdir(parents=True, exist_ok=True)
    state = load_state(args.state_file)
    state_lock = threading.Lock()
    shutdown_event = threading.Event()

    def on_sigint(_sig, _frame):
        print("\n[PAUSED] Shutdown requested. Finishing active files cleanly...")
        shutdown_event.set()

    signal.signal(signal.SIGINT, on_sigint)

    pending = collect_pending(src_resolved, dst_resolved, in_place=args.in_place, completed=state.get("completed_files"))
    print("=" * 90)
    print("  RMRL STANDALONE FAST-WEB-VIEW LINEARIZER (RECOMPRESS_FLATE=FALSE / ZERO IMAGE LOSS)")
    print(f"  Input: {src_resolved} | Output: {dst_resolved} | Pending: {len(pending)} | Workers: {args.workers}")
    print("=" * 90)

    if not pending:
        print("All files already linearized.")
        return

    t0 = time.time()
    ok_count = 0
    err_count = 0

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = {}
        for src_path in pending:
            if shutdown_event.is_set():
                break
            fut = pool.submit(linearize_single_pdf, src_path, dst_resolved / src_path.name, args.dry_run)
            futures[fut] = src_path.name

        for fut in as_completed(futures):
            name = futures[fut]
            try:
                res = fut.result()
                ok_count += 1
                diff_kb = (res["new_size"] - res["orig_size"]) / 1024.0
                if args.dry_run:
                    print(f"  [DRY-RUN] {name} | {res['pages']}p | is_linearized={res['already_linearized']}")
                else:
                    with state_lock:
                        state["completed_files"][name] = {
                            "orig_size": res["orig_size"],
                            "new_size": res["new_size"],
                            "pages": res["pages"],
                            "linearized": True,
                            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                        }
                        save_state_atomic(args.state_file, state)
                    print(
                        f"  [OK FAST-WEB-VIEW] {name} | {res['pages']}p | "
                        f"{res['orig_size'] / (1024 * 1024):.2f} MB -> {res['new_size'] / (1024 * 1024):.2f} MB "
                        f"({diff_kb:+.1f} KB)"
                    )
            except Exception as e:
                err_count += 1
                print(f"  [ERR] {name}: {e}", file=sys.stderr)

    elapsed = time.time() - t0
    print(f"\nFinished {ok_count} files ({err_count} errors) in {elapsed:.1f}s.")
    if err_count > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
