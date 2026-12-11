"""Pure incremental GEF indexes/dependencies in the existing DOCINT atomic state.

No domain ledger or report rewriting. Historical canonical evidence stays intact.
"""
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
from backend.docint.schemas import sha

RULE_VERSION = "docint-findings-1.1"
CURRENT_EVIDENCE_FACT = "CURRENT_EVIDENCE_FACT"     # snapshot value == state["evidence_facts"][fact id]


def snapshot_fact(state, fact_id, snapshot):
    """One evidence-history snapshot's fact, resolving the reference to the canonical current entry."""
    return snapshot["fact"] if "fact" in snapshot else state.get("evidence_facts", {}).get(fact_id)
STATES = {"OPEN", "RESOLVED", "CORROBORATED", "MATERIAL", "SUPERSEDED"}


def now():
    return datetime.now(timezone.utc).isoformat()


def transition(finding, status, revision, inputs, reason, actor="docint"):
    if status not in STATES:
        raise ValueError("Unsupported finding status")
    finding.setdefault("history", []).append(dict(status=status, claim_revision=revision,
        input_evidence_ids=sorted(set(inputs)), reason=reason, actor=actor, time=now()))
    finding.update(status=status, claim_revision=revision, input_evidence_ids=sorted(set(inputs)))
    return finding


def register_dependency(state, result_id, rule_id, input_ids, *, report=False, metadata=None):
    metadata = dict(metadata or {})
    metadata.setdefault("entity_ids", sorted({state.get("evidence_facts", {}).get(i, {}).get("entity_id", "") for i in input_ids} - {""}))
    state.setdefault("derived_dependencies", {})[result_id] = dict(result_id=result_id,
        rule_id=rule_id, rule_version=RULE_VERSION, input_evidence_ids=sorted(set(input_ids)),
        report=report, metadata=metadata, status="CURRENT")


def invalidate(state, changed_ids, revision, affected_entities=()):
    affected, pending = [], set(changed_ids)
    while True:
        new = []
        for key, dep in state.get("derived_dependencies", {}).items():
            entity_change = set(affected_entities).intersection(dep.get("metadata", {}).get("entity_ids", []))
            if key not in affected and (pending.intersection(dep["input_evidence_ids"]) or entity_change):
                dep.update(status="STALE_DUE_TO_NEW_EVIDENCE" if dep.get("report") else "STALE", stale_revision=revision)
                affected.append(key)
                new.append(key)
        if not new:
            return sorted(affected)
        pending.update(new)


def comparison_delta(previous_ids, current_ids, facts):
    old, new = set(previous_ids), set(current_ids)
    return dict(previous_evidence_ids=sorted(old), current_evidence_ids=sorted(new),
        added_evidence_ids=sorted(new-old), removed_evidence_ids=sorted(old-new), retained_evidence_ids=sorted(old & new),
        previous_evidence=[facts[i] for i in sorted(old) if i in facts],
        new_evidence=[facts[i] for i in sorted(new-old) if i in facts])


def reconcile_sum(facts, component_ids, stated_id, *, entity_id, revision):
    ids = list(component_ids) + [stated_id]
    if len({facts[i].get("unit", "") for i in ids}) != 1:
        raise ValueError("Cannot sum incompatible units")
    supported = sum((Decimal(facts[i]["normalized_value"]) for i in component_ids), Decimal(0))
    difference = Decimal(facts[stated_id]["normalized_value"]) - supported
    result_id = sha(RULE_VERSION, "GENERIC_SUM_COMPARISON", entity_id)[:24]
    return dict(result_id=result_id, finding_id=result_id, rule_id="GENERIC_SUM_COMPARISON", rule_version=RULE_VERSION, entity_id=entity_id,
        claim_revision=revision, input_evidence_ids=ids, supported_value=str(supported),
        stated_value=facts[stated_id]["normalized_value"], difference=str(difference), status="OPEN" if difference else "RESOLVED")


