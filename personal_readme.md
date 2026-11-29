# RMRL Archival Pipeline: Technical Specification & Architecture

A high-performance, 100% mathematically lossless digital preservation pipeline built to extract, compress, catalog, verify, and mirror the entire print heritage collection (**14,191 volumes / 231.42 GiB**) of the **Roja Muthiah Research Library (RMRL)** to the **Internet Archive** (`@KalvettuByte`).

---

## Architecture Overview

```mermaid
flowchart LR
    A["Stage 1: Downloader
(Next.js RSC + img2pdf)"] --> B["Stage 2: Compression
(16GB DDR5 Batch + pikepdf)"]
    B --> C["Stage 3: Metadata
(10GB Batch DocInfo/XMP)"]
    C --> D["Stage 4: Uploader
(Parallel S3 + 200B Safe Keys)"]
    D --> E["Stage 5: Verification
(Forensic Syntax & Parity)"]
```

The pipeline operates across five modular lifecycle stages, decoupled into dedicated packages:

| Directory | Core Responsibilities | Key Technologies |
| :--- | :--- | :--- |
| **`downloader/`** | RSC stream extraction, concurrent CloudFront chunked downloads, raw bitstream containerization. | `requests`, `img2pdf`, `tqdm` |
| **`compression/`** | 16 GB DDR5 batch streaming, NumPy LUT palette mapping, PNG Predictor 15, ISO linearization. | `pikepdf`, `numpy`, `PIL`, Win32 API |
| **`metadata/`** | In-memory batch injection of bilingual Tamil/Tanglish titles into DocInfo & Adobe XMP. | `pikepdf`, Dublin Core XML |
| **`uploader/`** | Multi-threaded Internet Archive S3 uploading, S3 key-length (<= 200B) constraint enforcement. | `internetarchive`, S3 API |
| **`verification/`** | Forensic page-count verification, structural linearization validation, metadata auditing. | `pikepdf`, SHA-256 / MD5 |

---

## Stage 1: Downloader (`downloader/download_rmrl.py`)

### Problem
The target digital library (`rmrl.in`) serves books exclusively through a client-side JavaScript page-flipper with zero download functionality, obfuscated page manifests, and dynamic hydration tokens.

### Technical Implementation
1. **Next.js React Server Components (RSC) Stream Scraping:**
   Instead of running resource-heavy browser headless automation (Puppeteer/Playwright), the scraper crafts raw HTTP GET requests directly to the Next.js App Router endpoint passing the internal RSC header:
   ```http
   RSC: 1
   Next-Router-State-Tree: %5B%22%22%2C%7B%22children%22%3A%5B%5B%22locale%22%2C%22en%22%2C%22d%22%5D...
   ```
   This triggers the server to return the serialized flight payload stream, extracting full bibliographic metadata (Tamil title, author, year, page count, and CloudFront asset manifests) for all 14,191 books across 716 catalog pages in seconds.

2. **Concurrent CloudFront Streaming:**
   Pulls original high-resolution page scans straight from the AWS CloudFront CDN edge (`d2pqb2rl3mcws3.cloudfront.net`). Employs persistent connection pooling (`requests.Session` with `HTTPAdapter(pool_connections=16, pool_maxsize=32)`) and exponential backoff retry loops.

3. **Bit-for-Bit Container Assembly via `img2pdf`:**
   Traditional PDF generators (ReportLab, Cairo, WeasyPrint) decode JPEG/PNG images into raw pixel buffers and re-encode them, causing lossy generational decay and chroma distortion. 
   `img2pdf` parses the raw `/DCTDecode` (JPEG) and `/FlateDecode` (PNG) markers and injects the raw byte stream directly into the PDF object stream wrapper:
   $$\text{PSNR} = \infty, \quad \Delta E = 0$$
   Zero pixel quantization, zero generational loss, and minimal CPU overhead during initial assembly.

---

## Stage 2: Lossless Compression (`compression/optimize_archive.py`)

