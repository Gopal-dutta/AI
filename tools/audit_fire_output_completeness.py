"""Collect synthetic report artifacts and compare Fire prompt code with the baseline.

Read-only against source/claims; writes only the task's audit directory.
No application imports, credentials, OCR, API or network operations.
"""
import ast
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "audit/fire_ila_output_completeness_20261024"
BASELINE = "256a6f38f577fbe3f4445fd33f62ab547a575613"

def functions(source):
    return {n.name: ast.dump(n, include_attributes=False) for n in ast.parse(source).body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}

def main():
    OUT.mkdir(parents=True, exist_ok=True)
    path = "backend/rag/repo_narrative.py"
    old = functions(subprocess.check_output(["git", "show", BASELINE + ":" + path], cwd=ROOT).decode("utf-8"))
    current = functions((ROOT / path).read_text(encoding="utf-8"))
    names = ["_p_fire_circumstances", "_p_fire_nature", "_p_fire_observations", "_p_fire_pp_cause",
             "_p_fire_eyewitness", "_global_rules", "_fire_two_paras", "_fire_facts_block"]
    comparisons = {k: {"ast_identical": old.get(k) == current.get(k),
                       "baseline_sha256": hashlib.sha256(old[k].encode()).hexdigest(),
                       "current_sha256": hashlib.sha256(current[k].encode()).hexdigest()}
                   for k in names if k in old and k in current}
    (OUT / "protected_baseline_prompts.json").write_text(json.dumps(comparisons, indent=2), encoding="utf-8")
    if len(sys.argv) > 1:
        source = Path(sys.argv[1])
        record = json.loads(source.read_text(encoding="utf-8"))
        shutil.copy2(source, OUT / "output_completeness.json")
        for key in ("docx", "pdf"):
            shutil.copy2(record[key], OUT / ("synthetic_detailed_fire_ila." + key))
        import fitz
        from PIL import Image, ImageDraw
        with fitz.open(OUT / "synthetic_detailed_fire_ila.pdf") as doc:
            thumbs = []
            for i, page in enumerate(doc):
                pix = page.get_pixmap(matrix=fitz.Matrix(0.65, 0.65))
                pic = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                thumbs.append(pic)
            w, h = max(p.width for p in thumbs), max(p.height for p in thumbs)
            sheet = Image.new("RGB", (w * 3, (h + 24) * ((len(thumbs) + 2) // 3)), "#ddd")
            draw = ImageDraw.Draw(sheet)
            for i, pic in enumerate(thumbs):
                x, y = (i % 3) * w, (i // 3) * (h + 24)
                sheet.paste(pic, (x, y + 24))
                draw.text((x + 8, y + 6), "Page %d" % (i + 1), fill="black")
            sheet.save(OUT / "synthetic_detailed_fire_ila_contact.png")
        print("Artifacts:", OUT)
    print(json.dumps({k: v["ast_identical"] for k, v in comparisons.items()}))

if __name__ == "__main__":
    main()
