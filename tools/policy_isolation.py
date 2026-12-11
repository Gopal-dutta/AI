"""The Policy Intelligence Engine's integration boundary (P7, plan 15.1) — shared by the suites' guards.

Through P6 nothing outside backend/policy_engine imported the engine. P7 (and P8's policy read) wire it behind
POLICY_ENGINE=v2 through a NARROW, explicit boundary: only the modules below may name the
engine, and only through the names listed for them. Any other importer — or any other name —
is a failure. Imports nothing from backend.

P9: the claim-to-policy mapping (policy_engine/mapping.py) is reached ONLY through `adapter` (apply_v2 ->
policy_mapping); the prefetch injects the classify call as a plain callable and never names the mapping module.
"""
import glob
import io
import os
import re
import tokenize

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# module (relative, '/') -> the engine names it may import
ALLOWED = {
    "backend/rag/repo_fill.py": {"engine_version", "adapter"},
    "backend/rag/report_prefetch.py": {"engine_version", "adapter", "claim_documents", "stored_pages",
                                       "is_api_placeholder", "reassert", "p9_reply_schema"},
    "backend/rag/derived_version.py": {"engine_version"},
    "backend/api/report.py": {"OWNED_KEYS"},
    # P8: the native policy read replaces the v1 policy reads of a policy document (v2 only)
    "backend/rag/doc_repo.py": {"engine_version", "extract"},
}
_IMPORT = re.compile(r"from\s+backend\.policy_engine(?:\.(\w+))?\s+import\s+([\w\s,]+?)(?:\s+as\s+\w+)?\s*$")


def _boundary_text(text):
    """Exclude only the approved provenance literal, never engine references.

    Fire ILA labels selected schedule evidence with this string. It is not a
    module/name access. Other literals (including dynamic import targets),
    comments, identifiers and every import retain the original strict checks.
    """
    tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))
    return tokenize.untokenize([
        t._replace(string="''") if t.type == tokenize.STRING and
        t.string in ("'selected_policy_engine'", '"selected_policy_engine"') else t
        for t in tokens])


def violations():
    """[(path, why)] for every file outside the engine that names it without approval."""
    bad = []
    files = glob.glob(os.path.join(_ROOT, "backend", "**", "*.py"), recursive=True) + \
        glob.glob(os.path.join(_ROOT, "frontend", "**", "*.py"), recursive=True)
    for p in files:
        if os.sep + "policy_engine" + os.sep in p:
            continue
        text = _boundary_text(io.open(p, encoding="utf-8", errors="ignore").read())
        if "policy_engine" not in text:
            continue
        rel = os.path.relpath(p, _ROOT).replace(os.sep, "/")
        if rel not in ALLOWED:
            bad.append((rel, "not an approved integration point"))
            continue
        for ln in text.splitlines():
            if "policy_engine" not in ln or ln.strip().startswith("#"):
                continue
            m = _IMPORT.search(ln.strip())
            if not m:
                if re.search(r"\bimport\b.*policy_engine|policy_engine.*\bimport\b", ln):
                    bad.append((rel, "unrecognised engine import: %s" % ln.strip()))
                continue
            if m.group(1) not in (None, "adapter"):
                bad.append((rel, "imports the engine module %r directly" % m.group(1)))
                continue
            extra = {n.strip() for n in m.group(2).split(",") if n.strip()} - ALLOWED[rel]
            if extra:
                bad.append((rel, "names %s outside its approved set" % sorted(extra)))
    return bad