### Problem
The raw downloaded archive spanned **~297.52 GB**. Running intensive image decompression and recompression algorithms across 14,191 files on a mechanical HDD causes catastrophic drive head thrashing (random concurrent read/write I/O) and slows processing to a crawl.

### Technical Implementation
1. **The 3-Phase Discrete In-Memory HDD-Rest Architecture:**
   Operates in discrete batches capped at **16.0 GB RAM**:
   * **Phase 1 (Sequential Read):** Sequentially streams up to 16 GB of raw PDFs off the mechanical HDD into DDR5 RAM (~150–180 MB/s). Read-only I/O; zero head thrashing.
   * **Phase 2 (Parallel In-Memory Crunch):** The mechanical HDD heads park and the drive remains **100% idle**. Ten worker threads execute the polymorphic compression matrix entirely in RAM. As each book finishes, its raw input buffer is freed (`item['data'] = None`) to prevent memory leaks.
   * **Phase 3 (Sequential Write & Prune):** Optimized PDF bytes are written back sequentially to `.tmp_<uuid>_<name>`. Once verified with `pikepdf.open()`, the temp file is atomically renamed via native NTFS directory pointers, and the uncompressed source original is safely unlinked.

2. **Win32 CPU Affinity Pinning (`0x03FF`):**
   Calls Windows Kernel32 API `SetProcessAffinityMask(GetCurrentProcess(), 0x03FF)` to pin the 10 worker threads strictly to **Cores 0–9** (6 Performance Cores + 4 Efficient Cores on an Intel Core i5-14600K). This leaves Cores 10–13 completely free for the Windows OS and user tasks, eliminating UI stuttering.

3. **Polymorphic In-Memory Compression Matrix:**
   * **Stage 2A: Vectorized C-Accelerated NumPy LUT Palette Mapping (for $\le 256$ colors):**
     Thousands of 19th-century scanned pages are high-contrast black-and-white or sepia lithographs stored as 24-bit uncompressed RGB.
     The engine extracts unique colors via NumPy. If $\le 256$ unique values exist:
     ```python
     lut = np.zeros(256, dtype=np.uint8)
     lut[vals] = np.arange(len(vals), dtype=np.uint8)
     idx_img = Image.fromarray(lut[arr], mode='P')
     pal = np.zeros((256, 3), dtype=np.uint8)
     pal[:len(vals)] = vals[:, None]
     idx_img.putpalette(pal.tobytes())
     ```
     Saved to PNG with Zlib Level 7. It then reconverts to original RGB mode and asserts:
     ```python
     assert idx_img.convert(orig_mode).tobytes() == raw_img_bytes
     ```
     If even a single subpixel differs, the candidate is discarded.
   * **Stage 2B: Spatial Predictor 15 (Continuous Tone):**
     For continuous tone photographic plates (> 256 colors), applies optimal 2D scanline spatial filtering (Paeth/Sub/Up/Average) combined with Zlib Level 7.
   * **Stage 2C: Structural Deflate & ISO Fast Web View Linearization:**
     ```python
     opt_pdf.save(
         out_stream,
         compress_streams=True,
         linearize=True,
         object_stream_mode=pikepdf.ObjectStreamMode.generate
     )
     ```
     Generates RFC 1951 Deflate object streams for all cross-reference tables and dictionaries, and linearizes object orders for instant byte-range streaming in web BookReaders.

4. **Zero-Negative Compression Guard:**
   $$\text{If } \text{Size}_{\text{optimized}} \ge \text{Size}_{\text{original}} \implies \text{Retain Original Bytes}$$

### Results
* **Original Size:** ~297.52 GB
* **Optimized Size:** 231.43 GB (231.42 GiB)
* **Net Space Reclaimed:** **66.09 GB (22.2% net reduction)** with 0% image quality loss.

---

## Stage 3: Metadata Embedding (`metadata/embed_metadata_batch.py`)

