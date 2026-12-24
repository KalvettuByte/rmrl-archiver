import argparse
import glob
import os
import sys
import pikepdf

if sys.stdout.encoding != "utf-8":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify RMRL PDFs on disk")
    parser.add_argument("--books-dir", "-b", default="./optimized", help="Directory of optimized PDFs")
    parser.add_argument("--raw-dir", "-r", default=None, help="Optional raw PDFs directory for page-count parity")
    parser.add_argument("--sample", type=int, default=15, help="Number of PDFs to sample (0 = verify all)")
    parser.add_argument("--require-linearized", action="store_true", help="Fail if any checked PDF is not linearized")
    args = parser.parse_args()

    files = sorted(glob.glob(os.path.join(args.books_dir, "*.pdf")))
    print(f"Total PDFs on disk in {args.books_dir}: {len(files):,}")
    if not files:
        print("ERROR: No PDF files found.")
        return 1

    if args.sample and args.sample > 0 and len(files) > args.sample:
        third = max(1, args.sample // 3)
        mid = len(files) // 2
        sample = files[:third] + files[mid : mid + third] + files[-(args.sample - 2 * third) :]
        print(f"\nVerifying {len(sample)} sampled PDFs across start, middle, end:\n")
    else:
        sample = files
        print(f"\nVerifying all {len(sample):,} PDFs:\n")

    raw_map = {}
    if args.raw_dir and os.path.isdir(args.raw_dir):
        for rp in glob.glob(os.path.join(args.raw_dir, "*.pdf")):
            raw_map[os.path.basename(rp)] = rp

    all_ok = True
    errors = 0
    for fpath in sample:
        name = os.path.basename(fpath)
        try:
            with pikepdf.Pdf.open(fpath) as pdf:
                pages = len(pdf.pages)
                lin = bool(pdf.is_linearized)
                title = str(pdf.docinfo.get("/Title", "N/A"))
                author = str(pdf.docinfo.get("/Author", ""))

                if args.require_linearized and not lin:
                    raise ValueError("PDF is not linearized (Fast Web View)")

                if name in raw_map:
                    with pikepdf.Pdf.open(raw_map[name]) as rpdf:
                        raw_pages = len(rpdf.pages)
                    if pages != raw_pages:
                        raise ValueError(f"Page count mismatch: optimized={pages} vs raw={raw_pages}")

                lin_tag = "LIN" if lin else "STD"
                print(f" OK [{pages:>4d} pgs | {lin_tag}] {name[:40]:<40} | Title: {title[:30]} | Author: '{author[:20]}'")
        except Exception as e:
            print(f" ERR on {name}: {e}")
            all_ok = False
            errors += 1

    if all_ok:
        print(f"\nVERIFICATION PASSED ({len(sample):,}/{len(sample):,} OK).")
        return 0

    print(f"\nVERIFICATION FAILED ({errors:,} error(s) out of {len(sample):,}).")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
