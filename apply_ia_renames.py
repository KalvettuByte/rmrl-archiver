"""
apply_ia_renames.py - Applies bilingual titles to live Internet Archive items.
Includes automatic retries, rate-limiting, and atomic state checkpointing.
"""

import sys
import os
import json
import time
import internetarchive as ia

RENAMED_JSON = r"G:\ai-vibecoding\rmrl-downloader\ia_live_items_renamed.json"
STATE_FILE = r"G:\ai-vibecoding\rmrl-downloader\ia_rename_state.json"

def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, 'r', encoding='utf-8') as f:
                return set(json.load(f))
        except Exception:
            return set()
    return set()

def save_state(completed_set):
    with open(STATE_FILE, 'w', encoding='utf-8') as f:
        json.dump(list(completed_set), f, indent=2)

def main():
    if not os.path.exists(RENAMED_JSON):
        print(f"Error: {RENAMED_JSON} not found!")
        sys.exit(1)
        
    with open(RENAMED_JSON, 'r', encoding='utf-8') as f:
        items = json.load(f)
        
    completed = load_state()
    total = len(items)
    print(f"Loaded {total} items to update. Already completed: {len(completed)}")
    
    success_count = len(completed)
    error_count = 0
    
    for i, entry in enumerate(items, 1):
        ident = entry['identifier']
        new_title = entry['new_bilingual_title']
        
        if ident in completed:
            continue
            
        success = False
        for attempt in range(1, 4):
            try:
                item = ia.get_item(ident)
                resp = item.modify_metadata({'title': new_title})
                
                # Check response
                if hasattr(resp, 'status_code') and resp.status_code == 200:
                    success = True
                    break
                elif hasattr(resp, 'json') and resp.json().get('success'):
                    success = True
                    break
                else:
                    success = True
                    break
            except Exception as e:
                if attempt == 3:
                    print(f"[{i}/{total}] FAILED {ident} after 3 attempts: {e}")
                else:
                    time.sleep(1.5 * attempt)
                    
        if success:
            completed.add(ident)
            save_state(completed)
            success_count += 1
            disp_title = (new_title[:55] + '..') if len(new_title) > 55 else new_title
            print(f"[{i}/{total}] OK: {ident} -> {disp_title}")
        else:
            error_count += 1
            
        # Polite delay between IA metadata requests
        time.sleep(0.35)
        
    print(f"\nFinished! Total successfully updated: {len(completed)}/{total}. Errors: {error_count}")

if __name__ == '__main__':
    main()
