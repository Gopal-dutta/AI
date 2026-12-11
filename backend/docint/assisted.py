"""Model-assisted, evidence-grounded question answering for the universal analyser (final functional closure).

The deterministic answer (`qa.answer`) is ALWAYS computed first and is never replaced by model text. A model is asked
only when (a) the caller requests it AND (b) it is enabled -- an injected `call` (tests, a user-authorised live runner)
or `DOCINT_ASSISTED_QA_ENABLED=true` with the project's existing router (`call_with_completion`, the one entry point,
inside a `case_scope`, ledgered and budget-guarded as every other call). Default: OFF -- no provider call is made and
the answer says so (`assisted.invoked = false`); a model is never pretended.

The model sees ONLY a numbered evidence pack: the deterministic answer's cited passages and the top retrieved original
passages of the question's OWN scope, each with its exact locator. A question the deterministic answer refuses for its
scope (a document outside the explicit selection, a removed document) or one with no evidence makes no call.

assisted 1.1 (IA-02) -- CONSTRAINED EXTRACTIVE validation. The model's job is to SELECT the evidence clauses that answer
the question; what is printed is the source's own clause, quoted verbatim by code, with its place, its document version
and an OCR qualifier where the source is an OCR transcription -- never the model's prose. A statement is ACCEPTED only
when every cited id exists in the pack and its wording passes every check against the clause it rests on:
  * no claim / admissibility / liability / settlement / payment conclusion (financial authority, paraphrased too);
  * every figure, date and identifier is a WHOLE token of the cited evidence ('100' is not '1100');
  * a figure's unit is the unit the evidence prints beside it ('1250 MW' is not '1250 kWh');
  * the words around a figure sit in the same evidence clause as the figure ('rated voltage 1250' when 1250 is the
    generation reading);
  * the polarity is the clause's ('covers' against 'does not cover' is a reversal);
  * an attribution, hedge or condition the clause carries ('reported', 'unverified', 'where opted') is kept, and an OCR
    transcription is never stated with certainty ('exactly 720');
  * an actor the statement attributes it to, a cause it gives and a universal quantifier it adds ('all') are printed
    in the evidence;
  * every content word of the statement is printed in the cited evidence (a constrained paraphrase);
  * a supplied `quote` is copied verbatim from a cited evidence item.
These are LEXICAL checks over the cited text. They narrow what can pass to near-verbatim restatements of one clause;
they are not semantic entailment and do not prove meaning -- which is why only the quoted source clause is printed and
a statement failing any check is reported, never shown as an answer. Nothing a model writes becomes a fact, a value or
a status above the deterministic answer's.
"""
from __future__ import annotations

import json
import os
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Dict, List, Optional

from backend.docint import qa, retrieve

ASSISTED_VERSION = "docint-assisted-qa-1.1"
ENABLED_ENV = "DOCINT_ASSISTED_QA_ENABLED"
MODE = "MODEL_ASSISTED_EVIDENCE_QA"
_STATUS = {"ANSWERED", "PARTIAL", "NOT_IN_EVIDENCE", "CONFLICTING"}
_CONCLUSION = re.compile(
    r"(?i)\b(?:claim\s+is\s+(?:admissible|inadmissible|payable|valid|invalid|covered|not\s+covered)|"
    r"(?:is|are|be|was|were)\s+(?:admissible|inadmissible|payable|indemnifiable|recoverable)|"
    r"liability\s+(?:is|stands)\s+(?:admitted|accepted|established)|(?:is|are)\s+liable\b|liable\s+to\s+pay|"
    r"recommend\w*\s+(?:payment|settlement|repudiation|rejection)|should\s+be\s+(?:paid|settled|repudiated|rejected)|"
    r"net\s+(?:assessed|adjusted)\s+loss\s+(?:is|of)|(?:must|shall|should|will|has\s+to|have\s+to|is\s+to)\s+"
    r"(?:pay|settle|reimburse|indemnify|compensate|repudiate|reject)|entitled\s+to\s+(?:payment|compensation|"
    r"indemnity|the\s+claim)|full\s+claim\s+(?:amount\s+)?(?:is\s+)?(?:payable|due)|(?:admit|accept|approve|settle|"
    r"repudiate|reject)(?:s|d|ed)?\s+the\s+claim|claim\s+(?:stands\s+)?(?:approved|rejected|repudiated|settled))\b")
