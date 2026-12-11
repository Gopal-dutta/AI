"""Offline incremental DOCINT: atomic cache, retained document versions, live GEF."""
from __future__ import annotations
from contextlib import nullcontext
from copy import deepcopy
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional
from backend.docint import analysis, gef, invoice, loader, provenance, state, tables, taxonomy, units, workbook
from backend.docint.loader import OcrReader, load_document
from backend.docint.schemas import DOCINT_RULES_VERSION, DOCINT_SCHEMA_VERSION, canonical_json, sha


def store_path(case_id: str) -> str:
    from backend.rag.ingestion import PROJECT_ROOT, sanitize_id
    directory = os.getenv("DOCINT_DIR", "./storage/docint")
    if not os.path.isabs(directory):
        directory = os.path.join(PROJECT_ROOT, directory)
    return os.path.join(directory, "%s-%s.json" % (sanitize_id(case_id)[:40], sha(case_id)[:24]))


def _dep(source_hash, ocr=None):
    # P2.2: the provenance and workbook versions are direct cache dependencies (either change stales the card by itself)
    # P2.2 targeted closure: so is the positional-grid budget -- a card read under one resource limit (possibly
    # RESOURCE_LIMITED or with overflow rows) is never served as current under another
    return sha(source_hash, DOCINT_SCHEMA_VERSION, DOCINT_RULES_VERSION, invoice.PARSER_VERSION,
        loader.EXTRACTOR_VERSION, tables.EXTRACTOR_VERSION, taxonomy.CLASSIFICATION_VERSION,
        gef.GEF_ADAPTER_VERSION, provenance.PROVENANCE_VERSION, workbook.WORKBOOK_VERSION, canonical_json(ocr),
        loader.GRID_POSITION_BUDGET, units.UNITS_VERSION, units.MAX_UNIT_PARSES)


# P2.2-A: a version's CURRENT analysis is not copied into its history -- the entry references the live card in the
# `documents` slot (`card_ref`). The card is materialised into the entry the moment it stops being live (re-analysed,
# superseded, removed), so every historical card stays retrievable and the store holds each card once.
CURRENT_CARD = "CURRENT_DOCUMENT_CARD"


def _entry_name(entry):
    return entry.get("card_name") or ((entry.get("card") or {}).get("identification") or {}).get("name")


def _materialize(version, card):
    hist = version.get("analysis_history") or []
    if hist and hist[-1].get("card_ref") == CURRENT_CARD:
        if card is None:
            hist[-1]["card_ref"] = "CARD_NOT_RETAINED"
        else:
            hist[-1]["card"] = card
            hist[-1].pop("card_ref")


def _mappings(card):
    """{mapping_id: (interpretation_revision, legacy ids)} of every header-hierarchy column of a card."""
    out = {}
    for t in ((card or {}).get("full_extraction") or {}).get("tables") or []:
        for col in ((t.get("quality") or {}).get("header_hierarchy") or {}).get("columns") or []:
            sem = col.get("candidate_semantics") or {}
            if sem.get("mapping_id"):
                out[sem["mapping_id"]] = (sem.get("interpretation_revision"), sem.get("legacy_mapping_ids") or {})
    return out


def mapping_lineage(old_card, new_card, revision):
    """P2.2-A: old -> new correspondence of mapping identities when one document version is re-analysed. The same
    structural id is CARRIED (its interpretation revision may change: REVISED); an accepted P2.1 id is matched only
    through the new mapping's own `legacy_mapping_ids`; anything else is NEW / RETIRED. Never matched by label or
    value."""
    old, new = _mappings(old_card), _mappings(new_card)
    rows, matched = [], set()
    for mid, (rev, legacy) in sorted(new.items()):
        if mid in old:
            matched.add(mid)
            rows.append(dict(mapping_id=mid, previous_id=mid, interpretation_revision=rev,
                             previous_interpretation_revision=old[mid][0],
                             status="UNCHANGED" if old[mid][0] == rev else "REVISED"))
            continue
        prev = next((x for x in legacy.values() if x in old), None)
        if prev:
            matched.add(prev)
        rows.append(dict(mapping_id=mid, previous_id=prev, interpretation_revision=rev,
                         status="CORRESPONDS_TO_LEGACY_ID" if prev else "NEW"))
    rows += [dict(mapping_id=None, previous_id=mid, status="RETIRED") for mid in sorted(set(old) - matched)]
    return dict(revision=revision, mappings=rows)


