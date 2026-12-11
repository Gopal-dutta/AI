"""Evidence-grounded question answering over the case documents (universal analyser, checkpoint G).

DETERMINISTIC and offline: no provider, model, embedding or network call. A question is routed by what it asks
(summary / locate / compare / contradictions / chronology / registers / what changed / a date, amount, quantity or
identifier / free retrieval) to the existing readings -- GEF facts, labelled values, item rows, registers and the
ORIGINAL passages (`retrieve`) -- and every material statement cites its exact source. It never invents: a value the
documents do not state is "not found in the readable content", with the documents that could not be read named (an
absence is never conclusive while content is unread). Disagreeing documents are shown side by side, never resolved.
Arithmetic is diagnostic only (operands and basis stated; LINE_ARITHMETIC_AUTHORITY_RESTRICTED and
DOCUMENT_WIDE_AUTHORITY_RESTRICTED unconditional).

`answer(result, question, documents=None, context=None)` -> {answer, status, intent, citations, ..., context}; the
returned `context` (documents, terms, intent) is what a follow-up question sends back.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from backend.docint import compare as cmp
from backend.docint import families as fam
from backend.docint import retrieve, transactions
from backend.docint.invoice import dec

QA_VERSION = "docint-qa-1.2"     # 1.1: family readings, derived candidates, premise check, assisted mode
# 1.2: strict document scope (an explicit selection is the scope; SCOPE_CONFLICT), full comparison answers,
#      extractive retrieval, figure / date / unit premise check, multi-family and compound questions, review in
#      answers and comparisons, immutable citation bindings
MODE = "DETERMINISTIC_EVIDENCE_QA"
_INTENTS = [
    ("CHANGED", r"what (?:has )?changed|after upload|since (?:the )?(?:last|previous)|newly (?:added|uploaded)"),
    ("SUMMARY", r"summar|overview|tell me (?:all|everything)|meaningful information|what does (?:the|this) \S+(?: \S+)? "
                r"contain|what is in (?:the|this)\b|describe (?:the|this) (?:document|file|report)"),
    ("CONTRADICT", r"contradict|conflict|inconsisten|disagree|discrepanc"),
    ("COMPARE", r"compar|differen|differ\b|versus|\bvs\.?\b|mismatch|match(?:es)? (?:the|with)|changes?\b|"
                r"\bextra\b|additional (?:items?|lines?|charges?)|increase|decrease|unchanged|subtract|deduct|"
                r"same (?:day|date|value|amount|quantity|figure|total|items?)|by how much"),
    ("FORMULA", r"formula|cached (?:value|result)|stored result"),
    ("CHRONO", r"chronolog|timeline|sequence of events|order of events"),
    ("REGISTER", r"stock|register|ledger|opening|closing|receipts?\b|issues?\b|running balance|bank statement"),
    ("LOCATE", r"\bwhere\b|which (?:documents?|worksheets?|sheets?|pages?|files?)|find (?:all )?(?:places|references|"
               r"mentions)|referenced|mentions?\b|mentioned|(?:every|all|each) occurrences?\b|passages? (?:containing|with|that "
               r"(?:contains?|mentions?))"),
    ("DATE", r"\bdate\b|\bwhen\b|\bon what day"),
    ("AMOUNT", r"amount|total|how much|\bvalue\b|\bsum\b|rupees|\brs\.?|price|cost|claimed"),
    ("QUANTITY", r"quantity|how many|\bqty\b|number of (?:units|items|pieces|bags|nos)"),
    ("IDENTIFIER", r"serial|model number|identifier|\bnumber\b|\bno\.?\b"),
]
_INTENTS_RE = [(k, re.compile(p, re.I)) for k, p in _INTENTS]
_SETDIFF = re.compile(r"(?i)\b(?:not|never)\s+(?:in|on|shown in|listed in|included in|present in|part of)\b|"
                      r"\b(?:missing|absent)\s+(?:from|in)\b|\bonly\s+(?:in|on)\b|\bbut not\b")
_FOLLOW = re.compile(r"(?i)^(?:and|also|what about|how about)\b|\b(?:it|this|that|those|these|them|same|there)\b")
_INTENT_WORDS = set(retrieve.tokens(
    "summary summarise summarize overview compare comparison difference differences different versus vs contradiction "
    "contradictory conflicting inconsistent chronology timeline sequence events where which find places references "
    "mentioned mention date when amount total how much value quantity many qty serial number identifier between across "
    "two both all tell meaningful contain contains say what is are was were the of in documents document "
    "stock register ledger balance changed uploading uploaded new show me any there worksheet sheet page file contains "
    "stated state says"))


def _cards(result, documents):
    cards = result.get("cards") or []
    return [c for c in cards if not documents or (c.get("identification") or {}).get("name") in documents]


_NAME_FOLLOW = re.compile(r"^(?:$|[?.!,;:]|(?:documents?|files?|reports?|sheets?|workbooks?|statements?|letters?|mails?|"
                          r"exports?|records?|logs?|data|cop(?:y|ies)|schedules?|bills?|forms?|notes?|vouchers?|"
                          r"certificates?|readings?|lists?|tables?|and|or|vs|versus|"
                          r"with|to|in|for|of|from|show|shows|say|says|state|states|mention|mentions|contain|contains|"
                          r"against|than)\b)")


def _named_alone(question: str, word: str) -> bool:
    """qa 1.1: a ONE-word file stem ('bank', 'invoice') names that document only where it stands as a name -- at the
    end of the question or before a document noun / connective -- never inside a phrase ('the bank clause')."""
    for m in re.finditer(r"(?i)\b%s\b" % re.escape(word), question):
        if _NAME_FOLLOW.match(question[m.end():].lstrip().lower()):
            return True
    return False


_FILE_RX = re.compile(r"(?i)(?<![\w.\-])[\w()\[\]\-]+\.(?:pdf|docx?|xlsx?|xlsm|csv|txt|png|jpe?g|tiff?|bmp|gif|eml|msg|"
                      r"html?)(?![\w-])")


def _file_names(result) -> List[str]:
    names = [(c.get("identification") or {}).get("name") or "" for c in result.get("cards") or []]
    names += [n.get("name") if isinstance(n, dict) else str(n) for n in result.get("not_processed") or []]
    return [n for n in names if n]


def exact_names(question: str, names: List[str]):
    """qa 1.2: the file names the question writes IN FULL (with extension), longest first; the question with those names
    blanked out (so 'invoice.pdf' never also names every other invoice through its stem or class); and any other
    file-like word the question writes (a document that is not in the case)."""
    found, rest = [], question
    for n in sorted(set(names), key=len, reverse=True):
        rx = re.compile(r"(?i)(?<![\w.\-])%s(?![\w-])" % re.escape(n))
        if rx.search(rest):
            found.append(n)
            rest = rx.sub(" ", rest)
    return found, rest, [m.group(0) for m in _FILE_RX.finditer(rest)]


def resolve_documents(result: Dict[str, Any], question: str) -> List[str]:
    """Documents the question names: a file name written in full first (never widened to its class), then a file stem
    standing as a name, then a classified kind."""
    exact, rest, _ = exact_names(question, [(c.get("identification") or {}).get("name") or ""
                                            for c in result.get("cards") or []])
    q = " " + " ".join(retrieve.tokens(rest)) + " "
    out = list(exact)
    for c in result.get("cards") or []:
        ident = c.get("identification") or {}
        name = ident.get("name") or ""
        if name in out:
            continue
        # the file name without extension and without copy / order numbers ('No Claim Mail _1_', '2-Policy Copy')
        stem = " ".join(t for t in retrieve.tokens(re.sub(r"\.[A-Za-z0-9]{2,5}$", "", name)) if not t.isdigit())
        kind = " ".join(retrieve.tokens(str((c.get("classification") or {}).get("primary") or "").replace("_", " ")))
        if stem and " %s " % stem in q and (" " in stem or _named_alone(rest, stem)):
            out.append(name)
        elif kind and kind != "unresolved" and len(kind) > 2 and " %s " % kind in q:
            out.append(name)
    return out


def _names(ns) -> str:
    return ", ".join(ns)


def scope_of(result: Dict[str, Any], question: str, documents: Optional[List[str]] = None,
             context: Optional[Dict[str, Any]] = None, intent: Optional[str] = None) -> Dict[str, Any]:
    """qa 1.2 (IA-01): the documents an answer may read, fixed BEFORE anything is read.

    An explicit selection IS the scope: no word of the question widens it -- not a class word ('invoice'), not a file
    stem. A selected document that is not active (removed / replaced / not processed) is named and nothing is read in
    its place. A document the question names by its full file name outside the selection is a SCOPE_CONFLICT: named,
    never read; when the question names no selected document at all, no answer is given from the selection in its
    place. Inside the selection, a full file name narrows the focus (never for a comparison). Without a selection, the
    question's own names (file name, stem, else kind) focus the answer over the whole case, and a follow-up keeps its
    earlier question's documents. Returns {allowed (None = the whole case), docs, notes, refusal, followed, ...}."""
    active = [(c.get("identification") or {}).get("name") for c in result.get("cards") or []]
    sel = [str(d) for d in documents or [] if str(d).strip()]
    known = _file_names(result) + sel
    exact, rest, files = exact_names(question, known)
    unknown = [f for f in files if not any(f.lower() == k.lower() for k in known)]
    out = dict(selected=bool(sel), allowed=None, docs=[], notes=[], refusal=None, followed=False, named=exact,
               outside=[], unavailable=[])
    nproc = {(n.get("name") if isinstance(n, dict) else str(n)): (n.get("status") if isinstance(n, dict) else "")
             for n in result.get("not_processed") or []}

    def gone_text(ns):
        why = "; ".join("%s: %s" % (n, "not processed (%s)" % nproc[n] if n in nproc else
                                    "not an active document of this case (removed, replaced or never uploaded)")
                        for n in ns)
        return "%s — nothing else is read in %s place." % (why, "its" if len(ns) == 1 else "their")

    if sel:
        allowed = [d for d in sel if d in active]
        gone = [d for d in sel if d not in active]
        outside = [n for n in exact if n not in sel] + unknown
        inside = [n for n in exact if n in allowed]
        out.update(outside=outside, unavailable=gone)
        if gone:
            if not allowed:
                out.update(docs=sel, refusal=dict(status="NOT_FOUND", answer="The selected document(s) could not be read: "
                                                  + gone_text(gone), unavailable_documents=gone))
                return out
            out["notes"].append("Not read: " + gone_text(gone))
        if outside:
            msg = ("The question names %s, outside the selected documents (%s): %s not read and nothing from %s is shown. "
                   "Select %s to include %s." % (_names(outside), _names(allowed), "it is" if len(outside) == 1 else
                                                 "they are", "it" if len(outside) == 1 else "them",
                                                 "it" if len(outside) == 1 else "them", "it" if len(outside) == 1 else "them"))
            if not inside:
                out.update(docs=allowed, allowed=allowed, refusal=dict(
                    status="SCOPE_CONFLICT", answer=msg + " No answer is given from the selected documents in its place.",
                    scope_conflict=dict(named_outside_selection=outside, selected=allowed)))
                return out
            out["notes"].append(msg)
        out.update(allowed=allowed, docs=inside if inside and intent not in ("COMPARE", "CONTRADICT") else allowed)
        return out
    gone = [n for n in exact if n not in active] + unknown
    named = [n for n in resolve_documents(result, question) if n in active]
    ctx = dict(context or {})
    if ctx.get("documents") and _FOLLOW.search(question) and not named and not gone:
        allowed = [d for d in ctx["documents"] if d in active]
        if not allowed:
            out.update(docs=list(ctx["documents"]), refusal=dict(
                status="NOT_FOUND", answer="The earlier question's documents could not be read: " + gone_text(ctx["documents"])))
            return out
        out.update(allowed=allowed, docs=allowed, followed=True)
        return out
    out["unavailable"] = gone
    if gone:
        if not named:
            out.update(docs=gone, refusal=dict(status="NOT_FOUND", answer="The question names a document that could not be "
                                               "read: " + gone_text(gone), unavailable_documents=gone))
            return out
        out["notes"].append("Not read: " + gone_text(gone))
    out["docs"] = named
    return out


def intent_of(question: str, skip=()) -> str:
    for k, rx in _INTENTS_RE:
        if k not in skip and rx.search(question):
            return k
    return "RETRIEVE"


def stem(t: str) -> str:
    return t[:-1] if len(t) > 3 and t.endswith("s") and not t.endswith("ss") else t


# printed abbreviations a question's plain word must also find (retrieval only; never a value change)
_SYNONYMS = {"account": ["ac", "a/c"], "number": ["no"], "quantity": ["qty"], "invoice": ["inv"], "amount": ["amt"],
             "inspection": ["jir", "survey", "visit"], "joint": ["jir"], "survey": ["jir", "inspection", "visit"],
             "manufactured": ["make", "manufacturer"], "manufacturer": ["make"], "financier": ["financial", "bank"],
             "date": ["dt"], "insured": ["insured"], "policy": ["pol"], "supplier": ["vendor", "seller"],
             "vendor": ["supplier", "seller"], "buyer": ["purchaser", "customer"]}


_GENERIC_LABEL = frozenset("no number date amount value total name detail details type".split())


def expand(terms):
    out = list(terms)
    for t in terms:
        out += [x for x in _SYNONYMS.get(t, []) if x not in out]
    return out


def _terms(question: str, docs: List[str]) -> Dict[str, Any]:
    quoted = re.findall(r'"([^"]+)"|\'([^\']{3,})\'', question)
    phrase = next((a or b for a, b in quoted), "")
    idents = [m.group(0) for m in cmp._IDENT.finditer(question.upper()) if len(m.group(0)) >= 6]
    if not phrase and idents:
        phrase = idents[0]
    doc_words = set(t for d in docs for t in retrieve.tokens(d))
    terms = [t for t in retrieve.query_terms(question) if t not in _INTENT_WORDS and t not in doc_words]
    return dict(phrase=phrase, terms=terms)


def _cite(x: Dict[str, Any]) -> Dict[str, Any]:
    # qa 1.2 (IA-11): every citation keeps the immutable binding of what it cites -- version, content hash, page kind,
    # table / row / column / cell, header and OCR / native route -- so the exact historical source can be reopened
    keep = ("document", "document_version_id", "source_hash", "page", "page_kind", "sheet", "line", "cell", "table_id",
            "row", "column", "header", "where", "text", "value", "fact_id", "kind", "route")
    out = {k: x[k] for k in keep if x.get(k) not in (None, "")}
    if not out.get("fact_id") and x.get("facts"):
        out["fact_id"] = x["facts"][0]["fact_id"]          # a retrieved passage that IS a canonical fact's source
        out["verification_state"] = x["facts"][0].get("verification_state")
    return out


