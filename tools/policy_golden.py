"""Policy golden specification — loader and validator (P0A.1).

Shared by tools/test_policy_golden_spec.py and tools/policy_scorecard.py.
Offline, stdlib + jsonschema (declared in requirements-dev.txt); imports nothing
from backend/.

    backend/data/policy_ontology.json   the ONE source of every enum
                              kind=control -> closed enum
                              kind=domain  -> listed value OR {value, recognition: unknown}
    golden.schema.json        structure; {"x-ontology": KEY} nodes resolved from the ontology
    load_golden(path)         golden with policy_truth_ref inlined (scenario goldens share
                              one policy truth file)
    validate(golden)          -> list of error strings ([] = valid)

semantic_errors() adds what a JSON schema cannot express: ids that must exist,
derivation-role limits, the must_never_be_primary_si gate on the expected answer,
unknown-term discipline, and "a printed heading is not cover" for engaged sections.
"""
from __future__ import annotations

import copy
import io
import json
import os
from typing import Any, Dict, List, Optional

import jsonschema

GOLDEN_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "golden", "policy")
# The production ontology is the ONE source (P1 moved it out of tools/).
ONTOLOGY_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                             "backend", "data", "policy_ontology.json")
SCHEMA_PATH = os.path.join(GOLDEN_DIR, "golden.schema.json")


def _load(path: str) -> Any:
    with io.open(path, encoding="utf-8") as fh:
        return json.load(fh)


def load_ontology() -> Dict[str, Any]:
    return {k: v for k, v in _load(ONTOLOGY_PATH).items()
            if isinstance(v, dict) and "values" in v}


def resolved_schema(ontology: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    onto = ontology or load_ontology()
    schema = copy.deepcopy(_load(SCHEMA_PATH))

    def walk(node):
        if isinstance(node, dict):
            if "x-ontology" in node:
                key = node["x-ontology"]
                if key not in onto:
                    raise KeyError("schema references unknown ontology key %r" % key)
                ent = onto[key]
                if ent["kind"] == "domain":
                    return {"anyOf": [{"enum": list(ent["values"])},
                                      {"$ref": "#/$defs/unknown_term"}]}
                return {"enum": list(ent["values"])}
            return {k: walk(v) for k, v in node.items()}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    return walk(schema)


def load_golden(path: str) -> Dict[str, Any]:
    """A golden with its policy_truth_ref (relative to the golden file) inlined."""
    g = _load(path)
    ref = g.get("policy_truth_ref")
    if ref:
        g = dict(g)
        g["policy_truth"] = _load(os.path.join(os.path.dirname(path), ref))
        del g["policy_truth_ref"]
    return g


def _term(v: Any) -> str:
    return v["value"] if isinstance(v, dict) else str(v or "")


def semantic_errors(g: Dict[str, Any], ontology: Dict[str, Any]) -> List[str]:
    errs: List[str] = []
    pt, ed = g.get("policy_truth") or {}, g.get("expected_derivation") or {}
    values = {v["vid"]: v for v in pt.get("values") or []}
    pids = {p["pid"] for p in pt.get("provisions") or []}
    sections = {s["sid"]: s for s in pt.get("sections") or []}
    known_ids = set(values) | pids | set(sections)

    # An unknown domain term must really be unknown: a listed value is written plainly.
    # ponytail: checked against the union of all domain lists, per-field lists if a
    # collision between two domains ever matters.
    listed = set()
    for ent in ontology.values():
        if ent["kind"] == "domain":
            listed |= set(ent["values"])

    def scan(node, path):
        if isinstance(node, dict):
            if node.get("recognition") == "unknown" and set(node) == {"value", "recognition"}:
                if node["value"] in listed:
                    errs.append("%s: %r is a listed ontology value; write it plainly"
                                % (path, node["value"]))
                return
            for k, v in node.items():
                scan(v, path + "/" + k)
        elif isinstance(node, list):
            for i, v in enumerate(node):
                scan(v, "%s/%d" % (path, i))
    scan(g, "")

    for s in ed.get("applicable_sections") or []:
        sec = sections.get(s["sid"])
        if sec is None:
            errs.append("applicable section %r not in policy_truth.sections" % s["sid"])
        elif sec["insuring_status"] != "granted":
            errs.append("applicable section %r has insuring_status %s — a printed heading is not cover"
                        % (s["sid"], sec["insuring_status"]))
    for vid in (ed.get("operative_value") or {}).get("vids") or []:
        if vid not in values:
            errs.append("operative_value vid %r not in policy_truth.values" % vid)

    never = set(ontology["never_operative_primary"]["values"])
    banned = {x.strip().lower() for x in g.get("must_never_be_primary_si") or []}
    for r in ed.get("derivation_roles") or []:
        v = values.get(r["vid"])
        if v is None:
            errs.append("derivation_roles vid %r not in policy_truth.values" % r["vid"])
            continue
        if r["role"] in ("operative_primary", "operative_primary_candidate"):
            if v["value_concept"] in never:
                errs.append("%s has value_concept %s and cannot be %s"
                            % (r["vid"], v["value_concept"], r["role"]))
            if v["label"].strip().lower() in banned:
                errs.append("%s (%s) is in must_never_be_primary_si but is %s"
                            % (r["vid"], v["label"], r["role"]))

    for key in ("sublimits", "addons", "exclusions", "warranties", "section_decisions"):
        for item in ed.get(key) or []:
            ref = item.get("vid") or item.get("pid") or item.get("sid")
            if ref not in known_ids:
                errs.append("%s refers to %r, not in policy_truth" % (key, ref))
    exc = ed.get("excess") or {}
    for ref in ([exc.get("vid")] if exc.get("vid") else []) + list(exc.get("candidates") or []):
        if ref not in values:
            errs.append("excess refers to %r, not in policy_truth.values" % ref)
    for rel in pt.get("relations") or []:
        for end in ("source", "target"):
            if rel[end] not in known_ids:
                errs.append("relation %s %r not in policy_truth" % (end, rel[end]))
    return errs


def validate(g: Dict[str, Any], ontology: Optional[Dict[str, Any]] = None,
             schema: Optional[Dict[str, Any]] = None) -> List[str]:
    onto = ontology or load_ontology()
    sch = schema or resolved_schema(onto)
    validator = jsonschema.Draft202012Validator(sch)
    errs = ["%s: %s" % ("/".join(map(str, e.absolute_path)) or "<root>", e.message)
            for e in sorted(validator.iter_errors(g), key=lambda e: list(map(str, e.absolute_path)))]
    return errs or semantic_errors(g, onto)
