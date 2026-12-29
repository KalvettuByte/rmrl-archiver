<div align="center">

# RMRL Archiver

**Lossless offline preservation of the Roja Muthiah Research Library (RMRL) digital collections**

[![Internet Archive](https://img.shields.io/badge/Internet%20Archive-29%2C775%20Items-1e3a8a?style=flat-square&logo=internetarchive&logoColor=white)](https://archive.org/details/roja-muthiah-research-library)
[![Preservation](https://img.shields.io/badge/Quality-Bit--for--Bit%20Lossless-0f766e?style=flat-square)](#archival-pipeline)
[![Optimized PDFs](https://img.shields.io/badge/PDF%20Payload-~433%20GiB-334155?style=flat-square)](#archive-at-a-glance)
[![Videos](https://img.shields.io/badge/Videos%20Queued-103%20(%7E117%20GiB)-b45309?style=flat-square)](#video-archive-queued)

[Browse Collection](https://archive.org/details/roja-muthiah-research-library) · [Archive Overview](#archive-at-a-glance) · [Pipeline](#archival-pipeline) · [Quickstart](#quickstart) · [Disclaimer](#disclaimer)

</div>

---

## Archive at a Glance

All preserved volumes are deposited on the Internet Archive inside the dedicated [**Roja Muthiah Research Library**](https://archive.org/details/roja-muthiah-research-library) collection (`patron-library-collection`, `@KalvettuByte`), unified by staff curator Jeff Kaplan on December 24, 2026 *(an older institutional [RojaMuthiah](https://archive.org/details/RojaMuthiah) collection of `1,965` items also exists separately)*.

| Collection | Preserved / Catalogued | Optimized Size | Date Span | Status |
| :--- | :---: | :---: | :---: | :---: |
| [**Main Tamil Books**](#main-tamil-books) | **`14,191 / 14,191`** | `231.42 GiB` | Early 1800s – late 1900s | ✅ Live |
| [**Official Publications**](#official-publications) *(Colonial + Assembly)* | **`1,324 / 1,327`** | `27.26 GB` | `1869` – `1984` | ✅ Live |
| [**Tamil Periodicals**](#periodicals) *(77 publications)* | **`13,576 / 13,577`** | `166.01 GB` | `1863` – `2024` | ✅ Live |
| [**Research Papers**](#research-papers) *(IM + BK)* | **`55 / 59`** | `222.58 MB` | `1970` – `2018` | ✅ Live |
| [**Personal Archives**](#personal-archives) *(IM + Manivannan + VD)* | **`629 / 672`** | `8.79 GiB` | `1811` – `2019` | ✅ Live |
| [**Video Archive**](#video-archive-queued) *(YouTube embeds)* | `103 / 103` probed | `~117.14 GiB` (`174.7 hrs`) | `1991` – present | 🕒 Queued |
| **Total Archived (PDFs)** | **`29,775` items** | **`~433 GiB` optimized** | **1800s – 2024** | **✅ Complete** |

---

## Why This Exists

The **Roja Muthiah Research Library (RMRL)** in Chennai stewards one of the richest collections of printed public-domain Tamil heritage on Earth — rare 19th-century printings, Siddha medical treatises, Sangam commentaries, early periodicals, Dravidian movement tracts, and regional histories.

`rmrl.in` serves these volumes exclusively inside an in-browser JavaScript page viewer:
- No option to download standalone PDFs.
- No offline reading on tablets, iPads, or e-readers (Kindle / Kobo).
- Long-term availability tied to active hosting infrastructure.

This pipeline preserves the public collection as **bit-for-bit lossless, metadata-embedded, Fast-Web-View linearized PDFs** ready for scholars, epigraphists, and everyday readers.

> **Note:** Changes to `rmrl.in`'s web structure may affect scraping routes. Always check the live site layout before re-running.

---

## Archival Pipeline

```mermaid
flowchart LR
    A["1. Catalog & Ingest\n(Next.js RSC + CDN)"] --> B["2. Lossless Optimize\n(Palette / Predictor 15)"]
    B --> C["3. Metadata + XMP\n(DocInfo + Dublin Core)"]
    C --> D["4. Linearize\n(Fast Web View)"]
    D --> E["5. Verify Parity\n(pikepdf + RGB audit)"]
    E --> F["6. Archive.org S3\n(<= 200-byte keys)"]
```

| Stage | Module | What It Does |
| :---: | :--- | :--- |
| **1** | `downloader/download_rmrl.py` | Queries Next.js React Server Components streams directly (no browser automation), fetches CloudFront page scans with pooled retries/backoff, and wraps raw streams losslessly via `img2pdf` + `pikepdf`. Missing `config.js` issues are recovered with `standalone/recover_periodicals_no_manifest.py`. |
| **2** | `compressor/compress_pdfs.py` | Strictly read-only on `raw/`. Packs `Gray8` (<256 shades) and `RGB8` (≤256 colors) into indexed LUT palettes with **pixel-for-pixel equality checks**, applies PNG `NoFilter` / `Adaptive` (`Predictor 15`, deflate level 7), and compresses object streams. Streams that don't shrink keep original bytes. |
| **3** | `metadata/embed_metadata_batch.py` | Injects PDF DocInfo (`/Title`, `/Author`, `/Subject`) and Adobe XMP Dublin Core streams (`dc:title`, `dc:creator`, `dc:date`, `dc:language`, `dc:subject`, `dc:identifier`, `dc:description`) in RAM (`--linearize --stream` supported). Maps all 77 Tamil periodical titles via `downloader/periodicals_translit.py`. |
| **4** | `linearize/linearize_pdfs.py` | Standalone Fast Web View linearizer (`pikepdf`, `recompress_flate=False`, `--in-place` supported) for instant first-page web streaming without altering image payloads. |
| **5** | `verification/verify_rmrl_final.py` | Verifies syntax integrity, exact page-count parity against `raw/`, `is_linearized`, and RGB pixel equality before any raw intermediates are pruned. |
| **6** | `uploader/upload_to_ia_parallel.py` | Multi-threaded S3-compatible uploader to Internet Archive with UTF-8 filename clamping (≤200 bytes) and complete native metadata preservation. |

---

## Collection Details

### Main Tamil Books

| Metric | Details |
| :--- | :--- |
| **Source** | [rmrl.in/en/dl/books](https://rmrl.in/en/dl/books) |
| **Volume Count & Size** | **`14,191` books** (100% census parity) · **`231.42 GiB`** |
| **Date Range & Language** | Early 1800s – late 20th century · Tamil (`tam`) / Bilingual English |
| **Naming Convention** | `[Catalog_ID] - [Tanglish_Author] - [Tanglish_Title] ([Tamil_Author] - [Tamil_Title]) ([Year]).pdf` |
| **IA Identifier** | `rmrl_[Catalog_ID]_[Year]` (e.g. `rmrl_00001_1897`) · S3 key ceiling ≤ 200 UTF-8 bytes |

---

### Official Publications

| Sub-Collection | Source | Preserved / Catalog | Size | Date Span | IA Identifier |
| :--- | :--- | :---: | :---: | :---: | :--- |
| **Colonial Records** | [colonial-records](https://rmrl.in/en/dl/official-publications/colonial-records) | **286 / 288** *(2 missing on S3)* | `8.18 GB` | `1869` – `1984` | `rmrl-publication-colonial-record-000001` … `000288` |
| **Madras Assembly Debates** | [madras-assembly-debates](https://rmrl.in/en/dl/official-publications/madras-assembly-debates) | **1,038 / 1,039** *(1 HTTP 403)* | `19.08 GB` | `1938-03-01` – `1969-03-22` | `rmrl-publication-madras-assembly-000001` … `001039` |

- **Creator:** `Roja Muthiah Research Library` · **Languages:** `eng` + `tam` · **Tags:** `rmrl-publication-colonial-record`, `rmrl-publication-madras-assembly`
- **Filenames:** `[Id_book] - [Title] ([Year]).pdf` (Colonial Records) · `[ID] - [Volume] - [Title].pdf` (Assembly Debates)

---

### Periodicals

| Metric | Details |
| :--- | :--- |
| **Source** | [rmrl.in/en/dl/periodicals](https://rmrl.in/en/dl/periodicals) (`1863` – `2024`, **77 publications**) |
| **Preserved / Catalogued** | **`13,576 / 13,577`** issues (`337,330` pages; `185` `NO_MANIFEST` issues recovered; `1` issue `118352_19270127_004_024` has HTTP 403 on page 12/14) |
| **Payload & Status** | **`166.01 GB`** optimized, linearized PDFs — **Completed & live** |
| **Attribution** | `contributor`: `Roja Muthiah Research Library` · `63` titles with verified historical `publisher`, `14` blank, **`0` individual editors in `creator`** |
| **Identifier & Tag** | `rmrl-periodical-[000001]-[english-slug-vol-date]` (e.g. `rmrl-periodical-000001-asoka-vol-1-no-3-mar-1948`) · Tag: `rmrl-periodical` |

<details>
<summary><b>Browse Full Index of All 77 RMRL Periodicals (13,577 catalogued issues)</b></summary>

| # | Tamil Name | English Transliteration | Issues | Years |
| :-: | :--- | :--- | :-: | :--- |
| 1 | அசோகா | Asoka | 1 | 1948 |
| 2 | அருணோதயம் | Arunodayam | 143 | 1863–1911 |
| 3 | அஜந்தா | Ajanta | 9 | 1947–1955 |
| 4 | ஆதி திராவிடன் | Adi Dravidan | 8 | 1920 |
| 5 | உமா | Uma | 16 | 1955–1987 |
| 6 | ஊழியன் | Oozhiyan | 573 | 1925–1939 |
| 7 | கமலாஸனி | Kamalasani | 2 | 1915 |
| 8 | கலாநிதி | Kalanidhi | 4 | 1942–1943 |
| 9 | கலாநிலயம் | Kalanilayam | 381 | 1928–1935 |
| 10 | கலைமகள் | Kalaimagal | 59 | 1913–1919 |
| 11 | கற்பகம் | Karpagam | 2 | 1916 |
| 12 | காதம்பரி | Kadambari | 3 | 1948–1949 |
| 13 | கிருஷிகன் | Krishikan | 1 | 1909 |
| 14 | குமரன் | Kumaran | 1,062 | 1923–1948 |
| 15 | குமரிமலர் | Kumarimalar | 335 | 1943–1985 |
| 16 | க்ஷத்திரிய மித்திரன் | Kshatriya Mitran | 24 | 1922–1925 |
| 17 | சக்தி | Shakthi | 116 | 1939–1954 |
| 18 | சத்தியவர்த்தமானி | Sathiya Varthamani | 12 | 1953–1954 |
| 19 | சிந்தாமணி | Chintamani | 46 | 1924–1930 |
| 20 | சிவாகமவித்யா | Sivagama Vidya | 3 | 1939–1941 |
| 21 | சிவாஜி | Sivaji | 975 | 1945–1979 |
| 22 | சுகுண சுந்தரம் | Suguna Sundaram | 11 | 1902–1903 |
| 23 | சுதேசமித்திரன் | Swadesamitran | 433 | 1931–1956 |
| 24 | செங்குந்த மித்திரன் | Senguntha Mitran | 32 | 1929–1933 |
| 25 | செம்மலர் | Semmalar | 251 | 1970–2017 |
| 26 | சைவசாஸ்திர பரிபாலனம் | Saiva Sastra Paripalanam | 14 | 1940–1941 |
| 27 | சைவப் பிரகாசம் | Saiva Prakasam | 4 | 1916–1917 |
| 28 | சைவம் | Saivam | 97 | 1915–1924 |
| 29 | ஞாயிறு | Gnayiru | 2 | 1933 |
| 30 | ஞானசம்பந்தம் | Gnanasambandam | 112 | 1942–1957 |
| 31 | ஞானபாநு | Gnanabanu | 12 | 1913–1914 |
| 32 | ஞானமிர்தம் | Gnanamirtham | 1 | 1892 |
| 33 | தமிழகம் | Tamilagam | 10 | 1903–1908 |
| 34 | தமிழரசு | Tamilarasu | 7 | 1923–1924 |
| 35 | தமிழர் நேசன் | Tamilar Nesan | 80 | 1917–1925 |
| 36 | தமிழியல் | Tamilial (Journal of Tamil Studies) | 98 | 1972–2024 |
| 37 | தமிழ் நாடு | Tamil Nadu | 14 | 1947–1948 |
| 38 | தமிழ் முரசு | Tamil Murasu | 29 | 1947–1950 |
| 39 | தமிழ்மகவு | Tamilmagavu | 11 | 1917–1918 |
| 40 | தனவைசிய ஊழியன் | Dhanavaisiya Oozhiyan | 241 | 1920–1925 |
| 41 | திராவிடநாடு | Dravida Nadu | 916 | 1942–1963 |
| 42 | திராவிடன் | Dravidan | 53 | 1955–1957 |
| 43 | திருநாவுக்கரசு | Thirunavukkarasu | 9 | 1905–1906 |
| 44 | திருப்புகழமிர்தம் | Thiruppugazhamirtham | 206 | 1936–1957 |
| 45 | திருமகள் | Thirumagal | 18 | 1942–1946 |
| 46 | தீக்கதிர் | Theekathir | 1,669 | 1963–1977 |
| 47 | தென்றல் | Thendral | 151 | 1954–1957 |
| 48 | தேனீ | Theni | 1 | 1905 |
| 49 | தொழிலாசிரியன் | Thozhilasiriyan | 4 | 1926 |
| 50 | நச்சினார்க்கினியன் | Nachinarkkiniyan | 16 | 1926–1927 |
| 51 | நம் நாடு | Nam Nadu | 1,283 | 1953–1957 |
| 52 | நவசக்தி | Navasakthi | 337 | 1920–1938 |
| 53 | நூருல் இஸ்லாம் | Noorul Islam | 50 | 1939–1947 |
| 54 | பாரத மணி | Bharatha Mani | 141 | 1938–1948 |
| 55 | பாரிஜாதம் | Parijatham | 23 | 1946–1950 |
| 56 | பித்தன் | Pithan | 9 | 1929–1930 |
| 57 | பேசும்படம் | Pesumpadam | 281 | 1944–1992 |
| 58 | பொது நலம் | Podhu Nalam | 37 | 1924–1925 |
| 59 | போர்வாள் | Porvaal | 178 | 1947–1952 |
| 60 | மங்கை | Mangai | 20 | 1945–1948 |
| 61 | மன்றம் | Manram | 126 | 1953–1957 |
| 62 | மாதர் மறுமணம் | Madhar Marumanam | 29 | 1936–1939 |
| 63 | மார்க்சிஸ்ட் | Marxist | 384 | 1989–2021 |
| 64 | முத்தாரம் | Muthaaram | 10 | 1956–1957 |
| 65 | முரசொலி | Murasoli | 185 | 1954–1957 |
| 66 | மேழிச்செல்வம் | Mezhichelvam | 67 | 1944–1953 |
| 67 | யாதவமித்திரன் | Yadhava Mitran | 12 | 1930–1931 |
| 68 | லக்ஷ்மி | Lakshmi | 30 | 1923–1927 |
| 69 | விவேக சிந்தாமணி | Viveka Chintamani | 164 | 1892–1918 |
| 70 | வைசியமித்திரன் | Vaisiya Mitran | 418 | 1911–1920 |
| 71 | ஜகன்மோகினி | Jaganmohini | 21 | 1932–1942 |
| 72 | ஜநவிநோதிநி | Janavinodhini | 69 | 1874–1888 |
| 73 | ஜன சக்தி | Janasakthi | 1,261 | 1938–1972 |
| 74 | ஹரிஸமய திவாகரம் | Harisamaya Divakaram | 76 | 1924–1934 |
| 75 | சிவநேசன் | Sivanesan | 2 | 1933–1934 |
| 76 | பஞ்சாமிர்தம் | Panchamirtham | 19 | 1924–1925 |
| 77 | முஸ்லிம் முரசு | Muslim Murasu | 68 | 1948–1957 |

</details>

---

### Research Papers

| Sub-Collection | Source | Preserved / Listed | Languages | IA Identifier |
| :--- | :--- | :---: | :---: | :--- |
| **Iravatham Mahadevan** | [mahadevan](https://rmrl.in/en/dl/research-papers/mahadevan) | **38 / 42** *(3 empty `?id=`, 1 dup)* | `eng` | `rmrl-research-mahadevan-01` … `38` |
| **R. Balakrishnan** | [balakrishnan](https://rmrl.in/en/dl/research-papers/balakrishnan) | **17 / 17** | `eng` (14), `tam` (3) | `rmrl-research-balakrishnan-01` … `17` |

- **Payload:** `275.53 MB` → **`222.58 MB`** (`19.2%` saved, `1,147` pages) · **Tag:** `rmrl-research-paper` · **Publisher:** blank · **Contributor:** `Roja Muthiah Research Library`
- **Source fixes:** Visually verified and renamed mislinked `rmrl-research-mahadevan-29` to *A Note on the Muruku Sign of the Indus Script (2006)* (*IJDL Vol. XXXV No. 2*).

---

### Personal Archives

| Sub-Collection | Source | Preserved / Listed | Size | Pages | Languages | IA Identifier |
| :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| **Iravatham Mahadevan Notebooks** (*"Gnanodayam"*) | [mahadevan](https://rmrl.in/en/dl/personal-archives/mahadevan) | **9 / 9** *(#8 missing on RMRL)* | `3.11 GiB` | `3,247` | `eng; tam` | `rmrl-archive-mahadevan-notebook-01` … `10` |
| **Manivannan Palm-Leaf Manuscripts** | [manivannan](https://rmrl.in/en/dl/personal-archives/manivannan) | **63 / 63** | `3.24 GiB` | — | `tam`, `tel`, `san` mixes | `rmrl-archive-manivannan-01` … `63` |
| **Prof. Vasanthi Devi Archive** *(7 folders)* | [vasanthi-devi](https://rmrl.in/en/dl/personal-archives/vasanthi-devi) | **557 / 600** *(43 `403` on RMRL CF)* | `2.44 GiB` | `4,099` | `eng; tam` | `rmrl-archive-vasanthi-devi-<folder>-001` … |

- **Attribution:** `contributor`: `Roja Muthiah Research Library` · `publisher`: blank · `creator`: `Iravatham Mahadevan` on notebooks; blank on Manivannan (donors credited in `description` + `189`-leaf visual audit across all 63 bundles) and Vasanthi Devi clippings.
- **Source fixes:** Recovered **17** broken Vasanthi Devi URLs (`13` `"Higher education"` → `"Higher_education"` mismatches, `3` truncated `&` IDs, `1` lowercase folder mismatch). Remaining `43` modern (1990s–2019) items return S3/CloudFront `403 AccessDenied` directly in Chrome.
- **Status:** **Completed & live directly inside [`roja-muthiah-research-library`](https://archive.org/details/roja-muthiah-research-library)** (no `opensource`).

---

### Video Archive (Queued)

`103 / 103` YouTube-hosted videos under [rmrl.in/en/dl/videos](https://rmrl.in/en/dl/videos) (`0` dead/private, `H.264/avc1 + Opus`):

| Sub-Collection | Count | Duration | Est. Size |
| :--- | :---: | :---: | :---: |
| **R. Balakrishnan — Keeladi 40** (`/videos/bk/keeladi40`) | `40` | `4.5 hrs` | `~1.52 GiB` |
| **R. Balakrishnan — Sangam / Speeches** (`/videos/bk/ss`) | `32` | `62.6 hrs` | `~21.00 GiB` |
| **Prof. Susan Seizer** *(Tamil Special Drama, 1991–1993)* | `31` | `107.7 hrs` | `~94.62 GiB` |

*(Note: `/en/dl/gateway` is a directory of 7 external Tamil research links only.)*

---

## Codebase Structure

```text
rmrl-archiver/
├── downloader/
│   ├── download_rmrl.py                   # Concurrent downloader & lossless PDF assembler
│   ├── catalog.py                         # Next.js RSC stream & CloudFront config.js parsers
│   ├── naming.py                          # Filename sanitization & <= 200-byte S3 key clamping
│   └── periodicals_translit.py            # 77-title Tamil-to-English transliteration & IA slugs
├── compressor/
│   ├── pdf_engine.py                      # Lossless PDF builder + Indexed/Predictor-15 optimizer
│   └── compress_pdfs.py                   # Parallel read-only lossless PDF compressor
├── linearize/
│   └── linearize_pdfs.py                  # Standalone Fast Web View linearizer (--in-place)
├── metadata/
│   ├── embed_metadata_batch.py            # In-memory/streaming DocInfo, XMP & --linearize
│   ├── enrich_manifest.py                 # Manifest catalog enrichment utility
│   └── sync_ia_metadata.py                # Dublin Core metadata updater for live items
├── uploader/
│   ├── upload_to_ia_parallel.py           # Multi-threaded Internet Archive S3 uploader
│   ├── upload_to_ia.py                    # Sequential reference uploader
│   ├── apply_ia_renames.py                # S3 safe key length (<= 200 bytes) remote renamer
│   └── fetch_and_rename_ia.py             # Remote catalog metadata synchronizer
├── verification/
│   └── verify_rmrl_final.py               # Page-count parity and linearization verifier
├── standalone/
│   └── recover_periodicals_no_manifest.py # Recovery for NO_MANIFEST Periodicals issues
├── old-archived/                          # Legacy Python v1 scripts
└── requirements.txt
```

---

## Quickstart

```bash
git clone https://github.com/KalvettuByte/rmrl-archiver.git
cd rmrl-archiver

python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 1. Download (books | colonial-records | madras-assembly-debates | periodicals | research-papers)
python downloader/download_rmrl.py --collection periodicals -o ./raw -s ./download_state.json --manifest-file ./ia_upload_manifest.json

# 2. Lossless compress (source stays read-only)
python compressor/compress_pdfs.py -i ./raw -o ./optimized -s ./optimization_state.json

# 3. Embed metadata & 4. Linearize (single-pass --linearize --stream or standalone)
python metadata/embed_metadata_batch.py -b ./optimized -m ./ia_upload_manifest.json -s ./metadata_embed_state.json --linearize --stream

# 5. Verify & 6. Upload to Internet Archive
python verification/verify_rmrl_final.py --books-dir ./optimized --raw-dir ./raw
python uploader/upload_to_ia_parallel.py --manifest ./ia_upload_manifest.json --data-dir ./optimized --workers 16
```

<details>
<summary><b>Internet Archive Metadata Standard</b></summary>

- **Collection:** [`roja-muthiah-research-library`](https://archive.org/details/roja-muthiah-research-library) (`patron-library-collection`)
- **Format:** `texts` (PDFs) · `movies` (upcoming videos)
- **Contributor:** `Roja Muthiah Research Library`
- **Source / Scanner / Sponsor:** `https://rmrl.in` / `RMRL Digitization / Preserved by KalvettuByte` / `KalvettuByte`
- **Identifier patterns:**
  - Main Tamil Books: `rmrl_[Catalog_ID]_[Year]`
  - Colonial Records: `rmrl-publication-colonial-record-000001` … `000288`
  - Madras Assembly Debates: `rmrl-publication-madras-assembly-000001` … `001039`
  - Tamil Periodicals: `rmrl-periodical-[000001]-[english-slug-vol-date]`
  - Research Papers: `rmrl-research-mahadevan-01` … `38`, `rmrl-research-balakrishnan-01` … `17`
  - Personal Archives: `rmrl-archive-mahadevan-notebook-01` … `10`, `rmrl-archive-manivannan-01` … `63`, `rmrl-archive-vasanthi-devi-<folder>-001` …
- **Remote Filename Ceiling:** Sanitized title constrained to ≤ 200 UTF-8 bytes

</details>

---

## Engineering & AI Use Disclosure

The extraction and assembly pipeline was developed using **Claude Opus 5.5 and Sonnet 5.5** for network inspection, architectural design, and planning, alongside **Google Antigravity with Gemini 3.8 Flash (High)** for systems implementation, batch optimization, and verification. All scraper logic, connection pooling, transliteration rules, and PDF assembly were manually reviewed, verified, and benchmarked before execution across the live library.

## Disclaimer

This is an independent, non-commercial cultural preservation project dedicated to safeguarding digital heritage. The vast majority of this archive consists of 19th- and early 20th-century rare printings, classical commentaries, and public-domain literature. RMRL performed the vital work of collecting and scanning these treasures; this pipeline ensures they remain open, durable, and readable offline for scholarly research and education.

If you are an authorized representative of any specific modern title and wish for it to be removed, please open an issue or email `kalvettubyte@gmail.com` and it will be promptly reviewed and unlisted.