def _bind_citations(result, res) -> Dict[str, Any]:
    """qa 1.2 (IA-11): a citation projected without its document's binding (a family / linkage reading) gains it from
    the analysed card: document version, content hash and the page's route -- never a value change."""
    by = {(c.get("identification") or {}).get("name"): c for c in result.get("cards") or []}
    routes: Dict[str, Dict] = {}
    for c in res.get("citations") or []:
        card = by.get(c.get("document"))
        if not card:
            continue
        ident = retrieve._ident(card)
        c.setdefault("document_version_id", ident.get("document_version_id"))
        c.setdefault("source_hash", ident.get("source_hash"))
        if not c.get("route") and (c.get("page") is not None or c.get("sheet")):
            r = routes.setdefault(c["document"], retrieve._route(card))
            if r.get((c.get("page"), c.get("sheet") or "")):
                c["route"] = r[(c.get("page"), c.get("sheet") or "")]
    return res


def _field_answer(result, docs, words) -> Optional[Dict[str, Any]]:
    """The documents' own LABELLED fields whose label names the asked words (a label may say 'Vendor' for a question's
    'supplier'): every value with its source; disagreement shown, never resolved. None when no label matches."""
    want = {stem(x) for x in expand(words)}
    if not want:
        return None
    specific = want - _GENERIC_LABEL
    cands = []
    for c in _cards(result, docs):
        for k, vals in cmp.labelled_values(c).items():
            lab = {stem(x) for x in retrieve.tokens(k.replace("_", " "))}
            hit = len(lab & want)
            # qa 1.1: a generic word ('name', 'no', 'date' ...) alone never makes a label the asked field when the
            # question names something specific ('vessel name' is not 'insured name')
            if specific and not (lab & specific):
                continue
            if hit and hit * 2 >= len(lab):
                cands += [(hit, k, v) for v in vals]
    if not cands:
        return None
    best = max(h for h, _, _ in cands)
    top = [(k, v) for h, k, v in cands if h == best]
    vc = cmp.value_compare([dict(value=v["value"]) for _, v in top]) if len(top) > 1 else dict(status="SINGLE")
    lines = ["- %s: %s  [%s]" % (k.replace("_", " "), v["value"], v["where"]) for k, v in top[:20]]
    return dict(status="CONFLICTING" if vc["status"] == "DISCREPANCY" else "ANSWERED",
                answer=("The documents DISAGREE (no value is chosen):" + "\n" if vc["status"] == "DISCREPANCY" else "")
                + "\n".join(lines), citations=[_cite(v) for _, v in top[:20]],
                labels=list(dict.fromkeys(k.replace("_", " ") for k, _ in top)))


def _not_read(result, docs=None) -> List[Dict[str, Any]]:
    out = []
    for c in _cards(result, docs):
        cov = retrieve.coverage(c)
        if not cov["complete"]:
            out.append(dict(document=cov["document"], status=cov["status"],
                            reason="; ".join(cov["extraction_failures"] + cov["unsupported"])[:200] or cov["status"]))
    for n in result.get("not_processed") or []:
        out.append(dict(document=n.get("name") if isinstance(n, dict) else str(n), status="NOT_PROCESSED",
                        reason=str((n or {}).get("status") if isinstance(n, dict) else "")))
    return out


def _absence(result, docs, what) -> Dict[str, Any]:
    nr = _not_read(result, docs)
    text = "No %s was found in the readable content of %d document(s)." % (what, len(_cards(result, docs)))
    if nr:
        text += " This is not conclusive: %s could not be read completely (%s)." % (
            ", ".join(x["document"] for x in nr), "; ".join("%s: %s" % (x["document"], x["reason"]) for x in nr))
    return dict(status="NOT_FOUND", answer=text, unread_documents=nr)


def _fact_answer(result, docs, terms, kind, question) -> Dict[str, Any]:
    """A date / amount / quantity / identifier the documents label: every candidate with its source; disagreement
    shown; a question naming no specific field is AMBIGUOUS when several fields qualify."""
    test = dict(DATE=lambda v: cmp.parse_date(v)[0] is not None, AMOUNT=lambda v: dec(v) is not None,
                QUANTITY=lambda v: dec(v) is not None or bool(re.match(r"^\s*\d", str(v))),
                IDENTIFIER=lambda v: bool(re.search(r"\d", str(v))))[kind]
    cands = []
    specific = [w for w in terms if stem(w) not in _GENERIC_LABEL]      # generic words alone name no field
    for c in _cards(result, docs):
        for k, vals in cmp.labelled_values(c).items():
            label_toks = {stem(x) for x in retrieve.tokens(k.replace("_", " "))}
            shared = label_toks & {stem(x) for x in expand(terms)}
            # a generic word ('no', 'number', 'date' ...) alone never makes a label the asked field
            score = len(shared - _GENERIC_LABEL) + 0.5 * len(shared & _GENERIC_LABEL)
            if kind == "AMOUNT" and re.search(r"total|amount|value|claim", k):
                score += 0.5
            if kind == "DATE" and "date" in k:
                score += 0.5
            for v in vals:
                if test(v["value"]) and (score >= 1 if specific else score > 0.4):
                    cands.append((score, k, v))
    if not cands:
        hits = retrieve.search(result.get("cards") or [], " ".join(expand(terms)) or question, documents=docs, k=40,
                               evidence_facts=result.get("evidence_facts"))["hits"]
        # an OCR reading may split a printed date ('29-10-20 26'): the passage is shown as read, never repaired
        rx = dict(DATE=r"\d{1,2}\s?[./-]\s?\d{1,2}\s?[./-]\s?\d{2}(?:\s?\d{2})?", AMOUNT=r"\d[\d,]*\.?\d*", QUANTITY=r"\d[\d,]*\.?\d*",
                  IDENTIFIER=r"(?=[A-Z0-9/-]*[0-9])[A-Z0-9][A-Z0-9/-]{4,}")[kind]
        want = {stem(x) for x in expand(terms)}
        hits = [h for h in hits if re.search(rx, h["text"]) and {stem(x) for x in retrieve.tokens(h["text"])} & want]
        if not hits and docs and kind in ("AMOUNT", "QUANTITY"):
            # the named document labels no such figure: its figure-bearing table rows as printed, nothing summed
            rows = [p for c in _cards(result, docs) for p in retrieve.passages(c)
                    if p["kind"] == "TABLE_ROW" and re.search(rx, p["text"])]
            if rows:
                return dict(status="PARTIAL", answer="No labelled %s matching the question is printed in %s; its "
                            "figure-bearing table rows as read (nothing is added up for you):\n" % (
                                kind.lower(), ", ".join(docs)) + "\n".join(
                                    "- %s  [%s]" % (p["text"][:200], retrieve.where(p)) for p in rows[:30]),
                            citations=[_cite(dict(p, where=retrieve.where(p))) for p in rows[:30]])
        if not hits:
            return _absence(result, docs, "%s matching '%s'" % (kind.lower(), " ".join(terms) or question))
        return dict(status="PARTIAL", answer="No labelled %s matches the question; these original passages mention "
                    "it (read them before relying on a value):\n" % kind.lower() + "\n".join(
                        "- %s  [%s]" % (h["text"][:200], h["where"]) for h in hits[:6]),
                    citations=[_cite(h) for h in hits[:6]])
    best = max(s for s, _, _ in cands)
    top = [(k, v) for s, k, v in cands if s == best]
    fields = sorted({k for k, _ in top})
    lines = ["- %s: %s  [%s]" % (k.replace("_", " "), v["value"], v["where"]) for k, v in top[:20]]
    vc = cmp.value_compare([dict(value=v["value"]) for _, v in top]) if len(top) > 1 else dict(status="SINGLE")
    if len(fields) > 1 and vc["status"] == "DISCREPANCY":      # different fields are never a disagreement
        return dict(status="AMBIGUOUS", answer="The question can refer to more than one recorded %s; please name the "
                    "field or document. Candidates:\n" % kind.lower() + "\n".join(lines),
                    citations=[_cite(v) for _, v in top[:20]], candidates=fields)
    if vc["status"] == "DISCREPANCY":
        text = "The documents DISAGREE on the %s (no value is chosen):\n%s" % (
            ", ".join(f.replace("_", " ") for f in fields), "\n".join(lines))
        if vc.get("difference"):
            text += "\nDifference: %s%s." % (vc["difference"], " (%s)" % vc["calculation"] if vc.get("calculation") else "")
        return dict(status="CONFLICTING", answer=text, citations=[_cite(v) for _, v in top[:20]], comparison=vc)
    return dict(status="ANSWERED", answer="\n".join(lines), citations=[_cite(v) for _, v in top[:20]],
                agreement=vc["status"])


def _with_review(result, res):
    """A surveyor's recorded decision on a cited reading travels with the answer (the source reading is still the one
    cited; a correction is the surveyor's MANUAL entry, never the document's value). qa 1.2 (IA-09): a cited value is
    matched by fact identity or by its exact place and value; a decision on a cited document that no longer applies
    (STALE) is named, never applied; a comparison carries the same decisions beside its values and, for a CURRENT
    decision, the comparison on the values as the decision leaves them (diagnostic only)."""
    try:
        from backend.docint import review
        from backend.rag.ingestion import sanitize_id
        proj = review.projection(sanitize_id(str(result.get("case_id") or "")), result.get("evidence_facts"),
                                 result.get("cards"))
    except Exception:
        return res
    idx = review.decision_index(proj)
    notes, used = [], set()
    for c in res.get("citations") or []:
        t = review.find_decision(c, idx)
        if t:
            e = t["effective"]
            used.add(t["target_key"])
            c["review"] = review.decision_note(t)
            notes.append("- surveyor decision on %s (%s): %s%s by %s, %s — reason: %s%s" % (
                c.get("where"), c.get("value") or c.get("text"), e["action"], " to %s (manual entry)" % e["corrected"]["value"]
                if e.get("corrected") else " of candidate %s" % c["review"]["selected_value"]
                if c["review"].get("selected_value") else "", e["actor_id"], e["time"][:19], e["reason"],
                " [STALE: %s]" % ", ".join(t["stale_reasons"]) if t["state"] == "STALE" else ""))
    cited_docs = {c.get("document") for c in res.get("citations") or []} | set(res.get("documents_read") or [])
    for t in proj["targets"].values():
        e = t.get("effective")
        if e and t["state"] == "STALE" and t["target_key"] not in used and t["target"].get("document") in cited_docs:
            # qa 1.2 (IA-09): the superseded reading is named by its version, never restated beside the current answer
            notes.append("- earlier surveyor decision on a superseded reading of %s (version %s): %s%s by %s, %s — STALE (%s): "
                         "it concerns a reading that is no longer current and is NOT applied" % (
                             t["target"].get("document"), str(t["target"].get("document_version_id") or "?")[:12],
                             e["action"],
                             " to %s (manual entry)" % e["corrected"]["value"] if e.get("corrected") else "", e["actor_id"],
                             e["time"][:19], ", ".join(t["stale_reasons"])))
    if isinstance(res.get("comparison"), dict):
        review.annotate(res["comparison"], proj)
        for f in res["comparison"].get("fields") or []:
            v = f.get("reviewed_view")
            if v:
                notes.append("- with the surveyor's current decision applied (a manual entry is not a document value; "
                             "diagnostic only): %s — %s%s" % (f["field"].replace("_", " "), "; ".join(
                                 "%s = %s (%s)" % (x["document"], x["value"], str(x["provenance"]).lower().replace("_", " "))
                                 for x in v["values"]), " (difference %s)" % v["difference"] if v.get("difference") else ""))
    if notes:
        res = dict(res, answer=res.get("answer", "") + "\nSurveyor review:\n" + "\n".join(dict.fromkeys(notes)),
                   reviewed=True)
    return res


def _summary(result, docs) -> Dict[str, Any]:
    out, cites = [], []
    for c in _cards(result, docs or None):
        ident = c.get("identification") or {}
        cov = retrieve.coverage(c)
        out.append("## %s — %s" % (ident.get("name"), str((c.get("classification") or {}).get("primary")).replace("_", " ").title()))
        out.append("Read state: %s (%s page(s), %s worksheet(s), %s text line(s), %s table(s), %s filled cell(s))%s" % (
            cov["status"], cov["pages"], cov["worksheets"], cov["text_regions"], cov["tables"], cov["meaningful_cells"],
            "" if cov["complete"] else " — NOT COMPLETE: " + "; ".join(cov["extraction_failures"] + cov["unsupported"])[:240]))
        if c.get("about"):
            out.append(str(c["about"]))
        lv = cmp.labelled_values(c)
        for k, vals in list(lv.items()):
            for v in vals[:2]:
                out.append("- %s: %s  [%s]" % (k.replace("_", " "), v["value"], v["where"]))
                cites.append(_cite(v))
        for reg in transactions.registers(c):
            out.append("- Register (%s, %s): %d transaction row(s), %d diagnostic difference(s), %d not checkable" % (
                reg["register_type"].replace("_", " ").lower(), reg.get("sheet") or "page %s" % reg.get("page"),
                reg["counts"]["transactions"], reg["counts"]["checks_differ"], reg["counts"]["not_checkable"]))
        ids = cmp.identifiers(c)
        if ids:
            out.append("- Identifiers printed: " + ", ".join("%s [%s]" % (k, v[0]["where"]) for k, v in list(ids.items())[:15]))
        tech = cmp.technical_values(c)
        if tech:
            out.append("- Technical values: " + "; ".join("%s %s (%s) [%s]" % (t["value"], t["unit"], t["context"][:60], t["where"])
                                                       for t in tech[:12]))
        for t in ((c.get("full_extraction") or {}).get("tables") or [])[:6]:
            rows = t.get("rows") or []
            if rows:
                out.append("- Table %s (%s row(s)): %s" % (t.get("table_id"), len(rows), " | ".join(
                    str(x.get("raw_text") or "") for x in rows[0])[:200]))
        if not lv and not cov["text_regions"]:
            out.append("- No readable content.")
    return dict(status="ANSWERED", answer="\n".join(out), citations=cites[:200],
                note="every value as printed with its source; nothing here is verified or approved")


