"""API display-precedence probe (offline, synthetic, zero provider / network).

Answers, through the CURRENT code, the two questions of the verification request:
  A. A valid case-record (API) claim number and a DIFFERENT claim number the claim
     correspondence pairs with the same policy -- what prints in the Fire ILA's
     "Insurers' Claim No." field, and what the Builder is handed?
  B. A case-record (API) policy period and a different period on the policy schedule --
     what does the prefetch's identity step leave in `policy_period` (the field the
     Fire ILA prints as PERIOD OF INSURANCE)?
Synthetic identifiers only (QZ...). Writes nothing outside stdout.
"""
import copy
import json
import os
import socket
import sys

ROOT = r"D:\New_2.0"
sys.path.insert(0, ROOT)
os.chdir(ROOT)
sys.stdout.reconfigure(encoding="utf-8")


def boom(*a, **k):
    raise RuntimeError("network / provider call attempted")


socket.socket.connect = boom
socket.create_connection = boom
import backend.env_loader as EL  # noqa: E402
EL.load_project_env = lambda *a, **k: None
from backend.llm import router as RT  # noqa: E402
for n in ("_cloud_complete", "_openai_complete", "_claude_complete"):
    if hasattr(RT, n):
        setattr(RT, n, boom)
from backend.api import report as R  # noqa: E402
from backend.rag import policy_particulars as PP  # noqa: E402
from backend.rag import repo_fill as RF  # noqa: E402

POL, API_CLAIM, DOC_CLAIM = "QZ-11-2222-0001", "QZCLM-API-0005", "QZCLM-CORR-0001"
out = {}

# ---- A. claim number -------------------------------------------------------------
raw = {"insurer_claim_no": API_CLAIM, "policy_no": POL,
       PP.PARTICULARS_KEY: json.dumps({"primary": {"policy_no": POL}, "related": [],
                                       "claim_references": [{"claim_no": DOC_CLAIM, "policy_no": POL,
                                                             "documents": ["Qzz intimation mail.pdf"]}]})}
prov = {"insurer_claim_no": {"source": "website_api"}, "policy_no": {"source": "website_api"}}
cn, res = R.report_claim_no(copy.deepcopy(raw), prov, {})
out["A1 report_claim_no (one rule, both departments, both renderers)"] = {"printed_value": cn, **res}
model = R.compose_fire_ila({"raw_fields": copy.deepcopy(raw), "field_provenance": prov,
                            "department": "Fire", "report_type": "ILA"})
row = [p for p in model["provenance"] if p.get("field") == "Insurers' Claim No."]
out["A2 Fire ILA composer: Insurers' Claim No."] = row[0] if row else "row not found"
out["A2 Fire ILA page-1 claim_no"] = (model.get("page1") or {}).get("claim_no")
# no competition: the API claim number alone
raw_nc = dict(raw, **{PP.PARTICULARS_KEY: json.dumps({"primary": {"policy_no": POL}, "related": [],
                                                      "claim_references": []})})
out["A3 no competing number: printed"] = R.report_claim_no(raw_nc, prov, {})[0]

# ---- B. policy period --------------------------------------------------------------
repo = {"documents": {"Qzz schedule.pdf": {"doc_type": "POLICY", "fields": {
            "policy_no": POL, "policy_period": "From 01-JUL-25 To 30-JUN-26 Midnight",
            "policy_structure": {"sum_insured_rows": []}}}},
        "by_field": {}, "doc_types": {"Qzz schedule.pdf": "POLICY"}, "_cache_bundle": ""}
fields = {"policy_no": POL, "policy_period": "From 23 Jul 2026 To 22 Jul 2027", "date_of_loss": "27 Aug 2026"}
fprov = {k: {"source": "website_api"} for k in fields}
api_period = fields["policy_period"]
RF.apply_policy_identity(repo, fields, fprov)
out["B1 apply_policy_identity (runs AFTER _restore_api_authoritative in the prefetch)"] = {
    "api_value": api_period, "policy_period_after": fields["policy_period"],
    "provenance_after": fprov["policy_period"], "fact_conflicts": fields.get("_fact_conflicts", "")}
f2 = {"raw_fields": dict(fields), "field_provenance": fprov, "department": "Fire", "report_type": "ILA"}
m2 = R.compose_fire_ila(f2)
row = [p for p in m2["provenance"] if p.get("field") == "Period of Insurance"]
out["B2 Fire ILA composer: Period of Insurance"] = row[0] if row else "row not found"

print(json.dumps(out, ensure_ascii=False, indent=1))

# ---- C. (fixes pass) the Fire prefetch mode and the Fire Builder hand-over -------------
fields_f = {"policy_no": POL, "policy_period": api_period, "date_of_loss": "27 Aug 2026"}
fprov_f = {k: {"source": "website_api"} for k in fields_f}
ident_f = RF.apply_policy_identity(copy.deepcopy(repo), fields_f, fprov_f, api_display=True)
out["C1 apply_policy_identity(api_display=True) -- the Fire department prefetch"] = {
    "policy_period_after": fields_f["policy_period"], "provenance_after": fprov_f["policy_period"],
    "document_period": ident_f.get("document_period"), "validity_on_contract_period": ident_f.get("validity"),
    "fact_conflicts": fields_f.get("_fact_conflicts")}
cn_f, res_f = R.report_claim_no(copy.deepcopy(raw), prov, {}, api_first=True)
out["C2 report_claim_no(api_first=True) -- the Fire ILA rule"] = {"printed_value": cn_f, **res_f}
handed_f = R._with_regarding_full(copy.deepcopy(raw), prov, fire=True)
out["C3 Fire Builder hand-over insurer_claim_no"] = handed_f.get("insurer_claim_no")
handed_e = R._with_regarding_full(copy.deepcopy(raw), prov, fire=False)
out["C4 non-Fire Builder hand-over insurer_claim_no (unchanged rule)"] = handed_e.get("insurer_claim_no")
print(json.dumps(out, indent=1, ensure_ascii=False))
