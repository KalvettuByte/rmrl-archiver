import sys
import requests
import re
import json

# Force UTF-8 for console output
sys.stdout.reconfigure(encoding='utf-8', errors='replace')

def get_page_books(page: int):
    url = f"https://rmrl.in/en/dl/books?page={page}"
    req_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "RSC": "1",
        "Next-Router-State-Tree": "%5B%22%22%2C%7B%22children%22%3A%5B%5B%22locale%22%2C%22en%22%2C%22d%22%5D%2C%7B%22children%22%3A%5B%22dl%22%2C%7B%22children%22%3A%5B%22books%22%2C%7B%22children%22%3A%5B%22__PAGE__%22%2C%7B%7D%5D%7D%5D%7D%5D%7D%5D%7D%2Cnull%2Cnull%2Ctrue%5D"
    }
    resp = requests.get(url, headers=req_headers, timeout=20)
    data = resp.text
    
    count_m = re.search(r'\"count\":(\d+)', data)
    total_catalog_pages = int(count_m.group(1)) if count_m else 0

    books = []
    matches = re.finditer(r'"Id_book"\s*:\s*"?(\d+)"?', data)
    for m in matches:
        b_id = m.group(1)
        start = max(0, m.start() - 200)
        end = min(len(data), m.end() + 600)
        block = data[start:end]

        # Extract Title_Tam (Tamil script)
        title_tam_m = re.search(r'"Title_Tam"\s*:\s*"([^"]+)"', block)
        title_rom_m = re.search(r'"Title_Rom"\s*:\s*"([^"]+)"', block)
        title = title_tam_m.group(1) if title_tam_m else (title_rom_m.group(1) if title_rom_m else f"Book_{b_id}")

        auth_tam_m = re.search(r'"Author_Tam"\s*:\s*"([^"]+)"', block)
        auth_rom_m = re.search(r'"Author_Rom"\s*:\s*"([^"]+)"', block)
        author = auth_tam_m.group(1) if auth_tam_m else (auth_rom_m.group(1) if auth_rom_m else "")

        books.append({
            "id": b_id,
            "title_tam": title.strip(),
            "author_tam": author.strip()
        })

    seen = set()
    unique = []
    for b in books:
        if b["id"] not in seen:
            seen.add(b["id"])
            unique.append(b)

    return total_catalog_pages, unique

total_pages, books_p1 = get_page_books(1)
print(f"Total Catalog Pages on RMRL: {total_pages}")
print(f"Found {len(books_p1)} books on Page 1:\n")
for idx, b in enumerate(books_p1, 1):
    auth_str = f" [{b['author_tam']}]" if b['author_tam'] else ""
    print(f"  {idx:2d}. [ID {b['id']:<4}] {b['title_tam']}{auth_str}")
