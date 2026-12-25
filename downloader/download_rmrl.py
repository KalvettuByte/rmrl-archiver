"""RMRL Concurrent Python Downloader & Lossless PDF Assembler.

Uses `requests.Session` connection pooling, `ThreadPoolExecutor` concurrency,
and `compressor.pdf_engine` lossless PDF assembly and verification.
"""

from __future__ import annotations

import argparse
import json
import signal
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests
from requests.adapters import HTTPAdapter

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from compressor.pdf_engine import build_pdf_from_images, save_bytes_atomic, save_json_atomic, verify_pdf_mem
from downloader.catalog import (
    CLOUDFRONT_BASE,
    BookMeta,
    CollectionKind,
    parse_catalog_rsc_for,
    parse_config_js,
    parse_periodical_issues_rsc,
    parse_periodicals_index_html,
    parse_research_papers_html,
)
from downloader.naming import (
    build_filename_for,
    build_periodical_display_title,
    make_safe_s3_key,
    scan_existing_books,
)
from downloader.periodicals_translit import build_periodical_ia_identifier


def _load_state(path: Path) -> dict[str, Any]:
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and "completed_books" in data:
                return data
        except Exception:
            pass
    return {"current_page": 1, "completed_books": {}, "total_bytes": 0}


def build_http_session(pool_size: int = 200) -> requests.Session:
    """Create a pooled `requests.Session` matching RMRL browser headers."""
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
            ),
            "Referer": "https://rmrl.in/",
        }
    )
    adapter = HTTPAdapter(pool_connections=pool_size, pool_maxsize=pool_size)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


def is_ip_healthy(session: requests.Session, heartbeat_url: str) -> bool:
    try:
        resp = session.get(heartbeat_url, timeout=10)
        return resp.status_code == 200 and len(resp.content) > 0
    except Exception:
        return False


def fetch_catalog_page(
    session: requests.Session,
    collection: CollectionKind,
    page: int,
    shutdown: threading.Event,
) -> list[BookMeta]:
    url = collection.catalog_url(page)
    for attempt in range(4):
        if shutdown.is_set():
            return []
        try:
            resp = session.get(
                url,
                headers={
                    "RSC": "1",
                    "Next-Router-State-Tree": collection.router_state_tree(),
                },
                timeout=25,
            )
            if resp.status_code in (429, 403):
                print(
                    f"[CRITICAL ALERT] HTTP {resp.status_code} detected on catalog page {page}; halting cleanly.",
                    file=sys.stderr,
                )
                shutdown.set()
                return []
            if resp.status_code != 200:
                print(f"  [WARN] Catalog page {page} HTTP {resp.status_code} (attempt {attempt + 1}/4)", file=sys.stderr)
                time.sleep(2)
                continue
            return parse_catalog_rsc_for(collection, resp.text)
        except Exception as e:
            print(f"  [WARN] Catalog page {page} exception: {e} (attempt {attempt + 1}/4)", file=sys.stderr)
            time.sleep(2)
    return []


def fetch_book_manifest(
    session: requests.Session,
    collection: CollectionKind,
    book_id: str,
    shutdown: threading.Event,
    acc_no: str = "",
) -> list[str]:
    if collection == CollectionKind.RESEARCH_PAPERS:
        base_url = collection.asset_base_url()
        asset_path = quote(acc_no, safe="/")
    else:
        base_url = CLOUDFRONT_BASE
        asset_path = collection.cloudfront_asset_path(book_id)
    config_url = f"{base_url}/{asset_path}/javascript/config.js"
    for _ in range(3):
        if shutdown.is_set():
            return []
        try:
            resp = session.get(config_url, timeout=15)
            if resp.status_code in (429, 403):
                if is_ip_healthy(session, collection.heartbeat_url()):
                    return []
                print(
                    f"[CRITICAL ALERT] Real throttling HTTP {resp.status_code} on {config_url}; halting cleanly.",
                    file=sys.stderr,
                )
                shutdown.set()
                return []
            if resp.status_code != 200:
                return []
            return parse_config_js(asset_path, resp.text, base_url=base_url)
        except Exception:
            time.sleep(0.5)
    return []