def reconcile(previous, evidence, cards, duplicates, revision, owned=False):
    # P2.4: `owned` -- the caller hands over a private previous state it never reads again (the service's own fresh
    # parse of the store): it is updated in place instead of deep-copied first. Default: copied, as before.
    state = previous if owned and previous is not None else deepcopy(previous or {})
    active = {f.fact_id: f.to_dict() for f in evidence["facts"]}
    all_facts = dict(state.get("evidence_facts", {}))
    previous_facts = dict(all_facts)
    updated = [i for i, f in active.items() if i in all_facts and f.get("dependency_fingerprint") != all_facts[i].get("dependency_fingerprint")]
    evidence_history = state.setdefault("evidence_history", {})
    # P2.2-A: the newest snapshot of a fact references the canonical `evidence_facts` entry (`fact_ref`) instead of a
    # second copy; it is materialised the moment the fact's value changes, so every earlier value stays retained
    for i, fact in active.items():
        snapshots = evidence_history.setdefault(i, [])
        last = snapshots[-1] if snapshots else None
        last_fact = None if last is None else last["fact"] if "fact" in last else previous_facts.get(i)
        if last is None or last_fact != fact:
            if last is not None and "fact" not in last:
                last["fact"] = deepcopy(previous_facts.get(i))
                last.pop("fact_ref", None)
            snapshots.append(dict(claim_revision=revision, fact_ref=CURRENT_EVIDENCE_FACT))
    all_facts.update(active)
    delta = comparison_delta(state.get("active_evidence_ids", []), active, all_facts)
    delta["previous_evidence"] = [previous_facts[i] for i in delta["previous_evidence_ids"] if i in previous_facts]
    delta["updated_evidence_ids"] = sorted(updated)
    changed = set(delta["added_evidence_ids"] + delta["removed_evidence_ids"] + updated)
    entities = sorted({all_facts[i].get("entity_id", "") for i in changed})
    affected = invalidate(state, changed, revision, entities)
    index = {k: {} for k in ("by_document_version", "by_entity", "by_invoice", "by_item", "by_key", "by_location", "by_effective_date")}
    for f in evidence["facts"]:
        for name, key in (("by_entity", f.entity_id), ("by_key", f.fact_key),
                          ("by_location", f.locator.sheet or f.locator.region),
                          ("by_effective_date", f.normalized_value if f.value_type == "date" else "")):
            if key:
                index[name].setdefault(key, []).append(f.fact_id)
    current = {}
    for card in cards:
        name = card["identification"]["name"]
        version = card.get("document_version_id", name)
        ids = [i for i, f in active.items() if f["source_document"] == name]
        index["by_document_version"][version] = ids
        entity = active[ids[0]]["entity_id"] if ids else "document:"+name
        inv = card.get("invoice") or {}
        if entity.startswith("invoice:"):
            index["by_invoice"].setdefault(entity, []).extend(ids)
        date_fact = inv.get("header", {}).get("invoice_date", {})
        if date_fact.get("normalized"):
            index["by_effective_date"].setdefault(date_fact["normalized"], []).extend(ids)
        for line in inv.get("lines", []):
            item = line["fields"].get("item_code")
            if item:
                row_ids = [evidence["links"][f["fact_id"]] for f in line["fields"].values() if f["fact_id"] in evidence["links"]]
                index["by_item"].setdefault(str(item["normalized"]), []).extend(row_ids)
        for finding in inv.get("findings", []):
            inputs = finding.get("facts", [])
            if finding["code"].startswith("ARITHMETIC_"):
                inputs = [i for c in inv.get("checks", []) if c["check"] == finding["code"][11:] and c["scope"] == finding.get("scope") for i in c["inputs"]]
            linked = [evidence["links"][i] for i in inputs if i in evidence["links"]] or ids
            key = sha(RULE_VERSION, finding["code"], entity, finding.get("scope", finding.get("key", "document")))[:24]
            current[key] = dict(finding, finding_id=key, entity_id=entity, rule_id=finding["code"],
                                rule_version=RULE_VERSION, input_evidence_ids=sorted(set(linked)))
            finding.update(finding_id=key, entity_id=entity, rule_id=finding["code"], rule_version=RULE_VERSION,
                           input_evidence_ids=sorted(set(linked)), claim_revision=revision)
    for finding in duplicates:
        names = sorted(finding["documents"])
        ids = [i for i, f in active.items() if f["source_document"] in names]
        key = sha(RULE_VERSION, finding["code"], names)[:24]
        current[key] = dict(finding, finding_id=key, entity_id="documents:"+"|".join(names),
                            rule_id=finding["code"], rule_version=RULE_VERSION, input_evidence_ids=sorted(ids))
        finding.update(finding_id=key, entity_id=current[key]["entity_id"], rule_id=finding["code"],
                       rule_version=RULE_VERSION, input_evidence_ids=sorted(ids), claim_revision=revision)
    for group in evidence["conflicts"]:
        fs = [f for f in evidence["facts"] if f.conflict_group == group]
        key = sha(RULE_VERSION, "ENTITY_VALUE_CONFLICT", fs[0].entity_id, fs[0].fact_key)[:24]
        current[key] = dict(finding_id=key, entity_id=fs[0].entity_id, rule_id="ENTITY_VALUE_CONFLICT",
            rule_version=RULE_VERSION, input_evidence_ids=[f.fact_id for f in fs], finding="Conflicting source readings require reconciliation")
    history = state.setdefault("findings", {})
    for key, finding in current.items():
        old = history.get(key)
        if old:
            updated = dict(old)
            if old["status"] == "SUPERSEDED" or old["input_evidence_ids"] != finding["input_evidence_ids"]:
                transition(updated, "OPEN", revision, finding["input_evidence_ids"], "active evidence changed")
            updated.update({k: v for k, v in finding.items() if k not in ("status", "input_evidence_ids")})
        else:
            updated = transition(finding, "OPEN", revision, finding["input_evidence_ids"], "finding first observed")
        history[key] = updated
        register_dependency(state, key, updated["rule_id"], updated["input_evidence_ids"])
    active_entities = {f["entity_id"] for f in active.values()}
    for key, finding in history.items():
        if key not in current and finding["status"] not in ("RESOLVED", "SUPERSEDED"):
            status = "RESOLVED" if finding["entity_id"] in active_entities else "SUPERSEDED"
            inputs = finding["input_evidence_ids"] + [i for i, f in active.items() if f["entity_id"] == finding["entity_id"]]
            transition(finding, status, revision, inputs, "rule no longer reports discrepancy" if status == "RESOLVED" else "source evidence superseded/removed")
    state.update(evidence_facts=all_facts, active_evidence_ids=sorted(active), claim_evidence_index=index,
        previous_revision=state.get("claim_revision", 0), claim_revision=revision,
        delta=dict(delta, affected_entities=entities, invalidated_results=affected),
        affected_comparisons={entity: [i for i, f in active.items() if f["entity_id"] == entity] for entity in entities})
    return state