def answer(result: Dict[str, Any], question: str, documents: Optional[List[str]] = None,
           context: Optional[Dict[str, Any]] = None, _split: bool = True) -> Dict[str, Any]:
    q = (question or "").strip()
    if not q:
        return dict(status="INVALID", answer="The question is empty.", mode=MODE, version=QA_VERSION, citations=[],
                    provider_calls=0, question=q, intent=None, documents=[], context=dict(context or {}))
    intent = intent_of(q)
    # qa 1.2 (IA-01): the documents this answer may read are fixed FIRST; nothing below reads outside them
    sc = scope_of(result, q, documents, context, intent)
    base = dict(question=q, mode=MODE, version=QA_VERSION, provider_calls=0,
                scope=dict(selected=sc["selected"], allowed=sc["allowed"], focus=sc["docs"], followed=sc["followed"],
                           named_outside_selection=sc["outside"], unavailable=sc["unavailable"]))
    if sc["refusal"]:
        return dict(base, citations=[], intent=intent, family=None, families=[], documents=sc["docs"],
                    followed_context=sc["followed"], context=dict(documents=sc["allowed"] or [], terms=[], phrase="",
                                                                  intent=intent), **sc["refusal"])
    if _split:
        parts = split_question(q)
        if len(parts) > 1:
            return _compound(result, q, parts, documents, context, base)
    allowed, docs = sc["allowed"], sc["docs"]
    scope = docs or allowed           # the documents read (None = every active document of the case)
    t = _terms(q, docs or allowed or [])
    if intent == "REGISTER" and not any(transactions.registers(c) for c in _cards(result, scope)):
        intent = intent_of(q, skip=("REGISTER",))      # 'stock' named, but no register to read: what else is asked
    if intent == "RETRIEVE" and len(docs or allowed or []) >= 2 and _SETDIFF.search(q):
        intent = "COMPARE"        # qa 1.2: what one document carries and the other does not, between two documents
    ctx = dict(context or {})
    followed = sc["followed"]
    if ctx and _FOLLOW.search(q):
        if not t["terms"] and not t["phrase"] and (ctx.get("terms") or ctx.get("phrase")):
            t = dict(phrase=ctx.get("phrase", ""), terms=list(ctx.get("terms") or []))
            followed = True
        if intent == "RETRIEVE" and ctx.get("intent") and ctx["intent"] != "COMPOUND":
            intent = ctx["intent"]
    cards = result.get("cards") or []
    ev = result.get("evidence_facts")
    res: Dict[str, Any]
    if intent == "CHANGED":
        delta = (result.get("reconciliation") or {}).get("delta") or {}
        stats = result.get("stats") or {}
        res = dict(status="ANSWERED", answer="Latest analysis: %d document(s) newly analysed (%s), %d reused, %d removed (%s). "
                   "Evidence records added: %d, removed: %d, updated: %d; dependent results marked stale: %d." % (
                       len(stats.get("analysed") or []), ", ".join(stats.get("analysed") or []) or "-",
                       len(stats.get("reused") or []), len(stats.get("dropped") or []),
                       ", ".join(stats.get("dropped") or []) or "-", len(delta.get("added_evidence_ids") or []),
                       len(delta.get("removed_evidence_ids") or []), len(delta.get("updated_evidence_ids") or []),
                       len(delta.get("invalidated_results") or [])),
                   citations=[_cite(dict(document=f.get("source_document"), where=retrieve.where(dict(
                       f.get("locator") or {}, document=f.get("source_document"))), value=f.get("value"),
                       fact_id=f.get("fact_id"))) for f in (delta.get("new_evidence") or [])[:30]
                       if not allowed or f.get("source_document") in allowed])
    elif intent == "SUMMARY":
        res = _summary(result, scope)
    elif intent in ("CONTRADICT", "COMPARE"):
        cdocs = docs or allowed or []
        use = cdocs if len(cdocs) >= 2 or intent == "CONTRADICT" else None
        if not use and allowed:
            use = allowed
        one = cdocs if len(cdocs) == 1 else []
        within = cmp.column_comparisons(_cards(result, one)[0]) if intent == "COMPARE" and one else []
        if intent == "COMPARE" and one and within:
            # one document setting values side by side (original / replacement ...): its own column comparison
            res = dict(status="CONFLICTING" if any(w["status"] == "DISCREPANCY" for w in within) else "ANSWERED",
                       answer=("Within %s:" % one[0]) + "\n" + "\n".join("- %s: %s — %s" % (
                           w["parameter"], "unchanged (exact agreement)" if w["status"] == "EXACT_AGREEMENT" else
                           w["status"].replace("_", " ").lower(), "; ".join(
                               "%s = %s [%s]" % (v["column"], v["value"], v["where"]) for v in w["values"])) for w in within),
                       citations=[_cite(dict(v, document=one[0], text=v["value"])) for w in within for v in w["values"]])
        elif intent == "COMPARE" and one:
            res = dict(status="AMBIGUOUS", answer="Name a second document to compare %s with." % one[0], citations=[])
        else:
            res = _compare_answer(result, cmp.compare(cards, use or None), intent, q, use)
    elif intent == "FORMULA":
        rows, cites = [], []
        for c in _cards(result, scope):
            for u in (c.get("source_inventory") or {}).get("units") or []:
                for f in u.get("formula_cells") or []:
                    w = retrieve.where(dict(document=(c.get("identification") or {}).get("name"), sheet=u.get("sheet"),
                                            cell=f.get("cell")))
                    rows.append("- %s: %s — stored result %s" % (w, f.get("formula"), repr(f.get("cached_value"))
                                if f.get("cached_value_available") else "NOT stored in the file (not calculated here)"))
                    cites.append(_cite(dict(document=(c.get("identification") or {}).get("name"), sheet=u.get("sheet"),
                                            cell=f.get("cell"), where=w, text=f.get("formula"))))
        res = dict(status="ANSWERED", answer="\n".join(rows), citations=cites) if rows else \
            _absence(result, scope, "spreadsheet formula")
    elif intent == "CHRONO":
        ev_ = cmp.chronology(_cards(result, scope))
        res = dict(status="ANSWERED" if ev_ else "NOT_FOUND",
                   answer="\n".join("- %s (%s%s): %s  [%s]" % (e["date"], e["label"], ", day/month order assumed"
                                                              if e["basis"] == "DMY_ASSUMED" else "", e["value"], e["where"])
                                    for e in ev_) or "No dated reading was found.",
                   citations=[_cite(e) for e in ev_])
    elif intent == "REGISTER" and any(transactions.registers(c) for c in _cards(result, scope)):
        lines, cites = [], []
        for c in _cards(result, scope):
            for reg in transactions.registers(c):
                lines.append("%s — %s (%s), period %s: %d transaction row(s)" % (
                    reg["document"], reg["register_type"].replace("_", " ").lower(), reg.get("sheet") or "page %s" % reg["page"],
                    "%s to %s" % (reg["period"]["first"], reg["period"]["last"]) if reg["period"] else "not stated",
                    reg["counts"]["transactions"]))
                row_toks = lambda x: set(retrieve.tokens(" ".join(str(v.get("raw_text")) for v in x["cells"].values())))
                narrow = [x for x in reg["rows"] if set(t["terms"]) & row_toks(x)]
                for x in narrow or reg["rows"]:
                    item = (x["cells"].get("item") or {}).get("raw_text") or ""
                    if narrow:
                        lines.append("- row %s as printed: %s  [%s]" % (x["row"], ", ".join(
                            "%s %s" % (k, v.get("raw_text") if v.get("raw_text") else v["state"].lower())
                            for k, v in x["cells"].items()), x["where"]))
                    for ch in x["checks"]:
                        lines.append("- row %s %s: %s %s%s" % (x["row"], item, ch["check"].lower().replace("_", " "),
                                     ch["status"].lower().replace("_", " "), " (expected %s, printed %s, difference %s)" % (
                                         ch["expected"], ch["stated"], ch["difference"]) if ch.get("expected") else
                                     " — " + ch.get("reason", "")))
                    cites.append(_cite(dict(document=reg["document"], where=x["where"], row=x["row"])))
                for tot in reg["column_totals"]:
                    lines.append("- column total %s: %s%s" % (tot["column"], tot["status"].lower().replace("_", " "),
                                 " (sum %s, printed %s)" % (tot["expected"], tot["stated"]) if tot.get("expected") else
                                 " — " + tot.get("reason", "")))
        res = dict(status="ANSWERED", answer="\n".join(lines), citations=cites[:200], authority=cmp.AUTHORITY)
    elif intent == "LOCATE" or (intent == "IDENTIFIER" and t["phrase"]):
        query = t["phrase"] or " ".join(_as_written(q, w) for w in (_subject(result, q, t["terms"])[0] or t["terms"]))
        fld = None if query else _field_answer(result, scope, [w for w in retrieve.query_terms(q)
                                                                if w not in ("where", "stated", "state", "find")])
        if fld:
            res = fld          # 'Where is the FIR number stated?': the field the document labels, with its location
        elif not query:
            res = dict(status="AMBIGUOUS", answer="Name the word, value or identifier to look for.", citations=[])
        else:
            s = retrieve.search(cards, query, documents=scope, k=25, evidence_facts=ev, phrase=t["phrase"])
            hits = [h for h in s["hits"] if not t["phrase"] or retrieve.norm_phrase(t["phrase"]) in retrieve.norm_phrase(h["text"])]
            if not hits:
                res = _absence(result, scope, "mention of '%s'" % query)
            else:
                by_doc: Dict[str, List] = {}
                for h in hits:
                    by_doc.setdefault(h["document"], []).append(h)
                res = dict(status="ANSWERED", answer="'%s' appears in %d document(s):\n" % (query, len(by_doc)) + "\n".join(
                    "- %s: %s" % (d, "; ".join("%s — \"%s\"" % (h["where"], h["text"][:140]) for h in hs[:6]))
                    for d, hs in by_doc.items()), citations=[_cite(h) for h in hits])
    elif intent in ("DATE", "AMOUNT", "QUANTITY", "IDENTIFIER"):
        res = _fact_answer(result, scope, t["terms"] or [w for w in retrieve.query_terms(q) if w not in _INTENT_WORDS or w in ("number", "date", "amount", "total", "quantity", "serial", "value")], intent, q)
    else:
        res = _retrieve_answer(result, scope, q, t, ev)
    res.setdefault("citations", [])
    fams = families_of(q)
    for family in fams:
        add = family_answer(family, result, scope, t["terms"], q, allowed=allowed)
        if add:
            res = _merge(add, res, intent)
    res = _with_derived(result, scope, q, intent, res, allowed)
    res = _premise_check(result, scope, q, res)
    res = dict(res, documents_read=[(c.get("identification") or {}).get("name") for c in _cards(result, scope)]
               if scope else [])
    res = _with_review(result, res)
    res = _ocr_disclosure(res)
    res = _bind_citations(result, res)
    if sc["notes"]:
        res = dict(res, answer=(res.get("answer") or "") + "\nScope:\n" + "\n".join("- " + n for n in sc["notes"]))
    return dict(res, intent=intent, family=fams[0] if fams else None, families=fams, documents=docs or (allowed or []),
                followed_context=followed, context=dict(documents=docs or (allowed or []), terms=t["terms"],
                                                        phrase=t["phrase"], intent=intent), **base)


# ── final closure (qa 1.1): document-family readings, derived candidates, premise check ───────────────────────────
# A family reading AUGMENTS the routed answer: the routed answer (and its canonical fact citations, which carry the
# surveyor's review decisions) is kept; the family's located readings are put first when they answer the question.
_FAMILY = [
    ("LINKAGE", r"supporting document|\blinked?\b|linkage|movement|purchase order|goods receipt|\bgrn\b|challan|gate\s*pass|"
                r"issue voucher|\bmiv\b|unmatched|duplicat|trace[ds]?\b|short(?:age|[\s-]+received)\b|received against|"
                r"refer(?:s|red)? to (?:delivery )?challan|shortfall|\bshort(?:age)?\b(?!\s+circuit)|\bPO-?\d|"
                r"(?:every|all|each|full|complete)\b[^?]{0,40}\b(?:received|delivered)\b|"
                r"\bsupports?\b[^?]{0,40}\b(?:entry|entries|register|row|transaction|movement|receipt|issue)|"
                r"(?:entry|entries|row|transaction)\b[^?]{0,40}\bsupport"),
    ("TECH", r"generation|downtime|down time|\bfault|alarm|scada|\bdgr\b|outage|tripped|availability|energy|\bkwh\b|"
             r"\bmwh\b|meter readings?|\breadings?\b"),
    ("POLICY", r"clause|warrant|exclusion|\bconditions?\b|endorse|sum insured|\bexcess\b|deductible|policy period|"
               r"financier|hypothecat|financial institution|bank (?:has|holds) an? interest|insurable interest|"
               r"period of insurance|risk location|footnote|add[\s-]?on|occupancy|premium|insured name|policy (?:number|no)"),
    ("INCIDENT", r"\bfir\b|police|stolen|theft|complainant|accused|panchanama|observed|joint inspection|"
                 r"reported (?:that|by)|date of (?:incident|occurrence|theft|report)|incident date"),
    ("ENGINEERING", r"\bmake\b|manufactur|\bbrand\b|\bmodel\b|serial|\brated\b|\brating\b|capacity|\bratio\b|root cause|"
                    r"failure|recommend|replacement|original spec"),
]
_FAMILY_RE = [(k, re.compile(p, re.I)) for k, p in _FAMILY]
_FAMILY_WORDS = set(retrieve.tokens(
    "clause clauses warranty warranties exclusion exclusions condition conditions endorsement endorsements policy "
    "sum insured excess deductible period insurance risk location footnote add on occupancy premium say says state "
    "stated fir police stolen theft complainant accused observed inspection reported incident occurrence generation "
    "downtime fault alarm scada dgr outage tripped zero dates days make manufacturer model serial rated rating "
    "capacity ratio root cause failure recommend recommendation replacement original specification linked linkage "
    "movement purchase order goods receipt grn challan gate pass issue voucher miv unmatched duplicate supporting "
    "document documents register missing which what when where who how many list show all any the is are was were"))


def family_of(question: str) -> Optional[str]:
    return next((k for k, rx in _FAMILY_RE if rx.search(question or "")), None)


_UNIT_SHOW = {"kwh": "kWh", "mwh": "MWh", "kw": "kW", "mw": "MW", "kva": "kVA", "kv": "kV", "kvar": "kVAr", "v": "V",
              "a": "A", "hz": "Hz"}


def families_of(question: str) -> List[str]:
    """qa 1.2 (IA-05): EVERY family the question touches ('police intimation' + 'stolen' + 'serial'), not the first."""
    return [k for k, rx in _FAMILY_RE if rx.search(question or "")]


