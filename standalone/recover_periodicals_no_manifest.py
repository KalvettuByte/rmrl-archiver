"""Standalone recovery downloader for RMRL Periodicals lacking CloudFront config.js.

Some RMRL Periodicals issues (e.g., Gnanabanu, Mezhichelvam, Harisamaya Divakaram,
Panchamirtham) omit `javascript/config.js` on CloudFront and instead stream
`files/page/1..pageCount.png` directly in the Next.js <canvas> viewer.
This standalone script downloads those missing issues losslessly via `img2pdf`
into `raw/` and updates `download_state.json`.
"""

import argparse
import io
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import img2pdf
import pikepdf
import requests

CLOUDFRONT_BASE = "https://d2pqb2rl3mcws3.cloudfront.net"
INVALID_FS_CHARS = re.compile(r'[\\/*?:"<>|]')


def sanitize_filename(name: str, max_chars: int = 160) -> str:
    """Mirror `downloader/naming.py` `sanitize_filename` for Windows/Linux parity."""
    mapped = INVALID_FS_CHARS.sub("_", name)
    collapsed = " ".join(mapped.split())
    trimmed = collapsed[:max_chars].strip()
    return trimmed if trimmed else "Untitled_Book"


def build_periodical_filename(meta: dict) -> str:
    """Build `RMRL_Periodical_<File> - <Tamil> (<English>) - <Vol> - <Date>.pdf`."""
    segs = [f"RMRL_Periodical_{meta['id'].strip()}", meta["title"].strip()]
    if meta.get("volume", "").strip():
        segs.append(meta["volume"].strip())
    if meta.get("date_display", "").strip():
        segs.append(meta["date_display"].strip())
    elif meta.get("year", "").strip():
        segs.append(meta["year"].strip())
    return f"{sanitize_filename(' - '.join(segs), 160)}.pdf"


def slugify_ascii(text: str) -> str:
    """Convert arbitrary text to lowercase ASCII hyphen-separated slug."""
    out = []
    prev_dash = True
    for ch in text:
        if ch.isascii() and ch.isalnum():
            out.append(ch.lower())
            prev_dash = False
        elif not prev_dash:
            out.append("-")
            prev_dash = True
    return "".join(out).strip("-")


def build_ia_identifier(order_index: int, meta: dict) -> str:
    """Build `rmrl-periodical-<000001>-<slug>` capped at 100 chars."""
    prefix = f"rmrl-periodical-{order_index:06d}"
    eng = meta.get("periodical_en") or meta.get("title", "")
    slug = slugify_ascii(f"{eng} {meta.get('volume', '')} {meta.get('date_display', '')}")
    if not slug:
        return prefix
    avail = 100 - len(prefix) - 1
    if len(slug) <= avail:
        return f"{prefix}-{slug}"
    cut = slug[:avail]
    dash = cut.rfind("-")
    clean = cut[:dash] if dash >= 8 else cut.rstrip("-")
    return f"{prefix}-{clean}" if clean else prefix


