# RMRL Archiver

Preserving the digital collections of the **Roja Muthiah Research Library (RMRL)** into standalone, lossless, offline PDFs.

- **Main Tamil Books preserved:** 14,191 (`231.42 GiB`, compressed losslessly and linearized)
- **Official Publications preserved:** 1,324 volumes (`27.26 GB`: 286 Colonial Records + 1,038 Madras Assembly Debates)
- **Preservation standard:** Bit-for-bit lossless (zero lossy compression, pixel-verified, Fast Web View linearized)
- **Destination:** [Internet Archive](https://archive.org/details/@kalvettubyte) under `@KalvettuByte`

---

## The Need

The **Roja Muthiah Research Library (RMRL)** in Chennai holds one of the richest collections of printed public domain Tamil heritage anywhere on Earth: rare 19th-century printings, Siddha medical works, Sangam commentaries, early periodicals, Dravidian movement tracts, and regional historical treatises.

The official website (`rmrl.in`) provides access strictly through an in-browser JavaScript page viewer:
- There is no option to download complete PDFs.
- Documents cannot be read offline on tablets/iPad or e-readers like kindle/kobo.
- Long-term access remains dependent on active hosting infrastructure and network stability.

This pipeline was developed to download the full public collection and package it into standardized, high-performance archival PDFs suitable for researchers, epigraphists, and general readers.

> **Note on existing Archive.org collection (`RojaMuthiah`):** An official [Roja Muthiah Research Library](https://archive.org/details/RojaMuthiah) collection (`1,965` items) already exists on Archive.org, but it covers only a small fraction of RMRL's online holdings and leaves out the bulk of the 14,191 Tamil books and Official Publications preserved here. Because external user accounts cannot upload directly into curated institutional collections without admin permissions, items here are deposited under `opensource` (Community Texts) with `Roja Muthiah Research Library` set as Creator/Publisher/Topics so they remain searchable and can be linked into `RojaMuthiah` or a dedicated collection later.

NOTE: Updates to rmrl.in website may cause change in structure of website thus making this pipeline outdated.Kindly check the website for latest web structure

---

## How It Works (The Archival Pipeline)

The workflow is divided into five modular stages, moving from catalog discovery to storage verification.

### 1. Catalog Extraction & Image Ingestion 
Rather than relying on browser automation, the downloader queries the Next.js React Server Components stream using internal routing headers. This pulls structured JSON manifests for every catalog volume directly from the server. High-resolution page scans are retrieved from the CloudFront CDN using a pooled HTTP session with automatic retries and exponential backoff. Raw image byte streams are then wrapped directly into PDF containers without any decoding or re-compression of the original images (via `rmrl-download` in Rust, or `img2pdf` in the archived v1 script).

### 2. Lossless Optimization and Compression
In v1, an in-memory Python batch processor handled all 14,191 Books (`297.5 GB` -> `231.42 GiB`, saving `66.1 GB`). In v2, lossless compression was rewritten in Rust (`rmrl-compress`, strictly read-only on `raw/` so source scans are never deleted) after discovering that Python's `mode='P'` NumPy LUT could overwrite indexed RGB color palettes on historical plates/maps:
- `Gray8` (<256 shades) and `RGB8` (<=256 colors) scans are packed into dense indexed palettes and checked pixel-for-byte against the original image buffer.
- `Indexed` and continuous-tone images are compressed using PNG `NoFilter` / `Adaptive` spatial prediction at deflate level 7.
- Loose dictionary objects and cross-reference tables are compressed using DEFLATE.
Any file or image stream that does not shrink retains its original bytes.

### 3. Metadata Embedding 
Books and official publications downloaded from the web viewer lack rich archival headers. `embed_metadata_batch.py` updates internal PDF headers across batches in RAM:
- Document Info dictionaries (`/Title`, `/Author`, `/Subject`) and Adobe XMP Dublin Core streams (`dc:title`, `dc:creator`, `dc:date`, `dc:language`, `dc:subject`, `dc:identifier`, `dc:description`) are injected with RMRL catalog attribution.
- For Books, linguistic transliteration is powered by `rmrl-tanglish`.

### 4. Fast Web View Linearization
`linearize/linearize_pdfs.py` runs as a dedicated standalone post-processing stage after metadata embedding (`pikepdf` with `recompress_flate=False`, `linearize=True`, and object stream compaction), ensuring every final PDF supports immediate first-page streaming over web connections without altering any compressed image payload.

### 5. Cloud Ingestion & S3 Synchronization 
Files are uploaded concurrently to the Internet Archive using its S3-compatible endpoints (`upload_to_ia_parallel.py`). Filenames are sanitized and constrained in UTF-8 byte length while preserving full native titles, dates, call numbers, locations, and collection tags in Archive.org metadata.

### 6. Archival Verification 
Integrity checks run across the completed repository using `pikepdf`. The verifier checks that every PDF opens cleanly without syntax errors, matches original page counts, confirms Fast Web View (`is_linearized`), and audits pixel-for-pixel equality (`RGB`) against raw scans before pruning raw intermediates.

---

## Engineering, Verification Methodology, and AI Use Disclosure

The extraction and assembly pipeline was developed using Claude Opus 5.5 and Sonnet 5.5 for network inspection, architectural design, and project planning, alongside Google Antigravity with Gemini 3.8 Flash (High) for systems implementation, batch optimization, and verification. Every component of scraper logic, connection pooling, transliteration rules, and PDF assembly was manually reviewed, verified, and benchmarked in local sandbox environments before execution across the live library.

---

## Archive Snapshot — Main Tamil Books

| Metric | Details |
| :--- | :--- |
| **Source URL** | [rmrl.in/en/dl/books](https://rmrl.in/en/dl/books) |
| **Total Volumes** | 14,191 books (100% complete, verified against catalog census) |
| **Total Payload** | 231.42 GiB |
| **Date Range** | Early 1800s to late 20th century |
| **Language** | Tamil (`tam`) / Bilingual English |
| **Full Bilingual Naming** | `[Catalog_ID] - [Tanglish_Author] - [Tanglish_Title] ([Tamil_Author] - [Tamil_Title]) ([Year]).pdf` |
| **S3 File Key Ceiling** | Dynamically constrained to $\le 200$ bytes (prevents S3 key-split errors with 3-byte UTF-8 Tamil) |
| **IA Item Identifier** | `rmrl_[Catalog_ID]_[Year]` (e.g. `rmrl_00001_1897`) |
| **Archive.org Collection** | Community Texts (`opensource`) |

---

## Archive Snapshot — Official Publications

Digitized official publications hosted under [rmrl.in/en/dl/official-publications](https://rmrl.in/en/dl/official-publications), comprising two sub-collections:

| Sub-Collection | Source URL | Preserved / Catalog | Final Size | Date Span | IA Identifier & Tag |
| :--- | :--- | :---: | :---: | :--- | :--- |
| **Colonial Records** | [official-publications/colonial-records](https://rmrl.in/en/dl/official-publications/colonial-records) | **286 / 288** *(2 missing on RMRL S3)* | `8.18 GB` | **`1869` – `1984`** | `rmrl-publication-colonial-record-000001` … `000288` |
| **Madras Legislative Assembly Debates** | [official-publications/madras-assembly-debates](https://rmrl.in/en/dl/official-publications/madras-assembly-debates) | **1,038 / 1,039** *(1 HTTP 403 on RMRL S3)* | `19.08 GB` | **`1938-03-01` – `1969-03-22`** | `rmrl-publication-madras-assembly-000001` … `001039` |

- **Creator:** `Roja Muthiah Research Library`
- **Languages:** `eng` + `tam` (`English, Tamil` on both Colonial Records and Madras Assembly Debates for safety)
- **Archive.org Collection:** Community Texts (`opensource`, with `Roja Muthiah Research Library` in Creator, Publisher, and Topics)
- **Filename Standard:** Leading RMRL `?id=` first (`[Id_book] - [Title] ([Year]).pdf` for Colonial Records; `[ID] - [Volume] - [Title].pdf` for Assembly Debates)
- **Archive.org Tags:** `rmrl-publication-colonial-record` and `rmrl-publication-madras-assembly`

---

## Roadmap (What's Next)

- **Completed:** Uploaded all **1,324 Official Publications** volumes (`27.26 GB`: `286` Colonial Records + `1,038` Madras Assembly Debates) to Archive.org under `@KalvettuByte`.
- Inspect and archive remaining RMRL Digital Library tabs (**Periodicals**, **Personal Collections**, **Research Papers**) using the same modular Rust + Python pipeline.

---

## Codebase Directory

```text
rmrl-archiver/
├── rust/
│   ├── Cargo.toml
│   ├── Cargo.lock
│   └── crates/
│       ├── rmrl-pdf/src/lib.rs            # Lossless PDF builder + Indexed/NoFilter/Level-7 optimizer
│       ├── rmrl-download/src/             # main.rs, catalog.rs, naming.rs (--collection + manifest)
│       └── rmrl-compress/src/main.rs      # Parallel read-only lossless PDF compressor
├── linearize/
│   └── linearize_pdfs.py                  # Standalone Fast Web View linearizer (recompress_flate=False)
├── metadata/
│   ├── embed_metadata_batch.py            # In-memory batch DocInfo and XMP metadata injector
│   ├── enrich_manifest.py                 # Manifest catalog enrichment utility
│   └── sync_ia_metadata.py                # Dublin Core metadata updater for live items
├── uploader/
│   ├── upload_to_ia_parallel.py           # Multi-threaded Internet Archive S3 uploader
│   ├── upload_to_ia.py                    # Sequential reference uploader
│   ├── apply_ia_renames.py                # S3 safe key length (<= 200 bytes) remote renamer
│   └── fetch_and_rename_ia.py             # Remote catalog metadata synchronizer
├── verification/
│   └── verify_rmrl_final.py               # Whole-archive page parity and linearization verifier
├── old-archived/                          # Legacy Python v1 downloader & compressor (archived)
│   ├── downloader/download_rmrl.py
│   └── compression/{optimize_archive.py, lossless_compressor.py}
├── requirements.txt                       # Project Python dependencies
└── README.md                              # Public repository documentation
```

---

## Quickstart

```bash
git clone https://github.com/KalvettuByte/rmrl-archiver.git
cd rmrl-archiver

# Build Rust Stage 1 & Stage 2 binaries
cargo build --manifest-path rust/Cargo.toml --release

# Create isolated Python environment for metadata, linearization, verification, and upload
python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 1. Download (books | colonial-records | madras-assembly-debates)
./rust/target/release/rmrl-download --collection colonial-records -o ./raw -s ./download_state.json --manifest-file ./ia_upload_manifest.json

# 2. Lossless compress (source directory stays read-only)
./rust/target/release/rmrl-compress -i ./raw -o ./optimized -s ./optimization_state.json

# 3. Embed metadata & 4. Linearize for Fast Web View
python metadata/embed_metadata_batch.py -b ./optimized -m ./ia_upload_manifest.json -s ./metadata_embed_state.json
python linearize/linearize_pdfs.py -i ./optimized -o ./final -s ./linearize_state.json

# 5. Verify & 6. Upload to Internet Archive
python verification/verify_rmrl_final.py --books-dir ./final
python uploader/upload_to_ia_parallel.py --manifest ./ia_upload_manifest.json --data-dir ./final --workers 4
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