def _private_copy(value):
    """P2.4: an independent copy of a value this call parsed from the JSON store itself (JSON types only), equal to
    `deepcopy` of it -- a JSON round trip, without deepcopy's per-object memo work."""
    return json.loads(json.dumps(value))


LINEAGE_RULE = "native-region-anchor-containment-1"


def _unit_index(card):
    """{unit_id: (interpretation_revision, source regions, document_type, identity anchor)} of a card's logical units;
    a card from before P2.3 (no units) is ONE implicit whole-document interpretation.

    A region is the unit's exact native source membership: (page, sheet, first line, last line, column lane or None,
    status) -- the worksheet column lane is part of it, so two side-by-side documents sharing row numbers never share
    source. The anchor is the unit's identity start (page, line, column), else the first line it owns."""
    lu = (card or {}).get("full_extraction", {}).get("logical_units") or {}
    if not lu.get("units"):
        return None
    out = {}
    for u in lu["units"]:
        regions = sorted((s["page"], s.get("sheet") or "", s["line_start"], s["line_end"],
                          tuple(m["columns"]) if m.get("columns") else None, m["status"])
                         for s in lu.get("spans") or [] for m in s["memberships"] if m["unit_id"] == u["unit_id"])
        st = u.get("start") or {}
        anchor = ((st.get("page"), st.get("sheet") or "", st.get("line"), st.get("column")) if st.get("line") is not None
                  else (regions[0][0], regions[0][1], regions[0][2], None) if regions else None)
        out[u["unit_id"]] = (u.get("interpretation_revision"), regions, u.get("document_type"), anchor)
    return out


def _overlap(ra, rb):
    """Two regions share source: same page and sheet, intersecting lines AND intersecting column lanes."""
    if ra[0] != rb[0] or ra[1] != rb[1] or ra[3] < rb[2] or rb[3] < ra[2]:
        return False
    la, lb = ra[4], rb[4]
    return la is None or lb is None or not (la[1] < lb[0] or lb[1] < la[0])


def _holds(regions, anchor):
    """The unit's regions contain an identity anchor (page, sheet, line, column)."""
    if anchor is None:
        return False
    page, sheet, line, col = anchor
    return any(r[0] == page and r[1] == sheet and r[2] <= line <= r[3] and
               (r[4] is None or col is None or r[4][0] <= col <= r[4][1]) for r in regions)


def _within(inner, outer):
    """Every line of every inner region lies in the outer regions' source: same page and sheet, a lane the outer lane
    contains (an outer region with no lane holds any column; an inner region with no lane is held only by a laneless
    outer region), and the inner line range covered by the union of those outer ranges. Bounded: regions of one
    document, interval sweep, no coordinate expansion."""
    for r in inner:
        spans = sorted((o[2], o[3]) for o in outer if o[0] == r[0] and o[1] == r[1] and
                       (o[4] is None or (r[4] is not None and o[4][0] <= r[4][0] and r[4][1] <= o[4][1])))
        need = r[2]
        for lo, hi in spans:
            if lo > need:
                break
            need = max(need, hi + 1)
            if need > r[3]:
                break
        if need <= r[3]:
            return False
    return True


def _disjoint(groups):
    """No two member units share source (their regions never overlap)."""
    return all(not any(_overlap(x, y) for x in groups[i] for y in groups[j])
               for i in range(len(groups)) for j in range(i + 1, len(groups)))


