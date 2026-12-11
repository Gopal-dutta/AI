"""DocumentFact -> GEF EvidenceFact handoff (no second truth store).

DOCINT keeps an analysis CACHE (cards); the evidence contract stays GEF's
`EvidenceFact`. Each DocumentFact becomes one EvidenceFact (`fact_key` 'docint.<key>')
with its locator; the derived analysis (arithmetic checks, duplicate findings) cites
DocumentFact ids, which `links` maps to the EvidenceFact ids.

Verification state: SOURCE_EXACT only for a value read deterministically from a
document's OWN digital content (native PDF text, DOCX, XLSX, TXT) whose role is
labelled AND whose source location, value and role the common gateway positively
supports (1.7, `units.source_support`); an OCR transcription, a layout-inferred
role, an unlocated reading or one the gateway did not establish is UNVERIFIED. Line-item facts
carry the GEF `table_row` marker (one row of many, never a scalar conflict).
"""
from __future__ import annotations

from typing import Any, Dict, List, Tuple

from backend.rag.evidence_foundation import (SOURCE_EXACT, UNVERIFIED, EvidenceFact, Locator,
                                             assign_conflicts)

# 1.3 (P2.1): the provenance chain also names the locator kind, the native-cell correspondence and the header-path
# relationship (chain markers only: the EvidenceFact identity, locator and verification state are unchanged)
# 1.4 (P2.2): the chain also names the workbook region a native-cell reading lies in (chain marker only)
# 1.5 (P2.3): a fact's logical-unit membership (re-derived through `units.membership`, the one containment check) is a
# chain marker; an ESTABLISHED single-unit membership in a multi-unit file binds the fact to that unit's entity, so
# two printed documents' particulars are never one document's scalar conflict. Candidate / unresolved membership keeps
# the document entity (never promoted). Fact identity, locator and verification state are unchanged.
# 1.6 (P2.3 strict equivalence): a reading whose extracted VALUE the common gateway does not support (units 1.4: the
# raw reading not printed / the value not that printed reading) is UNVERIFIED with a `value_support:UNRESOLVED` chain
# marker -- a valid source locator never makes an unsupported value SOURCE_EXACT. Fact identity and locator unchanged.
# 1.7 (P2.3 positive evidence authorization): SOURCE_EXACT needs POSITIVE support (`units.source_support`), never the
# absence of a detected issue: an accountable source location, this document / version, every named source record's
# own text, the complete value and (a numeric line role) the source's own role signals. A fact with no source location,
# outside every unit (validated directly) or whose role the source contradicts / does not establish is UNVERIFIED with
# its reason as a chain marker; the stored status alone never publishes it. A `normalized` attribute that is not the
# same value is named (`normalized:UNSUPPORTED`). Fact identity, value and locator unchanged.
GEF_ADAPTER_VERSION = "docint-gef-1.7"
_VALUE_ISSUES = ("VALUE_NOT_ACCOUNTED_BY_NAMED_SOURCES", "RAW_READING_NOT_PRINTED_BY_NAMED_SOURCES")
_DIGITAL = ("native_pdf", "docx", "xlsx", "csv", "txt")


def to_evidence(card: Dict[str, Any], claim_id: str) -> Tuple[List[EvidenceFact], Dict[str, str]]:
    # P2.4 cache closure: the card's locator is built once for its facts (operation memory, `units.locator_scope`)
    from backend.docint import units
    with units.locator_scope():
        return _to_evidence(card, claim_id)