def _merge(add: Dict[str, Any], res: Dict[str, Any], intent: str = "") -> Dict[str, Any]:
    # the routed answer (and its passages / canonical facts) is kept after the family reading unless it found nothing
    keep_old = bool(res.get("answer")) and res.get("status") not in ("NOT_FOUND", "INVALID")
    if keep_old and add.get("narrowed") and intent in ("COMPARE", "CONTRADICT"):
        keep_old = False      # qa 1.2 (IA-07): readings narrowed to the asked equipment / date are the comparison asked for
    if keep_old and intent in ("REGISTER", "SUMMARY") and not any(c.get("fact_id") for c in res.get("citations") or []):
        keep_old = False      # a register listing / summary beside a family answer is noise; a canonical fact is kept
    # qa 1.2: the routed answer's direct answer ('No — the documents state different dates ...') stays the first line
    lead = res.get("direct_answer") if keep_old else None
    old = res.get("answer") or ""
    if lead and old.startswith(lead):
        old = old[len(lead):].lstrip("\n")
    answer = (lead + "\n" if lead else "") + add["answer"] + ("\n\nOther matching readings:\n" + old if keep_old else "")
    status = "CONFLICTING" if add["status"] == "CONFLICTING" or (res.get("status") == "CONFLICTING" and intent in (
        "DATE", "AMOUNT", "QUANTITY", "IDENTIFIER", "COMPARE", "CONTRADICT")) else add["status"]
    out = dict(res, answer=answer, status=status if keep_old else add["status"],
               citations=add.get("citations", []) + ((res.get("citations") or []) if keep_old else []),
               family_reading=add.get("family_reading"))
    if not lead and add.get("direct_answer"):
        out["direct_answer"] = add["direct_answer"]
    return out


def _content_terms(terms, question):
    return [t for t in (terms or retrieve.query_terms(question)) if t not in _FAMILY_WORDS and len(t) > 2]


def _w(x):
    return x.get("where") or retrieve.where(x)


_ACTION_WORDS = frozenset(retrieve.tokens(
    "removed remove removes deleted delete deletes added add adds changed change changes revised revise revises replaced "
    "replace replaces amended amend amends cancelled cancel cancels still has have been any effect affect affected"))
_DOC_QUALIFIER = re.compile(r"(?i)\b[\w-]+\s+(?:service\s+|inspection\s+)?(?:report|document|file|letter|mail|form|"
                            r"certificate)\b")


def family_answer(kind, result, docs, terms, question, allowed=None) -> Optional[Dict[str, Any]]:
    """qa 1.2: `docs` is the scope read (focus, else the allowed documents, None = the whole case); `allowed` is the
    explicit scope (None = the whole case), which a movement trace never leaves."""
    cards = _cards(result, docs)
    words = _content_terms(terms, question)
    lines, cites = [], []
    if kind == "POLICY":
        profs = [(c, fam.policy_profile(c)) for c in cards]
        profs = [(c, p) for c, p in profs if p]
        if not profs:
            return None
        ql = question.lower()
        kinds = [k for k, rx in (("CLAUSE", r"clause"), ("WARRANTY", r"warrant"), ("EXCLUSION", r"exclusion"),
                                 ("CONDITION", r"\bcondition"), ("FOOTNOTE", r"footnote"), ("ADD_ON", r"add[\s-]?on|in-?built"),
                                 ("ENDORSEMENT", r"endorse")) if re.search(rx, ql)]
        fields = [k for k, rx in (("policy_number", r"policy (?:number|no)"), ("insured_name", r"insured name|name of (?:the )?insured"),
                                  ("period_of_insurance", r"period"), ("period_from", r"period|start|incept"),
                                  ("period_to", r"period|expir|end"), ("risk_location", r"risk location|location"),
                                  ("total_sum_insured", r"sum insured"), ("sum_insured", r"sum insured"),
                                  ("excess", r"excess|deductible"), ("occupancy", r"occupancy"), ("premium", r"premium"),
                                  ("financier", r"financ|hypothec|bank"))
                  if re.search(rx, ql)]
        for c, p in profs:
            doc = (c.get("identification") or {}).get("name")
            for f in fields:
                for v in p["fields"].get(f, [])[:4]:
                    lines.append("- %s — %s: %s  [%s]" % (doc, f.replace("_", " "), v["value"], v["where"]))
                    cites.append(_cite(dict(v, document=doc)))
            items = p["clauses"]
            hit = [x for x in items if words and set(map(stem, words)) & {stem(t) for t in retrieve.tokens(x["wording"] + " " + x["title"])}]
            if not hit and kinds:
                hit = [x for x in items if x["kind"] in kinds or (x["kind"].startswith("SPECIAL_") and x["kind"][8:] in kinds)]
            for x in hit[:40]:
                lines.append("- %s — [%s %s] %s  [%s]" % (doc, x["kind"].replace("_", " ").lower(), x["number"] or "",
                                                         x["wording"][:300], x["where"]))
                cites.append(_cite(dict(x["sources"][0], document=doc, kind="CLAUSE")))
            if re.search(r"endorse|revis|delet|added|addition|change|replac", ql):
                for e in p["endorsement_effects"]:
                    lines.append("- %s — endorsement wording (candidate effect %s, NOT applied): %s  [%s]" % (
                        doc, "/".join(e["effects"]), e["wording"][:300], e["where"]))
                    cites.append(dict(document=doc, where=e["where"], text=e["wording"][:300]))
        if len(profs) > 1 and re.search(r"compar|differ|change|endorse|schedule", ql):
            cp = fam.compare_policies(cards)
            for r in cp["fields"]:
                lines.append("- schedule field %s across documents: %s — %s" % (r["field"].replace("_", " "),
                             r["status"].lower().replace("_", " "), "; ".join("%s = %s [%s]" % (v["document"], v["value"], v["where"]) for v in r["values"])))
        lead = None
        if re.search(r"endorse", ql) and re.search(r"remov|delet|\badd|chang|revis|replac|amend|cancel|affect", ql):
            # qa 1.2 (IA-05): 'has the endorsement removed X?' -- answered from whether any endorsement wording read
            # names X; the endorsement's candidate effects are never applied
            subject = [w for w in words if w not in _ACTION_WORDS]
            sr = {_root(w) for w in subject}
            effs = [((c.get("identification") or {}).get("name"), e) for c, p in profs for e in p["endorsement_effects"]]
            if sr and effs:
                naming = [(d, e) for d, e in effs if sr & _roots(e["wording"])]
                printed = [((c.get("identification") or {}).get("name"), x) for c, p in profs for x in p["clauses"]
                           if sr & _roots(x["wording"] + " " + x["title"])]
                if naming:
                    lead = "The endorsement wording that names %s (candidate effect, NOT applied): %s." % (
                        "'%s'" % " ".join(subject), "; ".join("\"%s\" (%s) [%s]" % (e["wording"][:220], "/".join(
                            e["effects"]).lower(), e["where"]) for d, e in naming))
                else:
                    lead = ("No — none of the endorsement wording read names %s, so it records no change to it. The "
                            "endorsement wording read: %s.%s No endorsement effect is applied by this reading." % (
                                "'%s'" % " ".join(subject), "; ".join("\"%s\" (%s) [%s]" % (
                                    e["wording"][:200], "/".join(e["effects"]).lower(), e["where"]) for d, e in effs),
                                " The schedule still prints: %s." % "; ".join("\"%s\" [%s]" % (x["wording"][:220], x["where"])
                                                                           for d, x in printed) if printed else ""))
        if not lines and not lead:
            return None
        return dict(status="ANSWERED", answer=(lead + "\n" if lead else "") + "Policy readings (wording and schedule as "
                    "printed; no cover, applicability or admissibility is decided):\n" + "\n".join(dict.fromkeys(lines)),
                    citations=cites, family_reading="POLICY", **({"direct_answer": lead} if lead else {}))
    if kind == "INCIDENT":
        profs = [(c, fam.incident_profile(c)) for c in cards]
        profs = [(c, p) for c, p in profs if p]
        if not profs:
            return None
        ql = question.lower()
        aspects = {a for a, rx in (("date", r"\bwhen|date|day"), ("ref", r"number|\bno\b|reference|case"),
                                   ("qty", r"how many|quantit|number of|stolen|missing|damaged|observed"),
                                   ("stmt", r"observ|report|stat|said|account"), ("place", r"where|place|location|police station"),
                                   ("party", r"who|complainant|accused|party|parties|present|name")) if re.search(rx, ql)}
        aspects = aspects or {"date", "ref", "qty", "stmt", "place", "party"}
        all_inc = {}
        for c, p in profs:
            doc = (c.get("identification") or {}).get("name")
            for e in p["events"]:
                if e["role"] != "UNSTATED" and "date" in aspects:
                    lines.append("- %s — %s date: %s%s%s  [%s]" % (doc, e["role"].lower(), e["date"],
                                 " at %s" % e["time"] if e.get("time") else "",
                                 " (normalised candidate from OCR reading '%s'; review)" % e["read_as"] if e.get("read_as") else "",
                                 e["where"]))
                    cites.append(_cite(dict(e, document=doc)))
                    if e["role"] == "INCIDENT" and e["parsed"]:
                        all_inc.setdefault(e["parsed"], []).append(doc)
            for r in p["references"]:
                if "ref" in aspects:
                    lines.append("- %s — %s reference: %s  [%s]" % (doc, r["kind"], r["value"], r["where"]))
                    cites.append(_cite(dict(r, document=doc)))
            for q in p["quantities"]:
                if "qty" in aspects:
                    # qa 1.2 (IA-06): the clause's own role -- REPORTED (attributed), OBSERVED, NOT VERIFIED (the
                    # document says it could not be verified) or STATED -- travels with the figure
                    role = str(q.get("role") or "STATED").replace("_", " ")
                    lines.append("- %s — %s %s (%s): \"%s\"  [%s]" % (doc, q["quantity"], q["unit"], role,
                                                                  (q.get("clause") or q["context"])[:200], q["where"]))
                    cites.append(_cite(dict(q, document=doc)))
            if "stmt" in aspects:
                for x in p["observations"]:
                    lines.append("- %s — OBSERVED (the document's own wording): \"%s\"  [%s]" % (
                        doc, (x.get("clause") or x["text"])[:200], x["where"]))
                    cites.append(_cite(dict(x, document=doc)))
                for x in p["reported_statements"]:
                    lines.append("- %s — REPORTED / attributed (not an observation): \"%s\"  [%s]" % (
                        doc, (x.get("clause") or x["text"])[:200], x["where"]))
                    cites.append(_cite(dict(x, document=doc)))
                for x in p.get("not_verified") or []:
                    lines.append("- %s — NOT VERIFIED (the document records that it could not be verified; never an "
                                 "observation): \"%s\"  [%s]" % (doc, (x.get("clause") or x["text"])[:200], x["where"]))
                    cites.append(_cite(dict(x, document=doc)))
            for x in p["places"]:
                if "place" in aspects:
                    lines.append("- %s — place: %s  [%s]" % (doc, x["value"], x["where"]))
                    cites.append(_cite(dict(x, document=doc)))
            for x in p["parties"]:
                if "party" in aspects and x.get("name"):
                    lines.append("- %s — %s: %s  [%s]" % (doc, x["role"], x["name"], x["where"]))
                    cites.append(_cite(dict(x, document=doc)))
        conflict = len(all_inc) > 1 and "date" in aspects
        if conflict:
            lines.append("- The documents give DIFFERENT incident dates (none is chosen): " + "; ".join(
                "%s in %s" % (d, ", ".join(ds)) for d, ds in sorted(all_inc.items())))
        nums = {}
        for c, p in profs:
            for q in p["quantities"]:
                nums.setdefault(q["unit"].lower().rstrip("s."), []).append(q)
        for u, qs in nums.items():
            if len({q["quantity"] for q in qs}) > 1 and "qty" in aspects:
                conflict = True
                lines.append("- Quantities in '%s' differ across the passages (reported and observed accounts are kept "
                             "apart; none is chosen): %s" % (qs[0]["unit"], "; ".join("%s %s [%s]" % (
                                 q["quantity"], str(q.get("role") or "STATED").replace("_", " ").lower(), q["where"])
                                 for q in qs)))
        if not lines:
            return None
        return dict(status="CONFLICTING" if conflict else "ANSWERED", answer="Incident readings (incident, reporting and "
                    "survey dates kept apart; reported statements attributed):\n" + "\n".join(dict.fromkeys(lines)),
                    citations=cites, family_reading="INCIDENT")
    if kind == "TECH":
        recs = [(c, r) for c in cards for r in fam.technical_records(c)]
        if not recs:
            return None
        ql = question.lower()
        # qa 1.2 (IA-07): the equipment identifiers and the dates the question names narrow every reading AND every
        # comparison row; a reading keeps its own cell binding for its citation
        eqk = {re.sub(r"[^A-Z0-9]", "", m.group(0)) for m in cmp._IDENT.finditer(question.upper())}
        eq = [w for w in words if re.search(r"\d", w)]
        qdates = set(_question_dates(question).values())

        def eq_ok(e):
            if eqk:
                return re.sub(r"[^A-Z0-9]", "", str(e or "").upper()) in eqk
            return not eq or bool(e) and any(w.lower() in str(e).lower() for w in eq)

        def date_ok(d):
            return not qdates or d in qdates
        comparing = bool(re.search(r"compar|differ|discrepanc|mismatch|agree|between|how much|both records|two records",
                                   ql))
        narrowed = bool(eqk or eq or qdates)
        for c, r in recs:
            doc = (c.get("identification") or {}).get("name")
            sel = r["readings"]
            if re.search(r"\bzero\b|no generation|nil generation", ql):
                sel = r["zero"]
            elif re.search(r"missing|no data|not recorded|blank", ql):
                sel = r["missing"]
            elif re.search(r"down\s*time|outage|stoppage", ql):
                sel = r["downtime"]
            elif re.search(r"fault|alarm|code|tripped", ql):
                sel = r["faults"]
            if comparing and sel is r["readings"] and not narrowed:
                sel = []                    # a comparison question: the comparison rows below, not every reading
            sel = [x for x in sel if eq_ok(x["equipment"]) and date_ok(x.get("date_parsed"))]
            for x in sel[:60]:
                lines.append("- %s — %s %s%s: %s = %s (%s)%s%s%s  [%s]" % (
                    doc, x["equipment"] or "-", x["date"] or "", " %s" % x["time_normalized"] if x.get("time_normalized")
                    else "", x["column"], x["reading"] if x["reading"] else "(blank)", x["state"].lower(),
                    "; status %s" % x["status"] if x["status"] else "", "; fault %s" % x["fault"] if x["fault"] else "",
                    "; downtime %s" % x["downtime"] if x["downtime"] else "", x["where"]))
                cites.append(_cite(dict(x.get("source") or dict(document=doc, where=x["where"]), text=x["reading"])))
            if not sel and not comparing:
                lines.append("- %s — no matching reading (table %s); %d reading(s) in total, %d zero, %d missing" % (
                    doc, r["table_id"], len(r["readings"]), len(r["zero"]), len(r["missing"])))
        cmpr = fam.compare_technical(cards)
        rows = [d for d in cmpr["rows"] if eq_ok(d["equipment"]) and date_ok(d["date"])]
        shown = rows if narrowed else cmpr["discrepancies"]
        if comparing or [d for d in shown if d["status"] != "AGREEMENT"]:
            for d in shown:
                lines.append("- %s on %s%s (%s): %s — %s%s" % (
                    d["equipment"], d["date"], " %s" % d["time"] if d.get("time") else "", d.get("unit") or "-",
                    d["status"].lower().replace("_", " "), "; ".join("%s %s (%s) [%s]" % (
                        v["document"], v["reading"] or "(blank)", v["state"].lower(), v["where"]) for v in d["values"]),
                    "; difference %s%s (%s)" % (d["difference"], " " + _UNIT_SHOW.get(str(d.get("unit") or "").lower(),
                                                                          str(d.get("unit"))) if d.get("unit") not in
                                                 (None, "", "-") else "", d["calculation"]) if d.get("difference") else
                    ("; " + d["note"] if d.get("note") else "")))
        if not lines:
            return None
        bad = [d for d in shown if d["status"] != "AGREEMENT"]
        return dict(status="CONFLICTING" if bad and comparing else "ANSWERED",
                    answer="Operating-record readings (a blank / NA / dash reading is MISSING, never zero generation):\n"
                    + "\n".join(dict.fromkeys(lines)), citations=cites, family_reading="TECH", narrowed=bool(narrowed))
    if kind == "ENGINEERING":
        profs = [(c, fam.engineering_profile(c)) for c in cards]
        profs = [(c, p) for c, p in profs if p]
        if not profs:
            return None
        # qa 1.2 (IA-06): a word naming a DOCUMENT ('the OEM report', 'the inspection report') never asks for an
        # attribute -- 'OEM' there is no question about the make
        ql = _DOC_QUALIFIER.sub(" ", question).lower()
        for c, p in profs:
            doc = (c.get("identification") or {}).get("name")
            asked = {k for k, rx in (("make", r"make|manufactur|brand|\boem\b"), ("model", r"model|type"),
                                     ("serial_number", r"serial|s/n|sr\.? ?no"), ("capacity", r"capacity|rating|rated (?:power|output)"),
                                     ("voltage", r"voltage|\bkv\b"), ("current", r"current|amp"), ("ratio", r"ratio|\bct\b|\bpt\b"),
                                     ("material", r"material|winding|conductor"), ("year_of_manufacture", r"year"),
                                     ("technical_value", r"technical value|ratings")) if re.search(rx, ql)}
            for k, vals in p["attributes"].items():
                if k in asked or re.search(r"\ball\b|details|specification|equipment", ql):
                    for v in vals[:6]:
                        lines.append("- %s — %s: %s  [%s]" % (doc, k.replace("_", " "), v["value"], v["where"]))
                        cites.append(_cite(dict(v, document=doc)))
            if re.search(r"original|replacement|replaced|spec", ql):
                for x in p["original_vs_replacement"]:
                    lines.append("- %s — %s: original %s / replacement %s (%s)  [%s]" % (
                        doc, x["parameter"], x.get("original", "-"), x.get("replacement", "-"),
                        "unchanged, exact agreement" if x["status"] == "EXACT_AGREEMENT" else
                        x["status"].lower().replace("_", " "), x.get("where_original") or x.get("where")))
            for key, rx, label in (("failure_mechanism", r"cause|failure|mechanism|why", "stated cause / mechanism"),
                                   ("findings", r"find|observ|inspect", "finding"),
                                   ("recommendations", r"recommend|advis|suggest", "recommendation")):
                if re.search(rx, ql):
                    for x in p[key]:
                        lines.append("- %s — %s (the report's own wording): \"%s\"  [%s]" % (doc, label, x["text"][:240], x["where"]))
                        cites.append(_cite(dict(x, document=doc)))
        if not lines:
            return None
        differs = any(x["status"] == "DISCREPANCY" for _, p in profs for x in p["original_vs_replacement"]) and             re.search(r"original|replacement|replaced|spec", ql)
        return dict(status="CONFLICTING" if differs else "ANSWERED", answer="Engineering readings (as printed; reported vs verified is the report's own "
                    "wording):\n" + "\n".join(dict.fromkeys(lines)), citations=cites, family_reading="ENGINEERING")
    if kind == "LINKAGE":
        # qa 1.2 (IA-01 / IA-03): the trace never leaves the explicit scope (inside it a named document's partner may be
        # any other in-scope document); a reference the question names and its 'received / short' wording are answered
        # first, from printed references and quantities only (diagnostic; no valuation)
        lk = transactions.link(_cards(result, allowed))
        if not lk["documents"] and not lk["register_links"]:
            return None
        ql = question.lower()
        sel = {a for a, rx in (("missing", r"no supporting|without|missing|absent|not in the case"), ("dup", r"duplicat"),
                               ("unmatched", r"unmatched|not linked|orphan|no (?:matching|linked)"),
                               ("qty", r"quantit|short|differ|discrepan|mismatch|receiv|deliver"),
                               ("recon", r"reconcil|opening|closing|balance"), ("edges", r"link|trace|chain|movement|refer"))
               if re.search(rx, ql)} or {"missing", "dup", "unmatched", "qty", "recon", "edges"}
        leads, lcites = _linkage_leads(lk, cards, question, allowed)
        qids = {transactions._key(m.group(0)) for m in cmp._IDENT.finditer(question.upper())}
        named = set(docs or [])
        if named and "edges" in sel:          # a trace: every document connected to the named ones by printed references
            grow = True
            while grow:
                before = len(named)
                for e in lk["edges"]:
                    if e["from_document"] in named or e["to_document"] in named:
                        named |= {e["from_document"], e["to_document"]}
                grow = len(named) > before
        inv = lambda *ds: not named or bool(named & set(ds))
        asked_rows = [x for x in lk["register_links"] if transactions._key(x["reference"]) in qids]
        lk = dict(lk, edges=[e for e in lk["edges"] if inv(e["from_document"], e["to_document"])
                             and ("edges" in sel or ("qty" in sel and e["quantity_differences"]))],
                  register_links=asked_rows or [
                      x for x in lk["register_links"] if inv(x["register"], x.get("document"))
                      and (("missing" in sel and x["status"] == "MISSING_SUPPORTING_DOCUMENT") or
                           ("qty" in sel and x["status"] in ("QUANTITY_DIFFERS", "UNIT_INCOMPATIBLE")) or "edges" in sel)],
                  referenced_but_absent=[x for x in lk["referenced_but_absent"] if inv(x["cited_by"]) and "missing" in sel],
                  duplicates=[x for x in lk["duplicates"] if "dup" in sel and inv(*[d.get("document") for d in x.get("documents") or []]
                                                                                  + [x.get("register")])],
                  unmatched=[x for x in lk["unmatched"] if inv(x["document"]) and "unmatched" in sel],
                  reconciliation=[x for x in lk["reconciliation"] if inv(x["register"]) and "recon" in sel])
        for e in lk["edges"]:
            lines.append("- %s (%s) -> %s (%s): prints its reference %s  [%s]%s" % (
                e["from_document"], e["from_kind"].lower(), e["to_document"], e["to_kind"].lower(), e["reference"], e["where"],
                "; " + "; ".join("%s quantity %s%s: %s" % (q["item"], q["status"].lower().replace("_", " "),
                                 " (difference %s)" % q["difference"] if q.get("difference") is not None else "",
                                 ", ".join("%s %s%s [%s]" % (v["document"], v["value"], " %s" % v["unit"] if v.get("unit") else "",
                                                             v["where"]) for v in q["values"]))
                                 for q in e["quantity_differences"]) if e["quantity_differences"] else
                ("" if e.get("quantities_compared") else " (different movements: quantities not compared%s)" % (
                    "; as printed: " + "; ".join("%s %s %s%s [%s]" % (
                        v["document"], v.get("item") or "", v["quantity"], " " + v["unit"] if v.get("unit") else "",
                        v.get("where") or "") for v in e["quantities_as_printed"])
                    if e.get("quantities_as_printed") else ""))))
        for x in lk["register_links"]:
            lines.append("- register %s row %s (%s, %s %s): %s%s  [%s]" % (
                x["register"], x["row"], x["reference"], x.get("item", ""), x.get("register_quantity") or x.get("quantity") or "",
                x["status"].lower().replace("_", " "), " vs %s in %s" % (x["document_quantity"], x["document"])
                if x.get("document_quantity") else "", x["where"]))
        for x in lk["referenced_but_absent"]:
            lines.append("- reference %s printed in %s has no document in %s  [%s]" % (
                x["reference"], x["cited_by"], "the selected documents" if allowed is not None else "the case", x["where"]))
        for x in lk["duplicates"]:
            lines.append("- %s: %s (%s)" % (x["status"].lower().replace("_", " "), x.get("reference"), ", ".join(
                d.get("document") or "row %s" % d.get("row") for d in (x.get("documents") or x.get("rows") or []))))
        for x in lk["unmatched"]:
            lines.append("- unmatched transaction: %s %s %s  [%s]" % (x["document"], x["kind"].lower(), x["reference"], x["where"]))
        for x in lk["reconciliation"]:
            lines.append("- %s / %s: opening %s + receipts %s - issues %s = %s vs closing %s (%s); documented receipts %s "
                         "(%s), documented issues %s (%s)" % (
                             x["register"], x["item"], x["opening"] or "not stated", x["receipts"] or "not stated",
                             x["issues"] or "not stated", x.get("expected_closing") or "not computed",
                             x["closing"] or "not stated", (x.get("closing_status") or "not checkable").lower().replace("_", " "),
                             x.get("documented_receipts") or "none",
                             (x.get("receipts_status") or "not checkable").lower().replace("_", " "),
                             x.get("documented_issues") or "none",
                             (x.get("issues_status") or "not checkable").lower().replace("_", " ")))
        bad = any(e["quantity_differences"] for e in lk["edges"]) or lk["duplicates"] or lk["unmatched"] or any(
            x["status"] in ("MISSING_SUPPORTING_DOCUMENT", "QUANTITY_DIFFERS", "UNIT_INCOMPATIBLE") for x in lk["register_links"])
        if not lines and not leads:
            return None
        lead = "\n".join(leads)
        return dict(status="CONFLICTING" if bad or lead.startswith("No") else "ANSWERED",
                    answer=(lead + "\n" if lead else "") + "Movement linkage (diagnostic; an edge needs a printed "
                    "reference, nothing is assumed linked):\n" + "\n".join(lines),
                    citations=lcites + [_cite(dict(document=e["from_document"], where=e["where"], text=e["reference"]))
                                        for e in lk["edges"]] +
                    [_cite(dict(document=x["register"], where=x["where"], row=x["row"], text=x["reference"]))
                     for x in lk["register_links"]],
                    family_reading="LINKAGE", authority=transactions.AUTHORITY,
                    **({"direct_answer": leads[0]} if leads else {}))
    return None


