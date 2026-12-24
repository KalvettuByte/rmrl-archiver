"""
apply_ia_renames.py - Applies bilingual titles to live Internet Archive items.
Includes automatic retries, rate-limiting, and atomic state checkpointing.
"""

import sys
import os
import json
import time
import internetarchive as ia

RENAMED_JSON = os.path.join(".", "ia_live_items_renamed.json")
STATE_FILE = os.path.join(".", "ia_rename_state.json")

def load_state(path=STATE_FILE):
    if os.path.exists(path):
        try:
            with open(path, 'r', encoding='utf-8') as f:
                return set(json.load(f))
        except Exception:
            return set()
    return set()

def save_state(completed_set):
    with open(STATE_FILE, 'w', encoding='utf-8') as f:
        json.dump(list(completed_set), f, indent=2)

def _resp_ok(resp) -> bool:
    if hasattr(resp, "status_code"):
        return resp.status_code == 200
    if hasattr(resp, "json"):
        try:
            return bool(resp.json().get("success"))
        except Exception:
            return False
    return False


def _save_state_atomic(path: str, completed_set: set[str]) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(sorted(completed_set), f, indent=2)
    os.replace(tmp, path)


def main():
    renamed_json = sys.argv[1] if len(sys.argv) > 1 else RENAMED_JSON
    state_file = sys.argv[2] if len(sys.argv) > 2 else STATE_FILE
    if not os.path.exists(renamed_json):
        print(f"Error: {renamed_json} not found!")
        sys.exit(1)

    with open(renamed_json, "r", encoding="utf-8") as f:
        items = json.load(f)

    completed = load_state(state_file)
    total = len(items)
    print(f"Loaded {total} items to update. Already completed: {len(completed)}")

    error_count = 0

    for i, entry in enumerate(items, 1):
        ident = entry["identifier"]
        new_title = entry.get("new_bilingual_title") or entry.get("bilingual_title")
        if not new_title:
            print(f"[{i}/{total}] SKIP {ident}: missing title field")
            error_count += 1
            continue

        if ident in completed:
            continue

        success = False
        for attempt in range(1, 4):
            try:
                item = ia.get_item(ident)
                resp = item.modify_metadata({"title": new_title})
                if _resp_ok(resp):
                    success = True
                    break
                status = getattr(resp, "status_code", "unknown")
                if attempt == 3:
                    print(f"[{i}/{total}] FAILED {ident}: unexpected IA response status={status}")
                else:
                    time.sleep(1.5 * attempt)
            except Exception as e:
                if attempt == 3:
                    print(f"[{i}/{total}] FAILED {ident} after 3 attempts: {e}")
                else:
                    time.sleep(1.5 * attempt)

        if success:
            completed.add(ident)
            _save_state_atomic(state_file, completed)
            disp_title = (new_title[:55] + "..") if len(new_title) > 55 else new_title
            print(f"[{i}/{total}] OK: {ident} -> {disp_title}")
        else:
            error_count += 1

        time.sleep(0.35)

    print(f"\nFinished! Total successfully updated: {len(completed)}/{total}. Errors: {error_count}")

if __name__ == '__main__':
    main()