def _to_evidence(card: Dict[str, Any], claim_id: str) -> Tuple[List[EvidenceFact], Dict[str, str]]:
    out, links = [], {}
    identity = (card.get("fingerprints", {}).get("invoice") or {}).get("key")
    entity_id = "invoice:" + identity if identity else "document:" + str(card.get("identification", {}).get("name", ""))
    from backend.docint import units
    lu = card.get("logical_units") or {}
    multi = len(lu.get("units") or []) > 1
    for f in card.get("facts") or []:
        ref = f.get("ref") or {}
        method = str(ref.get("method") or "")
        state = SOURCE_EXACT if (method in _DIGITAL and f.get("status") == "SOURCE_EXACT") else UNVERIFIED
        chain = ["docint", f.get("fact_id", ""), str(f.get("status") or "")]
        if str(f.get("key") or "").startswith(("line.", "table.")):
            chain.append("table_row")
        if f.get("semantic_status") in ("UNRESOLVED", "REVIEW"):
            chain.append("semantic:" + f["semantic_status"])     # placement unproved: never a verified role
        if f.get("formula") or f.get("formula_origin"):
            # a spreadsheet's stored formula result (or a reading that may be one): its calculation origin travels
            chain.append("formula_origin:" + str((f.get("formula_origin") or {}).get("correspondence") or "CELL"))
        prov = f.get("source_provenance") or {}
        if prov:
            # P2.1: where the reading points (a native cell, a text-mirror line, a PDF text line ...) and whether its
            # native cell is ESTABLISHED / AMBIGUOUS / UNRESOLVED -- never an upgrade of verification_state
            corr = prov.get("correspondence") or {}
            chain.append("locator:" + str(prov.get("locator_kind")))
            chain.append("correspondence:" + str(corr.get("status")))
            chain += ["native_cell:" + i for i in corr.get("source_cell_ids") or [] if i]
            if prov.get("header_path"):
                chain.append("header_path:" + str(prov["header_path"].get("relationship_status")))
            if prov.get("region_id"):
                chain.append("workbook_region:" + str(prov["region_id"]))
        fact_entity = entity_id
        mem = units.membership(card, f) if lu.get("units") else []
        for m in mem:
            chain.append("logical_unit:%s:%s" % (m["unit_id"], m["status"]))
        if any(i.get("issue") in _VALUE_ISSUES for m in mem for i in m.get("constituent_issues") or []):
            state = UNVERIFIED
            chain.append("value_support:UNRESOLVED")
        if state == SOURCE_EXACT:
            # 1.7: positive authorization -- the stored status and a digital method are claims, the gateway decides
            sup = units.source_support(card, f, mem)
            if sup["status"] != units.ESTABLISHED:
                state = UNVERIFIED
                chain += ["source_support:" + i for i in sup["issues"]]
                if "SOURCE_LOCATION_UNAVAILABLE" in sup["issues"]:
                    chain.append("source_location:UNAVAILABLE")
                if set(sup["issues"]) & set(_VALUE_ISSUES):
                    chain.append("value_support:UNRESOLVED")
                for i, m in (("SEMANTIC_ROLE_CONTRADICTS_SOURCE", "CONTRADICTED"),
                             ("SEMANTIC_ROLE_NOT_ESTABLISHED_BY_SOURCE", "NOT_ESTABLISHED")):
                    if i in sup["issues"]:
                        chain.append("semantic_role:" + m)
        if units.normalized_status(f) == "UNSUPPORTED":
            chain.append("normalized:UNSUPPORTED")       # never an authority of its own; the value is published
        if multi and len(mem) == 1 and mem[0]["status"] == units.ESTABLISHED:
            fact_entity = "invoice-unit:" + mem[0]["unit_id"]
        e = EvidenceFact(
            claim_id=claim_id, fact_key="docint." + str(f.get("key")), value=f.get("value"),
            source_document=f.get("document", ""), source_hash=f.get("source_hash", ""),
            extraction_method="docint:" + (method or "unknown"), parser_version=GEF_ADAPTER_VERSION,
            source_role=[card.get("classification", {}).get("primary", "")],
            locator=Locator(page=ref.get("page"), sheet=ref.get("sheet") or "", cell=ref.get("cell") or "",
                            row=ref.get("row") if ref.get("row") is not None else ref.get("line"),
                            region=ref.get("table_id") or ""),
            source_excerpt=str(ref.get("excerpt") or "")[:240], verification_state=state,
            unit=f.get("unit") or "", raw_text=f.get("raw_text") or str(f.get("value", "")),
            printed_scale=f.get("printed_scale"), entity_id=fact_entity,
            source_record_id=f.get("fact_id", ""), extraction_dependency=card.get("extraction_dependency", ""),
            provenance_chain=chain).finalize()
        e.locator.column = ref.get("column")
        e.locator.logical_document_position = ref.get("logical_document_position")
        e.locator.verified_page = ref.get("verified_page") or (ref.get("page") if method in ("native_pdf", "ocr_cache") else None)
        e.locator.source_cell = ref.get("source_cell") or ref.get("cell") or ""
        e.locator.page_kind = ref.get("page_kind") or ("PHYSICAL" if e.locator.verified_page else "UNVERIFIED")
        e.finalize()
        out.append(e)
        links[f.get("fact_id", "")] = e.fact_id
    return out, links


def case_evidence(cards: List[Dict[str, Any]], claim_id: str) -> Dict[str, Any]:
    """Every card's EvidenceFacts with GEF conflict groups assigned across documents."""
    facts, links = [], {}
    for c in cards:
        f, l = to_evidence(c, claim_id)
        if not f:
            # Even unreadable/blank duplicate files have observable byte identity.
            # This is explicitly file metadata, never claimed as printed content.
            ident = c["identification"]
            failed = any(str(b).startswith("ANALYSIS_FAILED") for b in c.get("classification", {}).get("basis", []))
            f = [EvidenceFact(claim_id=claim_id, fact_key="docint.document.content_hash", value=ident["sha256"],
                source_document=ident["name"], source_hash=ident["sha256"], extraction_method="sha256_metadata",
                parser_version=GEF_ADAPTER_VERSION, verification_state=UNVERIFIED if failed else SOURCE_EXACT,
                source_role=["DOCUMENT_METADATA"], provenance_chain=["docint", "file_digest", "NOT_PRINTED_CONTENT"],
                entity_id="document:"+ident["name"]).finalize()]
        facts += f
        links.update(l)
    groups = {}
    for f in facts:
        groups.setdefault(f.entity_id, []).append(f)
    for group in groups.values():
        assign_conflicts(group)
        for f in group:
            if f.conflict_group:
                from backend.docint.schemas import sha
                f.conflict_group = sha(f.entity_id, f.conflict_group)[:16]
    return dict(facts=facts, links=links,
                conflicts=sorted({f.conflict_group for f in facts if f.conflict_group}))