_RECEIPT_KINDS = {"GRN": "goods receipt", "GATE_PASS": "gate pass", "DELIVERY_CHALLAN": "delivery challan"}
_ORDER_KINDS = {"PURCHASE_ORDER": "purchase order", "INVOICE": "invoice"}
_SHORT_RX = re.compile(r"(?i)\bshort(?:age|fall)?\b(?!\s+circuit)|less received|not received|\bdeficit\b|short[\s-]+supplied")


def _linkage_leads(lk, cards, question, allowed):
    """qa 1.2 (IA-03): the direct answers a movement question asks for, each from printed references / quantities.
    A reference the question names that no in-scope document carries as its OWN reference is reported unsupported --
    a document carrying a similar reference (MIV-12 for MIV-13) is named and never substituted. 'Was every unit
    received?' is answered from an order document (PO / invoice) against a receipt document (GRN / gate pass /
    challan) that print a reference to each other; the passages recording a shortfall are cited as printed."""
    ql = question.lower()
    scope = "the selected documents" if allowed is not None else "this case"
    leads, cites = [], []
    own = {transactions._key(d["own_reference"]["value"]): d for d in lk["documents"]}
    for m in cmp._IDENT.finditer(question.upper()):
        k, shown = transactions._key(m.group(0)), m.group(0)
        rows = [x for x in lk["register_links"] if transactions._key(x["reference"]) == k]
        printed = [(d, r) for d in lk["documents"] for r in d["references"] if transactions._key(r["value"]) == k]
        by = ["register %s row %s [%s]" % (x["register"], x["row"], x["where"]) for x in rows] + \
             ["%s [%s]" % (d["document"], r["where"]) for d, r in printed]
        cites += [_cite(dict(document=x["register"], where=x["where"], row=x["row"], text=x["reference"])) for x in rows]
        if k in own:
            d = own[k]
            if re.search(r"\bsupport|\bevidence\b|\bback(?:s|ed|ing)? up\b", ql):
                leads.append("%s carries %s as its own reference [%s]%s." % (
                    d["document"], d["own_reference"]["value"], d["own_reference"]["where"],
                    "; it is printed as a reference by " + "; ".join(dict.fromkeys(by)) if by else ""))
                cites.append(_cite(dict(document=d["document"], where=d["own_reference"]["where"],
                                        text=d["own_reference"]["value"])))
            continue
        if not by:
            continue
        pre = (re.match(r"[A-Z]+", k) or [""])[0]
        near = [d for kk, d in own.items() if pre and kk.startswith(pre) and kk != k]
        leads.append("No document in %s carries %s as its own reference, so nothing there supports it; %s is printed by "
                     "%s.%s" % (scope, shown, shown, "; ".join(dict.fromkeys(by)), "".join(
                         " %s carries %s [%s], a different reference — it is not substituted for %s." % (
                             d["document"], d["own_reference"]["value"], d["own_reference"]["where"], shown) for d in near)))
        cites += [_cite(dict(document=d["document"], where=d["own_reference"]["where"], text=d["own_reference"]["value"]))
                  for d in near]
    if re.search(r"receiv|deliver|short|\bevery\b|\ball\b", ql):
        groups: Dict[tuple, list] = {}
        for e in lk["edges"]:
            kinds = {e["from_document"]: e["from_kind"], e["to_document"]: e["to_kind"]}
            for q in e["quantity_differences"]:
                if q["status"] != "DISCREPANCY":
                    continue
                rec = [v for v in q["values"] if kinds.get(v["document"]) in _RECEIPT_KINDS]
                order = [v for v in q["values"] if kinds.get(v["document"]) in _ORDER_KINDS]
                if len(rec) == 1 and len(order) == 1:
                    key = (q["item"], rec[0]["document"], str(rec[0]["value"]))
                    groups.setdefault(key, [rec[0], kinds[rec[0]["document"]], []])[2].append(
                        (order[0], kinds[order[0]["document"]]))
        parts = []
        for (item, _, _), (r, rk, orders) in groups.items():
            fewer = []
            for o, ok in orders:
                dr, do = dec(str(r["value"] or "")), dec(str(o["value"] or ""))
                if dr is not None and do is not None:
                    fewer.append(do - dr)
            unit = r.get("unit") or ""
            parts.append("%s (%s) records %s%s of %s [%s] against %s%s" % (
                r["document"], _RECEIPT_KINDS[rk], r["value"], " %s" % unit if unit else "", item, r["where"],
                " and ".join("%s%s in %s (%s) [%s]" % (o["value"], " %s" % (o.get("unit") or "") if o.get("unit") else "",
                                                     o["document"], _ORDER_KINDS[ok], o["where"]) for o, ok in orders),
                " — %s%s %s" % (abs(fewer[0]), " %s" % unit if unit else "", "fewer" if fewer[0] > 0 else "more")
                if fewer and len(set(fewer)) == 1 else ""))
            cites += [_cite(dict(document=r["document"], where=r["where"], text=str(r["value"])))] + [
                _cite(dict(document=o["document"], where=o["where"], text=str(o["value"]))) for o, _ in orders]
        if parts:
            leads.append(("No — not every unit is recorded as received: " if re.match(
                r"(?i)\s*(?:was|were|is|are|did|has|have)\b", question) else "Received quantities differ: ") +
                "; ".join(parts) + ".")
        shortfall = [p for c in cards for p in retrieve.passages(c) if p["kind"] in ("TEXT_LINE", "TABLE_ROW")
                     and _SHORT_RX.search(p["text"])]
        if shortfall and (parts or re.search(r"short", ql)):
            leads.append("The shortfall is recorded in %s." % "; ".join("%s: \"%s\" [%s]" % (
                p["document"], p["text"][:200], retrieve.where(p)) for p in shortfall[:6]))
            cites += [_cite(dict(p, where=retrieve.where(p))) for p in shortfall[:6]]
    return leads, cites


