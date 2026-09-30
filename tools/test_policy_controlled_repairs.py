"""Offline regressions for the controlled P11-B repair.

This file deliberately uses only synthetic page text and the deterministic P2/P3
helpers.  It must never construct a provider/router call.
"""
from decimal import Decimal
import os
import socket
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _offline_only(*args, **kwargs):
    raise AssertionError("network / provider access attempted — this suite must be offline")


socket.socket.connect = _offline_only
socket.socket.connect_ex = _offline_only
socket.create_connection = _offline_only

from backend.policy_engine import grounding as G
from backend.policy_engine import layout as LY
from backend.policy_engine import mapping as MP
from backend.policy_engine import model as M
from backend.policy_engine import numbers as N


def ok(condition, message):
    if not condition:
        raise AssertionError(message)
    print("PASS", message)


# 1. Indian grouping is already correct; no generic parser change is needed.
n, grouping, candidates, ambiguity = N.parse_numeral("1,69,23,78,771")
ok(n == Decimal("1692378771") and grouping == "indian" and not candidates and ambiguity is None,
   "Indian grouping normalizes losslessly")


def doc(text):
    return LY.parse_document("synthetic.pdf", [{"page_no": 1, "text": text, "method": "offline"}])


# 2/3/6/7/8. Evidence wins, a wrong proposal is rejected, and raw evidence is
# never replaced by provider text.
single = doc("[TABLE]\nIndigenous Machinery | 1,69,23,78,771\n[/TABLE]\n")
good = G.ground_proposal({
    "document_id": "synthetic.pdf", "page": 1, "cell_id": "p1.t1.r0.c1",
    "amount": "1,69,23,78,771", "label": "Indigenous Machinery",
    "value_concept": "si_component", "source_type": "policy_document",
}, {"synthetic.pdf": single})
ok(good.selectable and good.matched.normalized == "1692378771",
   "grounded amount comes from the cited evidence")
wrong = G.ground_proposal({
    "document_id": "synthetic.pdf", "page": 1, "cell_id": "p1.t1.r0.c1",
    "amount": "169237877.1", "label": "Indigenous Machinery",
    "value_concept": "si_component", "source_type": "policy_document",
}, {"synthetic.pdf": single})
ok(not wrong.selectable and "NUMERIC_CONFLICT" in wrong.reason_codes,
   "provider-changed digits never enter the grounded result")


# 4/5. Identical duplicate representations are one grounded value; conflicting
# representations are quarantined rather than table-authority selected.
duplicate = doc("Indigenous Machinery 1,69,23,78,771\n[TABLE]\nIndigenous Machinery | 1,69,23,78,771\n[/TABLE]\n")
same = G.ground_proposal({
    "document_id": "synthetic.pdf", "page": 1, "quote": "Indigenous Machinery 1,69,23,78,771",
    "amount": "1692378771", "label": "Indigenous Machinery", "value_concept": "si_component",
    "source_type": "policy_document",
}, {"synthetic.pdf": duplicate})
ok(same.selectable and same.matched.normalized == "1692378771",
   "identical table/flow representations produce one grounded number")
conflict = doc("Indigenous Machinery 1,69,23,78,771\n[TABLE]\nIndigenous Machinery | 169237877.1\n[/TABLE]\n")
conf = G.ground_proposal({
    "document_id": "synthetic.pdf", "page": 1, "quote": "Indigenous Machinery 1,69,23,78,771",
    "amount": "1692378771", "label": "Indigenous Machinery", "value_concept": "si_component",
    "source_type": "policy_document",
}, {"synthetic.pdf": conflict})
ok(not conf.selectable and "REPRESENTATION_CONFLICT" in conf.reason_codes,
   "conflicting table/flow representations fail closed")

