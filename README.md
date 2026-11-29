# RMRL Archiver

Preserving the complete digital collection of the **Roja Muthiah Research Library (RMRL)** into standalone, lossless, offline PDFs.

- **Total books preserved:** 14,191 
- **Total archive payload:** 231.42 GiB (originally 298gb,compressed loselessly and linearised)
- **Preservation standard:** Bit-for-bit lossless (zero lossy compression algorithms applied,linearisation to allow fast web view and reduced loading times)
- **Destination:** [Internet Archive](https://archive.org/details/@kalvettubyte) under `@KalvettuByte`

---

## The Need

The **Roja Muthiah Research Library (RMRL)** in Chennai holds one of the richest collections of printed public domain Tamil heritage anywhere on Earth: rare 19th-century printings, Siddha medical works, Sangam commentaries, early periodicals, Dravidian movement tracts, and regional historical treatises.

The official website (`rmrl.in`) provides access strictly through an in-browser JavaScript page viewer:
- There is no option to download complete PDFs.
- Documents cannot be read offline on tablets/iPad or e-readers like kindle/kobo.
- Long-term access remains dependent on active hosting infrastructure and network stability.

This pipeline was developed to download the full public collection and package it into standardized, high-performance archival PDFs suitable for researchers, epigraphists, and general readers.

NOTE: Updates to rmrl.in website may cause change in structure of website thus making this pipeline outdated.Kindly check the website for latest web structure

---

## How It Works (The Archival Pipeline)

The workflow is divided into five modular stages, moving from catalog discovery to storage verification.

### 1. Catalog Extraction & Image Ingestion 
Rather than relying on browser automation, the downloader queries the Next.js React Server Components stream using internal routing headers (`RSC: 1`). This pulls structured JSON manifests for all 14,191 books directly from the server. High-resolution page scans are retrieved from the CloudFront CDN using a pooled HTTP session with automatic retries. Raw image byte streams are then wrapped directly into PDF containers using `img2pdf`, avoiding any decoding or re-compression of the original images.

### 2. Lossless Optimization and Compression
The raw downloaded files totaled roughly 297.5 GB. To optimize storage without altering pixel data, an in-memory batch processor reads up to 16 GB of PDFs into RAM at a time. The local drive remains idle while worker threads analyze each page image:
- Scans containing 256 or fewer unique colors are converted to indexed palettes via a lookup table, verified byte-for-byte against the original array.
- Continuous-tone images are compressed using standard PNG spatial prediction filters.
- Loose dictionary objects and cross-reference tables are compressed using DEFLATE (`object_stream_mode=generate`).
- Fast Web View linearization (`linearize=True`) is applied to allow immediate first-page streaming over web connections.
Any file that does not show reduced file size retains its original bytes. This stage reduced total archive size from 297.5 GB to 231.42 GiB, saving 66.1 GB of disk space.

### 3. Metadata Embedding 
Books downloaded from the web interface lack embedded document information. This module updates internal PDF headers across batches in RAM:
- Document Info dictionaries (`/Title`, `/Author`, `/Subject`) are made with both Tamil Unicode text and standardized Romanized transliterations.
- Adobe XMP streams are injected with standard Dublin Core schema fields (`dc:title`, `dc:language`, `dc:date`).
Linguistic transliteration is made possible with rmrl-tanglish a specially made transcriptor for this project. Open-tamil and other libraries felt inadequate so i tried to enhance them but ended up recreating them.😅perhaps I shouldve just gone with them,instead of reinventing fire every time 

### 4. Cloud Ingestion & S3 Synchronization 
Files are uploaded concurrently to the Internet Archive using its S3-compatible endpoints. The script handles multi-threaded transfers, metadata payloads, and transmission retries. Because the Internet Archive backend rejects file names longer than 200 bytes, filenames are dynamically checked and shortened in UTF-8 byte length where necessary, while keeping complete native titles inside internet archive titles in website.

### 5. Archival Verification 
Integrity checks run across the completed repository using pikepdf. The verifier checks that every PDF can be opened without syntax errors, verifies that page counts match original catalog entries, confirms that linearization flags are active, and checks that document metadata strings are present.

---

## Engineering & Verification Methodology

The extraction and assembly pipeline was developed using Claude Opus 5.5 and Sonnet 5.5 for network inspection, architectural design, and project planning, alongside Google Antigravity with Gemini 3.8 Flash (High) for systems implementation, batch optimization, and verification. Every component of scraper logic, connection pooling, transliteration rules, and PDF assembly was manually reviewed, verified, and benchmarked in local sandbox environments before execution across the live library.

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

## Codebase Directory

```text
rmrl-archiver/
├── downloader/
│   └── download_rmrl.py          # RSC stream scraper and CloudFront parallel fetcher
├── compression/
│   ├── optimize_archive.py       # 16 GB batch lossless optimizer with HDD rest architecture
│   └── lossless_compressor.py    # Palette remapping and spatial predictor engine
├── metadata/
│   ├── embed_metadata_batch.py   # In-memory batch DocInfo and XMP metadata injector
│   ├── enrich_manifest.py        # Manifest catalog enrichment utility
│   └── sync_ia_metadata.py       # Dublin Core metadata updater for live items
├── uploader/
│   ├── upload_to_ia_parallel.py  # Multi-threaded Internet Archive S3 uploader
│   ├── upload_to_ia.py           # Sequential reference uploader
│   ├── apply_ia_renames.py       # S3 safe key length (<= 200 bytes) remote renamer
│   └── fetch_and_rename_ia.py    # Remote catalog metadata synchronizer
├── verification/
│   └── verify_rmrl_final.py      # Whole-archive page parity and linearization verifier
├── requirements.txt              # Project dependencies
├── personal_readme.md            # Extended technical reference
└── README.md                     # Public repository documentation
```

---

## Quickstart

```bash
git clone https://github.com/KalvettuByte/rmrl-archiver.git
cd rmrl-archiver

python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate

pip install -r requirements.txt

# Run downloader across catalog range
python downloader/download_rmrl.py --output-dir "./books" --workers 8

# Optimize PDFs losslessly in batches
python compression/optimize_archive.py --input-dir "./books" --output-dir "./optimized"

# Multi-threaded upload to Internet Archive
python uploader/upload_to_ia_parallel.py --books-dir "./optimized" --workers 8
```

---

## Internet Archive Deposit & Metadata Standard

Every volume is uploaded to the **Internet Archive** with standardized Dublin Core metadata:
- **Collection:** `opensource` (Community Texts)
- **Format:** `texts`
- **Language:** `tam`
- **Identifier:** `rmrl_XXXXX_YYYY`
- **Remote Filename:** Bilingual title constrained to $\le 200$ bytes

---

## Disclaimer

This is an independent, non-commercial cultural preservation project conducted under the principles of digital archiving of cultural heritage.

The vast majority of this historical collection consists of 19th-century and early 20th-century rare printings, out-of-print classical commentaries, and public-domain literature. RMRL performed the vital work of collecting and scanning these physical treasures. This pipeline ensures those digital scans remain open, immortal, and readable for non-commercial scholarly research, education, and offline reading.

If you are an authorized representative of any specific modern title in this collection and wish for it to be removed, please open an issue or reach out to `kalvettubyte@gmail.com`, and the item will be promptly reviewed and unlisted.

---

**Preserved by [KalvettuByte](https://github.com/KalvettuByte)**