def _with_derived(result, docs, question, intent, res, allowed=None) -> Dict[str, Any]:
    """Derived readings beside the answer: a form's question | answer cell, an OCR-split date's normalised candidate, an
    identifier composed from two printed fragments, an OCR identifier's alternative candidate, and a warning when a cited
    scanned table does not reconcile with its own printed total. Never a replacement of what was read."""
    cards = _cards(result, docs)
    words = {stem(t) for t in retrieve.query_terms(question) if t not in _INTENT_WORDS}
    notes, cites = [], []
    if intent in ("DATE", "IDENTIFIER", "AMOUNT", "QUANTITY", "RETRIEVE") and words:
        for c in cards:
            frs = fam.form_readings(c)
            answered = {f["sources"][-1].get("where") for f in frs if f["kind"] == "FORM_ANSWER"
                        and {stem(t) for t in retrieve.tokens(f.get("label") or "")} & words}
            for f in frs:
                lab = {stem(t) for t in retrieve.tokens(f.get("label") or "")}
                src = f["sources"][-1]
                hit = (f["kind"] == "FORM_ANSWER" and len(lab & words) >= 1) or \
                      (f["kind"] == "COMPOSED_IDENTIFIER" and lab & words) or \
                      (f["kind"] == "NORMALISED_DATE" and intent == "DATE" and src.get("where") in answered) or                       (f["kind"] == "NORMALISED_DATE" and intent == "DATE" and any(
                          str(src.get("where")) == str(x.get("where")) or src.get("text", "")[:40] in str(res.get("answer"))
                          for x in res.get("citations") or [{}]))
                if not hit:
                    continue
                if f["kind"] == "FORM_ANSWER":
                    notes.append("- form answer to '%s': %s  [%s]" % (f["label"][:90], f["value"], src["where"]))
                else:
                    notes.append("- %s candidate (%s): %s — %s  [%s]" % (f["kind"].replace("_", " ").lower(), f["status"],
                                 f["value"], f.get("transformation", ""), "; ".join(x["where"] for x in f["sources"])))
                cites.append(dict(document=src.get("document"), where=src.get("where"), text=src.get("text"),
                                  kind=f["kind"], derived=f["kind"] != "FORM_ANSWER"))
    if intent in ("IDENTIFIER", "RETRIEVE", "LOCATE") or "POLICY" in families_of(question):
        cited = {c.get("document") for c in res.get("citations") or []}
        # qa 1.2 (IA-01): a candidate is read only from documents inside the explicit scope
        for x in fam.identifier_candidates(_cards(result, allowed)):
            if x["ocr_source"]["document"] in cited or (docs and x["ocr_source"]["document"] in docs):
                if words & {stem(t) for t in retrieve.tokens(x["ocr_source"]["text"])}:
                    notes.append("- OCR reading '%s' [%s] is %d character(s) from '%s' printed in %s [%s]: an ALTERNATIVE "
                                 "candidate for review; the OCR reading is not corrected" % (
                                     x["read_as"], x["ocr_source"]["where"], x["edit_distance"], x["candidate"],
                                     x["candidate_source"]["document"], x["candidate_source"]["where"]))
    for c in cards:
        name = (c.get("identification") or {}).get("name")
        if not any(x.get("document") == name for x in res.get("citations") or []):
            continue
        for chk in fam.ocr_consistency(c):
            if chk.get("status") == "DOES_NOT_RECONCILE":
                notes.append("- WARNING %s table %s does not reconcile: the rows read add up to %s but the printed total "
                             "reads %s (difference %s)%s. %s" % (name, chk["table_id"], chk["sum_of_rows"], chk["stated_total"], chk["difference"],
                                            "; malformed reading(s): " + ", ".join("%s '%s'" % (m["label"], m["read"])
                                                                                   for m in chk["malformed"]) if chk["malformed"] else "",
                                            chk["consequence"]))
    if not notes:
        return res
    out = dict(res, answer=(res.get("answer") or "") + "\nDerived readings and checks (candidates for review, never "
               "corrections):\n" + "\n".join(dict.fromkeys(notes)), citations=(res.get("citations") or []) + cites)
    if res.get("status") == "NOT_FOUND" and cites:
        out["status"] = "PARTIAL"
    return out


def _ocr_disclosure(res) -> Dict[str, Any]:
    """Every answer line citing an OCR-route passage says so where it cites it: an OCR transcription is unverified."""
    ans = res.get("answer") or ""
    for c in res.get("citations") or []:
        w = c.get("where")
        if w and "ocr" in str(c.get("route") or "").lower():
            ans = ans.replace("[%s]" % w, "[%s; OCR reading, unverified]" % w)
    return dict(res, answer=ans) if ans != res.get("answer") else res


_LABELISH = re.compile(r"^\s*(?:#+\s*)?[A-Za-z][A-Za-z .&/'()-]{2,40}?\s*:?\s*$")


def _values_below(result, hits) -> List[tuple]:
    """qa 1.1: a matching passage that is only a LABEL ('## Name of Insured', 'Insured Name:') and the text line printed
    directly below it on the same page -- the value of a form's label / value layout, shown as printed, never merged."""
    out = []
    by = {(c.get("identification") or {}).get("name"): c for c in result.get("cards") or []}
    for h in hits[:8]:
        if h.get("kind") != "TEXT_LINE" or not _LABELISH.match(h["text"]) or len(h["text"].split()) > 6:
            continue
        c = by.get(h.get("document"))
        nxt = [p for p in retrieve.passages(c) if p["kind"] == "TEXT_LINE" and p.get("page") == h.get("page")
               and p.get("sheet", "") == h.get("sheet", "") and isinstance(p.get("line"), int) and isinstance(h.get("line"), int)
               and h["line"] < p["line"] <= h["line"] + 2] if c else []
        if nxt and not re.match(r"^\s*#|.*:\s*$", nxt[0]["text"]):      # another heading / label is no value
            out.append((h, dict(nxt[0], where=retrieve.where(nxt[0]))))
    return out


# ── qa 1.2: one comparison rendering, extractive retrieval, premise check, compound questions ──────────────────────
def _root(t: Any) -> str:
    """A word's comparison root: plural stripped, its first six letters ('arrangements' / 'arranged' -> 'arrang');
    a number or an identifier as it is. Retrieval only -- never a value change."""
    t = str(t).lower()
    return stem(t)[:6] if t.isalpha() else t


def _roots(text: Any) -> set:
    return {_root(t) for t in retrieve.tokens(text)}


_DAYWORDS = {"day": "date", "days": "date", "dated": "date", "dates": "date"}


def _qroots(q: str) -> set:
    out = set()
    for t in retrieve.query_terms(q):
        out.add(_root(t))
        if t in _DAYWORDS:
            out.add(_DAYWORDS[t])
    return out


_MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
_TXT_DATE = re.compile(r"(?i)\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)"
                       r"[a-z]*\.?,?\s+(\d{4})\b|\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})"
                       r"(?:st|nd|rd|th)?,?\s+(\d{4})\b")


_DAY_MONTH = re.compile(r"(?i)\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)"
                        r"[a-z]*\b(?!\.?,?\s+\d{4})")


def _question_dates(q: str) -> Dict[str, str]:
    """{date as the question writes it: ISO date} -- numeric dates (day first) and written ones ('1 May 2026')."""
    import datetime
    out = {}
    for m in re.finditer(r"\b\d{1,2}[./-]\d{1,2}[./-]\d{2,4}\b", q):
        iso = cmp.parse_date(m.group(0))[0]
        if iso:
            out[m.group(0)] = iso
    for m in _TXT_DATE.finditer(q):
        d, mon, y = (m.group(1), m.group(2), m.group(3)) if m.group(1) else (m.group(5), m.group(4), m.group(6))
        try:
            iso = "%04d-%02d-%02d" % (int(y), _MONTHS[mon.lower()[:3]], int(d))
            datetime.date.fromisoformat(iso)
        except (ValueError, KeyError):
            continue
        out[m.group(0)] = iso
    return out


_YESNO = re.compile(r"(?i)^\s*(?:do|does|did|is|are|was|were|can|could|has|have|will|would)\b")
_SAME = re.compile(r"(?i)\bsame\b|\bagree|\bmatch|\bidentical|\bequal\b|\bconsistent|\bcorrespond")
_ARITH = re.compile(r"(?i)\bsubtract|\bdeduct|\bminus\b|\btake away|\badd(?:ed)? (?:to|together)|\bsum (?:of|up)|\bnet of")
_ITEMS_FIRST = re.compile(r"(?i)\bitems?\b|\blines?\b|quantit|\bqty\b|\brates?\b|\bextra\b|\badditional\b|charged|billed|"
                          r"\bprice|\beach\b")
_AGREE = ("EXACT_AGREEMENT", "NORMALIZED_AGREEMENT")


def _val(v: Any) -> str:
    v = (v or {}).get("value") if isinstance(v, dict) else v
    return str(v) if v not in (None, "") else "(not printed)"


def _named_item(code: Any, item: Any) -> str:
    desc = str((item or {}).get("value") or "")
    return " ".join(x for x in (str(code) if code and str(code) != desc else "", desc) if x) or "(unnamed row)"


def _signed(d: Any) -> str:
    d = str(d)
    return d if d.startswith("-") else "+" + d


def _item_line(m: Dict[str, Any], a: str, b: str):
    """One matched item row of two documents: each printed field unchanged / changed (a -> b, signed difference b - a) /
    not comparable (units). Returns (line, changed, citations)."""
    fs = {f["field"]: f for f in m["fields"]}
    ub = m.get("unit_basis") or {}
    parts, changed, cites = [], False, []
    for k in ("quantity", "rate", "amount", "line_total"):
        f = fs.get(k)
        if not f or len(f.get("values") or []) != 2:
            continue
        va, vb = [_val(x) for x in f["values"]]
        unit = (lambda u: " %s" % u if u else "") if k == "quantity" else (lambda u: "")
        st = f["status"]
        label = k.replace("_", " ")
        if st in _AGREE:
            parts.append("%s %s%s unchanged" % (label, va, unit(ub.get("a"))))
        elif st == "DISCREPANCY":
            changed = True
            parts.append("%s %s%s -> %s%s (%s)" % (label, va, unit(ub.get("a")), vb, unit(ub.get("b")),
                                                  _signed(f.get("difference")) if f.get("difference") else "differs"))
        elif st == "UNIT_INCOMPATIBLE":
            changed = True
            parts.append("%s %s %s vs %s %s — different units and no documented conversion: not compared" % (
                label, va, ub.get("a"), vb, ub.get("b")))
        elif st == "UNIT_BASIS_UNKNOWN":
            changed = True
            parts.append("%s %s%s vs %s%s — a unit is not printed on both rows: not compared" % (
                label, va, unit(ub.get("a")), vb, unit(ub.get("b"))))
        elif st == "MISSING":
            changed = True
            parts.append("%s printed only in %s (%s)" % (label, a if va != "(not printed)" else b,
                                                         va if va != "(not printed)" else vb))
        cites += [x for x in f["values"] if isinstance(x, dict) and x.get("where")]
    name = _named_item(m.get("item_code_a"), m.get("item_a"))
    if m.get("item_code_b") != m.get("item_code_a") or _val(m.get("item_b")) != _val(m.get("item_a")):
        nb = _named_item(m.get("item_code_b"), m.get("item_b"))
        if nb != name:
            name += " / %s" % nb
    basis = "" if m.get("match") == "EXACT" else " (rows paired by description, %s)" % str(
        m.get("confidence") or m.get("match") or "").lower()
    where = "; ".join(dict.fromkeys(str(x.get("where")) for x in (m.get("item_a") or {}, m.get("item_b") or {})
                                    if isinstance(x, dict) and x.get("where")))
    text = "- %s%s: %s%s" % (name, basis, ("; ".join(parts) if changed else "unchanged (%s)" % ", ".join(
        p.replace(" unchanged", "") for p in parts)) if parts else "no comparable figure printed",
        "  [%s]" % where if where else "")
    return text, changed, cites + [x for x in (m.get("item_a"), m.get("item_b")) if isinstance(x, dict) and x.get("where")]


_UNMATCHED = {"NOT_FOUND": "NOT FOUND in %s: no counterpart row, and its description is not printed there",
              "PRESENT_IN_TEXT_NOT_IN_ANY_TABLE": "no counterpart table row in %s (it is printed in its text)",
              "AMBIGUOUS_DUPLICATE_DESCRIPTION": "a row of the same description in %s is already paired: the "
                                                 "correspondence is AMBIGUOUS"}


