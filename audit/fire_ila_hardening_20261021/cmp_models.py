"""Diff two composed Fire ILA models (what prints): `cmp_models.py OLD/model.json NEW/model.json`."""
import json, sys, difflib
sys.stdout.reconfigure(encoding="utf-8")
a = json.load(open(sys.argv[1], encoding="utf-8")); b = json.load(open(sys.argv[2], encoding="utf-8"))
def flat(o, path=""):
    out = []
    if isinstance(o, dict):
        for k, v in o.items():
            if k in ("values", "provenance", "source_map"):
                continue
            out += flat(v, path + "/" + str(k))
    elif isinstance(o, list):
        for i, v in enumerate(o):
            out += flat(v, path + "[%d]" % i)
    else:
        out.append("%s = %s" % (path, o))
    return out
d = list(difflib.unified_diff(flat(a), flat(b), lineterm="", n=0))
print("printed model diff lines:", len(d))
for x in d[:80]:
    print(x[:400])
va, vb = a.get("values") or {}, b.get("values") or {}
print("values changed:", sorted(k for k in set(va) | set(vb) if va.get(k) != vb.get(k)))
