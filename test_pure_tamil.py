import sys
import requests
import re
import json

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

url = "https://rmrl.in/en/dl/books?page=1"
req_headers = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
    "RSC": "1",
    "Next-Router-State-Tree": "%5B%22%22%2C%7B%22children%22%3A%5B%5B%22locale%22%2C%22en%22%2C%22d%22%5D%2C%7B%22children%22%3A%5B%22dl%22%2C%7B%22children%22%3A%5B%22books%22%2C%7B%22children%22%3A%5B%22__PAGE__%22%2C%7B%7D%5D%7D%5D%7D%5D%7D%5D%7D%2Cnull%2Cnull%2Ctrue%5D"
}

resp = requests.get(url, headers=req_headers, timeout=20)
raw_text = resp.content.decode("utf-8", errors="ignore")

def extract_all_books_pure_tamil(text):
    books = []
    # Match all complete JSON book objects containing "Id_book":...
    matches = re.finditer(r'"Id_book"\s*:\s*(\d+)', text)
    for m in matches:
        b_id = m.group(1)
        # Find start '{' and end '}'
        start = text.rfind('{', 0, m.start())
        end = text.find('}', m.end()) + 1
        obj_str = text[start:end]
        try:
            data = json.loads(obj_str)
            title_tam = data.get("Title_Tam") or data.get("Search_Title_Tam") or data.get("Title_Rom") or f"Book_{b_id}"
            author_tam = data.get("Author_Tam") or data.get("Search_author_Tam") or data.get("Author_Rom") or ""
            year = data.get("year", "")
            
            books.append({
                "id": str(b_id),
                "title": title_tam.strip(),
                "author": author_tam.strip(),
                "year": str(year).strip()
            })
        except Exception:
            pass

    # Deduplicate
    seen = set()
    unique = []
    for b in books:
        if b["id"] not in seen:
            seen.add(b["id"])
            unique.append(b)
    return unique

books = extract_all_books_pure_tamil(raw_text)
print(f"Extracted {len(books)} books in Pure Native Tamil Script from Page 1:\n")
for idx, b in enumerate(books, 1):
    auth_str = f" [{b['author']}]" if b['author'] else ""
    yr_str = f" ({b['year']})" if b['year'] else ""
    print(f"  {idx:2d}. [ID {b['id']:<4}] {b['title']}{auth_str}{yr_str}")
