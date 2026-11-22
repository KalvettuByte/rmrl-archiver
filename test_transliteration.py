import sys
import requests
import re
import unicodedata

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

url = "https://rmrl.in/en/dl/books?page=1"
req_headers = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
    "RSC": "1",
    "Next-Router-State-Tree": "%5B%22%22%2C%7B%22children%22%3A%5B%5B%22locale%22%2C%22en%22%2C%22d%22%5D%2C%7B%22children%22%3A%5B%22dl%22%2C%7B%22children%22%3A%5B%22books%22%2C%7B%22children%22%3A%5B%22__PAGE__%22%2C%7B%7D%5D%7D%5D%7D%5D%7D%5D%7D%2Cnull%2Cnull%2Ctrue%5D"
}

resp = requests.get(url, headers=req_headers, timeout=20)
raw_text = resp.content.decode("utf-8", errors="ignore")

matches = re.finditer(r'"Id_book"\s*:\s*"?(\d+)"?', raw_text)
for m in list(matches)[:8]:
    b_id = m.group(1)
    start = max(0, m.start() - 200)
    end = min(len(raw_text), m.end() + 600)
    block = raw_text[start:end]

    title_m = re.search(r'"Title_Rom"\s*:\s*"([^"]+)"', block)
    auth_m = re.search(r'"Author_Rom"\s*:\s*"([^"]+)"', block)
    
    title = title_m.group(1) if title_m else ""
    author = auth_m.group(1) if auth_m else ""

    # 1. Standard ISO 15919 Transliteration (with exact scholarly diacritics: ā, ī, ū, ḷ, n̲, r̲)
    title_iso = unicodedata.normalize('NFC', title)
    author_iso = unicodedata.normalize('NFC', author)

    # 2. Simplified Romanized (Clean ASCII without combining diacritics)
    title_clean = "".join(c for c in unicodedata.normalize('NFKD', title) if not unicodedata.combining(c))
    author_clean = "".join(c for c in unicodedata.normalize('NFKD', author) if not unicodedata.combining(c))

    print(f"\n[Book ID {b_id}]")
    print(f"  ISO 15919 (Scholarly) : {author_iso} - {title_iso}")
    print(f"  Clean Windows Title   : {author_clean} - {title_clean}")
