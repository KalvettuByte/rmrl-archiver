# RMRL Archiver

Preserving the complete digital collection of the **Roja Muthiah Research Library (RMRL)** into standalone, lossless, offline PDFs.

- **Total books preserved:** 14,191
- **Total archive size:** 248.5 GB
- **Preservation standard:** 100% bit-for-bit lossless (zero re-compression)
- **Destination:** [Internet Archive](https://archive.org) under `@KalvettuByte`

---

## The need

The **Roja Muthiah Research Library (RMRL)**  holds one of the richest collections of printed public domain Tamil heritage anywhere on Earth .In its collection rare 19th-century printings, Siddha medical works, Sangam commentaries, early periodicals, and historical tracts are present

The problem is that the website (`rmrl.in`) only lets you read books through an in-browser JavaScript page-flipper:
- No PDF download button anywhere.
- Impossible to read offline on e-readers (like Kobo or Kindle or iPad/Tab).
- You are tethered to a browser and at the mercy of server uptime, link rot, or future paywalls.

I wanted these books accessible as real, standalone files that anyone can read offline on any device forever. So I wrote this pipeline to pull the entire library and assemble it properly.

---

## How It Works (The Lossless Pipeline)

Instead of taking screenshots or using lossy PDF tools that destroy 150-year-old Tamil typography, the pipeline works in clean steps:

- **1. Fast Catalog Extraction:** Queries the Next.js React Server Components stream (`RSC: 1` header) to grab metadata for all 14,191 books across 716 pages in minutes, without clunky browser scrapers like Selenium.
- **2. Parallel Raw Image Streaming:** Pulls the original high-res page scans straight from RMRL's CloudFront CDN into memory using a pooled 200-socket connection manager.
- **3. Zero Pixel Loss (`img2pdf`):** Most PDF tools decompress images and re-encode them into lossy JPEGs. This script uses `img2pdf` to inject the exact raw image bytes directly into the PDF container. Zero re-compression, zero blur, zero generational loss.
- **4. Fast Web View & Native Unicode (`pikepdf`):**
  - Linearizes every PDF (`linearize=True`) so web viewers (like Archive.org's BookReader) can stream page 1 instantly without waiting for a 100 MB file to download.
  - Injects pure Tamil Unicode metadata into the PDF document info (`/Title`, `/Author`).
- **5. Safe Atomic Writes:** Writes each book to an isolated temporary file first and renames it atomically to prevent broken or half-downloaded files.

---

## Archive Snapshot

| Metric | Details |
| :--- | :--- |
| **Volumes** | 14,191 books (100% complete, pages 1 to 716 verified) |
| **Size** | 248.49 GB |
| **Date Range** | Early 1800s to late 20th century |
| **Language** | Tamil (`tam`) |
| **File Naming** | `[Catalog_ID] - [Author] - [Title] ([Year]).pdf` |
| **Archive.org Slug** | `rmrl_[00001-14191]_[Year]` |

---

## Quickstart
This pipeline is specifically built for rmrl.in public domain preservation:
```bash
git clone https://github.com/KalvettuByte/rmrl-archiver.git
cd rmrl-archiver

python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate

pip install requests img2pdf pikepdf internetarchive tqdm
python download_rmrl.py --output-dir "/path/to/storage" --workers 8

# Multi-threaded batch uploader to Internet Archive
python upload_to_ia_parallel.py --workers 8 --limit 1000
```

---

## Internet Archive Deposit & Cloud Relay

Every volume is uploaded to the **Internet Archive** with clean Dublin Core metadata:
- **Collection:** `opensource` (Community Texts)
- **Format:** `texts`
- **Language:** `tam`
- **Identifier:** `rmrl_XXXXX_YYYY` (the first 5 digits after rmrl_ are the sequential catalog position; the 4-digit number is the publication year, e.g. `rmrl_00001_1897`).
- **Metadata:** Original Tamil book titles, authors, and publication years preserved.
- **Download:** When users download from Archive.org, they get the full original Tamil filename.

### High-Throughput Cloud Relay Architecture
Uploading 248.5 GB across transcontinental high-latency connections (~280 ms RTT to California) is accelerated using a two-stage relay:
1. **Stage 1 (Local to Cloud Ingestion):** The assembled PDFs are synced to high-speed cloud storage via `rclone` with 16 parallel streams (`--transfers 16`), saturating local broadband line rates.
2. **Stage 2 (Datacenter to IA S3 Deposit):** A cloud VM running in a US datacenter (Google Colab / GCP) executes `upload_to_ia_parallel.py` over a 10 Gbps peering link, depositing volumes into Internet Archive S3 at 35–50 MB/s with automatic retry and atomic state tracking (`ia_upload_state.json`).

---

## Disclaimer

This is an independent, non-commercial cultural preservation project conducted under the principles of the Right to Read and digital archiving of cultural heritage.

The vast majority of this historical collection consists of 19th-century and early 20th-century rare printings, out-of-print classical commentaries, and public-domain literature.

RMRL did the monumental job of collecting and scanning these physical treasures. This pipeline ensures those digital scans remain open, immortal, and readable for non-commercial scholarly research, education, and offline reading.

If you are a copyright holder or authorized representative of any specific modern title in this collection and wish for it to be removed, please open an issue or reach out to kalvettubyte@gmail.com with the details, and the item will be promptly reviewed and unlisted.

---

**Preserved by [KalvettuByte](https://github.com/KalvettuByte)**  
