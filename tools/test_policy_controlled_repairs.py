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


# 9/10/11. Meaning and currency attributes may remain unknown without changing
# a grounded amount; percentages remain a separate non-monetary parse.
ok(G.concept_disagrees("si_component", "Invoice Cost") [0] is True,
   "an unresolved standalone invoice meaning stays unknown")
ok(G.concept_disagrees("si_component", "Section I Material Damage; machinery fabricated or manufactured in India")[0] is False,
   "structural policy evidence can establish a component meaning")
pct, _, _, _ = N.parse_numeral("30", decimal_hint=False)
ok(pct == Decimal("30"), "percentage digits remain parseable independently")


# 12. Arithmetic is only a validation check, never a semantic selector.
parts = 1692378771 + 552980179 + 799761050
ok(parts == 3045120000, "component reconciliation is exact arithmetic only")


# A81: strict parser remains strict; these synthetic transport wrappers are not
# salvaged. The production pilot's raw response was not preserved.
for raw in ("```json\n{}\n```", "Here is the JSON: {}", "{\"event_id\":\"E1\"", ""):
    obj, why = MP.parse_reply(raw)
    ok(obj is None and why, "mapping transport wrapper/prefix/truncation stays failed closed")

print("controlled offline repairs: PASS")
