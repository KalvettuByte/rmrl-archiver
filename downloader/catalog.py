"""Catalog RSC stream and CloudFront `config.js` parsers for all RMRL collections."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any
from urllib.parse import unquote

from downloader.periodicals_translit import transliterate_periodical

CLOUDFRONT_BASE = "https://d2pqb2rl3mcws3.cloudfront.net"
RESEARCH_PAPERS_S3_BASE = "https://s3.us-east-1.amazonaws.com/rmrldl.in"

_ID_BOOK_RE = re.compile(r'"Id_book"\s*:\s*(\d+)')
_ASSEMBLY_ID_RE = re.compile(r'"ID"\s*:\s*"([^"]+)"')
_FLIPHTML5_VAR_RE = re.compile(r"var\s+fliphtml5_pages\s*=\s*(\[.*?\]);", re.DOTALL)
_FLIPHTML5_KEY_RE = re.compile(r"""["']?fliphtml5_pages["']?\s*:\s*(\[.*?\])""", re.DOTALL)
_TOTAL_PAGES_RE = re.compile(r"""totalPageCount["']?\s*[:=]\s*(\d+)""")
_DIRECT_PAGE_RE = re.compile(r"files/(?:page|thumb)/(\d+)\.(?:png|jpg)")
_PERIODICAL_LINK_RE = re.compile(r"""periodical\?title=([^"\\&']+)""")

_MONTH_MAP = {
    "jan": "01",
    "january": "01",
    "feb": "02",
    "february": "02",
    "mar": "03",
    "march": "03",
    "apr": "04",
    "april": "04",
    "may": "05",
    "jun": "06",
    "june": "06",
    "jul": "07",
    "july": "07",
    "aug": "08",
    "august": "08",
    "sep": "09",
    "sept": "09",
    "september": "09",
    "oct": "10",
    "october": "10",
    "nov": "11",
    "november": "11",
    "dec": "12",
    "december": "12",
}


class CollectionKind(str, Enum):
    BOOKS = "books"
    COLONIAL_RECORDS = "colonial-records"
    MADRAS_ASSEMBLY_DEBATES = "madras-assembly-debates"
    PERIODICALS = "periodicals"
    RESEARCH_PAPERS = "research-papers"

    def catalog_url(self, page: int) -> str:
        if self == CollectionKind.BOOKS:
            return f"https://rmrl.in/en/dl/books?page={page}"
        if self == CollectionKind.COLONIAL_RECORDS:
            return f"https://rmrl.in/en/dl/official-publications/colonial-records?page={page}"
        if self == CollectionKind.MADRAS_ASSEMBLY_DEBATES:
            return f"https://rmrl.in/en/dl/official-publications/madras-assembly-debates?page={page}"
        if self == CollectionKind.RESEARCH_PAPERS:
            return "https://rmrl.in/en/dl/research-papers"
        return "https://rmrl.in/en/dl/periodicals"

    def router_state_tree(self) -> str:
        trees = {
            CollectionKind.BOOKS: "%5B%22%22%2C%7B%22children%22%3A%5B%5B%22locale%22%2C%22en%22%2C%22d%22%5D%2C%7B%22children%22%3A%5B%22dl%22%2C%7B%22children%22%3A%5B%22books%22%2C%7B%22children%22%3A%5B%22__PAGE__%22%2C%7B%7D%5D%7D%5D%7D%5D%7D%5D%7D%2Cnull%2Cnull%2Ctrue%5D",
            CollectionKind.COLONIAL_RECORDS: "%5B%22%22%2C%7B%22children%22%3A%5B%5B%22locale%22%2C%22en%22%2C%22d%22%5D%2C%7B%22children%22%3A%5B%22dl%22%2C%7B%22children%22%3A%5B%22official-publications%22%2C%7B%22children%22%3A%5B%22colonial-records%22%2C%7B%22children%22%3A%5B%22__PAGE__%22%2C%7B%7D%5D%7D%5D%7D%5D%7D%5D%7D%2Cnull%2Cnull%2Ctrue%5D",
            CollectionKind.MADRAS_ASSEMBLY_DEBATES: "%5B%22%22%2C%7B%22children%22%3A%5B%5B%22locale%22%2C%22en%22%2C%22d%22%5D%2C%7B%22children%22%3A%5B%22dl%22%2C%7B%22children%22%3A%5B%22official-publications%22%2C%7B%22children%22%3A%5B%22madras-assembly-debates%22%2C%7B%22children%22%3A%5B%22__PAGE__%22%2C%7B%7D%5D%7D%5D%7D%5D%7D%5D%7D%2Cnull%2Cnull%2Ctrue%5D",
            CollectionKind.PERIODICALS: "%5B%22%22%2C%7B%22children%22%3A%5B%5B%22locale%22%2C%22en%22%2C%22d%22%5D%2C%7B%22children%22%3A%5B%22dl%22%2C%7B%22children%22%3A%5B%22periodicals%22%2C%7B%22children%22%3A%5B%22__PAGE__%22%2C%7B%7D%5D%7D%5D%7D%5D%7D%2Cnull%2Cnull%2Ctrue%5D",
        }
        return trees.get(self, "")

    def default_end_page(self) -> int:
        return {
            CollectionKind.BOOKS: 751,
            CollectionKind.COLONIAL_RECORDS: 15,
            CollectionKind.MADRAS_ASSEMBLY_DEBATES: 52,
            CollectionKind.PERIODICALS: 1,
            CollectionKind.RESEARCH_PAPERS: 1,
        }[self]

    def asset_base_url(self) -> str:
        if self == CollectionKind.RESEARCH_PAPERS:
            return RESEARCH_PAPERS_S3_BASE
        return CLOUDFRONT_BASE

    def cloudfront_asset_path(self, book_id: str) -> str:
        if self == CollectionKind.BOOKS:
            return book_id
        if self == CollectionKind.COLONIAL_RECORDS:
            return f"OP/{book_id}"
        if self == CollectionKind.MADRAS_ASSEMBLY_DEBATES:
            return f"OP/Assembly/{book_id}"
        if self == CollectionKind.RESEARCH_PAPERS:
            return book_id
        return f"Periodicals/{book_id}"

    def heartbeat_url(self) -> str:
        return {
            CollectionKind.BOOKS: f"{CLOUDFRONT_BASE}/1216/files/page/1.png",
            CollectionKind.COLONIAL_RECORDS: f"{CLOUDFRONT_BASE}/OP/31763/files/page/1.png",
            CollectionKind.MADRAS_ASSEMBLY_DEBATES: f"{CLOUDFRONT_BASE}/OP/Assembly/121569_19380301/files/page/1.png",
            CollectionKind.PERIODICALS: f"{CLOUDFRONT_BASE}/Periodicals/115836_194803_001_003/files/page/1.png",
            CollectionKind.RESEARCH_PAPERS: f"{RESEARCH_PAPERS_S3_BASE}/RP/IM/Dravidian%20Parallels%20in%20Proto%20Indian%20Script_1970/files/page/1.png",
        }[self]

    def collection_tag(self) -> str | None:
        return {
            CollectionKind.BOOKS: None,
            CollectionKind.COLONIAL_RECORDS: "rmrl-publication-colonial-record",
            CollectionKind.MADRAS_ASSEMBLY_DEBATES: "rmrl-publication-madras-assembly",
            CollectionKind.PERIODICALS: "rmrl-periodical",
            CollectionKind.RESEARCH_PAPERS: "rmrl-research-paper",
        }[self]

    def ia_identifier(self, order_index: int) -> str | None:
        tag = self.collection_tag()
        return f"{tag}-{order_index:06d}" if tag else None


@dataclass
class BookMeta:
    id: str = ""
    title: str = ""
    author: str = ""
    year: str = ""
    date_iso: str = ""
    date_display: str = ""
    volume: str = ""
    pages_spec: str = ""
    acc_no: str = ""
    place: str = ""
    publisher: str = ""
    subjects: list[str] = field(default_factory=list)
    periodical_ta: str = ""
    periodical_en: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v not in ("", [])}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> BookMeta:
        return cls(**{k: d[k] for k in cls.__dataclass_fields__ if k in d})