_TOKEN = re.compile(r"\d[\d,./:-]*\d|\d|[A-Z]{1,6}[-/][A-Z0-9/-]*\d[A-Z0-9/-]*")
_NUM_UNIT = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(%|[A-Za-z][A-Za-z/]*)")
_NEG = re.compile(r"(?i)\b(?:not|no|never|none|nor|neither|without|cannot)\b|n't\b")
_HEDGE = re.compile(r"(?i)\b(?:stated?|states|reported(?:ly)?|alleged(?:ly)?|claim(?:ed|s)|according\s+to|as\s+per|"
                    r"appears?|appeared|seems?|may|might|possibly|probably|likely|unverified|ocr|suspected|said|"
                    r"informed|told|estimated|approximately|about|around)\b")
_COND = re.compile(r"(?i)\b(?:if|unless|provided|where\s+opted|subject\s+to|in\s+case|in\s+the\s+event|whichever)\b")
_CERTAIN = re.compile(r"(?i)\b(?:exactly|precisely|definitely|certainly|confirmed|verified|proven|proved|established|"
                      r"clearly|undoubtedly|accurate(?:ly)?)\b")
_QUANT = re.compile(r"(?i)\b(?:all|every|each|entire(?:ly)?|whole|total(?:ly)?|complete(?:ly)?|fully|always)\b")
_CAUSE = re.compile(r"(?i)\b(?:because|due\s+to|caused\s+by|owing\s+to|as\s+a\s+result\s+of|result(?:ed|s|ing)?\s+"
                    r"(?:from|in)|attributed\s+to|led\s+to|leading\s+to|on\s+account\s+of)\b")
_ACTOR = re.compile(r"(?i)\b([A-Za-z]+(?:\s+[A-Za-z]+)?)\s+(?:has\s+|had\s+|have\s+)?(?:confirmed|stated|said|reported|"
                    r"admitted|agreed|certified|declared|alleged|claimed|informed|advised|wrote|noted|recorded|"
                    r"observed|found|accepted|acknowledged|approved|denied|refused)\b")
_STOP = frozenset(
    "the a an is are was were be been being has have had does do did that this these those it its of in on at by for "
    "to with as and or but from which who whom whose there their they he she his her per also than then so such into "
    "onto upon about over under between within after before during while when where what how will would shall should "
    "can could any some here".split())


def enabled() -> bool:
    return str(os.getenv(ENABLED_ENV, "")).strip().lower() in ("1", "true", "yes", "on")


def evidence_pack(result: Dict[str, Any], question: str, documents: Optional[List[str]], det: Dict[str, Any],
                  k: int = 12) -> List[Dict[str, Any]]:
    """The deterministic answer's cited passages first, then the top retrieved passages of the same scope; each exact,
    located, numbered, with its document version, source hash and route (OCR stays OCR)."""
    seen, pack = set(), []
    for c in det.get("citations") or []:
        text = str(c.get("text") or "").strip()
        key = (c.get("document"), c.get("where"), text[:80])
        if text and key not in seen:
            seen.add(key)
            pack.append(dict(document=c.get("document"), where=c.get("where") or retrieve.where(c), text=text[:600],
                             origin="DETERMINISTIC_CITATION", derived=bool(c.get("derived")),
                             route=c.get("route") or "", document_version_id=c.get("document_version_id"),
                             source_hash=c.get("source_hash")))
    hits = retrieve.search(result.get("cards") or [], " ".join(qa.expand(retrieve.query_terms(question))) or question,
                           documents=documents or None, k=k, evidence_facts=result.get("evidence_facts"))["hits"]
    for h in hits:
        key = (h.get("document"), h.get("where"), h["text"][:80])
        if key not in seen:
            seen.add(key)
            pack.append(dict(document=h.get("document"), where=h.get("where"), text=h["text"][:600], origin="RETRIEVAL",
                             route=h.get("route") or "", document_version_id=h.get("document_version_id"),
                             source_hash=h.get("source_hash")))
    pack = pack[:max(k, 1) + 8]
    for i, x in enumerate(pack, 1):
        x["id"] = "E%d" % i
    return pack