### Problem
Raw scanned PDFs lacked internal metadata headers, meaning PDF viewers, e-readers, and search engines could only identify files by local filenames.

### Technical Implementation
1. **10.0 GB Discrete Batch Processing:**
   Streams books in 10 GB RAM batches to preserve HDD performance.
2. **Dual-Layer Metadata Injection:**
   * **Standard PDF DocInfo:** Injects clean UTF-8 strings into `/Title` (Bilingual Tamil & Romanized Tanglish), `/Author`, `/Subject`, and sets `/Producer` to `"RMRL-Lossless-Optimizer"`.
   * **Adobe XMP Metadata Stream:** Injects standard Dublin Core XML metadata:
     * `dc:title` $	o$ `[Title in Tanglish] ([Native Tamil Title])`
     * `dc:language` $	o$ `tam`
     * `dc:date` $	o$ Publication year
3. **Decoupled Transliteration Engine:**
   Linguistic transliteration modules are cleanly abstracted with fallback guards, ensuring metadata synchronization operates independently across environments.

---

## Stage 4: Uploader (`uploader/upload_to_ia_parallel.py`)

### Problem
Uploading 231.42 GiB across 14,191 separate items over standard web forms or sequential scripts would take weeks and easily fail on network drops or S3 key length limits.

### Technical Implementation
1. **Concurrent S3 Worker Pool:**
   Uses `ThreadPoolExecutor` with 8 concurrent upload threads directly hitting `s3.us.archive.org`.
2. **Standardized Dublin Core Item Structure:**
   Each item is created with immutable collection metadata:
   * **Collection:** `opensource` (Community Texts)
   * **Mediatype:** `texts`
   * **Language:** `tam`
   * **Identifier:** `rmrl_[id]_[sanitized_title]`
3. **The $\le 200$-Byte S3 Key Length Constraint:**
   The Internet Archive S3 backend rejects files with URL-encoded filename keys exceeding 200 bytes with HTTP 400 Bad Request. Because Tamil Unicode characters expand to 3 bytes per character in UTF-8, long titles quickly exceed this limit.
   `apply_ia_renames.py` dynamically calculates the UTF-8 byte weight of the remote filename and truncates it safely:
   $$\text{len}(\text{filename.encode('utf-8')}) \le 200 \text{ bytes}$$
   The full, untruncated native Tamil title is permanently preserved inside the Dublin Core `title` metadata field.

---

## Stage 5: Verification (`verification/verify_rmrl_final.py`)

### Problem
Guaranteeing 100.0% integrity across 14,191 books without corrupt headers, truncated streams, or missing pages.

### Technical Implementation
1. **Forensic PDF Stream Auditing:**
   Opens every volume via `pikepdf.open()` and traverses the page tree:
   * Asserts `len(pdf.pages) == original_page_count`
   * Verifies every dictionary entry contains valid `/Type: /Page`
   * Confirms `pdf.is_linearized == True`
2. **Automated Sampling Across Distribution:**
   Audits sample slices across the first 50, middle 50, and last 50 items in the sequence, asserting docinfo `/Title` and XMP `dc:title` parity.
3. **Live Catalog Cross-Checking:**
   Compares local disk inventory against the Internet Archive metadata catalog API (`archive.org/advancedsearch.php?q=uploader:kalvettubyte@gmail.com`), asserting 14,191 / 14,191 parity.

---

## Hardware & Environment Profiles

* **CPU:** Intel Core i5-14600K (14 Cores: 6P + 8E, 20 Threads)
* **CPU Affinity Mask:** `0x03FF` (Cores 0–9 assigned to batch crunching; Cores 10–13 reserved for OS)
* **RAM:** DDR5 High-Bandwidth Memory (16 GB / 10 GB discrete RAM buffer thresholds)
* **Storage:** External Physical HDD (`E:\`) running dedicated Read-Only $\to$ Rest $\to$ Write-Only duty cycles.
