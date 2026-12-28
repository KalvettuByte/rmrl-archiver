# RMRL Archiver

Preserving the digital collections of the **Roja Muthiah Research Library (RMRL)** into standalone, lossless, offline PDFs.

- **Main Tamil Books preserved:** 14,191 (`231.42 GiB`, compressed losslessly and linearized)
- **Official Publications preserved:** 1,324 volumes (`27.26 GB`: 286 Colonial Records + 1,038 Madras Assembly Debates)
- **Tamil Periodicals preserved:** 13,576 / 13,577 issues across 77 publications (`166.01 GB` optimized PDFs, `337,330` catalog pages)
- **Research Papers preserved:** 55 / 59 unique reachable papers (`222.58 MB` optimized PDFs, `1,147` pages: 38 Iravatham Mahadevan + 17 R. Balakrishnan)
- **Personal Archives preserved:** 629 / 672 items (`8.79 GiB` optimized PDFs: 9 Iravatham Mahadevan Notebooks + 63 Manivannan palm-leaf manuscripts + 557 Prof. Vasanthi Devi papers; uploading directly to `roja-muthiah-research-library`)
- **Preservation standard:** Bit-for-bit lossless (zero lossy compression, pixel-verified, Fast Web View linearized)
- **Destination:** [Roja Muthiah Research Library Collection](https://archive.org/details/roja-muthiah-research-library) on Internet Archive (`@KalvettuByte`, `29,146` live + `629` Personal Archives depositing directly into the collection)

---

## The Need

The **Roja Muthiah Research Library (RMRL)** in Chennai holds one of the richest collections of printed public domain Tamil heritage anywhere on Earth: rare 19th-century printings, Siddha medical works, Sangam commentaries, early periodicals, Dravidian movement tracts, and regional historical treatises.

The official website (`rmrl.in`) provides access strictly through an in-browser JavaScript page viewer:
- There is no option to download complete PDFs.
- Documents cannot be read offline on tablets/iPad or e-readers like kindle/kobo.
- Long-term access remains dependent on active hosting infrastructure and network stability.

This pipeline was developed to download the full public collection and package it into standardized, high-performance archival PDFs suitable for researchers, epigraphists, and general readers.

> **Dedicated Archive.org Collection (`roja-muthiah-research-library`):** Archive.org staff curator Jeff Kaplan created the dedicated [Roja Muthiah Research Library](https://archive.org/details/roja-muthiah-research-library) collection (`patron-library-collection`) on December 24, 2026 to unify all **29,091** uploaded items (14,191 Tamil books, 286 Colonial Records, 1,038 Madras Assembly Debates, and 13,576 Tamil Periodicals). An older institutional [RojaMuthiah](https://archive.org/details/RojaMuthiah) collection (`1,965` items) also exists separately on Archive.org.

NOTE: Updates to rmrl.in website may cause change in structure of website thus making this pipeline outdated. Kindly check the website for latest web structure.

---

## How It Works (The Archival Pipeline)

The workflow is divided into six modular stages, moving from catalog discovery to storage verification.

### 1. Catalog Extraction & Image Ingestion 
Rather than relying on browser automation, `downloader/download_rmrl.py` queries the Next.js React Server Components stream using internal routing headers. This pulls structured JSON manifests for every catalog volume directly from the server. High-resolution page scans are retrieved from the CloudFront CDN using a pooled HTTP session with automatic retries and exponential backoff. Raw image byte streams are then wrapped directly into PDF containers without any decoding or re-compression of the original images (`compressor/pdf_engine.py` with `img2pdf` + `pikepdf`). Issues that omit `config.js` on CloudFront are recovered via `standalone/recover_periodicals_no_manifest.py`.

### 2. Lossless Optimization and Compression
`compressor/compress_pdfs.py` (backed by `compressor/pdf_engine.py`, strictly read-only on `raw/` so source scans are never deleted) optimizes eligible image streams in parallel across worker processes while verifying pixel-for-pixel equality against the original buffers:
- `Gray8` (<256 shades) and `RGB8` (<=256 colors) scans are packed into dense indexed palettes (`numpy` LUT + `Indexed`/`DeviceRGB`) and checked pixel-for-byte against the original image buffer.
- `Indexed` and continuous-tone images are compressed using PNG `NoFilter` / `Adaptive` spatial prediction (`Predictor 15`) at deflate level 7.
- Loose dictionary objects and cross-reference tables are compressed using DEFLATE object streams.
Any file or image stream that does not shrink retains its original bytes.

### 3. Metadata Embedding & Fast Web View Linearization
Books, official publications, and periodicals downloaded from the web viewer lack rich archival headers. `metadata/embed_metadata_batch.py` updates internal PDF headers across batches in RAM (and supports `--linearize --stream` for single-pass overlapped SSD streaming + Fast Web View):
- Document Info dictionaries (`/Title`, `/Author`, `/Subject`) and Adobe XMP Dublin Core streams (`dc:title`, `dc:creator`, `dc:date`, `dc:language`, `dc:subject`, `dc:identifier`, `dc:description`) are injected with RMRL catalog attribution.
- For Periodicals, all 77 Tamil titles are mapped via `downloader/periodicals_translit.py`.

### 4. Standalone Linearization
`linearize/linearize_pdfs.py` can also run as a standalone post-processing stage (`pikepdf` with `recompress_flate=False`, `linearize=True`, and object stream compaction, `--in-place` supported), ensuring every final PDF supports immediate first-page streaming over web connections without altering any compressed image payload.

### 5. Cloud Ingestion & S3 Synchronization 
Files are uploaded concurrently to the Internet Archive using its S3-compatible endpoints (`upload_to_ia_parallel.py`). Filenames are sanitized and constrained in UTF-8 byte length while preserving full native titles, dates, call numbers, locations, and collection tags in Archive.org metadata.

### 6. Archival Verification 
Integrity checks run across the completed repository using `pikepdf`. The verifier checks that every PDF opens cleanly without syntax errors, matches original page counts, confirms Fast Web View (`is_linearized`), and audits pixel-for-pixel equality (`RGB`) against raw scans before pruning raw intermediates.

---

## Engineering, Verification Methodology, and AI Use Disclosure

The extraction and assembly pipeline was developed using Claude Opus 5.5 and Sonnet 5.5 for network inspection, architectural design, and project planning, alongside Google Antigravity with Gemini 3.8 Flash (High) for systems implementation, batch optimization, and verification. Every component of scraper logic, connection pooling, transliteration rules, and PDF assembly was manually reviewed, verified, and benchmarked in local sandbox environments before execution across the live library.

---

## What has been archived: Main Tamil Books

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
| **Archive.org Collection** | [`roja-muthiah-research-library`](https://archive.org/details/roja-muthiah-research-library) (`patron-library-collection`) |

---

## Archived: Official Publications

Digitized official publications hosted under [rmrl.in/en/dl/official-publications](https://rmrl.in/en/dl/official-publications), comprising two sub-collections:

| Sub-Collection | Source URL | Preserved / Catalog | Final Size | Date Span | IA Identifier & Tag |
| :--- | :--- | :---: | :---: | :--- | :--- |
| **Colonial Records** | [official-publications/colonial-records](https://rmrl.in/en/dl/official-publications/colonial-records) | **286 / 288** *(2 missing on RMRL S3)* | `8.18 GB` | **`1869` – `1984`** | `rmrl-publication-colonial-record-000001` … `000288` |
| **Madras Legislative Assembly Debates** | [official-publications/madras-assembly-debates](https://rmrl.in/en/dl/official-publications/madras-assembly-debates) | **1,038 / 1,039** *(1 HTTP 403 on RMRL S3)* | `19.08 GB` | **`1938-03-01` – `1969-03-22`** | `rmrl-publication-madras-assembly-000001` … `001039` |

- **Creator:** `Roja Muthiah Research Library`
- **Languages:** `eng` + `tam` (`English, Tamil` on both Colonial Records and Madras Assembly Debates for safety)
- **Archive.org Collection:** [`roja-muthiah-research-library`](https://archive.org/details/roja-muthiah-research-library) (`patron-library-collection`)
- **Filename Standard:** Leading RMRL `?id=` first (`[Id_book] - [Title] ([Year]).pdf` for Colonial Records; `[ID] - [Volume] - [Title].pdf` for Assembly Debates)
- **Archive.org Tags:** `rmrl-publication-colonial-record` and `rmrl-publication-madras-assembly`

---

## Archived: Periodicals

Digitized Tamil periodicals hosted under [rmrl.in/en/dl/periodicals](https://rmrl.in/en/dl/periodicals), spanning **`1863` – `2024`** across **77 publications**:

| Metric | Details |
| :--- | :--- |
| **Source URL** | [rmrl.in/en/dl/periodicals](https://rmrl.in/en/dl/periodicals) |
| **Preserved / Catalogued** | **13,576 / 13,577** issues (`337,330` total catalog pages; `185` `NO_MANIFEST` issues recovered via `standalone/recover_periodicals_no_manifest.py`, `1` issue `118352_19270127_004_024` has `HTTP 403` on page 12/14 on RMRL CloudFront) |
| **Final Payload & Status** | **`166.01 GB`** optimized, metadata-embedded, Fast-Web-View linearized PDFs — **Completed & uploaded to Archive.org** (`@KalvettuByte`) |
| **Contributor / Publisher** | `contributor`: `Roja Muthiah Research Library` (`63` titles with verified historical `publisher`, `14` cleared/blank, `0` individual editors in `creator`) |
| **Languages** | `tam` + `eng` (`Tamil, English`) |
| **PDF Filename (`ia_key`)** | `RMRL_Periodical_[RMRL_ID] - [Tamil_Name] ([English_Name]) - [Vol_Date].pdf` ($\le 200$ bytes UTF-8) |
| **IA Display Title** | `RMRL_Periodical_[Tamil_Name] ([English_Name]) - [Vol_Date]` |
| **IA Item Identifier** | `rmrl-periodical-[000001]-[english-slug-vol-date]` ($\le 100$ ASCII chars, e.g. `rmrl-periodical-000001-asoka-vol-1-no-3-mar-1948`) |
| **Archive.org Collection & Tag** | [`roja-muthiah-research-library`](https://archive.org/details/roja-muthiah-research-library), tag `rmrl-periodical` |

<details>
<summary>Full Index of All 77 RMRL Periodicals (13,577 catalogued issues)</summary>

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

## Archived: Research Papers

Digitized scholarly research papers hosted under [rmrl.in/en/dl/research-papers](https://rmrl.in/en/dl/research-papers), spanning **`1970` – `2018`** across **2 author collections**:

| Sub-Collection | Source URL | Preserved / Listed | Raw → Optimized | Pages | Languages | IA Identifier Pattern |
| :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| **Iravatham Mahadevan Papers** | [research-papers/mahadevan](https://rmrl.in/en/dl/research-papers/mahadevan) | **38 / 42** *(3 empty `?id=`, 1 duplicate mislink)* | — | — | `eng` | `rmrl-research-mahadevan-01` … `38` |
| **R. Balakrishnan Papers** | [research-papers/balakrishnan](https://rmrl.in/en/dl/research-papers/balakrishnan) | **17 / 17** | — | — | `eng` (14), `tam` (3) | `rmrl-research-balakrishnan-01` … `17` |
| **Total** | [rmrl.in/en/dl/research-papers](https://rmrl.in/en/dl/research-papers) | **55 / 59** | **`275.53 MB` → `222.58 MB`** (`19.2%` saved) | **`1,147`** | `eng`, `tam` | Tag: `rmrl-research-paper` |

- **Author (`creator`):** Exact scholar (`Iravatham Mahadevan` / `R. Balakrishnan`)
- **Holding Library (`contributor`):** `Roja Muthiah Research Library`
- **Publisher:** Left blank (omitted when not uniformly present in catalog)
- **Source quirks documented & fixed:**
  - `3` Mahadevan entries have empty `?id=` on RMRL's site (*Inscriptions and Graffiti on Pottery from Pattanam (2006)*, *The Indus Fish Swam in the Great Bath (2011)*, *Dravidian Proof of the Indus Script via the Rig Veda (2014)*).
  - `rmrl-research-mahadevan-29`: RMRL's listing mislinked *"Aryan or Dravidian or Neither? (2002)"* to the 2006 *Muruku sign* PDF — verified page 1 visually and titled accurately as *A Note on the Muruku Sign of the Indus Script (2006)* (*IJDL Vol. XXXV No. 2, June 2006*).
- **Status:** Downloaded, losslessly compressed, XMP/DocInfo metadata-embedded, Fast-Web-View linearized, verified (`55/55 OK`), and **Completed & uploaded to Archive.org** (`@KalvettuByte`, `HTTP 200` on all 55 items).

---

## Archived: Personal Archives

Digitized personal archives hosted under [rmrl.in/en/dl/personal-archives](https://rmrl.in/en/dl/personal-archives), comprising **3 sub-collections** (**`629 / 672`** reachable items, **`8.79 GiB`** optimized PDFs):

| Sub-Collection | Source URL | Preserved / Listed | Optimized Size | Pages | Languages | IA Identifier Pattern |
| :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| **Iravatham Mahadevan Notebooks** (*"Gnanodayam"*) | [personal-archives/mahadevan](https://rmrl.in/en/dl/personal-archives/mahadevan) | **9 / 9** *(Notebook #8 missing on RMRL)* | `3.11 GiB` | `3,247` | `eng; tam` | `rmrl-archive-mahadevan-notebook-01` … `10` |
| **Asha Manivannan & Mani Manivannan Palm-Leaf Manuscripts** | [personal-archives/manivannan](https://rmrl.in/en/dl/personal-archives/manivannan) | **63 / 63** | `3.24 GiB` | — | `tam` (55), `tel` (2), `tam`/`tel`/`san` mixes (6) | `rmrl-archive-manivannan-01` … `63` |
| **Prof. Vasanthi Devi Archive** (`7` folders) | [personal-archives/vasanthi-devi](https://rmrl.in/en/dl/personal-archives/vasanthi-devi) | **557 / 600** *(43 `403 AccessDenied` on RMRL CloudFront)* | `2.44 GiB` | `4,099` | `eng; tam` | `rmrl-archive-vasanthi-devi-<folder>-001` … |
| **Total** | [rmrl.in/en/dl/personal-archives](https://rmrl.in/en/dl/personal-archives) | **629 / 672** (`93.6%`) | **`8.79 GiB`** | — | `tam`, `eng`, `tel`, `san` | Tag: `rmrl-personal-archive` |

- **Holding Library (`contributor`):** `Roja Muthiah Research Library` on all items; `publisher` left blank.
- **Creator attribution:**
  - **Mahadevan Notebooks:** `creator` = `Iravatham Mahadevan`
  - **Manivannan Manuscripts:** `creator` left blank (donors *Asha Manivannan & Mani Manivannan (2016)* credited in `description`). Opening, second, and closing leaves (`189` images) visually audited for scribes/dates/scripts (*Bundle 2* dated `1811`; *Bundle 26* lists *Agastya*; *Bundles 09, 17, 20, 36, 46, 47* language notes refined).
  - **Vasanthi Devi Archive:** `creator` left blank for newspaper clippings/third-party papers.
- **Source quirks documented & fixed:**
  - Recovered **17** Vasanthi Devi items broken by RMRL URL bugs: **13** from naive `"Higher education"` → `"Higher_education"` replacement, **3** truncated at unencoded `&` (`%26`), and **1** lowercase folder mismatch (`Convocation_003`).
  - Remaining **43** Vasanthi Devi items (modern late-1990s–2019 speeches, seminar notes, and newspaper clippings — no rare manuscripts) genuinely return S3/CloudFront `403 AccessDenied` in Chrome as well.
- **Status:** All **`629 / 629`** PDFs losslessly compressed, XMP/DocInfo metadata-embedded, Fast-Web-View linearized, and verified (`0` errors). Uploading directly into [`roja-muthiah-research-library`](https://archive.org/details/roja-muthiah-research-library) (no `opensource`).

---

## Roadmap (What's Next)

- **Completed:** Uploaded **14,191 Main Tamil Books** (`231.42 GiB`), **1,324 Official Publications** (`27.26 GB`: `286` Colonial Records + `1,038` Madras Assembly Debates), **13,576 Tamil Periodicals** (`166.01 GB` across `77` publications), and **55 Research Papers** (`222.58 MB`, `1,147` pages: `38` Iravatham Mahadevan + `17` R. Balakrishnan) to Archive.org (`@KalvettuByte`, collection [`roja-muthiah-research-library`](https://archive.org/details/roja-muthiah-research-library)).
- **Uploading directly to `roja-muthiah-research-library`:** **629 Personal Archives** items (`8.79 GiB`: `9` Mahadevan Notebooks + `63` Manivannan Manuscripts + `557` Vasanthi Devi papers).
- **Remaining RMRL tab:** `/en/dl/videos` (`31` Prof. Susan Seizer Tamil Special Drama videos + R. Balakrishnan speeches). `/en/dl/gateway` is a directory of 7 external links only.

---

## Codebase Directory

```text
rmrl-archiver/
├── downloader/
│   ├── download_rmrl.py                   # Concurrent downloader & lossless PDF assembler
│   ├── catalog.py                         # Next.js RSC stream & CloudFront config.js parsers
│   ├── naming.py                          # Filename sanitization & <= 200-byte S3 key clamping
│   └── periodicals_translit.py            # 77-title Tamil-to-English transliteration & IA slug helpers
├── compressor/
│   ├── pdf_engine.py                      # Lossless PDF builder + Indexed/Predictor-15 optimizer
│   └── compress_pdfs.py                   # Parallel read-only lossless PDF compressor
├── linearize/
│   └── linearize_pdfs.py                  # Standalone Fast Web View linearizer (--in-place supported)
├── metadata/
│   ├── embed_metadata_batch.py            # In-memory/streaming DocInfo, XMP & --linearize injector
│   ├── enrich_manifest.py                 # Manifest catalog enrichment utility
│   └── sync_ia_metadata.py                # Dublin Core metadata updater for live items
├── uploader/
│   ├── upload_to_ia_parallel.py           # Multi-threaded Internet Archive S3 uploader
│   ├── upload_to_ia.py                    # Sequential reference uploader
│   ├── apply_ia_renames.py                # S3 safe key length (<= 200 bytes) remote renamer
│   └── fetch_and_rename_ia.py             # Remote catalog metadata synchronizer
├── verification/
│   └── verify_rmrl_final.py               # Whole-archive page parity and linearization verifier
├── standalone/
│   └── recover_periodicals_no_manifest.py # Standalone recovery for NO_MANIFEST Periodicals issues
├── old-archived/                          # Legacy Python v1 scripts (archived)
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

# Create isolated Python environment
python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 1. Download (books | colonial-records | madras-assembly-debates | periodicals | research-papers)
python downloader/download_rmrl.py --collection periodicals -o ./raw -s ./download_state.json --manifest-file ./ia_upload_manifest.json

# 2. Lossless compress (source directory stays read-only)
python compressor/compress_pdfs.py -i ./raw -o ./optimized -s ./optimization_state.json

# 3. Embed metadata & 4. Linearize for Fast Web View (single-pass --linearize --stream or standalone)
python metadata/embed_metadata_batch.py -b ./optimized -m ./ia_upload_manifest.json -s ./metadata_embed_state.json --linearize --stream

# 5. Verify & 6. Upload to Internet Archive
python verification/verify_rmrl_final.py --books-dir ./optimized --raw-dir ./raw
python uploader/upload_to_ia_parallel.py --manifest ./ia_upload_manifest.json --data-dir ./optimized --workers 16
```

---

## Internet Archive Deposit & Metadata Standard

Every volume is deposited on the **Internet Archive** with standardized Dublin Core metadata:
- **Collection:** [`roja-muthiah-research-library`](https://archive.org/details/roja-muthiah-research-library) (`patron-library-collection`, migrated from `opensource`)
- **Format:** `texts`
- **Contributor (Holding Library):** `Roja Muthiah Research Library`
- **Languages:** `tam` (Main Tamil Books), `tam` + `eng` (Periodicals), `eng` + `tam` (Official Publications)
- **Identifiers:**
  - Main Tamil Books: `rmrl_[Catalog_ID]_[Year]` (e.g. `rmrl_00001_1897`)
  - Colonial Records: `rmrl-publication-colonial-record-000001` … `000288`
  - Madras Assembly Debates: `rmrl-publication-madras-assembly-000001` … `001039`
  - Tamil Periodicals: `rmrl-periodical-[000001]-[english-slug-vol-date]`
  - Research Papers: `rmrl-research-mahadevan-01` … `38`, `rmrl-research-balakrishnan-01` … `17`
  - Personal Archives: `rmrl-archive-mahadevan-notebook-01` … `10`, `rmrl-archive-manivannan-01` … `63`, `rmrl-archive-vasanthi-devi-<folder>-001` …
- **Remote Filename:** Sanitized title constrained to $\le 200$ UTF-8 bytes
- **Source / Scanner / Sponsor:** `https://rmrl.in` / `RMRL Digitization / Preserved by KalvettuByte` / `KalvettuByte`

---

## Disclaimer

This is an independent, non-commercial cultural preservation project conducted under the principles of digital archiving of cultural heritage.

The vast majority of this historical collection consists of 19th-century and early 20th-century rare printings, out-of-print classical commentaries, and public-domain literature. RMRL performed the vital work of collecting and scanning these physical treasures. This pipeline ensures those digital scans remain open, immortal, and readable for non-commercial scholarly research, education, and offline reading.

If you are an authorized representative of any specific modern title in this collection and wish for it to be removed, please open an issue or reach out to `kalvettubyte@gmail.com`, and the item will be promptly reviewed and unlisted.