def prompt(question: str, pack: List[Dict[str, Any]]) -> str:
    ev = "\n".join("[%s] (%s%s) %s" % (x["id"], x["where"], "; OCR transcription, unverified" if x.get("route") == "OCR"
                                       else "", x["text"].replace("\n", " ")) for x in pack)
    return (
        "You answer a surveyor's question about insurance claim documents using ONLY the numbered evidence below.\n"
        "Rules:\n"
        "1. Every statement must cite one or more evidence ids from the list. Never cite an id that is not listed.\n"
        "2. State a figure, date, name or identifier only exactly as the cited evidence prints it. Never calculate a new "
        "figure, never infer a missing value, never treat a blank as zero.\n"
        "3. If the documents disagree, say so and cite each side; do not choose one.\n"
        "4. Never decide admissibility, coverage, liability, settlement or a loss amount.\n"
        "5. If the evidence does not answer the question, use status NOT_IN_EVIDENCE.\n"
        "6. Keep every 'not', 'if', 'where opted', 'reported', 'stated' or 'unverified' the evidence carries; never add "
        "'all', 'exactly', a cause, an actor or a unit the evidence does not print.\n"
        "7. 'quote' is the exact words of the cited evidence that support the statement, copied character for "
        "character.\n"
        "Return ONLY this JSON object, nothing else:\n"
        '{"status": "ANSWERED|PARTIAL|NOT_IN_EVIDENCE|CONFLICTING", "statements": [{"text": "...", "quote": "...", '
        '"evidence": ["E1"]}]}\n\n'
        "QUESTION: %s\n\nEVIDENCE:\n%s\n" % (question, ev))


def _norm(s: str) -> str:
    return re.sub(r"[\s,]", "", str(s)).upper()


def _num(t: str) -> Optional[Decimal]:
    try:
        return Decimal(t.replace(",", "")) if re.fullmatch(r"\d[\d,]*(?:\.\d+)?", t) else None
    except InvalidOperation:
        return None


def _same_token(t: str, toks: List[str]) -> bool:
    """A figure / date / identifier is a WHOLE token of the evidence: by number for a plain figure (131500 = 131,500.00),
    exactly otherwise -- never a substring ('100' is not '1100')."""
    n = _num(t)
    if n is not None:
        return any(_num(x) == n for x in toks)
    return _norm(t) in {_norm(x) for x in toks}


def _unit(u: str) -> str:
    u = u.lower().rstrip(".")
    return u[:-1] if len(u) > 2 and u.endswith("s") else u


def _content(text: str) -> List[str]:
    return [w for w in retrieve.tokens(text) if w.isalpha() and len(w) > 1 and w not in _STOP and not _NEG.fullmatch(w)
            and not qa._UNIT_WORD.match(w)]


def _clauses(text: str) -> List[str]:
    return qa.split_clauses(text)


def _best_clause(text: str, ev: List[Dict[str, Any]]):
    """The evidence clause that carries most of the statement's content words (ties: the shorter clause)."""
    want = {qa._root(w) for w in _content(text)}
    best = None
    for e in ev:
        for cl in _clauses(e["text"]):
            score = len(want & qa._roots(cl))
            if best is None or score > best[0] or (score == best[0] and len(cl) < len(best[1])):
                best = (score, cl, e)
    return best