def _extract_enclosing_json_object(text: str, anchor_pos: int) -> str | None:
    start = text.rfind("{", 0, anchor_pos)
    if start < 0:
        return None
    depth = 0
    in_string = False
    escaped = False
    for idx in range(start, len(text)):
        ch = text[idx]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : idx + 1]
    return None


def _first_non_empty(obj: dict[str, Any], keys: tuple[str, ...]) -> str | None:
    for k in keys:
        val = obj.get(k)
        if isinstance(val, str):
            trimmed = val.strip()
            if trimmed:
                return trimmed
    return None


def _parse_iso_date_from_id(item_id: str) -> tuple[str, str]:
    if "_" in item_id:
        _, date_part = item_id.rsplit("_", 1)
        if len(date_part) == 8 and date_part.isdigit():
            y, m, d = date_part[0:4], date_part[4:6], date_part[6:8]
            return y, f"{y}-{m}-{d}"
    return "", ""


def _collect_subjects(obj: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for key in ("BT", "NT", "subject1", "subject2", "Geo_subject1", "Format"):
        val = obj.get(key)
        if isinstance(val, str):
            trimmed = val.strip()
            if trimmed and trimmed != "Book" and trimmed not in out:
                out.append(trimmed)
    return out


def _parse_periodical_date_iso(date_display: str, year_fallback: str) -> str:
    tokens = date_display.split()
    if len(tokens) == 3:
        t0, t1, t2 = tokens[0].strip(), tokens[1].strip(), tokens[2].strip()
        if len(t2) == 4 and t2.isdigit():
            # Format: "10 Sept. 1954"
            m = _MONTH_MAP.get(t1.rstrip(".").lower())
            day_digits = "".join(c for c in t0 if c.isdigit())
            if m and day_digits:
                return f"{t2}-{m}-{int(day_digits):02d}"
            # Format: "Sept. 10, 1954"
            m = _MONTH_MAP.get(t0.rstrip(".").lower())
            day_digits = "".join(c for c in t1.rstrip(",") if c.isdigit())
            if m and day_digits:
                return f"{t2}-{m}-{int(day_digits):02d}"
    if len(tokens) == 2:
        m = _MONTH_MAP.get(tokens[0].strip().rstrip(".").lower())
        if m and len(tokens[1]) == 4 and tokens[1].isdigit():
            return f"{tokens[1]}-{m}"
    return year_fallback


def parse_periodicals_index_html(html: str) -> list[str]:
    """Extract unique Tamil periodical titles from `https://rmrl.in/en/dl/periodicals` HTML."""
    titles: list[str] = []
    seen: set[str] = set()
    for m in _PERIODICAL_LINK_RE.finditer(html):
        decoded = unquote(m.group(1))
        if "%" not in decoded and decoded not in seen:
            seen.add(decoded)
            titles.append(decoded)
    return titles


def parse_periodical_issues_rsc(raw_text: str) -> list[BookMeta]:
    """Parse `\"issues\":[...]` from a periodical's Next.js RSC stream response."""
    idx = raw_text.find('"issues":[')
    if idx < 0:
        return []
    slice_text = raw_text[idx + len('"issues":') :]
    try:
        items, _ = json.JSONDecoder().raw_decode(slice_text)
    except json.JSONDecodeError:
        return []
    if not isinstance(items, list):
        return []

    books: list[BookMeta] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        file_id = _first_non_empty(item, ("File",))
        if not file_id or file_id in seen:
            continue
        seen.add(file_id)

        tamil_name = _first_non_empty(item, ("Name",)) or ""
        raw_eng = _first_non_empty(item, ("English",)) or ""
        english_name = transliterate_periodical(tamil_name, raw_eng)
        raw_year = item.get("Year")
        year = str(raw_year).strip() if isinstance(raw_year, (str, int)) else ""
        volume = _first_non_empty(item, ("Volume",)) or ""
        date_display = _first_non_empty(item, ("Date",)) or ""
        date_iso = _parse_periodical_date_iso(date_display, year)
        raw_pc = item.get("pageCount")
        pages_spec = str(raw_pc).strip() if isinstance(raw_pc, (str, int)) else ""
        title = f"{tamil_name} ({english_name})" if tamil_name else english_name
        subjects = [english_name]
        if tamil_name and tamil_name != english_name:
            subjects.append(tamil_name)

        books.append(
            BookMeta(
                id=file_id,
                title=title,
                year=year,
                date_iso=date_iso,
                date_display=date_display,
                volume=volume,
                pages_spec=pages_spec,
                subjects=subjects,
                periodical_ta=tamil_name,
                periodical_en=english_name,
            )
        )
    return books


def parse_catalog_rsc_for(collection: CollectionKind, raw_text: str) -> list[BookMeta]:
    """Parse book or official publication metadata records from a Next.js RSC stream response."""
    if collection == CollectionKind.PERIODICALS:
        return parse_periodical_issues_rsc(raw_text)

    books: list[BookMeta] = []
    seen: set[str] = set()

    if collection in (CollectionKind.BOOKS, CollectionKind.COLONIAL_RECORDS):
        for m in _ID_BOOK_RE.finditer(raw_text):
            b_id = m.group(1)
            if b_id in seen:
                continue
            obj_str = _extract_enclosing_json_object(raw_text, m.start())
            if not obj_str:
                continue
            try:
                data = json.loads(obj_str)
            except json.JSONDecodeError:
                continue
            if not isinstance(data, dict):
                continue

            title = _first_non_empty(data, ("Title_Tam", "Search_Title_Tam", "Title_Rom")) or f"Book_{b_id}"
            author = _first_non_empty(data, ("Author_Tam", "Search_author_Tam", "Author_Rom")) or ""
            raw_year = data.get("year")
            if isinstance(raw_year, str):
                year = "" if raw_year.strip() == "None" else raw_year.strip()
            elif isinstance(raw_year, int):
                year = str(raw_year)
            else:
                year = ""

            seen.add(b_id)
            books.append(
                BookMeta(
                    id=b_id,
                    title=title,
                    author=author,
                    year=year,
                    pages_spec=_first_non_empty(data, ("Page",)) or "",
                    acc_no=_first_non_empty(data, ("Acc_no",)) or "",
                    place=_first_non_empty(data, ("place_Tam",)) or "",
                    publisher=_first_non_empty(data, ("publisher_Tam", "Search_pub_Tam")) or "",
                    subjects=_collect_subjects(data),
                )
            )
    elif collection == CollectionKind.MADRAS_ASSEMBLY_DEBATES:
        for m in _ASSEMBLY_ID_RE.finditer(raw_text):
            b_id = m.group(1).strip()
            if not b_id or b_id in seen:
                continue
            obj_str = _extract_enclosing_json_object(raw_text, m.start())
            if not obj_str:
                continue
            try:
                data = json.loads(obj_str)
            except json.JSONDecodeError:
                continue
            if not isinstance(data, dict):
                continue

            title = _first_non_empty(data, ("Title", "Title_Tam")) or f"Debate_{b_id}"
            year, date_iso = _parse_iso_date_from_id(b_id)
            seen.add(b_id)
            books.append(
                BookMeta(
                    id=b_id,
                    title=title,
                    year=year,
                    date_iso=date_iso,
                    date_display=_first_non_empty(data, ("Date",)) or "",
                    volume=_first_non_empty(data, ("Volume",)) or "",
                    pages_spec=_first_non_empty(data, ("Pages",)) or "",
                )
            )

    return books


def _urls_from_pages_array(asset_path: str, pages: list[Any], base_url: str = CLOUDFRONT_BASE) -> list[str]:
    urls: list[str] = []
    for p in pages:
        rel: str | None = None
        if isinstance(p, dict):
            for k in ("l", "t", "n"):
                v = p.get(k)
                if isinstance(v, str):
                    rel = v
                    break
        elif isinstance(p, str):
            rel = p
        if rel:
            clean = rel.replace("files/thumb/", "files/page/").lstrip("/")
            if clean:
                urls.append(f"{base_url}/{asset_path}/{clean}")
    return urls


def parse_config_js(asset_path: str, js_text: str, base_url: str = CLOUDFRONT_BASE) -> list[str]:
    """Parse CloudFront/S3 `config.js` into ordered high-resolution page image URLs (Formats A–E)."""
    # Format A: var htmlConfig = { ... "fliphtml5_pages": [...] }
    if "htmlConfig" in js_text:
        start = js_text.find("{")
        end = js_text.rfind("}")
        if 0 <= start <= end:
            try:
                obj = json.loads(js_text[start : end + 1])
                if isinstance(obj, dict) and isinstance(obj.get("fliphtml5_pages"), list):
                    urls = _urls_from_pages_array(asset_path, obj["fliphtml5_pages"], base_url)
                    if urls:
                        return urls
            except json.JSONDecodeError:
                pass

    # Format B: var fliphtml5_pages = [...];
    m = _FLIPHTML5_VAR_RE.search(js_text)
    if m:
        try:
            pages = json.loads(m.group(1))
            if isinstance(pages, list):
                urls = _urls_from_pages_array(asset_path, pages, base_url)
                if urls:
                    return urls
        except json.JSONDecodeError:
            pass

    # Format C: "fliphtml5_pages": [...]
    m = _FLIPHTML5_KEY_RE.search(js_text)
    if m:
        try:
            pages = json.loads(m.group(1))
            if isinstance(pages, list):
                urls = _urls_from_pages_array(asset_path, pages, base_url)
                if urls:
                    return urls
        except json.JSONDecodeError:
            pass

    # Format D: totalPageCount fallback
    m = _TOTAL_PAGES_RE.search(js_text)
    if m:
        count = int(m.group(1))
        if count > 0:
            return [f"{base_url}/{asset_path}/files/page/{i}.png" for i in range(1, count + 1)]

    # Format E: direct page index scan fallback
    max_p = 0
    for m in _DIRECT_PAGE_RE.finditer(js_text):
        max_p = max(max_p, int(m.group(1)))
    if max_p > 0:
        return [f"{base_url}/{asset_path}/files/page/{i}.png" for i in range(1, max_p + 1)]

    return []


def parse_research_papers_html(html: str, sub_slug: str, s3_prefix: str, author: str) -> list[BookMeta]:
    """Parse `/en/dl/research-papers/<sub_slug>` HTML into deduplicated `BookMeta` records.

    Stores the S3 asset path (`<s3_prefix>/<raw_id>`) in `acc_no` and the final IA identifier
    (`rmrl-research-<sub_slug>-01`..`N`) in `id`.
    """
    from html import unescape

    pattern = re.compile(
        rf'<a[^>]+href="/en/dl/research-papers/{re.escape(sub_slug)}/ebook\?id=([^"]*)"[^>]*>(.*?)</a>',
        re.S,
    )
    out: list[BookMeta] = []
    seen_ids: set[str] = set()
    seq = 0
    for m in pattern.finditer(html):
        raw_id = unquote(unescape(m.group(1))).strip()
        inner = unescape(re.sub(r"<[^>]+>", "", m.group(2)))
        title = re.sub(r"\s+", " ", inner).strip()
        if not raw_id or raw_id in seen_ids:
            continue
        seen_ids.add(raw_id)
        seq += 1

        year = ""
        ym = re.search(r"\((\d{4})\)\s*$", title)
        if ym:
            year = ym.group(1)
            title = title[: ym.start()].strip()

        out.append(
            BookMeta(
                id=f"rmrl-research-{sub_slug}-{seq:02d}",
                title=title,
                author=author,
                year=year,
                acc_no=f"{s3_prefix}/{raw_id}",
                subjects=["rmrl-research-paper", f"rmrl-research-{sub_slug}", author],
            )
        )
    return out