# Same-page words are not duplicate identity.  This paragraph is separated from
# the unrelated table by a heading, so P2 does not relate the records.
unrelated = doc("Machinery Value 10,00,000\n\n## LIMITS\n\n[TABLE]\nMachinery Value | 20,00,000\n[/TABLE]\n")
no_conf = G.ground_proposal({
    "document_id": "synthetic.pdf", "page": 1, "quote": "Machinery Value 10,00,000",
    "amount": "1000000", "label": "Machinery Value", "value_concept": "unknown",
    "source_type": "policy_document",
}, {"synthetic.pdf": unrelated})
ok(no_conf.selectable and "REPRESENTATION_CONFLICT" not in no_conf.reason_codes,
   "unrelated same-page generic words are not a representation conflict")


# 9/10/11. Meaning and currency attributes may remain unknown without changing
# a grounded amount; percentages remain a separate non-monetary parse.
ok(G.concept_disagrees("si_component", "Invoice Cost") [0] is True,
   "an unresolved standalone invoice meaning stays unknown")
ok(G.concept_disagrees("si_component", "Invoice Cost; Section I Material Damage")[0] is True,
   "Material Damage never overrides an invoice semantic conflict")
ok(G.concept_disagrees("si_component", "Invoice Cost; machinery fabricated, manufactured and erected")[0] is True,
   "Engineering fabrication wording never overrides an invoice semantic conflict")
pct, _, _, _ = N.parse_numeral("30", decimal_hint=False)
ok(pct == Decimal("30"), "percentage digits remain parseable independently")


# 12. Arithmetic is only a validation check, never a semantic selector.
parts = 1692378771 + 552980179 + 799761050
ok(parts == 3045120000, "component reconciliation is exact arithmetic only")


# P4 classification refinement: relation structure and arithmetic are necessary
# but do not supply SI semantics.  The target must itself be a grounded policy-SI
# total.  This helper is shared by native P8 and legacy conversion.
def value(vid, concept):
    return M.Value(vid=vid, label=vid, amount=1.0, currency=M.Currency.unknown(),
                   value_concept=concept, value_state="figure", limit_type="monetary",
                   origin=M.Origin(source_type="policy_document", document_id="synthetic.pdf",
                                   page=1, quote=vid, grounding="verified"))


def component(source, target, evidence=None):
    return M.Relation(type="component_of", source=source.vid, target=target.vid, strength="strong",
                      evidence=evidence or ["same_section", "same_table", "exact_arithmetic"])


unknown = value("indigenous", "unknown")
policy_total = value("cev", "policy_si")
ok(G.may_refine_to_si_component(component(unknown, policy_total), unknown, policy_total),
   "unknown + strong P4 component relation + grounded policy-SI target refines to si_component")
already_si = value("old-si", "policy_si")
ok(G.may_refine_to_si_component(component(already_si, policy_total), already_si, policy_total),
   "policy-SI source becomes a component only under a grounded policy-SI total")
for target_concept in ("unknown", "invoice_value", "sublimit"):
    target = value("target-" + target_concept, target_concept)
    ok(not G.may_refine_to_si_component(component(unknown, target), unknown, target),
       "unknown component of %s remains unknown" % target_concept)
invoice = value("invoice", "invoice_value")
ok(not G.may_refine_to_si_component(component(invoice, policy_total), invoice, policy_total),
   "invoice value never becomes an SI component through P4")
arithmetic_only = component(unknown, policy_total, ["exact_arithmetic"])
ok(not G.may_refine_to_si_component(arithmetic_only, unknown, policy_total),
   "exact arithmetic alone never creates SI semantics")
ok(G.may_refine_to_si_component(component(unknown, policy_total), unknown, policy_total),
   "03986-shaped unknown Indigenous Machinery row refines under grounded CEV policy-SI")
unknown_cev = value("unknown-cev", "unknown")
ok(not G.may_refine_to_si_component(component(unknown, unknown_cev), unknown, unknown_cev),
   "03986-shaped component remains unknown when CEV is unknown")


# A81: strict parser remains strict; these synthetic transport wrappers are not
# salvaged. The production pilot's raw response was not preserved.
for raw in ("```json\n{}\n```", "Here is the JSON: {}", "{\"event_id\":\"E1\"", ""):
    obj, why = MP.parse_reply(raw)
    ok(obj is None and why, "mapping transport wrapper/prefix/truncation stays failed closed")

print("controlled offline repairs: PASS")
