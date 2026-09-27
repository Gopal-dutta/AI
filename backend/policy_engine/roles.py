"""S0 — document role (P2). Conservative and signal-based; STRUCTURE ONLY.

A role says what KIND of document this is (schedule, endorsement, annexure, wording,
certificate, declaration, claim_form, not_policy), from the generic phrases in
backend/data/policy_layout_signals.json and from table shapes. It never reads what a
figure means and never decides coverage.

Conservative rules:
  * a registration certificate or a claim intimation never becomes a schedule because
    it quotes a policy number, a period or a sum insured;
  * a table with an identifier column AND a value column (an insured item list) makes
    a short document an annexure — it is never skipped;
  * an extension / endorsement keeps its role even though it restates schedule data;
  * a survey / loss-assessment report, police record, challan or quotation that titles
    itself so at the head of page 1 is not_policy, however many policy particulars it
    quotes;
  * best_schedule_candidate() returns a policy-capable document (schedule first,
    whatever the role confidence) and None when there is none — never a not_policy,
    certificate, claim_form or unknown document.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional

from backend.policy_engine.layout import DocumentRole, LayoutDocument, signals


def _rx(p) -> str:
    return p["rx"] if isinstance(p, dict) else p


def found(pattern: str, text: str) -> bool:
    """Case-insensitive; also space-tolerant, because some PDF text layers drop
    the spaces between words ('TranscriptofProposal')."""
    return bool(re.search(pattern, text, re.I | re.M)
                or re.search(pattern.replace(r"\s+", r"\s*"), text, re.I | re.M))


def classify_role(doc: LayoutDocument) -> DocumentRole:
    sig = signals()
    text = "\n".join(p.raw_text for p in doc.pages)
    hits = {role: [p for p in pats if found(_rx(p), text)] for role, pats in sig["document_roles"].items()}
    sc: Dict[str, float] = {r: float(sum(p.get("w", 1) if isinstance(p, dict) else 1 for p in h))
                            for r, h in hits.items()}
    titled = {r: any(isinstance(p, dict) and p.get("title") for p in h) for r, h in hits.items()}
    policy_context = found(sig["policy_context"], text)
    item_list = any("item_list" in t.hints for t in doc.tables)
    si_tables = sum(1 for t in doc.tables if "sum_insured" in t.hints)
    if item_list:
        sc["annexure"] += 2
    if si_tables:
        sc["schedule"] += 1
    n_pages, chars = len(doc.pages), len(text)
    if chars > 20000 and len(doc.tables) <= n_pages:
        sc["wording"] += 1

    sub_hits = {role: {name: found(rx, text) for name, rx in subs.items()}
                for role, subs in sig["role_subroles"].items()}
    # An endorsement / extension announces itself at the head of its first page; the
    # same words deep inside a policy wording ("... extension of policy period ...")
    # describe a procedure, not this document.
    head = doc.pages[0].raw_text[:1500] if doc.pages else ""
    titled_endorsement = found(sig["endorsement_title"], head)
    extension = titled_endorsement and found(sig["role_subroles"]["endorsement"]["extension_of_policy"], text)
    sub_hits["endorsement"]["extension_of_policy"] = extension

    # AFFIRMATIVE evidence that the document is not part of the contract (survey,
    # police, invoice, statement ...). not_policy is never inferred from absence.
    non_policy = [p for p in sig.get("non_policy", []) if found(p, text)]
    # A report / record that TITLES itself as such before any policy title does is not
    # the contract, however many policy particulars it quotes (a survey report scores
    # like a schedule). ponytail: first-800-chars head; a title printed lower is missed.
    title_head = head[:800]
    np_title = re.search(sig["non_policy_title"].replace(r"\s+", r"\s*"), title_head, re.I)
    p_title = re.search((sig["policy_title"] + "|" + sig["endorsement_title"]).replace(r"\s+", r"\s*"), title_head, re.I)
    non_policy_titled = bool(np_title) and (not p_title or np_title.start() < p_title.start())
    if non_policy_titled:
        non_policy.append(sig["non_policy_title"])
    policy_looking = (sc["schedule"] >= 2 or policy_context or sc["endorsement"] >= 2
                      or sc["wording"] >= 2 or sc["annexure"] >= 3)

    role: str
    candidates: List[str] = []
    cap: Optional[float] = None                      # confidence ceiling for weak outcomes
    if titled["certificate"] and sc["certificate"] >= 3 and sc["certificate"] >= sc["schedule"]:
        role = "certificate"
    elif titled["claim_form"] and sc["claim_form"] >= 2 and sc["claim_form"] >= sc["schedule"]:
        role = "claim_form"
    elif non_policy_titled:
        role = "not_policy"
    elif sc["endorsement"] >= 2 and titled_endorsement:
        role = "endorsement"                         # title at the head of page 1: strong evidence
    elif sc["endorsement"] >= 3 and sc["schedule"] < 5:
        # strong amendment language but no title (lost first page, poor OCR, unusual
        # naming): kept and read as a policy candidate, never forced elsewhere
        role, candidates, cap = "policy_candidate", ["endorsement"], 0.4
    elif item_list and policy_context and sc["schedule"] < 5:
        role = "annexure"
    elif titled["annexure"] and policy_context and sc["annexure"] >= 3 and sc["schedule"] < 4:
        role = "annexure"
    elif sc["schedule"] >= 3 and (not non_policy or sc["schedule"] >= 5):
        role = "schedule"
    elif sc["wording"] >= 3 and not non_policy:
        role = "wording"
    elif sc["declaration"] >= 2:
        role = "declaration"
    elif non_policy:
        role = "not_policy"
    elif policy_looking:
        role, cap = "policy_candidate", 0.4
        candidates = [r for r in ("schedule", "endorsement", "annexure", "wording") if sc[r] >= 1]
    else:
        role, cap = "unknown", 0.0

    subrole: Optional[str] = None
    if role == "endorsement":
        subrole = next((k for k, v in sub_hits["endorsement"].items() if v), None)
    elif role == "annexure":
        subrole = "insured_item_list" if item_list else next((k for k, v in sub_hits["annexure"].items() if v), None)

    best = sc.get(role, 0.0)
    runner = max([v for r, v in sc.items() if r != role] or [0.0])
    conf = round(best / (best + runner), 2) if best + runner > 0 else 0.0
    if role == "not_policy":
        conf = round(len(non_policy) / (len(non_policy) + max(sc.values()) / 2.0 + 1.0), 2)
    if cap is not None:
        conf = min(conf if role != "policy_candidate" else max(conf, 0.1), cap)
    for u in doc.units:
        if u.kind == "schedule_header" and role != "schedule":
            u.kind = "preamble"
    return DocumentRole(role=role, subrole=subrole, confidence=conf, scores=sc,
                        signals={r: h for r, h in hits.items() if h}, schedule_score=sc["schedule"],
                        candidate_roles=candidates, non_policy_signals=len(non_policy))


# Roles that carry positive policy evidence. `unknown` has none by construction (a
# policy-looking document is a policy_candidate), and not_policy / certificate /
# claim_form carry affirmative evidence against being the contract.
POLICY_CAPABLE_ROLES = ("endorsement", "annexure", "wording", "declaration", "policy_candidate")


def best_schedule_candidate(docs: List[LayoutDocument]) -> Optional[str]:
    """The document to read as the policy schedule: a 'schedule' role wins (highest
    schedule score); failing that, the highest schedule score among the other
    policy-capable roles; failing that, None. A not_policy, certificate, claim_form or
    unknown document is NEVER returned merely because it is the only file."""
    pool = ([d for d in docs if d.role and d.role.role == "schedule"]
            or [d for d in docs if d.role and d.role.role in POLICY_CAPABLE_ROLES])
    return max(pool, key=lambda d: d.role.schedule_score).doc_id if pool else None