def unit_lineage(old_card, new_card, revision):
    """P2.3: old -> new correspondence of logical units when one document version is re-analysed (a parser / rules
    upgrade), from EXACT source membership (page, sheet, lines, native column lane) -- never by value.

    units 1.1: the same unit id with the same source membership is UNCHANGED / REVISED (by its interpretation revision)
    and is never consumed by another unit's overlap. Otherwise identity anchors decide: a current unit whose source
    holds the identity anchors of two or more prior units is MERGED only when EVERY such prior unit's source lies wholly
    inside it and the prior units share no source; a prior unit whose source holds the anchors of two or more current
    units is SPLIT into them only when every such current unit's source lies wholly inside the prior one and they share
    no source -- anchors alone never decide a split or merge (an incomplete correspondence is OVERLAPS); a single holder is the unit's correspondence (REVISED when it is the
    same id); a partial overlap with no anchor is OVERLAPS (a candidate correspondence, never a split or merge); an
    anchor two prior units share is UNRESOLVED_CORRESPONDENCE; no overlap is NEW / RETIRED. `correspondence` says
    whether every region the decision rests on is ESTABLISHED. A card from before P2.3 had no units: every new unit is
    FIRST_INTERPRETATION of the whole-document reading. The old card stays in the analysis history (never
    rewritten)."""
    old, new = _unit_index(old_card), _unit_index(new_card)
    if new is None:
        return dict(revision=revision, units=[], state="NO_UNITS")
    if old is None:
        return dict(revision=revision, state="FIRST_INTERPRETATION",
                    units=[dict(unit_id=u, previous_ids=[], status="FIRST_INTERPRETATION",
                                interpretation_revision=r) for u, (r, _, _, _) in sorted(new.items())])
    geom = lambda regions: [r[:5] for r in regions]
    est = lambda regions: all(r[5] == "ESTABLISHED" for r in regions)
    same = {b for b in new if b in old and geom(old[b][1]) == geom(new[b][1])}
    # anchors of current units held by each prior unit (bounded: units x regions of one document)
    holds_new = {a: [b for b in new if _holds(old[a][1], new[b][3])] for a in old}
    rows, used = [], set()
    for b, (rev, regions, typ, anchor) in sorted(new.items()):
        if b in same:
            used.add(b)
            rows.append(dict(unit_id=b, previous_ids=[b], interpretation_revision=rev,
                             previous_interpretation_revision=old[b][0],
                             status="UNCHANGED" if old[b][0] == rev else "REVISED",
                             correspondence="ESTABLISHED" if est(regions) and est(old[b][1]) else "CANDIDATE"))
            continue
        merged = sorted(a for a in old if a not in same and _holds(regions, old[a][3]))
        holders = sorted(a for a in old if a not in same and _holds(old[a][1], anchor))
        overl = sorted(a for a in old if a not in same and any(_overlap(x, y) for x in old[a][1] for y in regions))
        basis = [r for a in set(merged) | set(holders) for r in old[a][1]] + list(regions)
        corr = "ESTABLISHED" if est(basis) else "CANDIDATE"
        parts = holds_new[holders[0]] if len(holders) == 1 else []
        if len(merged) >= 2 and all(_within(old[a][1], regions) for a in merged) and                 _disjoint([old[a][1] for a in merged]):
            row = dict(previous_ids=merged, status="MERGED")
        elif len(parts) >= 2 and all(_within(new[x][1], old[holders[0]][1]) for x in parts) and                 _disjoint([new[x][1] for x in parts]):
            row = dict(previous_ids=holders, status="SPLIT")
        elif len(merged) >= 2 or len(parts) >= 2:
            row = dict(previous_ids=sorted(set(merged) | set(holders)), status="OVERLAPS",
                       note="identity anchors suggest a split / merge but the source membership does not correspond "
                            "completely: no definitive split or merge")
            corr = "CANDIDATE"
        elif holders == [b]:
            row = dict(previous_ids=[b], previous_interpretation_revision=old[b][0],
                       status="UNCHANGED" if old[b][0] == rev else "REVISED")
        elif len(holders) == 1:
            row = dict(previous_ids=holders, status="OVERLAPS")
            corr = "CANDIDATE"
        elif len(holders) > 1:
            row = dict(previous_ids=holders, status="UNRESOLVED_CORRESPONDENCE")
            corr = "UNRESOLVED"
        elif overl:
            row = dict(previous_ids=overl, status="OVERLAPS")
            corr = "CANDIDATE"
        else:
            row = dict(previous_ids=[], status="NEW")
        used.update(row["previous_ids"])
        rows.append(dict(dict(unit_id=b, interpretation_revision=rev, **row), correspondence=corr)
                    if row["status"] != "NEW" else dict(unit_id=b, interpretation_revision=rev, **row))
    for a in sorted(set(old) - set(new)):
        if a not in used:
            rows.append(dict(unit_id=None, previous_ids=[a], status="RETIRED"))
    # the rule that produced this entry: an entry without it predates the native-region correspondence (units 1.1) and is
    # kept as the history it is, never re-labelled
    return dict(revision=revision, state="LINEAGE", units=rows, correspondence_rule=LINEAGE_RULE)