def _unmatched_line(u: Dict[str, Any], src: str) -> str:
    rv = u.get("row_values") or {}
    vals = []
    for k in ("quantity", "rate", "amount", "line_total"):
        v = (rv.get(k) or {}).get("value")
        if v not in (None, ""):
            vals.append("%s %s%s" % (k.replace("_", " "), v, " %s" % rv["uom"]["value"]
                                     if k == "quantity" and (rv.get("uom") or {}).get("value") else ""))
    item = u.get("item") or {}
    return "- Only in %s (%s): %s%s%s  [%s]" % (
        src, _UNMATCHED.get(u["status"], "no counterpart in %s") % u.get("other_document"),
        _named_item((rv.get("item_code") or {}).get("value"), item), " — " + ", ".join(vals) if vals else "",
        "; printed in %s text at %s" % (u.get("other_document"), u["found_at"][0]["where"]) if u.get("found_at") else "",
        item.get("where"))


def _field_groups(rows: List[Dict[str, Any]]):
    """Fields stating the same values in the same documents are ONE line (a grand total, an unlabelled total and the
    printed total are one figure, not three findings)."""
    groups: Dict[tuple, List[Dict[str, Any]]] = {}
    for f in rows:
        key = (f["status"] in _AGREE, tuple((v.get("document"), str(v.get("value"))) for v in f["values"]))
        groups.setdefault(key, []).append(f)
    return list(groups.values())


def _compare_answer(result, r: Dict[str, Any], intent: str, q: str, use) -> Dict[str, Any]:
    """qa 1.2 (IA-04 / IA-05): the comparison as an answer -- every compared item with every printed field (unchanged /
    changed with its signed difference / not comparable), items only one document prints with their own printed values,
    fields grouped, missing fields named; a yes / no question about agreement or about subtracting two quantities is
    answered first from the same rows. Arithmetic is diagnostic only."""
    qr = _qroots(q)
    rows = r["contradictions"] if intent == "CONTRADICT" else r["fields"]
    lines_f, lines_i, cites, bad = [], [], [], False
    agreed = []
    groups = sorted(_field_groups(rows), key=lambda g: (not any(_roots(f["field"].replace("_", " ")) & qr for f in g),
                                                        g[0]["field"]))
    for g in groups:
        f = g[0]
        label = " / ".join(dict.fromkeys(x["field"].replace("_", " ") for x in g))
        if f["status"] in _AGREE:
            agreed.append("%s (%s)" % (label, _val(f["values"][0])))
        else:
            bad = bad or f["status"] in ("DISCREPANCY", "UNIT_INCOMPATIBLE")
            lines_f.append("- %s: %s — %s%s" % (label, f["status"].replace("_", " ").lower(), "; ".join(
                "%s = %s [%s]" % (v.get("document"), _val(v), v.get("where")) for v in f["values"]),
                " (difference %s%s)" % (f["difference"], " = %s" % f["calculation"] if f.get("calculation") else "")
                if f.get("difference") else ""))
        cites += [v for x in g for v in x["values"] if isinstance(v, dict)]
    if agreed:
        lines_f.append("- agree: %s" % ", ".join(agreed))
    for x in r.get("missing") or []:
        lines_f.append("- %s: stated only in %s (%s); not stated in %s" % (
            x["field"].replace("_", " "), ", ".join(x["stated_in"]), "; ".join(
                "%s [%s]" % (_val(v), v.get("where")) for v in x.get("values") or []), ", ".join(x["not_stated_in"])))
    for ic in r["items"]:
        a, b = ic["document_a"], ic["document_b"]
        block, changed_any = [], False
        for m in ic["matched"]:
            text, changed, cc = _item_line(m, a, b)
            block.append(text)
            changed_any = changed_any or changed
            cites += cc
            bad = bad or any(fd["status"] in ("DISCREPANCY", "UNIT_INCOMPATIBLE") for fd in m["fields"])
        for side in ("unmatched_b", "unmatched_a"):
            for u in ic[side]:
                block.append(_unmatched_line(u, b if side == "unmatched_b" else a))
                cites.append(u.get("item") or {})
                bad = bad or u["status"] == "NOT_FOUND"
        for x in ic["ambiguous"]:
            block.append("- %s — AMBIGUOUS correspondence: %s (no row is paired)" % (
                _val(x.get("item")), ", ".join(_val(y) for y in x.get("candidates") or [])))
        if block:
            lines_i.append("Items (%s -> %s; a difference is %s minus %s):" % (a, b, b, a))
            lines_i += block
    lines_w = []
    for w in r.get("within_document") or []:
        for row in w["rows"]:
            if row["status"] == "DISCREPANCY":
                lines_w.append("- %s, %s: %s" % (w["document"], row["parameter"], "; ".join(
                    "%s = %s [%s]" % (v["column"], v["value"], v["where"]) for v in row["values"])))
    if intent == "COMPARE" and r.get("shared_identifiers"):
        lines_w.append("- identifiers printed in more than one document: " + "; ".join(
            "%s (%s)" % (k, ", ".join(x["where"] for x in v[:4])) for k, v in list(r["shared_identifiers"].items())[:10]))
    lead = None
    if _ARITH.search(q):
        inc = [(ic, m, f) for ic in r["items"] for m in ic["matched"] for f in m["fields"]
               if f["field"] == "quantity" and f["status"] in ("UNIT_INCOMPATIBLE", "UNIT_BASIS_UNKNOWN")
               and (_roots(_val(m.get("item_a"))) | _roots(_val(m.get("item_b")))) & qr]
        if inc:
            ic, m, f = inc[0]
            ub = m.get("unit_basis") or {}
            lead = ("No — the two quantities are not on one documented unit basis: %s = %s%s [%s]; %s = %s%s [%s]. %s, "
                    "so they are not subtracted and no difference is computed." % (
                        ic["document_a"], _val(f["values"][0]), " %s" % ub["a"] if ub.get("a") else "",
                        f["values"][0].get("where"), ic["document_b"], _val(f["values"][1]),
                        " %s" % ub["b"] if ub.get("b") else "", f["values"][1].get("where"),
                        "No conversion between %s and %s is documented in the compared documents" % (ub.get("a"), ub.get("b"))
                        if f["status"] == "UNIT_INCOMPATIBLE" else "A unit is not printed on both rows"))
    elif _YESNO.search(q) and _SAME.search(q):
        rel = [f for f in rows if _roots(f["field"].replace("_", " ")) & qr]
        diff = [f for f in rel if f["status"] not in _AGREE]
        if diff:
            lead = "No — the documents state different %s: %s." % (" / ".join(dict.fromkeys(
                f["field"].replace("_", " ") for f in diff)), "; ".join("%s = %s [%s]" % (
                    v.get("document"), _val(v), v.get("where")) for v in diff[0]["values"]))
        elif rel:
            lead = "Yes — the documents state the same %s: %s." % (rel[0]["field"].replace("_", " "), "; ".join(
                "%s = %s [%s]" % (v.get("document"), _val(v), v.get("where")) for v in rel[0]["values"]))
    body = (lines_i + lines_f if _ITEMS_FIRST.search(q) else lines_f + lines_i) + lines_w
    if not body and not lead:
        return dict(status="ANSWERED", answer="No %s was found between %s in the compared readings." % (
            "contradiction" if intent == "CONTRADICT" else "comparable field", ", ".join(r["documents"])) + (
            " " + _absence(result, use, "Anything")["answer"].split(" This is ")[-1] if _not_read(result, use) else ""),
            citations=[], comparison=r)
    return dict(status="CONFLICTING" if bad or (lead or "").startswith("No") else "ANSWERED",
                answer=(lead + "\n" if lead else "") + ("Compared: %s.\n" % ", ".join(r["documents"])) + "\n".join(body),
                citations=[_cite(v) for v in cites if v.get("document") and v.get("where")][:200], comparison=r,
                authority=cmp.AUTHORITY, **({"direct_answer": lead} if lead else {}))


# ── extractive retrieval (IA-05) ─────────────────────────────────────────────────────────────────────────────────
_FRAME = frozenset(retrieve.tokens(
    "detail details information info particulars printed print state stated states say says said mention mentioned "
    "required require requires need needs needed according record records recorded shown write written describe "
    "described claim case file files document documents page sheet line row entry exactly exact give tell retrieve "
    "passage passages containing contains contain show list quote quoted read extract text wording explain wrote "
    "write writes occurrence occurrences every source sources identify identifies identified attribute "
    # qa 1.2: relational verbs frame a question ('which condition concerns disposing ...'); they are not its subject
    "concern concerns concerning concerned relate relates related relating regard regards regarding pertain "
    "pertains pertaining refer refers referring deal deals dealing"))
_DOC_NOUNS = frozenset(retrieve.tokens(
    "report reports quotation quotations quote quotes estimate estimates invoice invoices bill bills statement letter "
    "mail email form certificate schedule policy export register workbook spreadsheet copy voucher challan note"))
_COLOURS = (r"red|orange|yellow|green|blue|indigo|violet|purple|pink|brown|black|white|grey|gray|silver|golden|gold|"
            r"maroon|saffron|beige|cream|cyan|magenta|navy|olive|turquoise|crimson|khaki")
_NUM_UNIT = re.compile(r"\d[\d,]*(?:\.\d+)?\s*(?:[A-Za-z%°]|sq\b)")
_ATTRS = {"colour": re.compile(r"(?i)\b(?:%s)(?:ish)?\b" % _COLOURS),
          "date": re.compile(r"\b\d{1,2}\s?[./-]\s?\d{1,2}\s?[./-]\s?\d{2,4}\b|\b\d{1,2}\s+[A-Z][a-z]{2,8}\s+\d{4}\b"),
          "time": re.compile(r"\b\d{1,2}[:.]\d{2}\b|\b\d{3,4}\s*(?:hrs|hours)\b"),
          "duration": re.compile(r"(?i)\b\d+(?:\.\d+)?\s*(?:days?|weeks?|months?|years?|hours?|hrs?)\b"),
          "measure": _NUM_UNIT}
_ATTR_WORDS = {"colour": "colour", "color": "colour", "colours": "colour", "date": "date", "day": "date", "time": "time",
               "validity": "duration", "period": "duration", "duration": "duration", "tenure": "duration",
               "size": "measure", "length": "measure", "width": "measure", "height": "measure", "depth": "measure",
               "diameter": "measure", "weight": "measure", "capacity": "measure", "voltage": "measure",
               "current": "measure", "power": "measure", "rating": "measure", "temperature": "measure",
               "pressure": "measure", "speed": "measure", "area": "measure", "volume": "measure"}
_ABBREV = frozenset("no nos rs mr mrs ms dr st sr jr co ltd pvt inc vs viz etc approx fig sq m/s w.e.f".split())


def split_clauses(text: str, commas: bool = False) -> List[str]:
    """qa 1.2: abbreviation-safe clauses -- a sentence ends at '.', '!', '?' before a capital or a digit unless the word
    before the point is an abbreviation ('22 Nos. modules', 'Rs. 25,000', 'M/s. Zorvex') or an initial; ';' always
    ends a clause; with `commas`, ', ' before a lower-case word does too."""
    out, start = [], 0
    for m in re.finditer(r"[.;!?](?=\s)", text or ""):
        end = m.end()
        if m.group(0) != ";":
            prev = re.search(r"([A-Za-z/.]+)[.!?]$", text[start:end])
            word = (prev.group(1) if prev else "").lower().rstrip(".")
            nxt = text[end:].lstrip()[:1]
            if word in _ABBREV or len(word) == 1 or (nxt and not (nxt.isupper() or nxt.isdigit())):
                continue
        out.append(text[start:end])
        start = end
    out.append((text or "")[start:])
    if commas:
        out = [y for x in out for y in re.split(r",\s+(?=[a-z])", x)]
    return [x.strip() for x in out if x and x.strip()]


def _as_written(q: str, w: str) -> str:
    """A search term as the question spells it ('FINALPASSAGE', not the token 'finalpassage')."""
    m = re.search(r"(?i)(?<![\w-])%s(?![\w-])" % re.escape(w), q)
    return m.group(0) if m else w


def _kind_words(result) -> set:
    return {t for c in result.get("cards") or [] for t in retrieve.tokens(
        str((c.get("classification") or {}).get("primary") or "").replace("_", " ")) if len(t) > 2} | _DOC_NOUNS


def _subject(result, q: str, terms: List[str]):
    """(subject terms, attribute kinds) of a free question: frame words ('detail', 'stated'), generic label words and
    words naming a document ('quotation', 'report') are not what is asked about; an attribute word ('colour',
    'validity') is satisfied by a value of its kind."""
    kinds = _kind_words(result)
    names = {t for c in result.get("cards") or [] for t in retrieve.tokens(
        str((c.get("identification") or {}).get("name") or "")) if t.isalpha()}
    subj, attrs = [], []
    for w in terms:
        if w in _ATTR_WORDS:
            attrs.append((w, _ATTR_WORDS[w]))
        elif not (w in _FRAME or stem(w) in _GENERIC_LABEL or w in kinds or stem(w) in kinds or (w.isdigit() and len(w) < 5)
                  or len(w) < 3):
            subj.append(w)
    # a word that is part of a document's own name ('the OEM report' -> oem_report.docx) names the document, not what
    # is asked about -- unless nothing else is asked
    bare = [w for w in subj if w not in names]
    return list(dict.fromkeys(bare or subj)), attrs


_BARE_LABEL = re.compile(r"^\s*(?:#+.*|[^.!?:]{2,60}:\s*)$")
_LABEL_JOINERS = {"of", "and", "the", "&", "/", "-", "no", "no."}


def _bare_label(cl: str) -> bool:
    """A heading / label with no value ('## Name of Insured', 'Remarks:', 'Equipment Details') -- never a sentence
    ('The seal is violet.')."""
    s = cl.strip()
    if _BARE_LABEL.match(s):
        return True
    words = s.split()
    return not re.search(r"[.!?]$", s) and len(words) <= 4 and all(
        w[:1].isupper() or w.lower() in _LABEL_JOINERS for w in words)


def _clause_answer(hits, subj, attrs):
    """The clause of a retrieved passage that carries EVERY subject term (by root) and a value for every attribute
    asked -- quoted verbatim with its passage's place; None when no single clause does (the passages are then shown as
    context, never as an answer). A bare label ('## Name of Insured') answers nothing."""
    want = {_root(w) for w in subj}
    if not want and not attrs:
        return None
    for h in hits:
        clauses = [h["text"]] if h.get("kind") == "TABLE_ROW" else split_clauses(h["text"], commas=True)
        for cl in clauses:
            if _bare_label(cl):
                continue
            cr = _roots(cl)
            if want - cr:
                continue
            if all(_ATTRS[k].search(cl) or (_root(w) in cr and re.search(r"\d|[:=]\s*\S", cl)) for w, k in attrs):
                return cl.strip(), h
    return None