def save_json_atomic(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    tmp.replace(path)


def fetch_page(session: requests.Session, url: str) -> tuple[int, bytes | None, str]:
    """Fetch a single PNG page with exponential backoff (5 attempts)."""
    last_err = ""
    for attempt in range(5):
        try:
            resp = session.get(url, timeout=25)
            if resp.status_code == 200 and resp.content:
                return 200, resp.content, ""
            if resp.status_code == 404:
                return 404, None, "HTTP 404"
            last_err = f"HTTP {resp.status_code}"
        except Exception as e:
            last_err = str(e)
        if attempt < 4:
            time.sleep(0.4 * (2 ** attempt))
    return 0, None, last_err


def recover_issue(
    session: requests.Session,
    entry: dict,
    raw_dir: Path,
    img_workers: int,
    dry_run: bool,
) -> tuple[bool, str, int]:
    """Download all pages for one missing issue and assemble a lossless PDF."""
    meta = entry["meta"]
    item_id = meta["id"]
    pages_spec = str(meta.get("pages_spec", "")).strip()
    if not pages_spec.isdigit() or int(pages_spec) <= 0:
        return False, f"invalid pageCount={pages_spec!r}", 0
    total_pages = int(pages_spec)
    filename = build_periodical_filename(meta)
    out_path = raw_dir / filename

    if out_path.exists() and out_path.stat().st_size > 1000:
        return True, filename, out_path.stat().st_size

    if dry_run:
        return True, f"DRY-RUN {filename} ({total_pages}p)", 0

    urls = [
        (p, f"{CLOUDFRONT_BASE}/Periodicals/{item_id}/files/page/{p}.png")
        for p in range(1, total_pages + 1)
    ]

    page_bytes: dict[int, bytes] = {}
    with ThreadPoolExecutor(max_workers=img_workers) as pool:
        futs = {pool.submit(fetch_page, session, u): p for p, u in urls}
        for fut in as_completed(futs):
            p = futs[fut]
            code, data, err = fut.result()
            if data is None:
                return False, f"page {p}/{total_pages} failed ({err})", 0
            page_bytes[p] = data

    ordered_imgs = [page_bytes[p] for p in range(1, total_pages + 1)]
    pdf_bytes = img2pdf.convert(ordered_imgs)
    with pikepdf.open(io.BytesIO(pdf_bytes)) as chk:
        if len(chk.pages) != total_pages:
            return False, f"assembled page mismatch {len(chk.pages)} != {total_pages}", 0

    tmp_path = raw_dir / f".tmp_rec_{item_id}.pdf"
    tmp_path.write_bytes(pdf_bytes)
    tmp_path.replace(out_path)
    return True, filename, len(pdf_bytes)


def main() -> None:
    parser = argparse.ArgumentParser(description="Recover NO_MANIFEST RMRL Periodicals via direct pageCount PNGs")
    parser.add_argument("--base-dir", type=Path, required=True, help="Periodicals working directory (contains catalog_index.json)")
    parser.add_argument("-b", "--book-concurrency", type=int, default=6, help="Concurrent issues (default: 6)")
    parser.add_argument("-w", "--workers", type=int, default=8, help="Image workers per issue (default: 8)")
    parser.add_argument("--limit", type=int, default=None, help="Optional max issues to process")
    parser.add_argument("--dry-run", action="store_true", help="List missing issues without downloading")
    args = parser.parse_args()

    base = args.base_dir
    index_path = base / "catalog_index.json"
    state_path = base / "download_state.json"
    raw_dir = base / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)

    catalog = json.loads(index_path.read_text(encoding="utf-8"))
    state = json.loads(state_path.read_text(encoding="utf-8"))
    completed = state.setdefault("completed_books", {})

    missing = [e for e in catalog if e["meta"]["id"] not in completed]
    if args.limit:
        missing = missing[: args.limit]

    print(f"Catalog: {len(catalog)} | Completed: {len(completed)} | Missing to recover: {len(missing)}")
    if not missing:
        return

    session = requests.Session()
    adapter = requests.adapters.HTTPAdapter(pool_connections=100, pool_maxsize=100)
    session.mount("https://", adapter)
    session.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/128.0.0.0 Safari/537.36",
        "Referer": "https://rmrl.in/",
    })

    state_lock = threading.Lock()
    ok = 0
    fail = 0

    with ThreadPoolExecutor(max_workers=args.book_concurrency) as pool:
        futs = {
            pool.submit(recover_issue, session, entry, raw_dir, args.workers, args.dry_run): entry
            for entry in missing
        }
        for fut in as_completed(futs):
            entry = futs[fut]
            meta = entry["meta"]
            item_id = meta["id"]
            order_index = entry["order_index"]
            try:
                success, info, sz = fut.result()
                if success:
                    ok += 1
                    print(f"  [OK {ok}/{len(missing)}] [{item_id}] {info} ({sz / (1024*1024):.2f} MB)")
                    if not args.dry_run:
                        with state_lock:
                            completed[item_id] = {
                                "title_tam": meta["title"],
                                "author_tam": meta.get("author", ""),
                                "year": meta.get("year", ""),
                                "filename": info,
                                "size": sz,
                                "order_index": order_index,
                                "ia_identifier": build_ia_identifier(order_index, meta),
                                "collection_tag": "rmrl-periodical",
                                "date_iso": meta.get("date_iso", ""),
                                "date_display": meta.get("date_display", ""),
                                "volume": meta.get("volume", ""),
                                "pages_spec": meta.get("pages_spec", ""),
                                "acc_no": meta.get("acc_no", ""),
                                "place": meta.get("place", ""),
                                "publisher": meta.get("publisher", ""),
                                "subjects": meta.get("subjects", []),
                                "periodical_ta": meta.get("periodical_ta", ""),
                                "periodical_en": meta.get("periodical_en", ""),
                            }
                            state["total_bytes"] = sum(v.get("size", 0) for v in completed.values())
                            save_json_atomic(state_path, state)
                else:
                    fail += 1
                    print(f"  [FAIL] [{item_id}] {meta.get('title', '')}: {info}")
            except Exception as e:
                fail += 1
                print(f"  [ERR] [{item_id}]: {e}")

    print(f"\nRecovery complete: {ok} recovered, {fail} failed | Total tracked: {len(completed)}/{len(catalog)}")


if __name__ == "__main__":
    main()