def download_page_image(
    session: requests.Session,
    url: str,
    heartbeat_url: str,
    shutdown: threading.Event,
) -> bytes | None:
    max_attempts = 5
    last_err = ""
    for attempt in range(max_attempts):
        if shutdown.is_set():
            return None
        try:
            resp = session.get(url, timeout=20)
            if resp.status_code in (429, 403):
                if is_ip_healthy(session, heartbeat_url):
                    print(f"  [PAGE_ERR] {url} -> HTTP {resp.status_code} (asset denied/missing)", file=sys.stderr)
                    return None
                print(f"[CRITICAL ALERT] CloudFront rate limit HTTP {resp.status_code} on {url}; halting cleanly.", file=sys.stderr)
                shutdown.set()
                return None
            if resp.status_code == 404:
                print(f"  [PAGE_ERR] {url} -> HTTP 404 (not found on CloudFront)", file=sys.stderr)
                return None
            if resp.status_code == 200:
                if resp.content:
                    return resp.content
                last_err = "empty 200 body"
            else:
                last_err = f"HTTP {resp.status_code}"
        except Exception as e:
            last_err = f"request error: {e}"
        if attempt + 1 < max_attempts:
            time.sleep(0.4 * (2**attempt))
    print(f"  [PAGE_ERR] {url} failed after {max_attempts} attempts ({last_err})", file=sys.stderr)
    return None


def process_single_book(
    session: requests.Session,
    collection: CollectionKind,
    meta: BookMeta,
    output_dir: Path,
    workers: int,
    shutdown: threading.Event,
) -> tuple[str, int, float]:
    filename = build_filename_for(collection, meta)
    out_path = output_dir / filename
    if out_path.exists() and out_path.stat().st_size > 1000:
        return filename, 0, 0.0

    page_urls = fetch_book_manifest(session, collection, meta.id, shutdown, acc_no=meta.acc_no)
    if not page_urls:
        raise RuntimeError("NO_MANIFEST")

    total_pages = len(page_urls)
    print(f"  [STREAMING] [{meta.id}] {filename} ({total_pages} pages)")
    t0 = time.monotonic()
    hb = collection.heartbeat_url()

    buffers: list[bytes | None] = [None] * total_pages
    with ThreadPoolExecutor(max_workers=max(1, workers)) as img_pool:
        fut_map = {
            img_pool.submit(download_page_image, session, url, hb, shutdown): idx
            for idx, url in enumerate(page_urls)
        }
        for fut in as_completed(fut_map):
            idx = fut_map[fut]
            buffers[idx] = fut.result()

    elapsed = max(0.01, time.monotonic() - t0)
    dl_rate = total_pages / elapsed

    if any(b is None for b in buffers):
        raise RuntimeError("INCOMPLETE_PAGES")
    pages = [b for b in buffers if b is not None]

    author: str | None
    if meta.author.strip():
        author = meta.author
    elif collection != CollectionKind.BOOKS:
        author = "Roja Muthiah Research Library"
    else:
        author = None

    pdf_bytes = build_pdf_from_images(pages, meta.title, author, "RMRL-Python-Archiver")
    verify_pdf_mem(pdf_bytes, total_pages)
    save_bytes_atomic(out_path, pdf_bytes)
    return filename, total_pages, dl_rate


def build_description(collection: CollectionKind, order_index: int, meta: BookMeta) -> str:
    parts = [
        "Digitized from the Roja Muthiah Research Library (RMRL) digital archive (https://rmrl.in)."
    ]
    if collection == CollectionKind.PERIODICALS and meta.title:
        parts.append(f"Periodical: {meta.title}.")
    elif collection == CollectionKind.RESEARCH_PAPERS and meta.author:
        parts.append(f"Author: {meta.author}.")
    parts.append(f"Catalog ID: {meta.id}.")
    if order_index > 0 and collection != CollectionKind.RESEARCH_PAPERS:
        parts.append(f"Archive Order: #{order_index:06d}.")
    if meta.acc_no and collection != CollectionKind.RESEARCH_PAPERS:
        parts.append(f"Shelf Mark: {meta.acc_no}.")
    if meta.place:
        parts.append(f"Place: {meta.place}.")
    if meta.publisher:
        parts.append(f"Publisher: {meta.publisher}.")
    if meta.volume:
        parts.append(f"Volume: {meta.volume}.")
    if meta.date_display:
        label = "Issue Date" if collection == CollectionKind.PERIODICALS else "Session Date"
        parts.append(f"{label}: {meta.date_display}.")
    if meta.pages_spec:
        label = (
            "Pages"
            if collection in (CollectionKind.MADRAS_ASSEMBLY_DEBATES, CollectionKind.PERIODICALS)
            else "Physical"
        )
        parts.append(f"{label}: {meta.pages_spec.strip().rstrip('.')}.")
    if meta.year:
        parts.append(f"Publication Year: {meta.year}.")
    return (
        f"{' '.join(parts)}<br>Scraped from rmrl.in HTML flipbooks to pdf by "
        '<a href="https://github.com/KalvettuByte">KalvettuByte</a>.'
    )


