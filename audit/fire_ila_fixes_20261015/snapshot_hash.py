"""Hash of every file the validation runner copies (tools/run_validation.source_files)."""
import hashlib, json, sys
sys.path.insert(0, r"D:\New_2.0\tools")
from pathlib import Path
import run_validation as RV
h = hashlib.sha256(); files = {}
for p in RV.source_files():
    d = (RV.ROOT / p).read_bytes(); files[str(p).replace("\\", "/")] = hashlib.sha256(d).hexdigest()
    h.update(str(p).encode()); h.update(d)
out = {"snapshot_sha256": h.hexdigest(), "file_count": len(files), "files": files}
json.dump(out, open(sys.argv[1], "w"), indent=1)
print(out["snapshot_sha256"], len(files))
