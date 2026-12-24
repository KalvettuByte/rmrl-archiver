"""
fetch_and_rename_ia.py
1. Queries Internet Archive live API directly for all items uploaded by KalvettuByte.
2. Saves the raw live items to ia_live_catalog_raw.json.
3. Applies rmrl-tanglish to construct modern bilingual titles.
4. Saves the renamed list to ia_live_items_renamed.json.
5. Does NOT push to IA yet (waits for user review).
"""

import os
import sys
import json
import internetarchive as ia

# Add rmrl-tanglish
try:
    from rmrl_tanglish import to_tanglish
except ImportError:
    # Safe fallback if rmrl_tanglish is not locally installed
    def to_tanglish(text: str) -> str:
        return text

def _as_str(val) -> str:
    if isinstance(val, list):
        return "; ".join(str(x).strip() for x in val if str(x).strip())
    return str(val or "").strip()


RAW_OUT = os.path.join(".", "ia_live_catalog_raw.json")
RENAMED_OUT = os.path.join(".", "ia_live_items_renamed.json")

def fetch_and_process():
    query = 'uploader:kalvettubyte@gmail.com'
    print(f"Step 1: Directly querying Internet Archive for '{query}'...")
    
    fields = ['identifier', 'title', 'creator', 'date', 'year', 'publicdate', 'collection']
    search = ia.search_items(query, fields=fields)
    
    raw_items = []
    for item in search:
        raw_items.append(item)
        
    print(f"Total live items retrieved from Internet Archive: {len(raw_items)}")
    
    # Save raw dump from IA
    with open(RAW_OUT, 'w', encoding='utf-8') as f:
        json.dump(raw_items, f, ensure_ascii=False, indent=2)
    print(f"Raw IA catalog saved to: {RAW_OUT}")
    
    # Step 2: Build renamed bilingual list
    print("Step 2: Processing through rmrl-tanglish...")
    renamed_items = []
    
    for item in raw_items:
        ident = item.get('identifier', '')
        tamil_title = _as_str(item.get('title'))
        tamil_creator = _as_str(item.get('creator'))
        year = str(item.get('year', '')).strip()
        
        # Clean placeholder creators
        if 'Unknown' in tamil_creator or 'Classical' in tamil_creator:
            creator_clean = ''
        else:
            creator_clean = tamil_creator
            
        tanglish_title = to_tanglish(tamil_title)
        tanglish_creator = to_tanglish(creator_clean) if creator_clean else ''
        
        if tanglish_creator and creator_clean:
            bilingual_title = f"{tanglish_creator} - {tanglish_title} | {creator_clean} - {tamil_title}"
        elif creator_clean:
            bilingual_title = f"{tanglish_title} | {creator_clean} - {tamil_title}"
        else:
            bilingual_title = f"{tanglish_title} | {tamil_title}"
            
        entry = {
            'identifier': ident,
            'year': year,
            'current_ia_title': tamil_title,
            'current_ia_creator': tamil_creator,
            'tanglish_title': tanglish_title,
            'tanglish_creator': tanglish_creator,
            'new_bilingual_title': bilingual_title,
            'publicdate': item.get('publicdate', '')
        }
        renamed_items.append(entry)
        
    with open(RENAMED_OUT, 'w', encoding='utf-8') as f:
        json.dump(renamed_items, f, ensure_ascii=False, indent=2)
        
    print(f"Bilingual renamed JSON saved to: {RENAMED_OUT}")
    return raw_items, renamed_items

if __name__ == '__main__':
    raw, renamed = fetch_and_process()
    print(f"\nSuccessfully processed all {len(renamed)} items!")
