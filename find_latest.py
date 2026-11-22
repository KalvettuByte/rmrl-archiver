import json
import re

manifest_file = r'G:\ai-vibecoding\rmrl-downloader\ia_upload_manifest.json'
with open(manifest_file, 'r', encoding='utf-8') as f:
    manifest = json.load(f)

print(f"Total books: {len(manifest)}")

# 1. Last book in catalog sequence
last_item = manifest[-1]
print("\n=== LAST BOOK IN SEQUENCE (Item #14191) ===")
print("ID:", last_item.get('rmrl_id'))
print("Title:", last_item.get('title'))
print("Author:", last_item.get('creator'))
print("Year:", last_item.get('year'))
print("Filename:", last_item.get('filename'))

# Also check highest RMRL ID
highest_id_item = max(manifest, key=lambda x: int(x.get('rmrl_id', 0)))
print("\n=== HIGHEST RMRL ID ===")
print("ID:", highest_id_item.get('rmrl_id'))
print("Title:", highest_id_item.get('title'))
print("Author:", highest_id_item.get('creator'))
print("Year:", highest_id_item.get('year'))

# 2. Books with latest publication years
year_entries = []
for item in manifest:
    y_str = str(item.get('year', '')).strip()
    m = re.search(r'\b(1[6-9]\d\d|20\d\d)\b', y_str)
    if m:
        year_entries.append((int(m.group(1)), item))

year_entries.sort(key=lambda x: x[0], reverse=True)

print("\n=== TOP 10 LATEST BOOKS BY PUBLICATION YEAR ===")
for y, item in year_entries[:10]:
    author = item.get('creator', 'Unknown')
    title = item.get('title', 'Unknown')
    rid = item.get('rmrl_id')
    print(f"[{y}] ID {rid}: {author} - {title}")