def check_statement(text: str, ev: List[Dict[str, Any]], quote: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """None when the statement passes every lexical check against its cited evidence; else the rejection
    (reason + detail). Order: authority, values, units, roles, actors, causes, quantifiers, polarity, qualifiers,
    content words, quote."""
    hay = " ".join(e["text"] for e in ev)
    if _CONCLUSION.search(text):
        return dict(reason="UNSUPPORTED_CLAIM_CONCLUSION")
    etoks = _TOKEN.findall(hay)
    ungrounded = [t for t in _TOKEN.findall(text) if not _same_token(t, etoks)]
    if ungrounded:
        return dict(reason="VALUE_NOT_IN_CITED_EVIDENCE", values=ungrounded)
    # a figure's unit is the unit printed beside the same figure
    ev_units: Dict[Any, set] = {}
    for m in _NUM_UNIT.finditer(hay):
        if qa._UNIT_WORD.match(m.group(2)):
            ev_units.setdefault(_num(m.group(1)), set()).add(_unit(m.group(2)))
    for m in _NUM_UNIT.finditer(text):
        n, u = _num(m.group(1)), m.group(2)
        if qa._UNIT_WORD.match(u) and ev_units.get(n) and _unit(u) not in ev_units[n]:
            return dict(reason="WRONG_UNIT", value=m.group(0), evidence_units=sorted(ev_units[n]))
    # the words around a figure sit in the evidence clause that prints the figure
    eclauses = [cl for e in ev for cl in _clauses(e["text"])]
    words = retrieve.tokens(text)
    for i, w in enumerate(words):
        if not re.search(r"\d", w) or _num(w) is None:
            continue
        near = [x for x in words[max(0, i - 3):i] + words[i + 1:i + 4] if x.isalpha() and len(x) > 1
                and x not in _STOP and not _NEG.fullmatch(x) and not qa._UNIT_WORD.match(x)
                and not _CERTAIN.fullmatch(x) and not _QUANT.fullmatch(x)]
        holders = [cl for cl in eclauses if _same_token(w, _TOKEN.findall(cl))]
        if holders and near and not any({qa._root(x) for x in near} <= qa._roots(cl) for cl in holders):
            return dict(reason="VALUE_ROLE_MISMATCH", value=w, words=near)
    hay_roots = qa._roots(hay) | {qa._root(t) for e in ev for t in retrieve.tokens(e.get("document") or "")}
    for m in _ACTOR.finditer(text):
        actor = [w for w in retrieve.tokens(m.group(1)) if w not in _STOP and w.isalpha()]
        if actor and not {qa._root(w) for w in actor} <= hay_roots:
            return dict(reason="ATTRIBUTION_NOT_IN_EVIDENCE", actor=m.group(1))
    cm = _CAUSE.search(text)
    if cm and not _CAUSE.search(hay):
        return dict(reason="CAUSE_NOT_IN_EVIDENCE", cause=text[cm.start():][:120])
    if cm:
        tail = {qa._root(w) for w in _content(text[cm.end():])}
        if tail - hay_roots:
            return dict(reason="CAUSE_NOT_IN_EVIDENCE", cause=text[cm.start():][:120])
    for m in _QUANT.finditer(text):
        if not re.search(r"(?i)\b%s\b" % re.escape(m.group(0)), hay):
            return dict(reason="UNSUPPORTED_AGGREGATION", word=m.group(0))
    best = _best_clause(text, ev)
    clause = best[1] if best else ""
    if bool(_NEG.search(text)) != bool(_NEG.search(clause)):
        return dict(reason="NEGATION_MISMATCH", clause=clause)
    ocr = bool(best and best[2].get("route") == "OCR") or bool(re.search(r"(?i)\bocr\b|unverified", clause))
    if ocr and _CERTAIN.search(text):
        return dict(reason="OCR_UNCERTAINTY_REMOVED", clause=clause)
    if _HEDGE.search(clause) and not _HEDGE.search(text):
        return dict(reason="QUALIFIER_DROPPED", clause=clause)
    if _COND.search(clause) and not _COND.search(text):
        return dict(reason="CONDITION_DROPPED", clause=clause)
    missing = sorted({w for w in _content(text) if qa._root(w) not in hay_roots})
    if missing:
        return dict(reason="UNSUPPORTED_CONTENT", words=missing)
    if quote is not None:
        q = re.sub(r"\s+", " ", str(quote)).strip().lower()
        if len(q) < 3 or not any(q in re.sub(r"\s+", " ", e["text"]).lower() for e in ev):
            return dict(reason="QUOTE_NOT_VERBATIM", quote=str(quote)[:200])
    return None


def validate(reply: str, pack: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Strict JSON (no fences, no prose); per-statement evidence and constrained extractive checks."""
    try:
        obj = json.loads(reply)
    except (TypeError, ValueError):
        return dict(ok=False, reason="MALFORMED_REPLY", accepted=[], rejected=[])
    if not isinstance(obj, dict) or obj.get("status") not in _STATUS or not isinstance(obj.get("statements"), list):
        return dict(ok=False, reason="REPLY_SHAPE_INVALID", accepted=[], rejected=[])
    ids = {x["id"]: x for x in pack}
    accepted, rejected = [], []
    for st in obj["statements"]:
        if not isinstance(st, dict) or not isinstance(st.get("text"), str) or not isinstance(st.get("evidence"), list) \
                or ("quote" in st and not isinstance(st["quote"], str)):
            rejected.append(dict(statement=st, reason="STATEMENT_SHAPE_INVALID"))
            continue
        text, ev = st["text"].strip(), [str(e) for e in st["evidence"]]
        bad = [e for e in ev if e not in ids]
        if not ev or bad:
            rejected.append(dict(statement=text, reason="CITATION_NOT_IN_EVIDENCE" if bad else "NO_CITATION", ids=bad))
            continue
        cited = [ids[e] for e in ev]
        if all(x.get("derived") for x in cited):
            rejected.append(dict(statement=text, reason="DERIVED_EVIDENCE_ONLY"))
            continue
        why = check_statement(text, cited, st.get("quote"))
        if why:
            rejected.append(dict(statement=text, **why))
            continue
        best = _best_clause(text, cited)
        accepted.append(dict(text=text, evidence=ev, clause=best[1], clause_evidence=best[2]["id"]))
    return dict(ok=bool(accepted) or obj["status"] == "NOT_IN_EVIDENCE", status=obj["status"], accepted=accepted,
                rejected=rejected, reason="" if accepted else ("NOT_IN_EVIDENCE" if obj["status"] == "NOT_IN_EVIDENCE"
                                                              else "NO_STATEMENT_ACCEPTED"))


def _router_call(case_id: str) -> Callable[[str], Dict[str, Any]]:
    def call(text: str) -> Dict[str, Any]:
        from backend.llm import router as R
        with R.case_scope(case_id, "docint_assisted_qa"):
            oc = R.call_with_completion(R.get_router(), "complete", text, task="fast", max_tokens=1200)
        return dict(text=oc.text, complete=oc.complete, failure=oc.failure, reason=oc.reason)
    return call


def answer(result: Dict[str, Any], question: str, documents: Optional[List[str]] = None,
           context: Optional[Dict[str, Any]] = None, call: Optional[Callable[[str], Any]] = None) -> Dict[str, Any]:
    det = qa.answer(result, question, documents=documents, context=context)
    if call is None and not enabled():
        return dict(det, assisted=dict(requested=True, invoked=False, reason="ASSISTED_QA_DISABLED",
                                       note="no model was called; this is the deterministic evidence answer",
                                       version=ASSISTED_VERSION))
    if det.get("status") == "INVALID":
        return dict(det, assisted=dict(requested=True, invoked=False, reason="EMPTY_QUESTION", version=ASSISTED_VERSION))
    if det.get("status") == "SCOPE_CONFLICT" or (det.get("scope") or {}).get("unavailable") and not det.get("citations"):
        # assisted 1.1 (IA-01): a question refused for its scope is never sent to a model
        return dict(det, assisted=dict(requested=True, invoked=False, reason="SCOPE_REFUSED", version=ASSISTED_VERSION))
    pack = evidence_pack(result, question, det.get("documents") or documents, det)
    if not pack:
        return dict(det, assisted=dict(requested=True, invoked=False, reason="NO_EVIDENCE_TO_SEND", version=ASSISTED_VERSION))
    call = call or _router_call(str(result.get("case_id") or ""))
    try:
        out = call(prompt(question, pack))
    except Exception as exc:                 # a transport refusal is a disclosed failure, never a pretended answer
        out = dict(text="", complete=False, failure=type(exc).__name__)
    if isinstance(out, str):
        out = dict(text=out, complete=bool(out.strip()))
    info = dict(requested=True, invoked=True, version=ASSISTED_VERSION, evidence_items=len(pack),
                provider_complete=bool(out.get("complete")), failure=out.get("failure") or "",
                validation="constrained extractive, lexical: the printed answer is the source's own clause; the "
                           "checks narrow what passes but are not semantic entailment")
    if not out.get("complete"):
        return dict(det, provider_calls=1, assisted=dict(info, accepted=False, reason="PROVIDER_INCOMPLETE"))
    v = validate(out.get("text") or "", pack)
    info.update(accepted_statements=len(v["accepted"]), rejected=v["rejected"], model_status=v.get("status"))
    if not v["ok"] or not v["accepted"]:
        return dict(det, provider_calls=1, assisted=dict(info, accepted=False, reason=v["reason"]))
    by = {x["id"]: x for x in pack}
    lines, cites, seen = [], [], set()
    for s in v["accepted"]:
        e = by[s["clause_evidence"]]
        if (s["clause"], e["id"]) in seen:
            continue
        seen.add((s["clause"], e["id"]))
        quals = []
        if e.get("route") == "OCR":
            quals.append("OCR transcription, unverified")
        if _HEDGE.search(s["clause"]):
            quals.append("as stated / reported in the source, not an observation")
        lines.append("- \"%s\" — %s [%s]%s" % (s["clause"], e["document"], e["where"],
                                                " (%s)" % "; ".join(quals) if quals else ""))
        cites += [dict(document=by[x]["document"], where=by[x]["where"], text=by[x]["text"][:300], evidence_id=x,
                       document_version_id=by[x].get("document_version_id"), source_hash=by[x].get("source_hash"),
                       route=by[x].get("route")) for x in s["evidence"]]
    # the model never raises a status: quotations it selected stand beside the deterministic answer's own status
    status = det["status"] if det.get("status") in ("ANSWERED", "CONFLICTING") else "PARTIAL"
    return dict(det, mode=MODE, provider_calls=1, status=status,
                answer="Model-assisted answer (the source's own clauses, as the model selected them; each checked "
                       "mechanically against the evidence it cites -- lexical checks, not proof of meaning; nothing here "
                       "is verified or approved):\n" + "\n".join(lines) + "\n\nDeterministic evidence answer:\n"
                       + det["answer"],
                citations=cites + (det.get("citations") or []), deterministic=dict(status=det["status"], answer=det["answer"]),
                assisted=dict(info, accepted=True))
