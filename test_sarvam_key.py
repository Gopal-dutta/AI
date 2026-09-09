"""
test_sarvam_key.py — run this FIRST on your machine to verify the key + SDK.
=============================================================================
    pip install sarvamai --break-system-packages
    set SARVAM_API_KEY=your_key          (Windows)
    python test_sarvam_key.py path\\to\\any_scanned_hindi_or_kannada.pdf

What it does:
  1. prints which APIs your SDK version exposes (so we know exact names)
  2. runs ONE cheap digitization job on the file you give (<=10 pages)
  3. prints the first 600 chars of extracted text per page
  4. saves full output to sarvam_test_output.json

Uses only a few credits (about half a rupee per page). No pipeline touched.
"""
import json, os, sys

key = os.getenv("SARVAM_API_KEY", "").strip()
if not key:
    print("ERROR: set SARVAM_API_KEY env var first (never hardcode it).")
    sys.exit(1)

try:
    from sarvamai import SarvamAI
except ImportError:
    print("ERROR: pip install sarvamai --break-system-packages")
    sys.exit(1)

client = SarvamAI(api_subscription_key=key)

print("=== SDK surfaces available on this client ===")
surfaces = [a for a in dir(client) if not a.startswith("_")]
print(", ".join(surfaces))
doc_apis = [a for a in surfaces if "doc" in a.lower() or "vision" in a.lower()]
print("document-related:", doc_apis or "NONE FOUND — paste the list above back to the assistant")

if len(sys.argv) < 2:
    print("\nNo file given — key + SDK check done. To OCR-test:")
    print("  python test_sarvam_key.py path/to/scanned.pdf")
    sys.exit(0)

pdf = sys.argv[1]
lang = os.getenv("SARVAM_OCR_LANGUAGE", "auto")  # auto = any Indian language
print(f"\n=== digitizing {pdf} (language hint: {lang}) ===")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from backend.ocr.sarvam_ocr import sarvam_ocr_pdf

pages = sarvam_ocr_pdf(pdf, language=lang)
if not pages:
    print("No text returned — check the error above; if it says 'SDK surface not "
          "recognized', paste the surfaces list to the assistant for a 1-line fix.")
    sys.exit(2)

print(f"\nOK — {len(pages)} page(s) extracted. Preview:")
for i, p in enumerate(pages):
    print(f"\n--- page {i+1} ({len(p)} chars) ---")
    print(p[:600])

with open("sarvam_test_output.json", "w", encoding="utf-8") as f:
    json.dump({"file": pdf, "language": lang, "pages": pages}, f, ensure_ascii=False, indent=1)
print("\nFull output saved: sarvam_test_output.json")
print("Second run of the same file = 0 credits (cached in storage/ocr_cache/sarvam/).")
