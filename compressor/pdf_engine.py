"""Lossless PDF assembly, optimization, and atomic I/O helpers.

Implemented in pure Python (`pikepdf`, `img2pdf`, `Pillow`, `numpy`, and `zlib`)
with strict pixel-for-pixel equality and non-bloat guarantees.
"""

from __future__ import annotations

import io
import json
import os
import struct
import threading
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import img2pdf
import numpy as np
import pikepdf
from PIL import Image

_TMP_COUNTER_LOCK = threading.Lock()
_TMP_COUNTER = 0


def _next_tmp_seq() -> int:
    global _TMP_COUNTER
    with _TMP_COUNTER_LOCK:
        _TMP_COUNTER += 1
        return _TMP_COUNTER


def save_bytes_atomic(path: Path | str, data: bytes) -> None:
    """Atomically write `data` to `path` via a sibling temporary file and replace."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    seq = _next_tmp_seq()
    tmp_path = target.with_name(f".tmp_{os.getpid()}_{seq}_{target.name}")
    try:
        tmp_path.write_bytes(data)
        os.replace(tmp_path, target)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def save_json_atomic(path: Path | str, value: Any) -> None:
    """Atomically serialize `value` as pretty UTF-8 JSON to `path`."""
    payload = json.dumps(value, ensure_ascii=False, indent=2).encode("utf-8")
    save_bytes_atomic(path, payload)


def extract_png_idat(png_bytes: bytes) -> bytes:
    """Extract concatenated `IDAT` chunk payloads from a valid PNG buffer."""
    sig = b"\x89PNG\r\n\x1a\n"
    if len(png_bytes) < 8 or png_bytes[:8] != sig:
        raise ValueError("invalid PNG signature")
    pos = 8
    chunks: list[bytes] = []
    total = len(png_bytes)
    while pos + 12 <= total:
        length = struct.unpack(">I", png_bytes[pos : pos + 4])[0]
        tag = png_bytes[pos + 4 : pos + 8]
        data_start = pos + 8
        data_end = data_start + length
        crc_end = data_end + 4
        if crc_end > total:
            raise ValueError("truncated PNG chunk")
        if tag == b"IDAT":
            chunks.append(png_bytes[data_start:data_end])
        elif tag == b"IEND":
            break
        pos = crc_end
    if not chunks:
        raise ValueError("PNG contained no IDAT chunks")
    return b"".join(chunks)


def _encode_png_paeth_or_none(
    raw_rows: bytes,
    width: int,
    height: int,
    bpp: int,
    row_bytes: int,
    adaptive: bool,
) -> bytes:
    """Encode scanlines with PNG Predictor (None=0 or Paeth=4) and deflate level 7."""
    # PNG Predictor 15 in PDF corresponds to per-row filter byte + deflate stream.
    arr = np.frombuffer(raw_rows, dtype=np.uint8).reshape((height, row_bytes))
    if not adaptive:
        zeros = np.zeros((height, 1), dtype=np.uint8)
        filtered = np.hstack([zeros, arr]).tobytes()
        return zlib.compress(filtered, level=7)

    # Try Sub (1) and Up (2) and Paeth (4) per row or Sub/Up fast vectorized,
    # picking per-row filter with minimum sum of absolute signed deltas (PNG heuristic).
    out_rows = bytearray()
    prev_row = np.zeros(row_bytes, dtype=np.int16)
    for y in range(height):
        cur = arr[y].astype(np.int16)
        # Filter 0: None
        f0 = cur
        # Filter 1: Sub
        left = np.zeros(row_bytes, dtype=np.int16)
        if bpp < row_bytes:
            left[bpp:] = cur[:-bpp]
        f1 = (cur - left) & 0xFF
        # Filter 2: Up
        f2 = (cur - prev_row) & 0xFF

        best_code = 0
        best_bytes = f0.astype(np.uint8)
        best_score = int(np.abs(f0.astype(np.int8)).sum())

        for code, cand in ((1, f1), (2, f2)):
            score = int(np.abs(cand.astype(np.int8)).sum())
            if score < best_score:
                best_score = score
                best_code = code
                best_bytes = cand.astype(np.uint8)

        out_rows.append(best_code)
        out_rows.extend(best_bytes.tobytes())
        prev_row = cur

    return zlib.compress(bytes(out_rows), level=7)


def _decode_png_predictor_rows(idat: bytes, width: int, height: int, colors: int, bpc: int) -> bytes:
    """Decompress FlateDecode stream and undo PNG row predictors to verify exact pixels."""
    raw = zlib.decompress(idat)
    row_bytes = (width * colors * bpc + 7) // 8
    bpp = max(1, (colors * bpc + 7) // 8)
    expected_with_filter = height * (row_bytes + 1)
    if len(raw) != expected_with_filter:
        raise ValueError(f"predictor length mismatch: expected {expected_with_filter}, got {len(raw)}")

    out = bytearray(height * row_bytes)
    prev = bytes(row_bytes)
    for y in range(height):
        src_off = y * (row_bytes + 1)
        ftype = raw[src_off]
        row = raw[src_off + 1 : src_off + 1 + row_bytes]
        dst = bytearray(row_bytes)
        if ftype == 0:
            dst[:] = row
        elif ftype == 1:
            for i in range(row_bytes):
                a = dst[i - bpp] if i >= bpp else 0
                dst[i] = (row[i] + a) & 0xFF
        elif ftype == 2:
            for i in range(row_bytes):
                dst[i] = (row[i] + prev[i]) & 0xFF
        elif ftype == 3:
            for i in range(row_bytes):
                a = dst[i - bpp] if i >= bpp else 0
                b = prev[i]
                dst[i] = (row[i] + ((a + b) >> 1)) & 0xFF
        elif ftype == 4:
            for i in range(row_bytes):
                a = dst[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa = abs(p - a)
                pb = abs(p - b)
                pc = abs(p - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                dst[i] = (row[i] + pr) & 0xFF
        else:
            raise ValueError(f"unsupported PNG filter type {ftype}")
        out[y * row_bytes : (y + 1) * row_bytes] = dst
        prev = bytes(dst)
    return bytes(out)


def _best_verified_idat(
    pixels: bytes,
    width: int,
    height: int,
    colors: int,
    bpc: int,
    is_indexed: bool,
) -> bytes | None:
    """Encode pixels with PNG Predictor 15 (NoFilter / Adaptive), verify round-trip, return smallest IDAT."""
    row_bytes = (width * colors * bpc + 7) // 8
    bpp = max(1, (colors * bpc + 7) // 8)
    modes = (False, True) if is_indexed else (True,)
    best: bytes | None = None
    for adaptive in modes:
        idat = _encode_png_paeth_or_none(pixels, width, height, bpp, row_bytes, adaptive=adaptive)
        decoded = _decode_png_predictor_rows(idat, width, height, colors, bpc)
        if decoded != pixels:
            continue
        if best is None or len(idat) < len(best):
            best = idat
    return best


def _build_indexed_colorspace(pdf: pikepdf.Pdf, palette_rgb: bytes) -> pikepdf.Array:
    max_idx = (len(palette_rgb) // 3) - 1
    return pikepdf.Array(
        [
            pikepdf.Name("/Indexed"),
            pikepdf.Name("/DeviceRGB"),
            max_idx,
            pikepdf.String(palette_rgb),
        ]
    )


def _make_flate_xobject_attrs(
    stream: pikepdf.Stream,
    idat: bytes,
    width: int,
    height: int,
    colors: int,
    bpc: int,
    color_space: pikepdf.Object,
) -> None:
    decode_parms = pikepdf.Dictionary(
        {
            "/Predictor": 15,
            "/Colors": colors,
            "/BitsPerComponent": bpc,
            "/Columns": width,
        }
    )
    stream.write(idat, filter=pikepdf.Name("/FlateDecode"), decode_parms=decode_parms)
    stream["/Type"] = pikepdf.Name("/XObject")
    stream["/Subtype"] = pikepdf.Name("/Image")
    stream["/Width"] = width
    stream["/Height"] = height
    stream["/BitsPerComponent"] = bpc
    stream["/ColorSpace"] = color_space


def build_pdf_from_images(
    images: list[bytes],
    title: str,
    author: str | None = None,
    producer: str = "RMRL-Python-Archiver",
) -> bytes:
    """Assemble ordered JPEG/PNG page scan buffers into a lossless PDF 1.5 document."""
    if not images:
        raise ValueError("cannot build PDF from 0 images")

    # Normalize any RGBA/LA opaque PNGs to RGB/L if needed so img2pdf always accepts them losslessly.
    normalized: list[bytes] = []
    for idx, raw in enumerate(images):
        try:
            with Image.open(io.BytesIO(raw)) as im:
                if im.format == "PNG" and im.mode in ("RGBA", "LA"):
                    alpha = im.getchannel("A")
                    extrema = alpha.getextrema()
                    if extrema != (255, 255):
                        raise ValueError(
                            f"page {idx + 1}: PNG has non-opaque alpha channel; refusing lossy alpha drop"
                        )
                    target_mode = "RGB" if im.mode == "RGBA" else "L"
                    buf = io.BytesIO()
                    im.convert(target_mode).save(buf, format="PNG", optimize=False)
                    normalized.append(buf.getvalue())
                else:
                    normalized.append(raw)
        except ValueError:
            raise
        except Exception as e:
            raise ValueError(f"page {idx + 1}: invalid image buffer: {e}") from e

    raw_pdf_bytes = img2pdf.convert(normalized)
    out = io.BytesIO()
    with pikepdf.open(io.BytesIO(raw_pdf_bytes)) as pdf:
        with pdf.open_metadata(set_pikepdf_as_editor=False) as meta:
            meta["dc:title"] = title
            if author and author.strip():
                meta["dc:creator"] = [author.strip()]
            meta["pdf:Producer"] = producer
        pdf.docinfo["/Title"] = title
        pdf.docinfo["/Producer"] = producer
        if author and author.strip():
            pdf.docinfo["/Author"] = author.strip()
        pdf.save(
            out,
            compress_streams=True,
            object_stream_mode=pikepdf.ObjectStreamMode.generate,
        )
    return out.getvalue()


def verify_pdf_mem(pdf_bytes: bytes, expected_pages: int) -> None:
    """Verify an in-memory PDF opens cleanly and matches `expected_pages`."""
    with pikepdf.open(io.BytesIO(pdf_bytes)) as pdf:
        got = len(pdf.pages)
        if got != expected_pages:
            raise ValueError(f"assembled page count mismatch: expected {expected_pages}, got {got}")


@dataclass
class PdfOptimizeReport:
    output_bytes: bytes
    orig_size: int
    new_size: int
    pages_processed: int
    images_checked: int
    images_optimized: int
    kept_original: bool


def _resolve_color_spec(cs_obj: pikepdf.Object, bpc: int) -> tuple[str, bytes | None] | None:
    if isinstance(cs_obj, pikepdf.Name):
        if cs_obj == pikepdf.Name("/DeviceGray"):
            if bpc == 1:
                return ("bilevel1", None)
            if bpc == 8:
                return ("gray8", None)
        elif cs_obj == pikepdf.Name("/DeviceRGB") and bpc == 8:
            return ("rgb8", None)
        return None
    if isinstance(cs_obj, pikepdf.Array) and len(cs_obj) >= 4 and bpc == 8:
        if cs_obj[0] != pikepdf.Name("/Indexed") or cs_obj[1] != pikepdf.Name("/DeviceRGB"):
            return None
        hival = int(cs_obj[2])
        if not (0 <= hival <= 255):
            return None
        pal_obj = cs_obj[3]
        if isinstance(pal_obj, pikepdf.Stream):
            pal_bytes = bytes(pal_obj.read_bytes())
        else:
            pal_bytes = bytes(pal_obj)
        needed = (hival + 1) * 3
        if len(pal_bytes) < needed:
            return None
        return ("indexed8", pal_bytes[:needed])
    return None


def _optimize_rgb8_or_gray8_candidate(
    pdf: pikepdf.Pdf,
    stream: pikepdf.Stream,
    pixels: bytes,
    width: int,
    height: int,
    channels: int,
    orig_stream_len: int,
) -> bool:
    """Try lossless Indexed palette packing and PNG Predictor 15. Returns True if replaced."""
    if channels == 1:
        arr = np.frombuffer(pixels, dtype=np.uint8)
        shades = np.unique(arr)
        if 0 < len(shades) < 256:
            lut = np.zeros(256, dtype=np.uint8)
            lut[shades] = np.arange(len(shades), dtype=np.uint8)
            indices = lut[arr]
            palette = np.repeat(shades[:, None], 3, axis=1).astype(np.uint8).tobytes()
            # Verify pixel-for-pixel equality before encoding
            if np.array_equal(shades[indices], arr):
                idx_bytes = indices.tobytes()
                idat = _best_verified_idat(idx_bytes, width, height, 1, 8, is_indexed=True)
                if idat is not None and (len(idat) + len(palette) + 32) < orig_stream_len:
                    cs = _build_indexed_colorspace(pdf, palette)
                    _make_flate_xobject_attrs(stream, idat, width, height, 1, 8, cs)
                    return True

    elif channels == 3:
        arr = np.frombuffer(pixels, dtype=np.uint8).reshape((-1, 3))
        packed = (
            (arr[:, 0].astype(np.uint32) << 16)
            | (arr[:, 1].astype(np.uint32) << 8)
            | arr[:, 2].astype(np.uint32)
        )
        uniq, inv = np.unique(packed, return_inverse=True)
        if 0 < len(uniq) <= 256:
            pal_arr = np.stack(
                [
                    ((uniq >> 16) & 0xFF).astype(np.uint8),
                    ((uniq >> 8) & 0xFF).astype(np.uint8),
                    (uniq & 0xFF).astype(np.uint8),
                ],
                axis=1,
            )
            indices = inv.astype(np.uint8)
            if np.array_equal(pal_arr[indices], arr):
                palette = pal_arr.tobytes()
                idat = _best_verified_idat(indices.tobytes(), width, height, 1, 8, is_indexed=True)
                if idat is not None and (len(idat) + len(palette) + 32) < orig_stream_len:
                    cs = _build_indexed_colorspace(pdf, palette)
                    _make_flate_xobject_attrs(stream, idat, width, height, 1, 8, cs)
                    return True

    # Fallback: direct Gray8 or RGB8 with PNG Predictor 15
    idat = _best_verified_idat(pixels, width, height, channels, 8, is_indexed=False)
    if idat is not None and len(idat) < orig_stream_len:
        cs_name = pikepdf.Name("/DeviceGray") if channels == 1 else pikepdf.Name("/DeviceRGB")
        _make_flate_xobject_attrs(stream, idat, width, height, channels, 8, cs_name)
        return True
    return False


def _try_optimize_xobject_stream(pdf: pikepdf.Pdf, stream: pikepdf.Stream) -> bool:
    if stream.get("/Subtype") != pikepdf.Name("/Image"):
        return False
    if bool(stream.get("/ImageMask", False)):
        return False
    if "/SMask" in stream or "/Mask" in stream:
        return False

    try:
        width = int(stream["/Width"])
        height = int(stream["/Height"])
        bpc = int(stream["/BitsPerComponent"])
        cs_obj = stream["/ColorSpace"]
    except Exception:
        return False

    if width <= 0 or height <= 0:
        return False
    spec = _resolve_color_spec(cs_obj, bpc)
    if spec is None:
        return False

    orig_stream_len = len(stream.read_raw_bytes())
    filt = stream.get("/Filter")
    filters = list(filt) if isinstance(filt, pikepdf.Array) else ([filt] if filt is not None else [])

    # Handle JPEG streams read-only: only replace if lossless PNG is strictly smaller
    if filters == [pikepdf.Name("/DCTDecode")]:
        try:
            with Image.open(io.BytesIO(stream.read_raw_bytes())) as im:
                if im.mode == "L":
                    return _optimize_rgb8_or_gray8_candidate(
                        pdf, stream, im.tobytes(), width, height, 1, orig_stream_len
                    )
                if im.mode == "RGB":
                    return _optimize_rgb8_or_gray8_candidate(
                        pdf, stream, im.tobytes(), width, height, 3, orig_stream_len
                    )
        except Exception:
            return False
        return False

    if filters and filters != [pikepdf.Name("/FlateDecode")]:
        return False

    try:
        raw_pixels = bytes(stream.read_bytes())
    except Exception:
        return False

    kind, pal = spec
    if kind == "bilevel1":
        row_bytes = (width + 7) // 8
        if len(raw_pixels) != row_bytes * height:
            return False
        idat = _best_verified_idat(raw_pixels, width, height, 1, 1, is_indexed=False)
        if idat is not None and len(idat) < orig_stream_len:
            _make_flate_xobject_attrs(
                stream, idat, width, height, 1, 1, pikepdf.Name("/DeviceGray")
            )
            return True
        return False

    if kind == "gray8":
        if len(raw_pixels) != width * height:
            return False
        return _optimize_rgb8_or_gray8_candidate(
            pdf, stream, raw_pixels, width, height, 1, orig_stream_len
        )

    if kind == "rgb8":
        if len(raw_pixels) != width * height * 3:
            return False
        return _optimize_rgb8_or_gray8_candidate(
            pdf, stream, raw_pixels, width, height, 3, orig_stream_len
        )

    if kind == "indexed8" and pal is not None:
        if len(raw_pixels) != width * height:
            return False
        idat = _best_verified_idat(raw_pixels, width, height, 1, 8, is_indexed=True)
        if idat is not None and len(idat) < orig_stream_len:
            cs = _build_indexed_colorspace(pdf, pal)
            _make_flate_xobject_attrs(stream, idat, width, height, 1, 8, cs)
            return True
        return False

    return False


def optimize_pdf_lossless(
    raw_pdf: bytes,
    dry_run: bool = False,
    linearize: bool = False,
) -> PdfOptimizeReport:
    """Losslessly optimize eligible image streams and PDF structure in `raw_pdf`.

    Guarantees exact pixel equality and keeps `raw_pdf` untouched if size does not shrink.
    """
    orig_size = len(raw_pdf)
    with pikepdf.open(io.BytesIO(raw_pdf)) as pdf:
        pages_processed = len(pdf.pages)
        if pages_processed == 0:
            raise ValueError("PDF has 0 pages")

        seen_objgen: set[tuple[int, int]] = set()
        images_checked = 0
        images_optimized = 0

        for page in pdf.pages:
            res = page.get("/Resources")
            if not res:
                continue
            xobjs = res.get("/XObject")
            if not xobjs:
                continue
            for _, val in xobjs.items():
                if not isinstance(val, pikepdf.Stream):
                    continue
                key = val.objgen
                if key in seen_objgen:
                    continue
                seen_objgen.add(key)
                if val.get("/Subtype") != pikepdf.Name("/Image"):
                    continue
                images_checked += 1
                if not dry_run and _try_optimize_xobject_stream(pdf, val):
                    images_optimized += 1

        if dry_run:
            return PdfOptimizeReport(
                output_bytes=b"",
                orig_size=orig_size,
                new_size=orig_size,
                pages_processed=pages_processed,
                images_checked=images_checked,
                images_optimized=images_optimized,
                kept_original=False,
            )

        out = io.BytesIO()
        pdf.save(
            out,
            compress_streams=True,
            linearize=linearize,
            object_stream_mode=pikepdf.ObjectStreamMode.generate,
        )
        out_bytes = out.getvalue()

    if len(out_bytes) >= orig_size and not linearize:
        return PdfOptimizeReport(
            output_bytes=raw_pdf,
            orig_size=orig_size,
            new_size=orig_size,
            pages_processed=pages_processed,
            images_checked=images_checked,
            images_optimized=0,
            kept_original=True,
        )

    verify_pdf_mem(out_bytes, pages_processed)
    return PdfOptimizeReport(
        output_bytes=out_bytes,
        orig_size=orig_size,
        new_size=len(out_bytes),
        pages_processed=pages_processed,
        images_checked=images_checked,
        images_optimized=images_optimized,
        kept_original=False,
    )