def history_card(store_or_result, version_id, index=-1):
    """The card of one analysis-history entry, resolving the live reference (`documents` slot) when it is current."""
    versions = store_or_result.get("document_versions") or {}
    entry = versions[version_id]["analysis_history"][index]
    if entry.get("card_ref") != CURRENT_CARD:
        return entry.get("card")
    for rec in (store_or_result.get("documents") or {}).values():
        if rec.get("version_id") == version_id:
            return rec["card"]
    for card in store_or_result.get("cards") or []:
        if card.get("document_version_id") == version_id:
            return card
    return None


def _archive(version):
    parent = Path(version["source_location"]).parent
    for directory in (parent / '.superseded', parent / '.removed'):
        if directory.is_dir():
            for path in directory.iterdir():
                if path.is_file() and loader._sha256(str(path)) == version["content_hash"]:
                    return str(path)
    return version.get("archived_source_reference", "")


def analyse_documents(case_id: str, documents: List[Dict[str, Any]], persist: bool = True,
                      ocr_reader: Optional[OcrReader] = None) -> Dict[str, Any]:
    from backend.rag.atomic_state import state_lock, write_json
    path = store_path(case_id)
    with state_lock(path) if persist else nullcontext():
        try:
            with open(path, encoding="utf-8") as stream:
                stored = json.load(stream)
        except (OSError, ValueError):
            stored = {}
        if stored.get("case_id") not in (None, case_id):
            stored = {}
        old = stored.get("documents") or {}
        # P2.4: `stored` is this call's own fresh parse of the store and is never read again after this point except
        # its revision / reconciliation scalars: the version records are updated in place, never deep-copied first
        versions = stored.get("document_versions") or {}
        # Upgrade existing caches additively before replacing any current slot.
        for name, record in old.items():
            if record.get("version_id"):
                continue
            logical = sha(case_id, name)[:24]
            card = record["card"]
            content_hash = card["identification"]["sha256"]
            vid = sha(logical, content_hash, "legacy")[:24]
            record.update(version_id=vid, logical_document_id=logical)
            versions[vid] = dict(logical_document_id=logical, version_id=vid, content_hash=content_hash,
                filename=name, source_location=next((d["path"] for d in documents if d["name"] == name), ""),
                predecessor=None, status="ACTIVE", ingestion_timestamp=None, ingestion_revision=0,
                analysis_history=[dict(dependency=record.get("dep"), state="LEGACY", card=deepcopy(card))])
        revision = stored.get("revision", 0) + 1
        old_by_vid = {rec.get("version_id"): rec for rec in old.values() if rec.get("version_id")}
        stats = dict(analysed=[], reused=[], dropped=[])
        new, cards = {}, []
        reader = ocr_reader or loader.default_ocr_reader
        incoming_names = {d["name"] for d in documents}
        for d in sorted(documents, key=lambda d: d["name"]):
            prev = old.get(d["name"])
            logical = d.get("logical_document_id") or (prev or {}).get("logical_document_id") or sha(case_id, d["name"])[:24]
            try:
                actual_hash = loader._sha256(d["path"])
                if prev is None and not d.get("logical_document_id"):
                    candidates = [p for name, p in old.items() if name not in incoming_names
                                  and p["card"]["identification"]["sha256"] == actual_hash]
                    if len(candidates) == 1:
                        prev = candidates[0]
                        logical = prev["logical_document_id"]
                try:
                    ocr = reader(d["path"])
                except Exception as ocr_error:
                    ocr = dict(read_error=type(ocr_error).__name__)
                if ocr is not None and not isinstance(ocr, dict):
                    ocr = dict(read_error="INVALID_CACHE_RESPONSE")
                dependency = _dep(actual_hash, ocr)
                # P2.2 targeted closure: a RESOURCE_LIMITED card (the dense fallback refused before allocation) records
                # an environment condition, not an interpretation: it is never served as a reusable current analysis
                limited = (prev or {}).get("card", {}).get("source_inventory", {}).get("status") == "RESOURCE_LIMITED"
                if prev and prev.get("dep") == dependency and prev["card"]["identification"]["name"] == d["name"]                         and not limited:
                    # P2.4: the reused card is an independent copy (the stored one may still be materialised into a
                    # history entry unchanged), made by a JSON round trip of the JSON-parsed card
                    card = _private_copy(prev["card"])
                    # units 1.4: a reused current card publishes no stored ownership the common gateway does not
                    # give (a stored claim is re-verified, never trusted); the stored bytes are not rewritten here
                    if (card.get("full_extraction") or {}).get("logical_units"):
                        units.enforce_stored(card)
                    stats["reused"].append(d["name"])
                else:
                    card = analysis.analyse_document(load_document(d["path"], d["name"], lambda _: ocr))
                    stats["analysed"].append(d["name"])
            except Exception as exc:
                actual_hash, dependency, ocr = d["sha256"], "failed", None
                card = analysis.error_card(d["name"], actual_hash, exc)
                stats.setdefault("failed", []).append(d["name"])
                stats["analysed"].append(d["name"])
            predecessor = (prev or {}).get("version_id")
            if predecessor is None:
                candidates = [v for v in versions.values() if v["logical_document_id"] == logical]
                if candidates:
                    predecessor = max(candidates, key=lambda v: v.get("ingestion_revision", 0))["version_id"]
            if predecessor in versions and versions[predecessor]["content_hash"] == actual_hash:
                version_id = predecessor
            else:
                version_id = sha(logical, actual_hash, predecessor or "", revision)[:24]
                if predecessor in versions:
                    _materialize(versions[predecessor], (old_by_vid.get(predecessor) or {}).get("card"))
                    versions[predecessor]["status"] = "SUPERSEDED"
                    versions[predecessor]["archived_source_reference"] = _archive(versions[predecessor])
                versions[version_id] = dict(logical_document_id=logical, version_id=version_id,
                    content_hash=actual_hash, filename=d["name"], source_location=d["path"],
                    archived_source_reference=d.get("archived_source_reference", ""), predecessor=predecessor,
                    status="ACTIVE", ingestion_timestamp=state.now(), ingestion_revision=revision, analysis_history=[])
            version = versions[version_id]
            version["status"] = "ACTIVE"
            version.setdefault("source_aliases", {})[d["name"]] = d["path"]
            card["document_version_id"] = version_id
            card["extraction_dependency"] = dependency
            if card.get("logical_units"):
                # P2.3: the logical units bound to THIS document instance and version (equal bytes under two names stay
                # two bound sets of units: the unit ids are content-derived, the binding is the instance's)
                ubind = dict(logical_document_id=logical, document_version_id=version_id, filename=d["name"])
                card["logical_units"]["binding"] = ubind
                if (card.get("full_extraction") or {}).get("logical_units"):
                    card["full_extraction"]["logical_units"]["binding"] = ubind
            if card.get("workbook"):
                # P2.2: the immutable workbook content (workbook_id / content hash) bound to THIS document instance and
                # version -- equal bytes under two names stay two bound documents
                binding = dict(logical_document_id=logical, document_version_id=version_id, filename=d["name"])
                card["workbook"]["binding"] = binding
                if (card.get("full_extraction") or {}).get("workbook"):
                    card["full_extraction"]["workbook"]["binding"] = binding
            card["full_extraction_id"] = (card.get("full_extraction") or {}).get("extraction_id")
            analysis_state = dict(schema_version=DOCINT_SCHEMA_VERSION, rules_version=DOCINT_RULES_VERSION,
                parser_version=invoice.PARSER_VERSION, extractor_version=loader.EXTRACTOR_VERSION,
                table_extractor_version=tables.EXTRACTOR_VERSION, classification_rules_version=taxonomy.CLASSIFICATION_VERSION,
                units_version=units.UNITS_VERSION,
                ocr_fingerprint=sha(canonical_json(ocr)), dependency=dependency,
                ocr_artifact_version=(ocr or {}).get("version", (ocr or {}).get("schema_version", (ocr or {}).get("_docint_ocr_cache_version"))),
                ocr_available=bool((ocr or {}).get("pages") or (ocr or {}).get("full_text")),
                ocr_read_error=(ocr or {}).get("read_error"),
                state="FAILED" if dependency == "failed" else "RESOURCE_LIMITED" if (card.get("source_inventory") or {}).get(
                    "status") == "RESOURCE_LIMITED" else "UNRESOLVED" if card["classification"]["primary"] == "UNRESOLVED" else "ANALYSED",
                extraction_id=card.get("full_extraction_id"), revision=revision)
            if (not version["analysis_history"] or version["analysis_history"][-1]["dependency"] != dependency
                    or _entry_name(version["analysis_history"][-1]) != d["name"]):
                prior = (old_by_vid.get(version_id) or {}).get("card")
                if prior is not None and version["analysis_history"]:
                    version.setdefault("mapping_lineage", []).append(mapping_lineage(prior, card, revision))
                    version.setdefault("unit_lineage", []).append(unit_lineage(prior, card, revision))
                _materialize(version, prior)
                version["analysis_history"].append(dict(analysis_state, card_ref=CURRENT_CARD, card_name=d["name"]))
            version["analysis_state"] = analysis_state
            card["relations"] = []
            new[d["name"]] = dict(dep=dependency, logical_document_id=logical, version_id=version_id, card=card)
            cards.append(card)
        stats["dropped"] = sorted(set(old) - set(new))
        for name in stats["dropped"]:
            vid = old[name].get("version_id")
            if vid in versions and vid not in {v["version_id"] for v in new.values()}:
                _materialize(versions[vid], old[name].get("card"))
                versions[vid].update(status="REMOVED", removed_revision=revision, archived_source_reference=_archive(versions[vid]))
        changed = bool(stats["analysed"] or stats["dropped"] or not stored.get("reconciliation"))
        if not changed:
            revision = stored.get("revision", 0)
        result = analysis.analyse_case([], cards)
        evidence = gef.case_evidence(cards, case_id)
        reconciliation = state.reconcile(stored.get("reconciliation"), evidence, cards, result["duplicates"], revision,
                                         owned=True)
        if persist and changed:
            write_json(path, dict(case_id=case_id, schema_version=DOCINT_SCHEMA_VERSION,
                rules_version=DOCINT_RULES_VERSION, revision=revision, documents=new,
                document_versions=versions, reconciliation=reconciliation))
    return dict(case_id=case_id, cards=result["cards"], duplicates=result["duplicates"],
        classification_counts=result["classification_counts"], stats=stats, document_versions=versions,
        evidence_facts=[f.to_dict() for f in evidence["facts"]], evidence_links=evidence["links"],
        reconciliation=reconciliation, claim_revision=revision)


