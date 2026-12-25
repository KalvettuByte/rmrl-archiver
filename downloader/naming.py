"""Filename sanitization, S3 key byte-length clamping, and disk resume helpers."""

from __future__ import annotations

import os
import re
from pathlib import Path

from downloader.catalog import BookMeta, CollectionKind

_INVALID_FS_CHARS = re.compile(r'[\\/*?:"<>|]')


def sanitize_filename(name: str, max_chars: int = 160) -> str:
    """Sanitize filenames for Windows/Linux while preserving Tamil Unicode characters."""
    mapped = _INVALID_FS_CHARS.sub("_", name)
    collapsed = " ".join(mapped.split())
    trimmed = collapsed[:max_chars].strip()
    return trimmed if trimmed else "Untitled_Book"


def build_filename_for(collection: CollectionKind, meta: BookMeta) -> str:
    """Build a sanitized PDF filename for `collection`, always starting with RMRL's item ID."""
    if collection == CollectionKind.BOOKS:
        parts = [meta.id]
        if meta.author.strip():
            parts.append(meta.author.strip())
        parts.append(meta.title.strip())
        base = " - ".join(parts)
        if meta.year.strip():
            base = f"{base} ({meta.year.strip()})"
        return f"{sanitize_filename(base, 160)}.pdf"

    if collection == CollectionKind.COLONIAL_RECORDS:
        base = f"{meta.id} - {meta.title.strip()}"
        if meta.year.strip():
            base = f"{base} ({meta.year.strip()})"
        return f"{sanitize_filename(base, 160)}.pdf"

    if collection == CollectionKind.MADRAS_ASSEMBLY_DEBATES:
        parts = [meta.id]
        if meta.volume.strip():
            parts.append(meta.volume.strip())
        parts.append(meta.title.strip())
        return f"{sanitize_filename(' - '.join(parts), 160)}.pdf"

    if collection == CollectionKind.RESEARCH_PAPERS:
        parts = [meta.id]
        if meta.author.strip():
            parts.append(meta.author.strip())
        parts.append(meta.title.strip())
        base = " - ".join(parts)
        if meta.year.strip():
            base = f"{base} ({meta.year.strip()})"
        return f"{sanitize_filename(base, 160)}.pdf"

    # CollectionKind.PERIODICALS
    segs = [f"RMRL_Periodical_{meta.id.strip()}", meta.title.strip()]
    if meta.volume.strip():
        segs.append(meta.volume.strip())
    if meta.date_display.strip():
        segs.append(meta.date_display.strip())
    elif meta.year.strip():
        segs.append(meta.year.strip())
    return f"{sanitize_filename(' - '.join(segs), 160)}.pdf"


def build_periodical_display_title(meta: BookMeta) -> str:
    """Build Archive.org Display Title: `RMRL_Periodical_<Tamil> (<English>) - <Vol> - <Date>`."""
    segs = [f"RMRL_Periodical_{meta.title.strip()}"]
    if meta.volume.strip():
        segs.append(meta.volume.strip())
    if meta.date_display.strip():
        segs.append(meta.date_display.strip())
    elif meta.year.strip():
        segs.append(meta.year.strip())
    return " - ".join(segs)


def make_safe_s3_key(filename: str, max_bytes: int = 200) -> str:
    """Truncate a `.pdf` filename on a UTF-8 char boundary so its S3 key fits within `max_bytes`."""
    raw_bytes = filename.encode("utf-8")
    if len(raw_bytes) <= max_bytes:
        return filename
    stem = filename[:-4] if filename.endswith(".pdf") else filename
    suffix = ".pdf"
    avail = max(0, max_bytes - len(suffix))
    stem_bytes = stem.encode("utf-8")[:avail]
    trimmed = stem_bytes.decode("utf-8", errors="ignore").rstrip()
    return f"{trimmed}{suffix}"


def leading_item_id(filename: str) -> str | None:
    """Extract a leading item ID prefix (e.g., `121569_19380301` or `rmrl-research-mahadevan-01`)."""
    if " - " not in filename:
        return None
    raw_head = filename.split(" - ", 1)[0].strip()
    head = raw_head.removeprefix("RMRL_Periodical_")
    if head and all(c.isascii() and (c.isalnum() or c in ("_", "-")) for c in head) and any(c.isdigit() for c in head):
        return head
    return None


def scan_existing_books(output_dir: Path | str) -> dict[str, str]:
    """Scan `output_dir` for existing valid PDFs (>1000 bytes) keyed by leading item ID."""
    existing: dict[str, str] = {}
    out_path = Path(output_dir)
    if not out_path.is_dir():
        return existing
    for entry in os.scandir(out_path):
        name = entry.name
        if not name.endswith(".pdf") or name.startswith(".tmp_"):
            continue
        item_id = leading_item_id(name)
        if not item_id:
            continue
        try:
            if entry.is_file() and entry.stat().st_size > 1000:
                existing[item_id] = name
        except OSError:
            continue
    return existing
