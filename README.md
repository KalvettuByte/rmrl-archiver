# RMRL Archiver

Preserving the complete digital collection of the **Roja Muthiah Research Library (RMRL)** into standalone, lossless, offline PDFs.

- **Total books preserved:** 14,191 / 14,191 (100% Complete)
- **Total archive payload:** 231.42 GiB
- **Preservation standard:** 100% bit-for-bit lossless (zero raster re-compression)
- **Destination:** [Internet Archive](https://archive.org/details/@kalvettubyte) under `@KalvettuByte`

---

## The Need

The **Roja Muthiah Research Library (RMRL)** in Chennai holds one of the richest collections of printed public domain Tamil heritage anywhere on Earth: rare 19th-century printings, Siddha medical works, Sangam commentaries, early periodicals, Dravidian movement tracts, and regional historical treatises.

The website (`rmrl.in`) only provides an in-browser JavaScript page-flipper:
- No PDF download option.
- Impossible to read offline on e-readers (such as Kobo, Kindle, or tablets).
- Vulnerable to link rot, server downtime, and permanent loss of cultural access.

This pipeline was built to pull the complete collection and assemble it into permanent, standardized, high-performance archival PDFs accessible to researchers, epigraphists, and readers worldwide.

---

## How It Works (The Lossless Pipeline)

Instead of lossy screen grabs or converters that degrade 150-year-old Tamil typography, the pipeline operates in clean, modular stages:

- **1. Fast Catalog Extraction:** Queries the Next.js React Server Components stream (`RSC: 1` header) to extract full bibliographic metadata and image manifests for all 14,191 books across 716 catalog pages, bypassing heavy browser emulation (Selenium/Puppeteer).
- **2. Concurrent Raw Byte Streaming:** Pulls original high-resolution page scans straight from RMRL's CloudFront CDN (`d2pqb2rl3mcws3.cloudfront.net`) using an asynchronous connection pool with exponential backoff and IP rate monitoring.
- **3. Zero Pixel Loss (`img2pdf`):** Standard PDF converters decompress images and re-encode them into lossy JPEGs, causing blur and compression artifacts. This pipeline uses `img2pdf` to directly wrap the raw `/DCTDecode` (JPEG) and `/FlateDecode` (PNG) byte streams straight into the PDF container with **zero raster re-compression**.
- **4. Fast Web View & DEFLATE Optimization (`pikepdf`):**
  - **Linearization (`linearize=True`):** Reorganizes PDF internal cross-reference streams for Fast Web View, allowing web viewers (like Archive.org's BookReader) to stream page 1 instantly without waiting for the entire file to download.
  - **Structural Compression (`object_stream_mode=generate`):** Compresses loose metadata dictionaries and cross-reference streams using RFC 1951 DEFLATE (zlib), minimizing container overhead without touching image pixels.
  - Injects native Tamil Unicode metadata into the PDF document info (`/Title`, `/Author`).
- **5. Safe Atomic Writes:** Downloads to isolated temporary buffers with checksum validation before renaming and indexing, ensuring zero half-downloaded or corrupted files.

---

## Engineering & Verification Methodology

The extraction and assembly scripts were developed with AI assistance for rapid prototyping and HTML/RSC reverse-engineering. **Every line of scraper logic, network session handling, transliteration rules, and PDF assembly code was manually reviewed, verified, and tested in sandbox environments before execution across the live library.**

---

## Archive Snapshot

| Metric | Details |
| :--- | :--- |
| **Total Volumes** | 14,191 books (100% complete, verified against catalog census) |
| **Total Payload** | 231.42 GiB |
| **Date Range** | Early 1800s to late 20th century |
| **Language** | Tamil (`tam`) / Bilingual English |
| **Full Bilingual Naming** | `[Catalog_ID] - [Tanglish_Author] - [Tanglish_Title] ([Tamil_Author] - [Tamil_Title]) ([Year]).pdf` |
| **S3 File Key Ceiling** | Dynamically constrained to $\le 200$ bytes (prevents S3 key-split errors with 3-byte UTF-8 Tamil) |
| **IA Item Identifier** | `rmrl_[Catalog_ID]_[Year]` (e.g. `rmrl_00001_1897`) |
| **Archive.org Collection** | Community Texts (`opensource`) |

---

## File-by-File Codebase Directory

### 1. Download & Assembly Engines
* **`download_rmrl.py`:** Master scraper and PDF assembler. Intercepts CloudFront CDN, extracts `config.js` flipbook page manifests, downloads raw image slices, and constructs linearized, lossless PDFs via `img2pdf` and `pikepdf`.
* **`inspect_rmrl.py`:** Diagnostic probe to inspect RMRL API endpoints, image URL patterns, and JavaScript configuration objects.
* **`find_latest.py`:** Scans the library to detect newly ingested catalog IDs on `rmrl.in`.
* **`test_catalog_rsc.py`:** Tests Next.js React Server Component (RSC) streams to extract hidden bibliographic data.

### 2. Transliteration, Metadata Enrichment & Renaming
* **`enrich_manifest.py`:** Injects phonetically standardized Tanglish (Romanized) titles alongside native Unicode Tamil titles into the master manifest.
* **`rename_to_tamil.py`:** Standardizes raw numerical PDF filenames (e.g. `12020.pdf`) into canonical bilingual archival filenames (`ID - Tanglish Author - Tanglish Title (Tamil Author - Tamil Title) (Year).pdf`).
* **`test_transliteration.py`:** Unit tests for phonetic Tamil transliteration algorithms.
* **`test_pure_tamil.py` & `test_tamil_metadata.py`:** Validates NFC/NFD Unicode normalization to ensure Tamil typography renders properly across all PDF viewers.

### 3. Internet Archive Ingestion & Synchronization
* **`ia_upload_manifest.json`:** The master database containing complete bibliographic records for all 14,191 books.
* **`upload_to_ia.py`:** Single-threaded baseline uploader to the Internet Archive via S3 API.
* **`upload_to_ia_parallel.py`:** High-throughput multi-threaded batch uploader utilizing `ThreadPoolExecutor`, atomic state persistence, and automatic retry backoff.
* **`sync_ia_metadata.py`:** Modifies and enriches Dublin Core metadata on live Archive.org items in-place.
* **`apply_ia_renames.py` & `fetch_and_rename_ia.py`:** Enforces safe $\le 200$-byte S3 filenames on remote Archive.org items to prevent key-length rejections.

---

## Quickstart

```bash
git clone https://github.com/KalvettuByte/rmrl-archiver.git
cd rmrl-archiver

python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate

pip install requests img2pdf pikepdf internetarchive tqdm

# Run downloader across a range of catalog IDs
python download_rmrl.py --output-dir "./books" --workers 8

# Multi-threaded uploader to Internet Archive
python upload_to_ia_parallel.py --workers 8
```

---

## Internet Archive Deposit & Metadata Standard

Every volume is uploaded to the **Internet Archive** with standardized Dublin Core metadata:
- **Collection:** `opensource` (Community Texts)
- **Format:** `texts`
- **Language:** `tam`
- **Identifier:** `rmrl_XXXXX_YYYY`
- **Remote Filename:** Bilingual title constrained to $\le 200$ bytes
- **Standardized Attribution:**
  ```html
  <p>Scraped from rmrl.in HTML flipbooks to pdf by <a href="https://github.com/KalvettuByte">KalvettuByte</a></p>
  ```

---

## Disclaimer

This is an independent, non-commercial cultural preservation project conducted under the principles of digital archiving of cultural heritage.

The vast majority of this historical collection consists of 19th-century and early 20th-century rare printings, out-of-print classical commentaries, and public-domain literature. RMRL performed the vital work of collecting and scanning these physical treasures. This pipeline ensures those digital scans remain open, immortal, and readable for non-commercial scholarly research, education, and offline reading.

If you are an authorized representative of any specific modern title in this collection and wish for it to be removed, please open an issue or reach out to `kalvettubyte@gmail.com`, and the item will be promptly reviewed and unlisted.

---

**Preserved by [KalvettuByte](https://github.com/KalvettuByte)**