def _absent_modifier(result, scope, q: str, subj: List[str]):
    """qa 1.2 (IA-05): a specific word the question puts directly before another subject word ('saffron crane') that
    no readable passage of the scope carries, while the other word is carried -- the documents do not record that
    thing; passages about the other word are context, not an answer. (absent, present) or None."""
    if len(subj) < 2:
        return None
    hay = set()
    for c in _cards(result, scope):
        for p in retrieve.passages(c):
            hay |= _roots(p["text"])
    absent = [w for w in subj if w.isalpha() and _root(w) not in hay]
    present = [w for w in subj if _root(w) in hay]
    for a in absent:
        for p in present:
            # a modifier stands before a NOUN; a word before a gerund is a verb taking it as object ('... disposing')
            if p.lower().endswith("ing"):
                continue
            if re.search(r"(?i)\b%s\s+%s" % (re.escape(a), re.escape(p)), q):
                return a, p
    return None


def _retrieve_answer(result, scope, q: str, t: Dict[str, Any], ev) -> Dict[str, Any]:
    cards = result.get("cards") or []
    query = t["phrase"] or " ".join(t["terms"]) or q
    # qa 1.2: a one- or two-digit number alone is no search term ('9' found row 'TRN-9'); the premise check reads it
    sterms = [w for w in expand(retrieve.query_terms(query)) if not (w.isdigit() and len(w) <= 2)]
    s = retrieve.search(cards, " ".join(sterms) or query, documents=scope, k=8, evidence_facts=ev, phrase=t["phrase"])
    top = max([h["score"] for h in s["hits"]] or [0])
    # qa 1.2 (IA-05): relevance RELATIVE to the best passage -- a small case scores every passage low ('The seal is
    # violet.' scored below the old absolute 1.0 and was reported not found)
    hits = [h for h in s["hits"] if h["score"] > 0 and h["score"] >= min(1.0, 0.35 * top)]   # never stricter than 1.0
    spec = {stem(w) for w in expand(t["terms"])} - _GENERIC_LABEL
    if spec and not t["phrase"]:
        # qa 1.1: a passage sharing only a generic word ('name', 'date', 'no') with the question is not relevant
        hits = [h for h in hits if spec & {stem(x) for x in retrieve.tokens(h["text"])}]
    subj, attrs = _subject(result, q, t["terms"])
    gap = None if t["phrase"] else _absent_modifier(result, scope, q, subj)
    if gap:
        ctx = [h for h in hits if _root(gap[1]) in _roots(h["text"])][:4]
        res = dict(status="NOT_FOUND", answer="No readable passage of %s mentions '%s'%s. %s" % (
            "the selected documents" if scope else "the case", gap[0], " together with '%s'" % gap[1],
            ("Passages that mention '%s' are shown for context only; they do not answer the question:\n" % gap[1]
             + "\n".join("- \"%s\"  [%s]" % (h["text"][:220], h["where"]) for h in ctx)) if ctx else ""),
            citations=[_cite(h) for h in ctx], absent_terms=[gap[0]])
        nr = _not_read(result, scope)
        if nr:
            res["answer"] += "\nThis is not conclusive: %s could not be read completely." % ", ".join(x["document"] for x in nr)
            res["unread_documents"] = nr
        return res
    fld = _field_answer(result, scope, t["terms"]) if not t["phrase"] else None
    found = _clause_answer(hits, subj, attrs) if hits else None
    # qa 1.2 (IA-05): a labelled field answers only when its label names what is asked -- 'quotation number' does not
    # answer 'what crane arrangements does the quotation require?'; the clause that carries the subject does
    if fld and found and subj and not ({_root(w) for w in subj} & _roots(" ".join(fld.get("labels") or []))):
        fld = None
    if fld:
        return dict(fld, answer=fld["answer"] + ("\n" + "Related original passages:" + "\n" + "\n".join(
            "- \"%s\"  [%s]" % (h["text"][:200], h["where"]) for h in hits[:4]) if hits else ""),
            citations=fld["citations"] + [_cite(h) for h in hits[:4]])
    if not hits:
        return _absence(result, scope, "content matching '%s'" % (" ".join(subj) or query))
    if found:
        cl, h = found
        others = [x for x in hits if x is not h and {_root(w) for w in subj} & _roots(x["text"])]
        res = dict(status="ANSWERED", answer="\"%s\"  [%s]\n(quoted from the passage: \"%s\")" % (cl, h["where"], h["text"][:300])
                   + ("\nOther passages that mention it:\n" + "\n".join("- \"%s\"  [%s]" % (x["text"][:200], x["where"])
                                                                       for x in others)[:1200] if others else ""),
                   citations=[_cite(h)] + [_cite(x) for x in others],
                   extractive_answer=dict(clause=cl, where=h["where"], basis="every subject term of the question in one "
                                          "clause of the cited passage (an extract, not an interpretation)"))
        return res
    else:
        res = dict(status="PARTIAL", answer="The most relevant original passages (as extracted; read in context — no "
                   "single passage states the whole answer, no conclusion is drawn from them):\n" + "\n".join(
                       "- \"%s\"  [%s]" % (h["text"][:220], h["where"]) for h in hits), citations=[_cite(h) for h in hits])
    below = _values_below(result, hits)
    if below:
        res["answer"] += ("\nPrinted on the line below a matching label (a form's label / value layout; read it on "
                          "the page):\n" + "\n".join("- \"%s\" -> \"%s\"  [%s]" % (h["text"][:80], n["text"][:160],
                                                                                 n["where"]) for h, n in below))
        res["citations"] += [_cite(n) for _, n in below]
    return res


# ── premise check (IA-10) ────────────────────────────────────────────────────────────────────────────────────────
_PQ_NUM = re.compile(r"(?<![\w/.:,-])(\d[\d,]*(?:\.\d+)?)(?![\w/:-]|[.,]\d)")
_UNIT_WORD = re.compile(r"(?i)^\s*(km|kms|m|mm|cm|kg|kgs|g|mt|t|tonnes?|kw|kwh|mw|mwh|kva|kv|v|a|amps?|hp|nos?|bags?|"
                        r"sets?|pcs|pieces|units?|trips?|litres?|liters?|l|sq\s*m|sqm|sqft|ft|days?|hrs?|hours?|"
                        r"rs|inr|%)(?![A-Za-z])")
_PARTICIPLE = re.compile(r"(?i)^(?:\w+(?:ed|en)|stolen|lost|burnt|burned|broken|torn|missing|damaged|new|old|extra|"
                         r"additional|more|other|total|whole|full|half|such|same|different|separate|original|"
                         r"replacement|current|actual)$")
_STRUCT = frozenset("line lines row rows item items entry entries figure figures value values amount amounts number "
                    "numbers total totals page pages column columns cell cells document documents".split())
_PQ_STOP = frozenset(retrieve._STOP | {"not", "no", "nor", "but", "then", "than", "per", "only", "also", "were", "was"})


def _head_noun(question: str, end: int) -> Optional[str]:
    """The noun a figure counts: the last word of the noun phrase after it, skipping participles and adjectives
    ('24 stolen modules' -> 'modules', '9 current transformers' -> 'transformers'); a structural word is no head."""
    words = re.findall(r"[A-Za-z][A-Za-z-]*", question[end:])[:4]
    head = None
    for w in words:
        lw = w.lower()
        if lw in _PQ_STOP:
            break
        if lw in _STRUCT or _PARTICIPLE.match(lw):
            continue
        head = lw
    return stem(head) if head and len(head) > 2 else None


def _premise_check(result, docs, question, res) -> Dict[str, Any]:
    """qa 1.2 (IA-10): every figure and date the QUESTION asserts is checked against the readable passages of the
    scope -- a date as a date (written or numeric), a figure with its unit next to it or near the noun it counts (on
    either side), including single digits; a figure inside an identifier ('TRN-9', 'INV-07') is no figure. A premise
    no passage states is named with what the documents DO state for that noun -- the answer never adopts it."""
    qd = _question_dates(question)
    blank = question
    for k in qd:
        blank = blank.replace(k, " " * len(k))
    claims = []          # (as written, kind, value, unit, noun)
    for k, iso in qd.items():
        claims.append((k, "DATE", iso, None, None))
    for m in list(_DAY_MONTH.finditer(blank)):
        claims.append((m.group(0), "DAY_MONTH", "-%02d-%02d" % (_MONTHS[m.group(2).lower()[:3]], int(m.group(1))),
                       None, None))
        blank = blank.replace(m.group(0), " " * len(m.group(0)))
    for m in _PQ_NUM.finditer(blank):
        v = m.group(1).replace(",", "")
        if re.fullmatch(r"(?:19|20)\d\d", v) and not _UNIT_WORD.match(blank[m.end():]):
            claims.append((m.group(1), "YEAR", v, None, None))
            continue
        um = _UNIT_WORD.match(blank[m.end():])
        # qa 1.2: '250 bags of cement' counts cement (shown by its noun after 'of'); '250 bags' counts bags
        of = re.match(r"(?i)\s+of\s+(?:the\s+)?([A-Za-z][A-Za-z-]{2,})", blank[m.end() + um.end():]) if um else None
        claims.append((m.group(1), "NUMBER", v, um.group(1).lower() if um else None,
                       (of.group(1).lower() if of else stem(um.group(1).lower())) if um else _head_noun(blank, m.end())))
    if not claims:
        return res
    ps = [p for c in _cards(result, docs) for p in retrieve.passages(c)]
    hay = " ".join(p["text"] for p in ps)
    flat = " " + re.sub(r"(?<=\d),(?=\d)", "", re.sub(r"\s+", " ", hay)) + " "
    hay_dates = {cmp.parse_date(m.group(0))[0] for m in re.finditer(r"\b\d{1,2}[./-]\d{1,2}[./-]\d{2,4}\b", hay)}
    hay_dates |= set(_question_dates(hay).values())
    missing, shown = [], []
    for asw, kind, v, unit, noun in claims:
        if kind == "DATE":
            ok = v in hay_dates
        elif kind == "DAY_MONTH":
            ok = any(str(d or "").endswith(v) for d in hay_dates)
        elif kind == "YEAR":
            ok = v in flat
        else:
            num = r"(?<![\w.:/-])%s(?:\.0+)?(?![\w:/-]|\.\d)" % re.escape(v)
            if unit:        # the unit decides the match; the noun only selects what is shown
                u = unit if unit == "%" else (unit[:-1] if unit.endswith("s") and len(unit) > 2 else unit)
                rx = num + r"\W{0,5}%s%s(?![A-Za-z])" % (re.escape(u), "" if u == "%" else "s?")
            elif noun:
                rx = r"%s\W+(?:[\w.]+\W+){0,4}?%s|%s\w*\W+(?:[\w.]+\W+){0,5}?%s" % (
                    num, re.escape(noun[:6]), re.escape(noun[:6]), num)
            else:
                rx = num
            ok = re.search(rx, flat, re.I) is not None
        if not ok:
            missing.append(asw)
            if noun and len(noun) > 2:
                shown += [p for p in ps if noun[:6] in p["text"].lower() and p not in shown][:4]
    if not missing:
        return res
    note = ("Premise check: the question states %s, which no readable passage of %s states. The answer does not adopt "
            "it." % (", ".join("'%s'" % v for v in missing), "the selected documents" if docs else "the case"))
    if shown:
        note += " What the documents state for it:\n" + "\n".join(
            "- \"%s\"  [%s]" % (p["text"][:200], retrieve.where(p)) for p in shown[:6])
    out = dict(res, answer=note + "\n" + (res.get("answer") or ""), premise_not_found=missing,
               citations=(res.get("citations") or []) + [_cite(dict(p, where=retrieve.where(p))) for p in shown[:6]])
    return out


# ── compound questions (IA-05) ───────────────────────────────────────────────────────────────────────────────────
_INTERROG = r"(?:what|which|who|whom|whose|when|where|how|why|is|are|was|were|does|do|did|can|could|has|have)\b"
_SPLIT = re.compile(r"(?i)(?:\?|;)\s+(?=%s)|,?\s+and\s+(?:also\s+)?(?=%s)" % (_INTERROG, _INTERROG))
_ANAPHOR = re.compile(r"(?i)\b(?:it|its|they|them|their|those|these|both|that one|this one|the same)\b")
_NP_AND = re.compile(r"(?i)^((?:what|which|who)\s+(?:is|are|was|were)\s+)(.+?)\s+and\s+((?:its|their)\s+\S.*)$")


def split_question(q: str) -> List[str]:
    """A question asking two different things ('What is the invoice total and when was the FIR registered?') is split
    at a sentence end or at 'and' before a question word -- only when each part is a question of its own (no part leans
    on another through 'it' / 'they' / 'both') and the parts route to different readings. Otherwise it stays whole."""
    parts = [p.strip(" ,;?") for p in _SPLIT.split(q) if p and p.strip(" ,;?")]
    if len(parts) < 2:
        # qa 1.2: 'What is the A and its B?' asks two attributes of one subject: 'What is the A?' + 'What is its B?'
        m = _NP_AND.match(q.strip().rstrip("?").strip())
        if m and len(m.group(2).split()) >= 2 and not re.search(r"(?i)\bbetween\b", m.group(2)):
            return [m.group(1) + m.group(2) + "?", m.group(1) + m.group(3) + "?"]
        return [q]
    if any(len(p.split()) < 3 for p in parts) or any(_ANAPHOR.search(p) for p in parts[1:]):
        return [q]
    routes = {(intent_of(p), tuple(families_of(p))) for p in parts}
    return [p + "?" for p in parts] if len(routes) > 1 else [q]


def _compound(result, q, parts, documents, context, base) -> Dict[str, Any]:
    subs = []
    for i, p in enumerate(parts):
        # a part leaning on the first ('its validity') reads the documents the first part read
        use = (subs[0].get("documents") or documents) if i and _ANAPHOR.search(p) else documents
        subs.append(answer(result, p, documents=use, context=context, _split=False))
    st = [s["status"] for s in subs]
    status = ("ANSWERED" if all(x == "ANSWERED" for x in st) else "NOT_FOUND" if all(x == "NOT_FOUND" for x in st)
              else "CONFLICTING" if "CONFLICTING" in st else "PARTIAL")
    docs = list(dict.fromkeys(d for s in subs for d in s.get("documents") or []))
    return dict(base, status=status, answer="The question asks %d things; each is answered from the same documents:\n\n"
                % len(parts) + "\n\n".join("Part %d — %s\n%s" % (i + 1, p, s["answer"])
                                           for i, (p, s) in enumerate(zip(parts, subs))),
                citations=[c for s in subs for c in s.get("citations") or []], compound=True,
                parts=[dict(question=p, status=s["status"], intent=s["intent"], family=s.get("family"),
                            documents=s.get("documents")) for p, s in zip(parts, subs)],
                intent="COMPOUND", family=None, families=[], documents=docs,
                followed_context=any(s.get("followed_context") for s in subs),
                context=dict(documents=docs, terms=[], phrase="", intent=subs[-1]["intent"]))
