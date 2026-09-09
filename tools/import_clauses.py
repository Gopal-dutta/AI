"""
tools/import_clauses.py -- load Clauses.txt into backend/data/clause_catalogue.json

The catalogue is DATA, not code (backend/rag/clause_catalogue.py docstring:
"Add the firm's full ~352-clause reference there and nothing here changes").
This script is the importer for that data. It never touches any .py file.

Source format (one block per clause, blank-line separated):

    <Clause Name>
    Family: <policy family, e.g. Engineering>
    Wording: <reference wording>

    Admissibility: <how the clause bears on admissibility>

Mapping into the catalogue schema:
    name          <- the heading line
    code          <- an endorsement code found in the name (DE-1..DE-5, etc.)
    family        <- DERIVED from the name: clause|warranty|condition|exclusion|addon
                     (the source's "Family: Engineering" is a POLICY family and
                      goes to metadata.policy_family instead)
    wording       <- Wording:
    admissibility <- Admissibility:
    consideration <- "" (not present in the source)
    aliases       <- []
    metadata      <- {"policy_family": ..., "source": "Clauses.txt"}

Merging: an incoming clause whose normalized name (or code) already exists is
MERGED into the existing entry -- it only fills fields the existing entry left
empty, so the 33 hand-written starter entries keep their curated
`consideration`, `aliases` and `metadata`. Nothing is overwritten.

    venv\\Scripts\\python.exe tools\\import_clauses.py            dry run, prints the plan
    venv\\Scripts\\python.exe tools\\import_clauses.py --write    writes the catalogue
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import sys
from collections import Counter

sys.stdout.reconfigure(encoding="utf-8")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

SRC = os.path.join(ROOT, "Clauses.txt")
CAT = os.path.join(ROOT, "backend", "data", "clause_catalogue.json")

from backend.rag.clause_catalogue import _norm, _norm_code   # the live normalizers

_KEY = re.compile(r"^(Family|Wording|Admissibility)\s*:\s*(.*)$", re.I)

# -- reconstruction of the PDF-extraction damage in Clauses.txt --------------
#
# Two distinct artefacts, both repaired deterministically from the file itself.
#
# (1) TRUNCATED NAME. The name cell overflowed and its tail is the head of the
#     wording cell, e.g.
#         name    "... Work on Public Holidays, Express"
#         wording "Freight including Air Freight In consideration of the ..."
#     Detected by the name ending on a dangling word, repaired by moving the
#     wording prefix up to the start of the real sentence back into the name.
_DANGLING = re.compile(
    r"(?:,|\b(?:and|or|for|of|the|to|in|on|with|including|from|by|a|an"
    r"|Express))$", re.I)   # "Express" splits the compound "Express Freight"
# Where a clause wording actually starts. Everything before the first of these
# in a truncated block still belongs to the NAME.
_SENTENCE = re.compile(
    r"\b(?:It is (?:agreed|hereby)|In consideration|The insurance|This (?:policy|endorsement)|"
    r"Notwithstanding|Subject to|It is understood|Go Digit)", re.I)

# (2) ORPHANED WORDING FRAGMENT. The heading is not a name at all but the
#     continuation of another clause's wording; the file is sorted by heading,
#     so the orphan sits far from its parent. Each parent below ends mid
#     sentence in the source, and the fragment completes it verbatim.
_FRAGMENT_PARENT = {
    # "... shall not indemnify the Insured in respect of expenses incurred" +
    "for replacing or rectifying piles":
        ("Special Conditions Concerning Piling Foundation And Retaining Wall Works", 1),
    "for reinstating profiles or dimensions":
        ("Special Conditions Concerning Piling Foundation And Retaining Wall Works", 2),
    # "... the insurance shall be extended to cover:" +
    "the cost of installation, testing, supervision freight":
        ("Temporary Repairs", 1),
    # "... to achieve compatibility ..." -- undamaged-machinery incompatibility
    "the replacement restoration or recompilation of an equipment":
        ("Incompatibility Of Undamaged Machinery", 1),
    # the "50" stub is the 50:50 clause split across two rows
    "50":
        ("50: 50 Clause", 1),
}


def _fragment_parent(name):
    k = name.strip().rstrip(".").lower()
    for pref, val in _FRAGMENT_PARENT.items():
        p = pref.lower()
        # "50" is a bare stub: exact only, or it would swallow "50: 50 Clause"
        if (k == p) if len(p) <= 3 else k.startswith(p):
            return val
    return None


def _repair_name(b):
    """Move a wording prefix back into a name the PDF truncated. Mutates b.

    A well-formed block's wording opens on its sentence marker. When the marker
    instead sits a little way in, everything before it overflowed out of the
    name cell and belongs to the name."""
    name, wording = b["name"], b["wording"]
    if not wording or not _DANGLING.search(name.rstrip()):
        return
    m = _SENTENCE.search(wording)
    if not m or m.start() == 0 or m.start() > 220:
        return
    prefix = wording[:m.start()].strip()
    # a real wording never carries sentence punctuation before its opening marker
    if not prefix or len(prefix) > 120 or re.search(r"[.;:!?]", prefix):
        return
    b["name"] = (name + " " + prefix).strip()
    b["wording"] = wording[m.start():].strip()

# Endorsement codes printed inside a clause name, e.g. "... Exclusion DE-4".
_CODE = re.compile(r"\b(DE-?\d+|EAR\s?\d+|CAR\s?\d+|IAR\s?\d+|MLOP\s?\d+)\b", re.I)


def parse(path):
    raw = io.open(path, encoding="utf-8").read().replace("\r\n", "\n")
    out, cur, field = [], None, None
    for ln in raw.split("\n"):
        s = ln.strip()
        m = _KEY.match(s)
        if m:
            if cur is not None:
                field = m.group(1).lower()
                cur[field] = m.group(2).strip()
            continue
        if not s:
            field = None
            continue
        if field and cur is not None:
            cur[field] = (cur[field] + " " + s).strip()
        else:
            cur = {"name": s, "family": "", "wording": "", "admissibility": ""}
            out.append(cur)
            field = None
    return out


def derive_family(name):
    n = name.lower()
    if "warranty" in n:
        return "warranty"
    if "exclusion" in n:
        return "exclusion"
    if "condition" in n:
        return "condition"
    if "cover" in n or n.startswith("cover ") or n.endswith(" cover"):
        return "addon"
    return "clause"


def main(write=False):
    blocks = parse(SRC)
    print("parsed %d blocks from Clauses.txt" % len(blocks))

    # (2) reattach orphaned wording fragments to the clause they continue
    by_name = {b["name"].strip().lower(): b for b in blocks}
    reattached = []
    fragments = []
    for b in blocks:
        pv = _fragment_parent(b["name"])
        if not pv:
            continue
        parent, order = pv
        tgt = by_name.get(parent.strip().lower())
        if not tgt:
            continue
        b["_parent"] = (tgt, order, b["name"])
        fragments.append(b)
    for b in sorted(fragments, key=lambda x: x["_parent"][1]):
        tgt, _order, frag_name = b["_parent"]
        tgt["wording"] = " ".join(x for x in (tgt["wording"], frag_name, b["wording"]) if x).strip()
        reattached.append((frag_name, tgt["name"]))

    # (1) repair names the PDF truncated mid-phrase
    repaired = []
    for b in blocks:
        if b.get("_parent"):
            continue
        before = b["name"]
        _repair_name(b)
        if b["name"] != before:
            repaired.append((before, b["name"]))

    kept, skipped = [], []
    for b in blocks:
        if b.get("_parent"):
            continue
        if len(b["name"]) < 4:
            skipped.append(b)
            continue
        code_m = _CODE.search(b["name"])
        kept.append({
            "name": b["name"],
            "code": (code_m.group(1).upper().replace(" ", "-") if code_m else ""),
            "family": derive_family(b["name"]),
            "wording": b["wording"],
            "consideration": "",
            "admissibility": b["admissibility"],
            "aliases": [],
            "metadata": {"policy_family": b["family"] or "Engineering",
                         "source": "Clauses.txt"},
        })

    print("\nREATTACHED %d orphaned wording fragment(s) to their parent clause:"
          % len(reattached))
    for frag, parent in reattached:
        print("   %-58s -> %s" % (frag[:58], parent[:60]))
    print("\nREPAIRED %d truncated name(s) from their own wording:" % len(repaired))
    for before, after in repaired:
        print("   %s\n     -> %s" % (before[:92], after[:118]))
    if skipped:
        print("\nSKIPPED %d block(s):" % len(skipped))
        for b in skipped:
            print("   %-96s" % b["name"][:96])

    cat = json.load(io.open(CAT, encoding="utf-8"))
    existing = cat["clauses"]
    by_norm = {_norm(e["name"]): e for e in existing}
    for e in existing:
        for a in e.get("aliases") or []:
            by_norm.setdefault(_norm(a), e)
    by_code = {_norm_code(e["code"]): e for e in existing if e.get("code")}

    merged, added, internal_dupes = [], [], []
    seen = {}
    for c in kept:
        k = _norm(c["name"])
        if k in seen:
            internal_dupes.append((c["name"], seen[k]))
            continue
        seen[k] = c["name"]
        tgt = by_norm.get(k) or (by_code.get(_norm_code(c["code"])) if c["code"] else None)
        if tgt:
            filled = []
            for f in ("wording", "admissibility", "code"):
                if not str(tgt.get(f) or "").strip() and str(c.get(f) or "").strip():
                    tgt[f] = c[f]
                    filled.append(f)
            md = tgt.setdefault("metadata", {})
            md.setdefault("policy_family", c["metadata"]["policy_family"])
            md.setdefault("source", c["metadata"]["source"])
            if _norm(c["name"]) != _norm(tgt["name"]) and c["name"] not in (tgt.get("aliases") or []):
                tgt.setdefault("aliases", []).append(c["name"])
                filled.append("alias")
            merged.append((c["name"], tgt["name"], filled))
        else:
            added.append(c)
            by_norm[k] = c
            if c["code"]:
                by_code.setdefault(_norm_code(c["code"]), c)

    print("\nMERGED into an existing entry: %d" % len(merged))
    for src, dst, filled in merged:
        print("   %-46s -> %-32s filled: %s" % (src[:46], dst[:32], ",".join(filled) or "nothing"))
    if internal_dupes:
        print("\nDUPLICATE within Clauses.txt (kept the first): %d" % len(internal_dupes))
        for a, b in internal_dupes:
            print("   %-50s == %s" % (a[:50], b[:50]))
    print("\nNEW entries: %d" % len(added))
    print("family split of new entries:", dict(Counter(c["family"] for c in added)))
    print("new entries carrying a code:",
          [(c["name"][:40], c["code"]) for c in added if c["code"]])

    total = len(existing) + len(added)
    print("\ncatalogue: %d -> %d entries" % (len(existing), total))

    # collision safety: no two entries may normalize to the same key
    final = existing + added
    coll = [k for k, n in Counter(_norm(e["name"]) for e in final).items() if n > 1]
    print("normalized-name collisions in the result:", coll or "none")
    short = [e["name"] for e in final if len(_norm(e["name"])) < 4]
    print("dangerously short normalized names:", short or "none")

    if not write:
        print("\nDRY RUN -- nothing written. Re-run with --write to apply.")
        return

    shutil.copyfile(CAT, CAT + ".bak")
    cat["clauses"] = final
    rm = cat.get("_readme")
    if isinstance(rm, list):
        rm = [l for l in rm if "STARTER set" not in l and "append the rest here" not in l
              and "policies. This is a" not in l]
        rm.append("Imported from Clauses.txt: %d clauses (Engineering family)." % len(added))
        cat["_readme"] = rm
    with io.open(CAT, "w", encoding="utf-8") as f:
        json.dump(cat, f, ensure_ascii=False, indent=2)
    print("\nwrote %s (backup at %s.bak)" % (os.path.relpath(CAT, ROOT), os.path.basename(CAT)))


if __name__ == "__main__":
    main(write="--write" in sys.argv)
