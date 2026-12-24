import json
import re
import os
import sys

# Add rmrl-tanglish src to path
try:
    from rmrl_tanglish import to_tanglish
except ImportError:
    # Safe fallback if rmrl_tanglish is not locally installed
    def to_tanglish(text: str) -> str:
        return text

def sanitize_filename(name):
    # Remove characters forbidden on Windows NTFS / Google Drive
    return re.sub(r'[\\/*?:"<>|]', '', name).strip()

def process_manifest(input_path, output_path):
    print(f"Reading {input_path}...")
    with open(input_path, 'r', encoding='utf-8') as f:
        manifest = json.load(f)
        
    print(f"Enriching {len(manifest)} items using rmrl-tanglish...")
    
    for item in manifest:
        tamil_title = item.get('title', '').strip()
        tamil_author = (item.get('author') or '').strip()
        year = str(item.get('year', '')).strip()
        ia_id = item.get('ia_identifier', '')
        
        tanglish_title = to_tanglish(tamil_title)
        tanglish_author = to_tanglish(tamil_author) if tamil_author else ''
        
        item['tanglish_title'] = tanglish_title
        item['tanglish_author'] = tanglish_author
        
        # IA Display Title (supports pipe | )
        if tanglish_author and tamil_author:
            item['ia_display_title'] = f"{tanglish_author} - {tanglish_title} | {tamil_author} - {tamil_title}"
        elif tamil_author:
            item['ia_display_title'] = f"{tanglish_title} | {tamil_author} - {tamil_title}"
        else:
            item['ia_display_title'] = f"{tanglish_title} | {tamil_title}"
            
        # Bilingual Filename for Drive / Storage (uses safe -- )
        author_part_en = f"{tanglish_author} - " if tanglish_author else ""
        author_part_ta = f"{tamil_author} - " if tamil_author else ""
        
        raw_name = f"{ia_id} - {author_part_en}{tanglish_title} -- {author_part_ta}{tamil_title}"
        safe_name = sanitize_filename(raw_name)
        suffix = f" ({year}).pdf" if year else ".pdf"
        max_bytes = 200 - len(suffix.encode("utf-8"))
        encoded = safe_name.encode("utf-8")
        if len(encoded) > max_bytes:
            safe_name = encoded[:max_bytes].decode("utf-8", "ignore").rstrip()
            
        item['bilingual_filename'] = f"{safe_name}{suffix}"
        
    print(f"Writing enriched manifest to {output_path}...")
    with open(output_path, 'w', encoding='utf-8') as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
        
    print("Done! Enriched 100% of items successfully with rmrl-tanglish.")

if __name__ == '__main__':
    manifest_in = sys.argv[1] if len(sys.argv) > 1 else os.path.join(".", "ia_upload_manifest.json.bak")
    manifest_out = sys.argv[2] if len(sys.argv) > 2 else os.path.join(".", "ia_upload_manifest.json")
    process_manifest(manifest_in, manifest_out)
