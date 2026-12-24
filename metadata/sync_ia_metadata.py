"""
sync_ia_metadata.py - Query live items from Internet Archive,
generate modern Tanglish bilingual titles via rmrl-tanglish,
save to JSON, and patch Internet Archive metadata in-place.
"""

import sys
import os
import json
import time
import internetarchive as ia
try:
    from rmrl_tanglish import to_tanglish
except ImportError:
    # Safe fallback if rmrl_tanglish is not locally installed
    def to_tanglish(text: str) -> str:
        return text

def _resp_ok(resp) -> bool:
    if hasattr(resp, "status_code"):
        return resp.status_code == 200
    if hasattr(resp, "json"):
        try:
            return bool(resp.json().get("success"))
        except Exception:
            return False
    return False


def _as_str(val) -> str:
    if isinstance(val, list):
        return "; ".join(str(x).strip() for x in val if str(x).strip())
    return str(val or "").strip()


OUTPUT_JSON = os.path.join(".", "ia_live_items_renamed.json")

def fetch_live_ia_items():
    query = 'uploader:kalvettubyte@gmail.com'
    print(f"Querying Internet Archive API directly for: {query}...")
    
    fields = ['identifier', 'title', 'creator', 'date', 'year', 'publicdate']
    results = list(ia.search_items(query, fields=fields))
    print(f"Retrieved {len(results)} live items directly from Archive.org.")
    return results

def build_bilingual_metadata(ia_items):
    renamed_items = []
    
    print("Generating modern Tanglish titles using rmrl-tanglish...")
    for item in ia_items:
        ident = item.get('identifier')
        tamil_title = _as_str(item.get('title'))
        tamil_creator = _as_str(item.get('creator'))
        
        # Clean creator if it was placeholder
        if 'Unknown' in tamil_creator or 'Classical' in tamil_creator:
            clean_creator = ''
        else:
            clean_creator = tamil_creator
            
        tanglish_title = to_tanglish(tamil_title)
        tanglish_creator = to_tanglish(clean_creator) if clean_creator else ''
        
        if tanglish_creator and clean_creator:
            bilingual_title = f"{tanglish_creator} - {tanglish_title} | {clean_creator} - {tamil_title}"
        elif clean_creator:
            bilingual_title = f"{tanglish_title} | {clean_creator} - {tamil_title}"
        else:
            bilingual_title = f"{tanglish_title} | {tamil_title}"
            
        entry = {
            'identifier': ident,
            'original_title': tamil_title,
            'original_creator': tamil_creator,
            'tanglish_title': tanglish_title,
            'tanglish_creator': tanglish_creator,
            'bilingual_title': bilingual_title,
            'year': item.get('year')
        }
        renamed_items.append(entry)
        
    print(f"Saving {len(renamed_items)} items to {OUTPUT_JSON}...")
    with open(OUTPUT_JSON, 'w', encoding='utf-8') as f:
        json.dump(renamed_items, f, ensure_ascii=False, indent=2)
        
    print("JSON successfully created from live IA data.")
    return renamed_items

def patch_ia_metadata(renamed_items, delay=0.5):
    print(f"\nStarting in-place metadata patch for {len(renamed_items)} items on Internet Archive...")
    success = 0
    failed = 0
    
    for i, entry in enumerate(renamed_items, 1):
        ident = entry['identifier']
        new_title = entry['bilingual_title']
        
        try:
            item = ia.get_item(ident)
            # Patch title metadata on IA
            resp = item.modify_metadata({'title': new_title})
            
            # Check response
            if _resp_ok(resp):
                print(f"[{i}/{len(renamed_items)}] SUCCESS: {ident} -> {new_title[:60]}...")
                success += 1
            else:
                status = getattr(resp, 'status_code', 'unknown')
                print(f"[{i}/{len(renamed_items)}] FAILED: {ident} (status={status})")
                failed += 1
        except Exception as e:
            print(f"[{i}/{len(renamed_items)}] ERROR on {ident}: {e}")
            failed += 1
            
        time.sleep(delay)
        
    print(f"\nPatch complete! Successfully updated {success} items on Archive.org. Failed: {failed}")

if __name__ == '__main__':
    items = fetch_live_ia_items()
    renamed = build_bilingual_metadata(items)
    
    # Print 5 preview samples
    print("\n--- PREVIEW SAMPLES ---")
    for s in renamed[:5]:
        print(f"ID   : {s['identifier']}")
        print(f"Title: {s['bilingual_title']}")
        print()
        
    # Check if user wants to execute patch
    if '--apply' in sys.argv:
        patch_ia_metadata(renamed)
    else:
        print("Run with --apply to push updates live to Internet Archive.")
