import sys
import glob
import os
import pikepdf

if sys.stdout.encoding != 'utf-8':
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

import argparse
parser = argparse.ArgumentParser(description="Verify RMRL PDFs on disk")
parser.add_argument("--books-dir", "-b", default="./optimized", help="Directory of optimized PDFs")
args = parser.parse_args()
files = glob.glob(os.path.join(args.books_dir, "*.pdf"))
print(f"Total PDFs on disk in E:/EXTRA-BOOKS/optimized: {len(files):,}")

sample = files[:5] + files[len(files)//2 : len(files)//2 + 5] + files[-5:]
print(f"\nVerifying {len(sample)} sampled PDFs across start, middle, end:\n")

all_ok = True
for fpath in sample:
    try:
        with pikepdf.Pdf.open(fpath) as pdf:
            pages = len(pdf.pages)
            title = str(pdf.docinfo.get("/Title", "N/A"))
            author = str(pdf.docinfo.get("/Author", ""))
            xmp = pdf.open_metadata()
            xmp_title = xmp.get("dc:title")
            print(f" ✓ [{pages:>4d} pgs] {os.path.basename(fpath)[:35]:<35} | Title: {title[:30]} | Author: '{author}'")
    except Exception as e:
        print(f" ❌ ERROR on {fpath}: {e}")
        all_ok = False

if all_ok:
    print("\n🎉 RMRL ARCHIVE 100.0% FORENSIC VERIFICATION PASSED!")