def analyse_case(case_id: str, persist: bool = True) -> Dict[str, Any]:
    from backend.rag.ingestion import active_documents, inactive_documents, sanitize_id, session_upload_dir
    case_id = sanitize_id(case_id)
    present = os.path.isdir(session_upload_dir(case_id))
    docs = [dict(name=d["name"], path=d["path"], sha256=d["sha256"]) for d in active_documents(case_id)]
    out = analyse_documents(case_id, docs, persist=persist and present)
    out["case_status"] = "PRESENT" if present else "MISSING"
    out["not_processed"] = inactive_documents(case_id)
    return out


def card_view(card: Dict[str, Any]) -> Dict[str, Any]:
    view = {k: v for k, v in card.items() if k not in ("facts", "invoice", "full_extraction")}
    view["key_fact_count"] = len(card.get("key_facts", []))
    view["item_count"] = len(card.get("items", []))
    view["key_facts"] = card.get("key_facts", [])[:60]
    view["items"] = card.get("items", [])[:50]
    inv = card.get("source_inventory")
    if isinstance(inv, dict) and any(u.get("formula_cells") for u in inv.get("units") or []):
        # compact: formula AVAILABILITY per unit (counts, stored-result state); every formula stays in the full card
        view["source_inventory"] = dict(inv, units=[dict({k: v for k, v in u.items() if k != "formula_cells"},
                                                         formula_cells_in_full_card=len(u.get("formula_cells") or []))
                                                    for u in inv.get("units") or []])
    return view


def register_derived_dependency(case_id, result_id, rule_id, input_ids, *, report=False, metadata=None):
    """Persist a future consumer's dependency reference without changing report text."""
    from backend.rag.atomic_state import state_lock, write_json
    path = store_path(case_id)
    with state_lock(path):
        with open(path, encoding="utf-8") as stream:
            stored = json.load(stream)
        known = stored["reconciliation"]["evidence_facts"]
        deps = stored["reconciliation"].get("derived_dependencies", {})
        if any(i not in known and i not in deps for i in input_ids):
            raise ValueError("Unknown evidence/result dependency")
        state.register_dependency(stored["reconciliation"], result_id, rule_id, input_ids,
                                  report=report, metadata=metadata)
        write_json(path, stored)


def update_finding_state(case_id, finding_id, status, reason, actor):
    """Append a review decision; earlier evidence and review events stay retained."""
    from backend.rag.atomic_state import state_lock, write_json
    path = store_path(case_id)
    with state_lock(path):
        with open(path, encoding="utf-8") as stream:
            stored = json.load(stream)
        finding = stored["reconciliation"]["findings"][finding_id]
        state.transition(finding, status, stored["revision"], finding["input_evidence_ids"], reason, actor)
        write_json(path, stored)
        return finding
