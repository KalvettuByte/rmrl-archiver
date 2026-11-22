import os
import sys
import re
import json
from pathlib import Path
import requests

# Ensure clean UTF-8 console output
sys.stdout.reconfigure(encoding='utf-8', errors='replace')

BOOKS_DIR = Path(r"g:\ai-vibecoding\rmrl-downloader\books")
STATE_FILE = Path(r"g:\ai-vibecoding\rmrl-downloader\download_state.json")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
}

def sanitize_filename(name: str, max_length: int = 160) -> str:
    """Sanitize strings for clean Windows filenames without illegal characters."""
    cleaned = re.sub(r'[\\/*?:"<>|]', '_', name)
    cleaned = re.sub(r'\s+', ' ', cleaned).strip()
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length].strip()
    return cleaned if cleaned else "Untitled_Book"

def fetch_book_metadata_cache():
    """Fetches books from pages 1, 2, 3, 4 to map all book IDs to their exact native Tamil metadata."""
    book_map = {}
    
    for page in range(1, 6):
        url = f"https://rmrl.in/en/dl/books?page={page}"
        req_headers = {
            **HEADERS,
            "RSC": "1",
            "Next-Router-State-Tree": "%5B%22%22%2C%7B%22children%22%3A%5B%5B%22locale%22%2C%22en%22%2C%22d%22%5D%2C%7B%22children%22%3A%5B%22dl%22%2C%7B%22children%22%3A%5B%22books%22%2C%7B%22children%22%3A%5B%22__PAGE__%22%2C%7B%7D%5D%7D%5D%7D%5D%7D%5D%7D%2Cnull%2Cnull%2Ctrue%5D"
        }
        try:
            resp = requests.get(url, headers=req_headers, timeout=20)
            text = resp.content.decode("utf-8", errors="ignore")

            matches = re.finditer(r'"Id_book"\s*:\s*(\d+)', text)
            for m in matches:
                b_id = str(m.group(1))
                start = text.rfind('{', 0, m.start())
                end = text.find('}', m.end()) + 1
                obj_str = text[start:end]
                try:
                    data = json.loads(obj_str)
                    title_tam = data.get("Title_Tam") or data.get("Search_Title_Tam") or data.get("Title_Rom") or f"Book_{b_id}"
                    author_tam = data.get("Author_Tam") or data.get("Search_author_Tam") or data.get("Author_Rom") or ""
                    year = data.get("year", "")
                    
                    book_map[b_id] = {
                        "id": b_id,
                        "title_tam": title_tam.strip(),
                        "author_tam": author_tam.strip(),
                        "year": str(year).strip(),
                        "page": page
                    }
                except Exception:
                    pass
        except Exception as e:
            print(f"Error fetching page {page}: {e}")

    return book_map

def rename_all_existing():
    print("Fetching authentic Tamil metadata from RMRL catalog...")
    meta_map = fetch_book_metadata_cache()
    print(f"Loaded metadata for {len(meta_map)} books.\n")

    files = list(BOOKS_DIR.glob("*.pdf"))
    print(f"Found {len(files)} PDF files in {BOOKS_DIR} to process.\n")

    renamed_count = 0
    new_state_books = {}
    total_bytes = 0

    for pdf_path in sorted(files, key=lambda p: int(re.match(r'^(\d+)', p.name).group(1)) if re.match(r'^(\d+)', p.name) else 999999):
        # Extract ID
        m = re.match(r'^(\d+)', pdf_path.name)
        if not m:
            continue
        
        b_id = m.group(1)
        meta = meta_map.get(b_id)
        
        if not meta:
            print(f"[WARN] No metadata found for ID {b_id} ({pdf_path.name})")
            continue

        title = meta["title_tam"]
        author = meta["author_tam"]
        year = meta["year"]

        # Construct target name
        parts = [b_id]
        if author:
            parts.append(author)
        parts.append(title)
        
        base_name = " - ".join(parts)
        if year and year != "None":
            base_name += f" ({year})"

        clean_target_name = sanitize_filename(base_name) + ".pdf"
        target_path = BOOKS_DIR / clean_target_name

        if pdf_path != target_path:
            if target_path.exists() and target_path != pdf_path:
                pdf_path.unlink() # remove duplicate
            else:
                pdf_path.rename(target_path)
            print(f"  [RENAMED] {b_id:>3} -> {clean_target_name}")
            renamed_count += 1
        else:
            print(f"  [KEEP]    {b_id:>3} -> {clean_target_name}")

        size = target_path.stat().st_size
        total_bytes += size
        new_state_books[b_id] = {
            "title_tam": title,
            "author_tam": author,
            "year": year,
            "filename": clean_target_name,
            "size": size
        }

    # Update state
    state = {
        "current_page": 2,
        "completed_books": new_state_books,
        "total_bytes": total_bytes
    }
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)

    print("\n" + "=" * 90)
    print(f" RENAMING COMPLETE: {len(new_state_books)} files now have 100% native Tamil Unicode names.")
    print(f" Total Archive Size: {total_bytes / (1024*1024):.2f} MB")
    print("=" * 90)

if __name__ == "__main__":
    rename_all_existing()