def build_manifest_entries(collection: CollectionKind, state: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    tag = collection.collection_tag() or "rmrl-books"
    for item_id, entry in state.get("completed_books", {}).items():
        order_index = entry.get("order_index") or 0
        ia_identifier = entry.get("ia_identifier", "")
        if not ia_identifier:
            if collection == CollectionKind.RESEARCH_PAPERS:
                ia_identifier = item_id
            elif collection == CollectionKind.PERIODICALS and order_index > 0:
                ia_identifier = build_periodical_ia_identifier(
                    order_index,
                    entry.get("periodical_en", ""),
                    entry.get("volume", ""),
                    entry.get("date_display", ""),
                )
            elif order_index > 0:
                ia_identifier = collection.ia_identifier(order_index) or f"rmrl_{item_id}"
            else:
                ia_identifier = f"rmrl_{item_id}"

        meta_tmp = BookMeta(
            id=item_id,
            title=entry.get("title_tam", ""),
            author=entry.get("author_tam", ""),
            year=entry.get("year", ""),
            date_iso=entry.get("date_iso", ""),
            date_display=entry.get("date_display", ""),
            volume=entry.get("volume", ""),
            pages_spec=entry.get("pages_spec", ""),
            acc_no=entry.get("acc_no", ""),
            place=entry.get("place", ""),
            publisher=entry.get("publisher", ""),
            subjects=entry.get("subjects", []),
            periodical_ta=entry.get("periodical_ta", ""),
            periodical_en=entry.get("periodical_en", ""),
        )

        if collection == CollectionKind.MADRAS_ASSEMBLY_DEBATES:
            title = meta_tmp.title
            if meta_tmp.volume:
                title += f" - {meta_tmp.volume}"
            if meta_tmp.date_display:
                title += f" ({meta_tmp.date_display})"
        elif collection == CollectionKind.PERIODICALS:
            title = build_periodical_display_title(meta_tmp)
        else:
            title = meta_tmp.title

        if collection == CollectionKind.BOOKS:
            creator = meta_tmp.author or "Unknown"
            language: str | list[str] = "tam"
            base_subjects = ["Tamil literature", "RMRL", "Roja Muthiah Research Library", "Tamil books"]
        elif collection == CollectionKind.COLONIAL_RECORDS:
            creator = "Roja Muthiah Research Library"
            language = ["eng", "tam"]
            base_subjects = [
                "rmrl-publication-colonial-record",
                "RMRL",
                "Roja Muthiah Research Library",
                "Colonial Records",
                "Official publications",
            ]
        elif collection == CollectionKind.MADRAS_ASSEMBLY_DEBATES:
            creator = "Roja Muthiah Research Library"
            language = ["eng", "tam"]
            base_subjects = [
                "rmrl-publication-madras-assembly",
                "RMRL",
                "Roja Muthiah Research Library",
                "Madras Legislative Assembly Debates",
                "Official publications",
            ]
        elif collection == CollectionKind.RESEARCH_PAPERS:
            has_tamil = any("\u0B80" <= ch <= "\u0BFF" for ch in meta_tmp.title)
            creator = meta_tmp.author or "Unknown"
            language = "tam" if has_tamil else "eng"
            base_subjects = [
                "rmrl-research-paper",
                "RMRL",
                "Roja Muthiah Research Library",
                "Research Papers",
            ]
        else:
            creator = "Roja Muthiah Research Library"
            language = ["tam", "eng"]
            base_subjects = [
                "rmrl-periodical",
                "RMRL",
                "Roja Muthiah Research Library",
                "Tamil Periodicals",
            ]

        all_subjects = list(base_subjects)
        for s in meta_tmp.subjects:
            if s not in all_subjects:
                all_subjects.append(s)

        record: dict[str, Any] = {
            "order_index": order_index,
            "rmrl_id": item_id,
            "ia_identifier": ia_identifier,
            "collection_tag": tag,
            "filename": entry["filename"],
            "ia_key": make_safe_s3_key(entry["filename"], 200),
            "title": title,
            "creator": creator,
            "date": meta_tmp.date_iso or meta_tmp.year,
            "year": meta_tmp.year,
            "language": language,
            "contributor": "Roja Muthiah Research Library",
            "subject": "; ".join(all_subjects),
            "description": build_description(collection, order_index, meta_tmp),
        }
        if meta_tmp.publisher:
            record["publisher"] = meta_tmp.publisher
        if meta_tmp.place:
            record["location"] = meta_tmp.place
        if meta_tmp.acc_no and collection != CollectionKind.RESEARCH_PAPERS:
            record["call_number"] = meta_tmp.acc_no
        out.append(record)

    out.sort(key=lambda r: (r["order_index"], r["rmrl_id"]))
    return out


def load_or_build_catalog_index(
    session: requests.Session,
    collection: CollectionKind,
    index_path: Path,
    scan_end_page: int,
    shutdown: threading.Event,
) -> list[dict[str, Any]]:
    if index_path.exists():
        try:
            existing = json.loads(index_path.read_text(encoding="utf-8"))
            if isinstance(existing, list) and existing:
                print(f"  [INDEX] Loaded {len(existing)} catalog entries from {index_path}")
                return existing
        except Exception:
            pass

    seen: set[str] = set()
    entries: list[dict[str, Any]] = []
    if collection == CollectionKind.PERIODICALS:
        print("  [INDEX] Fetching periodicals list from https://rmrl.in/en/dl/periodicals ...")
        try:
            resp = session.get("https://rmrl.in/en/dl/periodicals", timeout=25)
            index_html = resp.text if resp.status_code == 200 else ""
        except Exception as e:
            print(f"  [WARN] Periodicals index error: {e}", file=sys.stderr)
            index_html = ""
        titles = parse_periodicals_index_html(index_html)
        print(f"  [INDEX] Found {len(titles)} periodicals; fetching issue manifests...")
        for idx, tamil_title in enumerate(titles):
            if shutdown.is_set():
                break
            url = f"https://rmrl.in/en/dl/periodicals/periodical?title={quote(tamil_title)}"
            rsc_text = ""
            for attempt in range(4):
                if shutdown.is_set():
                    break
                try:
                    resp = session.get(url, headers={"RSC": "1"}, timeout=25)
                    if resp.status_code == 200:
                        rsc_text = resp.text
                        break
                    if resp.status_code in (429, 403):
                        print(
                            f"[CRITICAL ALERT] HTTP {resp.status_code} on periodical {idx + 1}; halting cleanly.",
                            file=sys.stderr,
                        )
                        shutdown.set()
                        break
                except Exception:
                    pass
                time.sleep(1 + attempt)
            issues = parse_periodical_issues_rsc(rsc_text)
            print(f"    [{idx + 1:02d}/{len(titles)}] {tamil_title} -> {len(issues)} issues")
            for meta in issues:
                if meta.id not in seen:
                    seen.add(meta.id)
                    entries.append(
                        {"order_index": len(entries) + 1, "page": 1, "meta": meta.to_dict()}
                    )
    elif collection == CollectionKind.RESEARCH_PAPERS:
        import re as _re
        for sub_slug, s3_prefix, author in [
            ("mahadevan", "RP/IM", "Iravatham Mahadevan"),
            ("balakrishnan", "RP/BK", "R. Balakrishnan"),
        ]:
            if shutdown.is_set():
                break
            url = f"https://rmrl.in/en/dl/research-papers/{sub_slug}"
            print(f"  [INDEX] Fetching {author} papers from {url} ...")
            resp = session.get(url, timeout=25)
            papers = parse_research_papers_html(resp.text, sub_slug, s3_prefix, author) if resp.status_code == 200 else []
            # Fill missing year from /ebook?id=<raw_id> header `<Collection> / <Title>, <Year>`
            for meta in papers:
                if shutdown.is_set():
                    break
                if not meta.year:
                    raw_id = meta.acc_no.split("/", 2)[2]
                    try:
                        er = session.get(
                            f"https://rmrl.in/en/dl/research-papers/{sub_slug}/ebook?id={quote(raw_id)}",
                            timeout=20,
                        )
                        if er.status_code == 200:
                            clean_html = _re.sub(r"<!--.*?-->", "", er.text)
                            ym = _re.search(r",\s*((?:19|20)\d{2})\s*</div>", clean_html)
                            if ym:
                                meta.year = ym.group(1)
                    except Exception:
                        pass
                entries.append({"order_index": len(entries) + 1, "page": 1, "meta": meta.to_dict()})
            print(f"    -> {len(papers)} unique papers indexed for {author}")
    else:
        print(
            f"  [INDEX] Crawling pages 1..={scan_end_page} to lock sequential order_index (000001..N)..."
        )
        for page in range(1, scan_end_page + 1):
            if shutdown.is_set():
                break
            items = fetch_catalog_page(session, collection, page, shutdown)
            for meta in items:
                if meta.id not in seen:
                    seen.add(meta.id)
                    entries.append(
                        {"order_index": len(entries) + 1, "page": page, "meta": meta.to_dict()}
                    )

    if entries and not shutdown.is_set():
        save_json_atomic(index_path, entries)
    print(f"  [INDEX] Locked {len(entries)} items into {index_path}")
    return entries


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="download_rmrl",
        description="RMRL Concurrent Python Downloader & Lossless PDF Assembler",
    )
    parser.add_argument(
        "--collection",
        choices=[c.value for c in CollectionKind],
        default=CollectionKind.BOOKS.value,
        help="Collection to archive",
    )
    parser.add_argument("--start-page", type=int, default=None, help="Catalog page to start from")
    parser.add_argument("--end-page", type=int, default=None, help="Catalog page to end at")
    parser.add_argument("-o", "--output-dir", default="books", help="Output directory for PDFs")
    parser.add_argument(
        "-s", "--state-file", default="download_state.json", help="State JSON file path"
    )
    parser.add_argument(
        "--index-file", default=None, help="Catalog index snapshot path for deterministic ordering"
    )
    parser.add_argument(
        "--manifest-file", default=None, help="Optional IA upload manifest JSON output path"
    )
    parser.add_argument(
        "-b", "--book-concurrency", type=int, default=4, help="Simultaneous books to download"
    )
    parser.add_argument(
        "-w", "--workers", type=int, default=8, help="Concurrent image workers per book"
    )
    parser.add_argument("--limit", type=int, default=None, help="Max new books to archive")
    parser.add_argument(
        "--delay", type=float, default=0.0, help="Cooldown delay between books in seconds"
    )
    args = parser.parse_args()

    collection = CollectionKind(args.collection)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    state_file = Path(args.state_file)
    manifest_file = Path(args.manifest_file) if args.manifest_file else None

    state = _load_state(state_file)
    start_page = args.start_page if args.start_page is not None else max(1, state.get("current_page", 1))
    end_page = args.end_page if args.end_page is not None else collection.default_end_page()

    existing_on_disk = scan_existing_books(output_dir)
    state_lock = threading.Lock()
    in_flight: set[str] = set()
    shutdown = threading.Event()
    archived_count = 0

    def _on_sigint(_sig: int, _frame: Any) -> None:
        print("\n[PAUSED] Ctrl+C received. Draining active books and flushing state...")
        shutdown.set()

    signal.signal(signal.SIGINT, _on_sigint)
    session = build_http_session()
    thread_local = threading.local()

    def get_worker_session() -> requests.Session:
        s = getattr(thread_local, "session", None)
        if s is None:
            s = build_http_session(pool_size=max(32, args.workers * 2))
            thread_local.session = s
        return s

    print("=" * 90)
    print(f"  RMRL PYTHON CONCURRENT ARCHIVER ({collection.value}) | ZERO-LOSS LOSSLESS PDF")
    print(
        f"  Pages: {start_page}..={end_page} | Output: {output_dir} | "
        f"Books: {args.book_concurrency} | ImgWorkers: {args.workers}"
    )
    print("=" * 90)

    queue: list[tuple[int, int | None, BookMeta]] = []
    if collection != CollectionKind.BOOKS:
        index_path = (
            Path(args.index_file)
            if args.index_file
            else (state_file.parent if str(state_file.parent) not in ("", ".") else Path("."))
            / "catalog_index.json"
        )
        full_end = max(collection.default_end_page(), end_page)
        indexed = load_or_build_catalog_index(session, collection, index_path, full_end, shutdown)
        for entry in indexed:
            pg = int(entry.get("page", 1))
            if start_page <= pg <= end_page:
                queue.append((pg, int(entry["order_index"]), BookMeta.from_dict(entry["meta"])))

    def _run_book(page: int, order_index: int | None, book: BookMeta) -> None:
        nonlocal archived_count
        try:
            filename, pages, rate = process_single_book(
                get_worker_session(), collection, book, output_dir, args.workers, shutdown
            )
            if pages > 0:
                sz = (output_dir / filename).stat().st_size
                with state_lock:
                    existing_on_disk[book.id] = filename
                    state["current_page"] = page
                    if order_index is not None:
                        if collection == CollectionKind.RESEARCH_PAPERS:
                            ia_identifier = book.id
                        elif collection == CollectionKind.PERIODICALS:
                            ia_identifier = build_periodical_ia_identifier(
                                order_index, book.periodical_en, book.volume, book.date_display
                            )
                        else:
                            ia_identifier = collection.ia_identifier(order_index) or ""
                    else:
                        ia_identifier = ""
                    state["completed_books"][book.id] = {
                        "title_tam": book.title,
                        "author_tam": book.author,
                        "year": book.year,
                        "filename": filename,
                        "size": sz,
                        "order_index": order_index,
                        "ia_identifier": ia_identifier,
                        "collection_tag": collection.collection_tag() or "",
                        "date_iso": book.date_iso,
                        "date_display": book.date_display,
                        "volume": book.volume,
                        "pages_spec": book.pages_spec,
                        "acc_no": book.acc_no,
                        "place": book.place,
                        "publisher": book.publisher,
                        "subjects": book.subjects,
                        "periodical_ta": book.periodical_ta,
                        "periodical_en": book.periodical_en,
                    }
                    state["total_bytes"] = sum(e["size"] for e in state["completed_books"].values())
                    save_json_atomic(state_file, state)
                    archived_count += 1
                    done_n = archived_count
                    if manifest_file is not None and done_n % 25 == 0:
                        save_json_atomic(manifest_file, build_manifest_entries(collection, state))
                ia_suffix = f" | IA: {ia_identifier}" if ia_identifier else ""
                print(
                    f"  [OK SAVED] [{book.id}] {filename} ({sz / (1024 * 1024):.2f} MB, "
                    f"{pages}p [{rate:.1f}p/s]){ia_suffix} | Session: {done_n}"
                )
        except Exception as err:
            print(f"  [SKIP/ERR] [{book.id}] {book.title}: {err}", file=sys.stderr)
        finally:
            with state_lock:
                in_flight.discard(book.id)
            if args.delay > 0:
                time.sleep(args.delay)

    submitted_new = 0
    with ThreadPoolExecutor(max_workers=max(1, args.book_concurrency)) as pool:
        futures = []
        if collection == CollectionKind.BOOKS:
            for page in range(start_page, end_page + 1):
                if shutdown.is_set():
                    break
                print(f"\n>>> SCANNING CATALOG PAGE {page} OF {end_page} <<<")
                books = fetch_catalog_page(session, collection, page, shutdown)
                if not books:
                    print(f"  [INFO] No books found on Page {page}.")
                    continue
                for book in books:
                    if shutdown.is_set() or (args.limit is not None and submitted_new >= args.limit):
                        break
                    with state_lock:
                        if (
                            book.id in existing_on_disk
                            or book.id in state["completed_books"]
                            or book.id in in_flight
                        ):
                            continue
                        in_flight.add(book.id)
                    submitted_new += 1
                    futures.append(pool.submit(_run_book, page, None, book))
                if args.limit is not None and submitted_new >= args.limit:
                    break
        else:
            for page, order_index, book in queue:
                if shutdown.is_set() or (args.limit is not None and submitted_new >= args.limit):
                    break
                with state_lock:
                    if (
                        book.id in existing_on_disk
                        or book.id in state["completed_books"]
                        or book.id in in_flight
                    ):
                        continue
                    in_flight.add(book.id)
                submitted_new += 1
                futures.append(pool.submit(_run_book, page, order_index, book))

        for fut in as_completed(futures):
            fut.result()

    save_json_atomic(state_file, state)
    if manifest_file is not None:
        entries = build_manifest_entries(collection, state)
        save_json_atomic(manifest_file, entries)
        print(f"Manifest saved: {manifest_file} ({len(entries)} entries)")

    print(
        f"\nDone. Newly archived: {archived_count} | "
        f"Total tracked: {len(state['completed_books'])} | Output: {output_dir}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
