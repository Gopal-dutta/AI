"""Offline checks for atomic P8 response/native checkpoints, outbound guard wiring and the audit-bound
historical unknown-cost acknowledgement (no provider transport anywhere)."""

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)

import copy
import json
import jsonschema
import os
import re
import socket
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

def boom(*a, **k):
    raise AssertionError("unexpected network/provider access")

socket.socket.connect = socket.socket.connect_ex = socket.create_connection = boom
from backend.llm import router as R
R._cloud_complete = R._openai_complete = R._claude_complete = boom
# `.env` is reloaded with override=True by every module imported later (report generation imports several):
# without this stub DOC_REPO_DIR / UPLOAD_DIR / REPORTS_DIR snap back to the REAL storage mid-test (CLAUDE.md §13).
import backend.env_loader as _env_loader
_env_loader.load_project_env = lambda *a, **k: ""
from backend.policy_engine import extract as EX
from backend.policy_engine import claim as CL
from backend.policy_engine import mapping as MP
from backend.policy_engine import model as M
from policy_validation_runner import (Checkpoints, OutboundGuard, atomic_install_json, atomic_install_bundle,
                                     recover_install_bundle, p8_read, p9_map,
                                     visible_text_leaks, write_report_snapshot, STAGES, StageMachine,
                                     atomic_json, run_production, sha256_json, ProviderGuardStop,
                                     report_identity, artifact_current, main as runner_main,
                                     MappingIncomplete as PVR_MappingIncomplete, install_attempt as PVR_install_attempt)

base = Path(ROOT / "tools/golden/policy/p8")
pages = json.loads((base / "documents.json").read_text(encoding="utf-8"))["documents"]["syn_p8_schedule.pdf"]
reply = json.loads((base / "replies.json").read_text(encoding="utf-8"))["syn_p8_schedule.pdf"]
unit_re = re.compile(r"read it to the end\): ([^\n]+)")

class Fake:
    def __init__(self): self.calls = 0
    def __call__(self, prompt, prefix, mt):
        self.calls += 1
        match = unit_re.search(prompt)
        units = [x.strip() for x in match.group(1).split(",")] if match else []
        data = {"units_completed": units, "core": [], "sections": [], "values": [], "provisions": [],
                "co_insurance": [], "references": [], "locations": [], "effects": [], "subjects": []}
        return json.dumps(data, ensure_ascii=False), True

with tempfile.TemporaryDirectory() as td:
    cp = Checkpoints(td)
    fake = Fake()
    original_todict = EX.DocumentRead.to_dict
    def crash_before_native(self):
        raise RuntimeError("injected crash after P8 replies, before native serialization")
    EX.DocumentRead.to_dict = crash_before_native
    try:
        p8_read(cp, "syn_p8_schedule.pdf", pages, fake)
    except RuntimeError:
        pass
    finally:
        EX.DocumentRead.to_dict = original_todict
    raw_files = list((Path(td) / "p8/attempts").glob("*.json"))
    assert raw_files and all(json.loads(p.read_text(encoding="utf-8"))["raw_reply"] for p in raw_files)
    paid = fake.calls
    # Resume replays the exact response from disk; no provider call is repeated.
    read = p8_read(cp, "syn_p8_schedule.pdf", pages, fake)
    assert read.policy is not None and fake.calls == paid
    installed_native = cp.read(next((Path(td) / "p8").glob("*.native.json")))
    cp_installed = Checkpoints(Path(td) / "new-audit")
    assert p8_read(cp_installed, "syn_p8_schedule.pdf", pages, fake, installed=installed_native).policy is not None
    assert fake.calls == paid
    again = p8_read(cp, "syn_p8_schedule.pdf", pages, fake)
    assert again.policy is not None and fake.calls == paid
    changed_pages = copy.deepcopy(pages)
    changed_pages[0]["text"] += "\nSchedule note: source revision B."
    p8_read(cp, "syn_p8_schedule.pdf", changed_pages, fake)
    assert fake.calls > paid  # changed source SHA must never reuse stale raw/native data
    current_version = EX.EXTRACT_VERSION
    try:
        EX.EXTRACT_VERSION = current_version + ".stale-test"
        before_version_change = fake.calls
        p8_read(cp_installed, "syn_p8_schedule.pdf", pages, fake, installed=installed_native)
        assert fake.calls > before_version_change
    finally:
        EX.EXTRACT_VERSION = current_version

fake_out = lambda *a, **k: "fake-only"
guard = OutboundGuard("case-A", {"policy_read"}, 0.5, fake_out)
with guard.installed():
    for case, op in (("case-B", "policy_read"), ("case-A", "report")):
        try:
            with R.case_scope(case, op): R._cloud_complete("prompt")
            raise AssertionError("guard should reject unauthorized operation")
        except ProviderGuardStop:
            pass
    with R.case_scope("case-A", "policy_read"):
        assert R._cloud_complete("prompt") == "fake-only"
assert guard.calls == 1

def priced_fake(*a, **k): return "priced-fake"
priced_fake.last_metadata = {"cost_usd": 0.4}
cap = OutboundGuard("case-A", {"policy_read"}, 0.4, priced_fake)
with cap.installed():
    with R.case_scope("case-A", "policy_read"): assert R._cloud_complete("first") == "priced-fake"
    try:
        with R.case_scope("case-A", "policy_read"): R._cloud_complete("second")
        raise AssertionError("cap must block before the next outbound call")
    except ProviderGuardStop:
        pass
assert cap.calls == 1 and cap.estimated_cost_usd == 0.4

# Each configured provider operation is routed through the installed outbound poison.
for operation in ("policy_read", "policy_mapping"):
    allowed = OutboundGuard("case-A", {operation}, 1.0, fake_out)
    with allowed.installed(), R.case_scope("case-A", operation):
        outcome = R.call_with_completion(R.get_router(), "cached_complete", "authorized fake",
                                         cache_context="fixed prefix", task="deep", max_tokens=20)
        assert outcome.complete and outcome.text == "fake-only"
    assert allowed.calls == 1
blocked_render = OutboundGuard("case-A", set(), 1.0, fake_out)
with blocked_render.installed():
    try:
        with R.case_scope("case-A", "report_narrative"):
            R.call_with_completion(R.get_router(), "cached_complete", "renderer must not call",
                                   cache_context="", task="deep", max_tokens=20)
        raise AssertionError("renderer provider operation must be denied")
    except ProviderGuardStop:
        pass
assert blocked_render.calls == 0

unknown = OutboundGuard("case-A", {"policy_read"}, 1.0, lambda *a, **k: "unpriced")
with unknown.installed():
    with R.case_scope("case-A", "policy_read"): R._cloud_complete("first; caller can checkpoint this")
    try:
        with R.case_scope("case-A", "policy_read"): R._cloud_complete("second")
        raise AssertionError("unknown cost must block the next outbound")
    except ProviderGuardStop:
        pass
assert unknown.calls == 1 and unknown.unknown_cost

with tempfile.TemporaryDirectory() as td:
    root = Path(td); old = root / "case.json"; replacement = root / "new.json"
    old.write_text('{"state":"old"}', encoding="utf-8")
    replacement.write_text('{"state":"new"}', encoding="utf-8")
    import unittest.mock
    replace_original = os.replace
    def crash_on_active_replace(src, dst):
        if Path(dst) == old: raise RuntimeError("crash before active replacement")
        return replace_original(src, dst)
    with unittest.mock.patch("policy_validation_runner.os.replace", crash_on_active_replace):
        try: atomic_install_json(replacement, old, root / "audit-backup")
        except RuntimeError: pass
    assert json.loads(old.read_text(encoding="utf-8")) == {"state": "old"}
    digest = atomic_install_json(replacement, old, root / "audit-backup")
    assert json.loads(old.read_text(encoding="utf-8")) == {"state": "new"}
    assert json.loads((root / "audit-backup/case.json.before.json").read_text(encoding="utf-8")) == {"state": "old"}
    cp = Checkpoints(root / "audit")
    ident = report_identity(digest, {"fields": {"x": "y"}}, {"d": 1}, {"m": 1}, "v2")
    snap = write_report_snapshot(cp, {"fields": {"x": "y"}}, ident)
    assert cp.read(snap)["case_state_sha256"] == digest
    assert cp.read(snap)["snapshot_identity"] == ident["snapshot_identity"]
    assert visible_text_leaks("client report clean") == []
    assert set(visible_text_leaks("_policy_mapping reason_code")) == {"_policy_mapping", "reason_code"}
    assert set(cp.read(cp.state_path)["stages"]) == set(STAGES)
    old.write_text('{"state":"old"}', encoding="utf-8")
    old2, new2 = root / "case-meta.json", root / "new-meta.json"
    old2.write_text('{"state":"old-meta"}', encoding="utf-8")
    new2.write_text('{"state":"new-meta"}', encoding="utf-8")
    journal = root / "audit/install-transaction.json"
    try:
        atomic_install_bundle({old: replacement.read_bytes(), old2: new2.read_bytes()}, root / "audit", journal,
                             fault_after=1)
    except RuntimeError:
        pass
    recovered = recover_install_bundle(journal)
    assert recovered["status"] == "complete"
    assert json.loads(old.read_text(encoding="utf-8")) == {"state": "new"}
    assert json.loads(old2.read_text(encoding="utf-8")) == {"state": "new-meta"}
    assert json.loads(Path(recovered["files"][0]["backup"]).read_text(encoding="utf-8")) == {"state": "old"}
    hits = {name: 0 for name in STAGES}
    handlers = {name: (lambda n=name: hits.__setitem__(n, hits[n] + 1) or {"identity": n})
                for name in STAGES}
    reusable = {name: (lambda: True) for name in STAGES}
    StageMachine(cp).run(handlers, reusable)
    assert all(v == 1 for v in hits.values())
    StageMachine(cp).run(handlers, reusable)
    assert all(v == 1 for v in hits.values())

# P9 uses the production strict mapper with a deterministic fixture policy/claim and a fake transport.
policy = M.PolicyModel.from_dict({
    "program_family": "standard_fire_special_perils", "recognition_level": "known_family",
    "documents": [{"doc": "schedule.pdf", "role": "schedule"}],
    "sections": [{"sid": "S1", "title": "Section I - Fire", "family": "property_damage",
                  "interest": "material_damage", "insuring_status": "granted", "heading_present": True,
                  "subject_matters": ["stock"]}],
    "values": [{"vid": "v1", "label": "Stock", "amount": 50000000,
                "currency": {"code": "INR", "status": "explicit", "evidence": {"quote": "Sum Insured INR", "page": 1}},
                "value_concept": "policy_si", "value_state": "figure", "limit_type": "monetary",
                "origin": {"source_type": "policy_document", "document_id": "schedule.pdf", "page": 1},
                "sid": "S1", "raw": "50000000", "subject_matter": "stock"}],
    "state": {"period": ["2026-01-01", "2026-12-31"], "status_at_loss": "in_period", "break_periods": []}})
claim = CL.build_claim_model([
    {"kind": "cause", "text": "fire broke out in the godown due to a short circuit",
     "source": {"category": "claim_form", "document_id": "claim.pdf", "page": 1,
                "quote": "Fire broke out in the godown due to a short circuit"}},
    {"kind": "subject", "ref": "s", "description": "stock of cotton bales",
     "source": {"category": "claim_form", "document_id": "claim.pdf", "page": 1,
                "quote": "Stock of cotton bales damaged"}},
    {"kind": "interest", "interest": "material_damage", "occurred": "true", "claimed": "true",
     "source": {"category": "claim_form", "document_id": "claim.pdf", "page": 1,
                "quote": "Stock of cotton bales damaged"}}])
claim_pages = {"claim.pdf": [{"page_no": 1, "text": "Fire broke out in the godown due to a short circuit. Stock of cotton bales damaged"}]}
assert MP.policy_records(policy) and claim.events

class MappingFake:
    def __init__(self): self.calls = 0
    def __call__(self, prompt, prefix, mt):
        self.calls += 1
        request = MP.parse_request(prompt)
        event = json.loads(prefix.split("===== CLAIM EVENT =====\n", 1)[1])
        records = [{"id": r["id"], "answer": M.open_answer(r["type"])} for r in request["records"]]
        return json.dumps({"event_id": request["event_id"], "records": records}), True

with tempfile.TemporaryDirectory() as td:
    cp = Checkpoints(td); fake = MappingFake(); original_write = cp.write
    def fail_before_mapping(path, value):
        if str(path).endswith(".mapping.json"):
            raise RuntimeError("crash immediately before mapping checkpoint")
        original_write(path, value)
    cp.write = fail_before_mapping
    try:
        p9_map(cp, policy, claim, claim_pages, fake)
    except RuntimeError:
        pass
    raw_paid = fake.calls
    assert list((Path(td) / "p9/attempts").glob("*.json")) and raw_paid > 0
    cp.write = original_write
    mapping = p9_map(cp, policy, claim, claim_pages, fake)
    assert mapping.version == MP.MAPPING_VERSION and mapping.status == "complete" and fake.calls == raw_paid
    # Persisted MappingResult is reused before the supplied callback can be reached.
    def forbidden(*a, **k): raise AssertionError("cached mapping repeated P9")
    assert p9_map(cp, policy, claim, claim_pages, forbidden).cache_key == mapping.cache_key
    # A crash after MappingResult replacement is recoverable without touching transport.
    mapping_file = next((Path(td) / "p9").glob("*.mapping.json"))
    mapping_file.unlink()
    original_write = cp.write
    def fail_after_mapping(path, value):
        original_write(path, value)
        if str(path).endswith(".mapping.json"):
            raise RuntimeError("crash immediately after MappingResult was atomically saved")
    cp.write = fail_after_mapping
    try: p9_map(cp, policy, claim, claim_pages, fake)
    except RuntimeError: pass
    cp.write = original_write
    count_after_saved_mapping = fake.calls
    assert p9_map(cp, policy, claim, claim_pages, forbidden).status == "complete"
    assert fake.calls == count_after_saved_mapping
    changed_policy = M.PolicyModel.from_dict(policy.to_dict())
    changed_policy.values[0].label += " revision"
    before_stale_policy = fake.calls
    p9_map(cp, changed_policy, claim, claim_pages, fake)
    assert fake.calls > before_stale_policy
    changed_claim = M.ClaimModel.from_dict(claim.to_dict())
    changed_claim.reported_cause += " revised"
    before_stale_claim = fake.calls
    p9_map(cp, policy, changed_claim, claim_pages, fake)
    assert fake.calls > before_stale_claim
    # Grounding is explicit metadata, not merely an opaque component of cache_key.
    current_key = MP.cache_key(policy, claim, MP.ground_claim(claim, claim_pages))
    current_mapping_path = cp.path("p9", current_key + ".mapping.json")
    checkpoint = cp.read(current_mapping_path)
    checkpoint["claim_grounding_sha256"] = "stale-grounding"
    cp.write(current_mapping_path, checkpoint)
    before_stale_grounding = fake.calls
    refreshed = p9_map(cp, policy, claim, claim_pages, fake)
    # A stale parsed checkpoint is rejected; the exact durable raw reply is
    # strictly reparsed offline, so no paid call is repeated.
    assert fake.calls == before_stale_grounding and refreshed.cache_key == current_key
    assert cp.read(current_mapping_path)["claim_grounding_sha256"] != "stale-grounding"
    current_mapping_version = MP.MAPPING_VERSION
    try:
        MP.MAPPING_VERSION = current_mapping_version + ".stale-test"
        before_version_change = fake.calls
        p9_map(cp, policy, claim, claim_pages, fake)
        assert fake.calls > before_version_change
    finally:
        MP.MAPPING_VERSION = current_mapping_version

zero = OutboundGuard("case-A", {"policy_read"}, 0.0, fake_out)
with zero.installed():
    try:
        with R.case_scope("case-A", "policy_read"): R._cloud_complete("prompt")
        raise AssertionError("zero cap should reject before outbound")
    except ProviderGuardStop:
        pass
assert zero.calls == 0

# Exercise the existing production document renderers directly on synthetic saved
# report state. Both use their normal production formatting code; outputs stay in
# a temporary directory, and the provider transport remains poisoned above.
import os
from backend.api import report as Report
render_dir = tempfile.mkdtemp(prefix="policy-validation-render-")
os.environ["REPORTS_DIR"] = render_dir
docx_path = Path(Report._render_docx({"department": "Engineering", "report_type": "ILA",
    "raw_fields": {}, "observations": {}, "sections": []}, "offline_synthetic"))
pdf_path = Path(Report._render_pdf({"department": "Engineering", "report_type": "ILA",
    "raw_fields": {}, "observations": {}, "sections": []}, "offline_synthetic"))
assert docx_path.is_file() and pdf_path.is_file()
from docx import Document as DocxDocument
docx_text = "\n".join(p.text for p in DocxDocument(docx_path).paragraphs)
try:
    import pdfplumber
    with pdfplumber.open(str(pdf_path)) as rendered_pdf:
        pdf_text = "\n".join(page.extract_text() or "" for page in rendered_pdf.pages)
except ImportError:
    from pypdf import PdfReader
    pdf_text = "\n".join(page.extract_text() or "" for page in PdfReader(str(pdf_path)).pages)
assert visible_text_leaks(docx_text) == [] and visible_text_leaks(pdf_text) == []
print("P8 raw-response crash/replay and native payload reuse: PASS; outbound guard fake-only checks: PASS")
print("Production DOCX/PDF render seams with poisoned network and leak scan: PASS")

# Durable orchestration matrix.  The handlers deliberately use the same checkpoint
# API as the production runner: a provider-shaped result is written before the
# injected fault, and restart consumes that result without increasing either
# counter.  Rendering artefacts are treated in exactly the same way.
CRASH_POINTS = (
    "p8_first_raw", "p8_all_raw", "p8_native", "after_policy", "after_all_p8",
    "p9_raw", "p9_mapping", "derive", "report_snapshot", "docx", "pdf",
)
with tempfile.TemporaryDirectory() as td:
    for crash_point in CRASH_POINTS:
        cp = Checkpoints(Path(td) / crash_point)
        calls = {"p8": 0, "p9": 0, "docx": 0, "pdf": 0}
        injected = [False]
        def checkpoint(name, value):
            path = cp.path("matrix", name + ".json")
            if not path.exists(): cp.write(path, value)
            return cp.read(path)
        def fault(name):
            if crash_point == name and not injected[0]:
                injected[0] = True
                raise RuntimeError("injected " + name)
        def p8_handler():
            if not cp.path("matrix", "p8-raw.json").exists():
                calls["p8"] += 1
            raw = checkpoint("p8-raw", {"raw_reply": "{}", "complete": True})
            fault("p8_first_raw")
            fault("p8_all_raw")
            if not cp.path("matrix", "p8-native.json").exists():
                checkpoint("p8-native", {"payload": {"version": EX.EXTRACT_VERSION}, "raw": raw})
            fault("p8_native")
            fault("after_policy")
            fault("after_all_p8")
            return checkpoint("p8-native", {})
        def p9_handler():
            if not cp.path("matrix", "p9-raw.json").exists():
                calls["p9"] += 1
            raw = checkpoint("p9-raw", {"raw_reply": "{}", "complete": True})
            fault("p9_raw")
            if not cp.path("matrix", "p9-mapping.json").exists():
                checkpoint("p9-mapping", {"mapping": {"version": MP.MAPPING_VERSION}, "raw": raw})
            fault("p9_mapping")
            return checkpoint("p9-mapping", {})
        def derive_handler():
            output = checkpoint("derive", {"complete": True})
            fault("derive")
            return output
        def snapshot_handler():
            output = checkpoint("snapshot", {"complete": True})
            fault("report_snapshot")
            return output
        def docx_handler():
            if not cp.path("matrix", "docx.json").exists():
                calls["docx"] += 1
                checkpoint("docx", {"sha256": "synthetic"})
            fault("docx")
            return checkpoint("docx", {})
        def pdf_handler():
            if not cp.path("matrix", "pdf.json").exists():
                calls["pdf"] += 1
                checkpoint("pdf", {"sha256": "synthetic"})
            fault("pdf")
            return checkpoint("pdf", {})
        handlers = {name: (lambda n=name: {"stage": n}) for name in STAGES}
        handlers.update({"P8_POLICY_DOCS": p8_handler, "P9_MAPPING": p9_handler,
                         "DERIVE_PROJECT": derive_handler, "REPORT_INPUT_SNAPSHOT": snapshot_handler,
                         "DOCX_RENDER": docx_handler, "PDF_RENDER": pdf_handler})
        reusable = {name: (lambda: True) for name in STAGES}
        inputs = {name: (lambda n=name: {"case": "synthetic", "stage": n}) for name in STAGES}
        try: StageMachine(cp).run(handlers, reusable, inputs)
        except RuntimeError as exc: assert str(exc) == "injected " + crash_point
        paid_before = dict(calls)
        StageMachine(cp).run(handlers, reusable, inputs)
        assert calls["p8"] == paid_before["p8"], (crash_point, paid_before, calls)
        if crash_point not in ("p8_first_raw", "p8_all_raw", "p8_native", "after_policy", "after_all_p8"):
            assert calls["p9"] == paid_before["p9"], (crash_point, paid_before, calls)
        assert cp.read(cp.state_path)["stages"]["DONE"]["status"] == "complete"
print("11-point synthetic checkpoint/restart matrix: PASS (zero repeated P8/P9 calls)")

# Full production runner integration, isolated from active storage.  Pages are
# injected through the existing stored_pages seam; no OCR fallback is available.
import contextlib
import hashlib
import io
import unittest.mock


class SimulatedCrash(BaseException):
    """A process kill: no semantic `except Exception` (the P9 mapper's included) may absorb it."""


REPORT_STAGES = {"REPORT_INPUT_SNAPSHOT", "DOCX_RENDER", "PDF_RENDER", "CLIENT_LEAK_SCAN", "DONE"}
SUMMARY_KEYS = ("repository_head", "git_clean", "case", "source_hashes", "engine", "extract_version",
                "mapping_version", "engine_suffix", "policy_side_documents", "deterministic_p8_windows",
                "oversized_atomic_units", "installed_reusable_native_reads", "audit_reusable_native_reads",
                "replayable_raw_response_checkpoints", "p9_checkpoint_state",
                "estimated_new_policy_read_attempts", "estimated_new_policy_mapping_calls",
                "new_run_spend_usd", "hard_cost_cap_usd", "allowed_operations", "report_provider_block",
                "through_report", "report_profile", "report_readiness")
results = {}

with tempfile.TemporaryDirectory() as td:
    from backend.rag import doc_repo as DR
    from backend.policy_engine import adapter as AD
    from backend.rag.ingestion import session_upload_dir
    old_repo_dir, old_upload_dir, old_reports_dir = (os.environ.get("DOC_REPO_DIR"),
        os.environ.get("UPLOAD_DIR"), os.environ.get("REPORTS_DIR"))
    os.environ["DOC_REPO_DIR"] = str(Path(td) / "repo")
    os.environ["UPLOAD_DIR"] = str(Path(td) / "uploads")
    os.environ["REPORTS_DIR"] = str(Path(td) / "reports")
    docs = json.loads((base / "documents.json").read_text(encoding="utf-8"))["documents"]
    stored_fixture = {"policy.pdf": docs["syn_p8_schedule.pdf"],
                      "endorsement.pdf": docs["syn_p8_endorsement.pdf"]}
    repo = {"doc_types": {"policy.pdf": "POLICY", "endorsement.pdf": "ENDORSEMENT"},
            "documents": {"policy.pdf": {"doc_type": "POLICY"},
                          "endorsement.pdf": {"doc_type": "ENDORSEMENT"}}}
    fixture_replies = json.loads((base / "replies.json").read_text(encoding="utf-8"))
    timeline = []                       # ordered PRINT / TRANSPORT marks across the whole section

    def running_stage(audit):
        try:
            stages = json.loads((Path(audit) / "run-state.json").read_text(encoding="utf-8"))["stages"]
        except (OSError, ValueError):
            return None
        return next((n for n in STAGES if stages.get(n, {}).get("status") == "running"), None)

    class Transport:
        """One fake for both seams: the P8/P9 call (prompt, prefix, max_tokens) and the provider transport
        behind the guard (prompt, cache_context=, task=, max_tokens=). Records kind, op, stage, request hash."""
        def __init__(self, audit=None, cost=0.01, fenced_p9=False, cross_type=False):
            self.audit, self.calls, self.fenced_p9, self.cross_type = audit, [], fenced_p9, cross_type
            self.last_metadata = {"cost_usd": cost, "model": "offline-fake"}
        def __call__(self, prompt, prefix=None, max_tokens=None, *, cache_context=None, task=None, **_):
            kind = "p9" if "===== POLICY RECORDS" in prompt else "p8"
            self.calls.append({"kind": kind, "op": getattr(R._call_state, "op", None),
                               "stage": running_stage(self.audit) if self.audit else None,
                               "request": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
                               "output_schema": _.get("output_schema")})
            timeline.append("TRANSPORT")
            if kind == "p9":
                request = MP.parse_request(prompt)
                # cross_type: the real p9.3 failure — well-formed JSON, every answer from ANOTHER type's vocabulary
                wrong = {"mapping_answer": "applicable", "applicability_answer": "uncertain",
                         "exclusion_engagement": "true"}
                records = [{"id": r["id"], "answer": wrong[M.answer_key(r["type"])] if self.cross_type
                            else M.open_answer(r["type"]), "claim_ids": [], "reason": "offline"}
                           for r in request["records"]]
                reply = {"event_id": request["event_id"], "records": records}
                if _.get("output_schema") is not None and not self.cross_type:
                    jsonschema.validate(reply, _["output_schema"])      # the fake honours THIS request's schema
                body = json.dumps(reply)
                # the real p9.2 failure: a complete, valid object wrapped in Markdown fences
                return ("```json\n" + body + "\n```" if self.fenced_p9 else body), True
            which = "syn_p8_endorsement.pdf" if "endorsement" in prompt.lower() else "syn_p8_schedule.pdf"
            result = copy.deepcopy(fixture_replies[which])
            result["units_completed"] = [x.strip() for x in unit_re.search(prompt).group(1).split(",")]
            return json.dumps(result), True
        def count(self, kind):
            return sum(1 for c in self.calls if c["kind"] == kind)
        def requests(self, kind):
            return {c["request"] for c in self.calls if c["kind"] == kind}
        def report_calls(self):
            return sum(1 for c in self.calls if c["stage"] in REPORT_STAGES)

    renders = {"docx": 0, "pdf": 0}
    orig_docx, orig_pdf = Report._render_docx, Report._render_pdf
    def counting_docx(report, sid):
        renders["docx"] += 1; return orig_docx(report, sid)
    def counting_pdf(report, sid):
        renders["pdf"] += 1; return orig_pdf(report, sid)

    def make_case(case_name, narrative=True, sub_type="Erection"):
        atomic_json(Path(DR._repo_path(case_name)), copy.deepcopy(repo))
        case_folder = Path(session_upload_dir(case_name)); case_folder.mkdir(parents=True, exist_ok=True)
        atomic_json(case_folder / "_api_fields.json", {"raw_summary": {"dateLoss": "18/08/2026",
            "causeLoss": "flood water damaged plant and machinery", "estimatedLoss": "100000"}})
        slot = {"department": "Engineering", "report_type": "ILA",
                "fields": {"ila_occurrence": "Saved offline occurrence."} if narrative else {},
                "field_provenance": {}, "detailed_observations": {}}
        if sub_type:
            slot["sub_type"] = sub_type
        atomic_json(case_folder / ".ingestion_meta.json", {"files": {}, "profiles": {},
                                                           "report_prefetches": {"engineering": slot}})

    def inside_temp():
        for path in (DR._repo_path("probe"), os.environ.get("UPLOAD_DIR", ""), os.environ.get("REPORTS_DIR", "")):
            assert str(Path(path).resolve()).startswith(str(Path(td).resolve())), ("left the temp tree", path)

    def run(case_name, audit, transport, fault_hook=None, through_report=True, report_type="ILA"):
        inside_temp()
        try:
            return run_production(case_name, audit, engine="v2", max_cost_usd=1.0, through_report=through_report,
                                  authorized=True, run_real=True, fake_transport=transport, fault_hook=fault_hook,
                                  report_type=report_type, out=lambda *_a, **_k: None)
        finally:
            inside_temp()

    def state(audit):
        return Checkpoints(audit).read(Checkpoints(audit).state_path)["stages"]

    try:
        with unittest.mock.patch.object(AD, "stored_pages", lambda *_a, **_k: copy.deepcopy(stored_fixture)), \
             unittest.mock.patch.object(Report, "_render_docx", counting_docx), \
             unittest.mock.patch.object(Report, "_render_pdf", counting_pdf):
            # ---- full production-wired end to end, then a zero-delta rerun -------------------------------
            case = "offline_runner_case"; make_case(case); audit = Path(td) / "audit"
            t = Transport(audit)
            outcomes = run(case, audit, t)
            assert outcomes["DONE"]["status"] == "complete"
            assert t.count("p8") > 0 and t.count("p9") > 0 and t.report_calls() == 0
            first = (t.count("p8"), t.count("p9"), dict(renders))
            outcomes = run(case, audit, t)
            assert outcomes["DONE"]["status"] == "complete"
            assert (t.count("p8"), t.count("p9"), dict(renders)) == first, "rerun repeated provider or render work"
            results["full production-wired fake end-to-end"] = "PASS"

            # ---- multi-document resume: Policy.PDF durable, endorsement interrupted ----------------------
            resume_case = "offline_runner_resume"; make_case(resume_case)
            resume_audit = Path(td) / "resume-audit"; rt_ = Transport(resume_audit)
            def stop_after_schedule(tag, **detail):
                if tag == "p8_document_complete" and detail.get("document") == "policy.pdf":
                    raise SimulatedCrash("after durable Policy.PDF")
            try:
                run(resume_case, resume_audit, rt_, stop_after_schedule)
                raise AssertionError("expected injected schedule/endorsement boundary stop")
            except SimulatedCrash:
                pass
            native = Checkpoints(resume_audit).read(Checkpoints(resume_audit).path("p8", sha256_json("policy.pdf")[:16] + ".native.json"))
            assert native and not native["payload"].get("incomplete_units"), native
            policy_requests = {c["request"] for c in rt_.calls if c["kind"] == "p8"}
            before = len(rt_.calls)
            final = run(resume_case, resume_audit, rt_)
            assert final["DONE"]["status"] == "complete"
            assert not ({c["request"] for c in rt_.calls[before:]} & policy_requests), "a completed request repeated"
            results["multi-document runner resume"] = "PASS"

            # ---- the production-wired 11-point crash matrix ---------------------------------------------
            production_faults = (
                ("p8_raw_saved", None), ("p8_all_raw_before_native", None),
                ("p8_native_saved", None), ("p8_document_complete", "policy.pdf"),
                ("p8_all_documents_complete", None), ("p9_raw_saved", None),
                ("p9_mapping_saved", None), ("derive_project", None),
                ("report_snapshot_saved", None), ("docx_saved", None), ("pdf_saved", None),
            )
            matrix = []
            for index, (point, document) in enumerate(production_faults, 1):
                matrix_case = "offline_matrix_%02d" % index; make_case(matrix_case)
                matrix_audit = Path(td) / ("matrix-%02d" % index)
                mt = Transport(matrix_audit)
                def matrix_fault(tag, **detail):
                    if tag == point and (document is None or detail.get("document") == document):
                        raise SimulatedCrash(point)
                r0 = dict(renders)
                try:
                    run(matrix_case, matrix_audit, mt, matrix_fault)
                    raise AssertionError("fault did not trigger: " + point)
                except SimulatedCrash as exc:
                    assert str(exc) == point
                st = state(matrix_audit)
                restart_stage = next(n for n in STAGES if st[n]["status"] in ("failed", "running"))
                first_p8, first_p9 = mt.count("p8"), mt.count("p9")
                first_req = {"p8": mt.requests("p8"), "p9": mt.requests("p9")}
                r1 = dict(renders)
                started = {n: st[n].get("started_at") for n in STAGES}
                mark = len(mt.calls)
                resumed = run(matrix_case, matrix_audit, mt)
                assert resumed["DONE"]["status"] == "complete"
                after = mt.calls[mark:]
                st2 = state(matrix_audit)
                row = {"n": index, "point": point, "restart_stage": restart_stage,
                       "first_p8": first_p8, "restart_p8": sum(c["kind"] == "p8" for c in after),
                       "first_p9": first_p9, "restart_p9": sum(c["kind"] == "p9" for c in after),
                       "repeat_p8": len({c["request"] for c in after if c["kind"] == "p8"} & first_req["p8"]),
                       "repeat_p9": len({c["request"] for c in after if c["kind"] == "p9"} & first_req["p9"]),
                       "first_docx": r1["docx"] - r0["docx"], "first_pdf": r1["pdf"] - r0["pdf"],
                       "restart_docx": renders["docx"] - r1["docx"], "restart_pdf": renders["pdf"] - r1["pdf"],
                       "report_calls": sum(c["stage"] in REPORT_STAGES for c in mt.calls),
                       "stages_rerun": [n for n in STAGES if st2[n].get("started_at") != started[n]],
                       "final": [n for n in STAGES if st2[n]["status"] == "complete"][-1]}
                assert row["repeat_p8"] == 0 and row["repeat_p9"] == 0, row
                assert row["report_calls"] == 0 and row["final"] == "DONE", row
                if index >= 6:                              # every P8 read is durable: no P8 again
                    assert row["restart_p8"] == 0, row
                if index >= 7:                              # the MappingResult is durable: no P9 again
                    assert row["restart_p9"] == 0, row
                matrix.append(row)
            assert len(matrix) == 11
            gen = lambda n: "generated" if n else "reused"
            print("\nPRODUCTION-WIRED CRASH MATRIX")
            print("%-3s %-26s %-22s %8s %10s %8s %10s %9s %9s %-10s %-10s %-6s"
                  % ("#", "crash point", "restart stage", "P8 first", "P8 restart", "P9 first",
                     "P9 restart", "P8 repeat", "P9 repeat", "DOCX", "PDF", "final"))
            for r in matrix:
                print("%-3d %-26s %-22s %8d %10d %8d %10d %9d %9d %-10s %-10s %-6s"
                      % (r["n"], r["point"], r["restart_stage"], r["first_p8"], r["restart_p8"], r["first_p9"],
                         r["restart_p9"], r["repeat_p8"], r["repeat_p9"], gen(r["restart_docx"]),
                         gen(r["restart_pdf"]), r["final"]))
            repeat_p8 = sum(r["repeat_p8"] for r in matrix); repeat_p9 = sum(r["repeat_p9"] for r in matrix)
            results["production-wired crash matrix"] = "11/11 PASS"
            results["completed P8 request repeats"] = repeat_p8
            results["completed P9 repeats"] = repeat_p9

            # ---- report resume A / B / C (rows 9 / 10 / 11) + C' crash before DONE -----------------------
            a, b, c = matrix[8], matrix[9], matrix[10]
            assert (a["restart_p8"], a["restart_p9"], a["restart_docx"], a["restart_pdf"]) == (0, 0, 1, 1), a
            assert (b["restart_p8"], b["restart_p9"], b["restart_docx"], b["restart_pdf"]) == (0, 0, 0, 1), b
            assert b["first_docx"] == 1 and b["first_pdf"] == 0, b
            assert (c["restart_p8"], c["restart_p9"], c["restart_docx"], c["restart_pdf"]) == (0, 0, 0, 0), c
            assert c["first_docx"] == 1 and c["first_pdf"] == 1, c
            done_case = "offline_before_done"; make_case(done_case); done_audit = Path(td) / "before-done"
            dt = Transport(done_audit)
            def stop_before_done(tag, **_d):
                if tag == "before_done": raise SimulatedCrash(tag)
            try:
                run(done_case, done_audit, dt, stop_before_done); raise AssertionError("before_done not hit")
            except SimulatedCrash:
                pass
            st = state(done_audit); started = {n: st[n].get("started_at") for n in STAGES}
            mark, r1 = len(dt.calls), dict(renders)
            run(done_case, done_audit, dt)
            st2 = state(done_audit)
            rerun = [n for n in STAGES if st2[n].get("started_at") != started[n]]
            assert len(dt.calls) == mark and renders == r1, (dt.calls[mark:], renders, r1)
            assert rerun == ["PRECHECK", "DONE"], rerun     # the offline summary + the one remaining stage
            print("C' crash before DONE -> restart ran only", rerun, "(PRECHECK = offline pre-network summary)")
            results["DOCX resume"] = "PASS"; results["PDF resume"] = "PASS"

            # ---- report identity: an artifact is never accepted for another snapshot ---------------------
            id_case = "offline_identity"; make_case(id_case); id_audit = Path(td) / "identity"
            it = Transport(id_audit)
            run(id_case, id_audit, it)
            icp = Checkpoints(id_audit)
            def rerun_regenerates(label):
                calls, r1 = len(it.calls), dict(renders)
                run(id_case, id_audit, it)
                assert len(it.calls) == calls, (label, "provider call during report identity test")
                assert renders["docx"] == r1["docx"] + 1 and renders["pdf"] == r1["pdf"] + 1, (label, renders, r1)
                for kind in ("docx", "pdf"):
                    saved = icp.read(icp.path("report", kind + ".json"))
                    snap = icp.read(icp.path("report", "input-snapshot.json"))
                    assert saved["snapshot_identity"] == snap["snapshot_identity"], label
            # (a) the live case state / stage outputs really change
            def edit_repo():
                path = Path(DR._repo_path(id_case)); data = json.loads(path.read_text(encoding="utf-8"))
                data["_identity_probe"] = data.get("_identity_probe", 0) + 1; atomic_json(path, data)
            def edit_stage(stage, mutate):
                stt = icp.read(icp.state_path); mutate(stt["stages"][stage]["result"]); icp.write(icp.state_path, stt)
            live_changes = {
                "case_state_sha256": edit_repo,
                "report_data_sha256": lambda: edit_stage("DERIVE_PROJECT", lambda r: r["report_fields"].__setitem__("_probe", "x")),
                "policy_derivation_sha256": lambda: edit_stage("DERIVE_PROJECT", lambda r: r["derivation"].__setitem__("_probe", 1)),
                "mapping_sha256": lambda: edit_stage("P9_MAPPING", lambda r: r.__setitem__("_probe", 1)),
            }
            for label, change in live_changes.items():
                change(); rerun_regenerates(label)
            # (b) every component: an artifact recorded under a different value is not reused
            components = ("case_state_sha256", "report_profile", "report_data_sha256", "policy_derivation_sha256",
                          "mapping_sha256", "engine", "extract_version", "mapping_version")
            current = icp.read(icp.path("report", "docx.json"))["snapshot_components"]
            assert set(current) == set(components), current
            for comp in components:
                for kind in ("docx", "pdf"):
                    path = icp.path("report", kind + ".json"); saved = icp.read(path)
                    saved["snapshot_components"] = {**saved["snapshot_components"], comp: "stale-" + comp}
                    saved["snapshot_identity"] = sha256_json(saved["snapshot_components"])
                    icp.write(path, saved)
                rerun_regenerates(comp)
            # (c) the live engine / reader / mapping version is part of the identity itself
            saved = icp.read(icp.path("report", "docx.json"))
            stt = icp.read(icp.state_path)["stages"]
            args = (saved["snapshot_components"]["case_state_sha256"], stt["DERIVE_PROJECT"]["result"]["report_fields"],
                    stt["DERIVE_PROJECT"]["result"]["derivation"], stt["P9_MAPPING"]["result"])
            prof = saved["snapshot_components"]["report_profile"]
            assert prof == {"department": "Engineering", "report_type": "ILA", "sub_type": "Erection"}, prof
            live = report_identity(*args, "v2", prof)
            assert artifact_current(saved, "docx_path", live)
            # an Erection artifact is never current for a Solar (or any other) profile
            for other in ({**prof, "sub_type": "Solar"}, {**prof, "report_type": "FSR"}, {**prof, "department": "Fire"}):
                assert not artifact_current(saved, "docx_path", report_identity(*args, "v2", other)), other
            from backend.rag import derived_version as DVN
            for label, module, attr in (("EXTRACT_VERSION", EX, "EXTRACT_VERSION"),
                                        ("MAPPING_VERSION", MP, "MAPPING_VERSION"),
                                        ("engine suffix", DVN, "ENGINE_V2_SUFFIX")):
                with unittest.mock.patch.object(module, attr, getattr(module, attr) + ".moved"):
                    assert not artifact_current(saved, "docx_path", report_identity(*args, "v2", prof)), label
            assert not artifact_current(saved, "docx_path", report_identity(*args, "v3", prof)), "engine"
            # (d) the bytes still matter: a modified file is not reused even with the same identity
            Path(saved["docx_path"]).write_bytes(Path(saved["docx_path"]).read_bytes() + b"\0")
            assert not artifact_current(saved, "docx_path", live)
            results["report identity negative tests"] = "PASS"

            # ---- the CLI --run-real path with an injected provider transport ----------------------------
            cli_case = "offline_cli"
            def cli(argv, transport, expect_exit=None):
                buf = io.StringIO()
                class Tee(io.StringIO):
                    def write(self, s):
                        if "pre_network_summary" in s: timeline.append("SUMMARY_PRINT")
                        return buf.write(s)
                inside_temp()
                try:
                    with contextlib.redirect_stdout(Tee()):
                        code = runner_main(argv, transport=transport)
                except SystemExit as exc:
                    code = ("exit", exc.code)
                finally:
                    inside_temp()
                return code, buf.getvalue()
            def fresh(name):
                make_case(name); return str(Path(td) / ("cli-" + name))
            # 1 no --authorized / 2 wrong case / 3a an operation outside the semantic set
            for argv in (["--run-real"], ["--run-real", "--authorized", "some_other_case"],
                         ["--run-real", "--authorized", cli_case, "--allowed-operations", "policy_read,report_narrative"]):
                ct = Transport()
                code, _ = cli(["--case", cli_case, "--audit-dir", fresh(cli_case)] + argv, ct)
                assert code == ("exit", 2) and not ct.calls, (argv, code)
            # 3b an allowed-but-not-this-stage operation: P8 policy_read refused at the guard
            ct = Transport(); audit_cli = fresh("cli_op")
            code, _ = cli(["--case", "cli_op", "--audit-dir", audit_cli, "--run-real", "--authorized", "cli_op",
                           "--allowed-operations", "policy_mapping", "--max-new-cost-usd", "1"], ct)
            assert code == 3 and not ct.calls, code
            assert not list((Path(audit_cli) / "p8" / "attempts").glob("*.json")), "a refusal is not an attempt"
            # 4a known prior spend at the cap / 4b the cap reached during the run
            ct = Transport(); audit_cli = fresh("cli_cap")
            atomic_json(Path(audit_cli) / "p8" / "attempts" / "prior.json",
                        {"complete": True, "metadata": {"cost_usd": 1.0, "cost_status": "known"}})
            code, _ = cli(["--case", "cli_cap", "--audit-dir", audit_cli, "--run-real", "--authorized", "cli_cap",
                           "--max-new-cost-usd", "1.0"], ct)
            assert code == 3 and not ct.calls, code
            ct = Transport(cost=0.01); audit_cli = fresh("cli_cap_run")
            code, _ = cli(["--case", "cli_cap_run", "--audit-dir", audit_cli, "--run-real", "--authorized",
                           "cli_cap_run", "--max-new-cost-usd", "0.02"], ct)
            assert code == 3 and len(ct.calls) == 2, (code, len(ct.calls))
            # 5 a previous unknown-cost attempt stops the next provider attempt
            ct = Transport(); audit_cli = fresh("cli_unknown")
            atomic_json(Path(audit_cli) / "p8" / "attempts" / "timeout.json",
                        {"complete": False, "raw_reply": "", "error_class": "ReadTimeout", "metadata": {}})
            code, _ = cli(["--case", "cli_unknown", "--audit-dir", audit_cli, "--run-real", "--authorized",
                           "cli_unknown", "--max-new-cost-usd", "1.0"], ct)
            assert code == 3 and not ct.calls, code
            # 6 / 7 authorized policy_read + policy_mapping through the production router seam; summary first
            audit_cli = fresh("cli_ok"); ct = Transport(Path(audit_cli))
            timeline.clear()
            code, printed = cli(["--case", "cli_ok", "--audit-dir", audit_cli, "--run-real", "--authorized", "cli_ok",
                                 "--max-new-cost-usd", "1.0", "--through-report", "--report-type", "ILA"], ct)
            assert code == 0, (code, printed[-500:])
            ops = {c["op"] for c in ct.calls}
            assert ops == {"policy_read", "policy_mapping"}, ops
            assert ct.count("p8") > 0 and ct.count("p9") > 0 and ct.report_calls() == 0
            assert timeline.index("SUMMARY_PRINT") < timeline.index("TRANSPORT"), timeline[:5]
            events = Checkpoints(audit_cli).read(Path(audit_cli) / "events.json")
            run_id = events[-1]["run_id"]; names = [e["event"] for e in events if e["run_id"] == run_id]
            assert names.index("SUMMARY_COMPLETE") < names.index("FIRST_TRANSPORT"), names
            summary = json.loads((Path(audit_cli) / "precheck-summary.json").read_text(encoding="utf-8"))
            missing = [k for k in SUMMARY_KEYS if k not in summary]
            assert not missing, missing
            assert summary["report_provider_block"]["allowed_operations_during_report"] == []
            # a transport before the summary is refused outright
            from policy_validation_runner import OutboundGuard as OG
            pre = OG("cli_ok", {"policy_read"}, 1.0, Transport(), preflight=lambda: False)
            with pre.installed(), R.case_scope("cli_ok", "policy_read"):
                try:
                    R._cloud_complete("x"); raise AssertionError("pre-summary transport allowed")
                except ProviderGuardStop:
                    pass
            assert pre.calls == 0
            # 8 the report stage blocks EVERY provider operation
            audit_cli = fresh("cli_report"); ct = Transport(Path(audit_cli)); refused = []
            orig_generate = Report._generate_report_impl
            def generate_trying_provider(req):
                for op in ("policy_read", "policy_mapping", "report_narrative"):
                    try:
                        with R.case_scope("cli_report", op):
                            R.call_with_completion(R.get_router(), "cached_complete", "report must not call",
                                                   cache_context="", task="deep", max_tokens=20)
                    except ProviderGuardStop:
                        refused.append(op)
                return orig_generate(req)
            with unittest.mock.patch.object(Report, "_generate_report_impl", generate_trying_provider):
                try:
                    cli(["--case", "cli_report", "--audit-dir", audit_cli, "--run-real", "--authorized", "cli_report",
                         "--max-new-cost-usd", "1.0", "--through-report", "--report-type", "ILA"], ct)
                    raise AssertionError("report-stage provider access was not refused")
                except RuntimeError as exc:
                    assert "report generation attempted provider access" in str(exc), exc
            assert refused == ["policy_read", "policy_mapping", "report_narrative"], refused
            assert ct.report_calls() == 0
            results["--run-real fake transport guard"] = "PASS"
            results["pre-network summary ordering"] = "PASS"

            # ---- --dry-run: offline, zero transport, a complete summary --------------------------------
            ct = Transport(); audit_dry = fresh("cli_dry")
            code, printed = cli(["--case", "cli_dry", "--audit-dir", audit_dry, "--dry-run"], ct)
            assert code == 0 and not ct.calls
            summary = json.loads(printed)
            assert not [k for k in SUMMARY_KEYS if k not in summary]
            assert summary["estimated_new_policy_read_attempts"] > 0
            code, printed = cli(["--case", "cli_ok", "--audit-dir", str(Path(td) / "cli-cli_ok"), "--dry-run"], Transport())
            done_summary = json.loads(printed)
            assert code == 0 and done_summary["estimated_new_policy_read_attempts"] == 0
            assert done_summary["estimated_new_policy_mapping_calls"] == 0 and done_summary["p9_reusable"] is True
            results["--dry-run"] = "PASS"

            # ---- A88: an incomplete mapping is never installed; the current (p9.5, A89) request-specific schema completes ----
            p94, p94_audit = "offline_p94", Path(td) / "p94-audit"; make_case(p94)
            def semantic(transport):
                return run_production(p94, p94_audit, engine="v2", max_cost_usd=1.0, through_report=False,
                                      authorized=True, run_real=True, provider_transport=transport,
                                      out=lambda *_a, **_k: None)
            def case_bytes():
                return (Path(DR._repo_path(p94)).read_bytes(), (Path(session_upload_dir(p94)) / ".ingestion_meta.json").read_bytes())
            before = case_bytes()
            t93 = Transport(p94_audit, cross_type=True)
            for attempt in (1, 2):                              # the second run proves: no automatic retry
                with unittest.mock.patch.object(MP, "MAPPING_VERSION", "p9.3"):
                    inside_temp()
                    try:
                        semantic(t93); raise AssertionError("an incomplete mapping must stop the run")
                    except PVR_MappingIncomplete as exc:
                        assert "MAPPING_INCOMPLETE" in str(exc), exc
                    inside_temp()
                assert t93.count("p9") == 1, ("P9 must not be re-sent", attempt, t93.count("p9"))
            assert case_bytes() == before, "the active case state must NOT be replaced by an incomplete mapping"
            st94 = state(p94_audit)
            assert st94["P9_MAPPING"]["status"] == "failed" and st94["DERIVE_PROJECT"]["status"] == "not_started" \
                and st94["INSTALL_CASE_STATE"]["status"] == "not_started", {k: st94[k]["status"] for k in STAGES}
            assert not (p94_audit / "installs").exists(), "no install attempt for an incomplete mapping"
            ev = [json.loads(x.read_text(encoding="utf-8")) for x in (p94_audit / "p9").glob("incomplete-*.json")]
            assert ev and ev[0]["code"] == "MAPPING_INCOMPLETE" and ev[0]["installed"] is False \
                and ev[0]["mapping_version"] == "p9.3", ev
            assert list((p94_audit / "p9" / "attempts").glob("*.json")), "the raw reply is preserved"
            assert any(not json.loads(x.read_text(encoding="utf-8"))["complete"] for x in (p94_audit / "p9").glob("*.mapping.json")), \
                "the incomplete MappingResult is preserved as evidence"
            p93_attempts = {x.name for x in (p94_audit / "p9" / "attempts").glob("*.json")}
            t94 = Transport(p94_audit)
            inside_temp(); out94 = semantic(t94); inside_temp()
            assert MP.MAPPING_VERSION == "p9.5" and out94["DONE"]["status"] == "complete"
            assert t94.count("p8") == 0, "the audit's current P8 reads must be reused (0 P8 calls)"
            p9c = [c for c in t94.calls if c["kind"] == "p9"]
            assert len(p9c) == 1, "exactly one p9.5 call"
            _br = p9c[0]["output_schema"]["properties"]["records"]["items"]["anyOf"]
            _ids = [i for b in _br for i in b["properties"]["id"]["enum"]]
            assert 0 < len(_br) <= 8 and len(_ids) == len(set(_ids)), "A89: one branch per record type, each id in one enum"
            assert {x.name for x in (p94_audit / "p9" / "attempts").glob("*.json")} - p93_attempts, \
                "the p9.3 raw reply must not be replayed as p9.5"
            installed = json.loads(Path(DR._repo_path(p94)).read_text(encoding="utf-8"))["_policy_mapping"]
            assert installed["version"] == "p9.5" and installed["status"] == "complete", (installed["version"], installed["status"])
            att = sorted((p94_audit / "installs").glob("attempt-*"))
            assert [x.name for x in att] == ["attempt-001"] and (att[0] / "result.json").is_file() \
                and (att[0] / "journal.json").is_file() and list((att[0] / "install-backup").glob("*.before.json")), att
            mark = len(t94.calls); semantic(t94)
            assert len(t94.calls) == mark, "cache proof: policy_read 0, policy_mapping 0"
            results["incomplete mapping never installed, no retry; p9.5 completes (P8 0, P9 1, cache 0/0)"] = "PASS"
            # ---- immutable install evidence: two attempts, the first byte-identical afterwards ----
            inst = Path(td) / "install-evidence"; inst.mkdir()
            tgt = inst / "case.json"; tgt.write_text('{"v": 0}', encoding="utf-8")
            r1 = PVR_install_attempt(inst / "audit", {tgt: b'{"v": 1}'})
            snap1 = {p.relative_to(inst / "audit"): p.read_bytes() for p in (inst / "audit").rglob("*") if p.is_file()}
            r2 = PVR_install_attempt(inst / "audit", {tgt: b'{"v": 2}'})
            after = {p.relative_to(inst / "audit"): p.read_bytes() for p in (inst / "audit").rglob("*") if p.is_file()}
            assert (r1["attempt"], r2["attempt"]) == ("attempt-001", "attempt-002")
            assert all(after[k] == v for k, v in snap1.items()), "attempt-001 evidence changed after attempt-002"
            assert r1["files"][0]["before_sha256"] != r2["files"][0]["before_sha256"] \
                and r2["files"][0]["before_sha256"] == r1["files"][0]["new_sha256"], (r1, r2)
            assert json.loads(tgt.read_text(encoding="utf-8")) == {"v": 2}
            results["immutable install evidence (attempt-001 unchanged after attempt-002)"] = "PASS"
            # ---- report profile + zero-AI report readiness (fail closed in PRECHECK) --------------------
            from policy_validation_runner import resolve_report_profile, report_readiness, ReportNotReady
            ILA_KEYS, FSR_KEYS = list(Report._narrative_keys("ILA", "Engineering")), list(Report._narrative_keys("FSR", "Engineering"))
            # 1 / 2 the saved Engineering / Erection profile resolves; Solar is never substituted
            make_case("prof_erection")
            prof = resolve_report_profile("prof_erection", "ILA")
            assert (prof["department"], prof["sub_type"], prof["report_type"], prof["problems"]) == \
                ("Engineering", "Erection", "ILA", []), prof
            make_case("prof_nosub", sub_type=None)
            nosub = resolve_report_profile("prof_nosub", "ILA")
            assert nosub["sub_type"] is None and any("sub_type" in x for x in nosub["problems"]), nosub
            nt = Transport(Path(td) / "prof-nosub")
            try:
                run("prof_nosub", Path(td) / "prof-nosub", nt); raise AssertionError("missing sub_type was not refused")
            except ReportNotReady as exc:
                assert "sub_type" in str(exc) and "Solar" not in str(exc), exc
            assert not nt.calls
            seen = []
            orig_generate = Report._generate_report_impl
            def recording_generate(req):
                seen.append((req.department, req.report_type, req.sub_type)); return orig_generate(req)
            rt5 = Transport(Path(td) / "prof-erection")
            r0 = dict(renders)
            with unittest.mock.patch.object(Report, "_generate_report_impl", recording_generate):
                out5 = run("prof_erection", Path(td) / "prof-erection", rt5)
            # 5 a persisted ILA occurrence: through fake P8 / P9 and deterministic DOCX / PDF
            assert out5["DONE"]["status"] == "complete" and rt5.count("p8") > 0 and rt5.count("p9") > 0
            assert renders["docx"] == r0["docx"] + 1 and renders["pdf"] == r0["pdf"] + 1
            assert seen and set(seen) == {("Engineering", "ILA", "Erection")}, seen
            # 9 the ILA contract is the ILA occurrence family
            ila_ready = report_readiness("prof_erection", prof)
            assert ila_ready["keys"] == ILA_KEYS and ila_ready["ready"], ila_ready
            # 8 an explicit FSR uses the FSR contract (and is not ready here: no saved FSR narrative)
            fsr_prof = resolve_report_profile("prof_erection", "FSR")
            fsr_ready = report_readiness("prof_erection", fsr_prof)
            assert fsr_ready["keys"] == FSR_KEYS and fsr_ready["missing"] == FSR_KEYS and set(FSR_KEYS).isdisjoint(ILA_KEYS)
            ft = Transport(Path(td) / "prof-fsr")
            try:
                run("prof_erection", Path(td) / "prof-fsr", ft, report_type="FSR"); raise AssertionError("FSR not refused")
            except ReportNotReady as exc:
                assert str(exc) == ("REPORT_NOT_DETERMINISTIC_READY: missing saved Engineering / Erection / FSR narrative: "
                                    + ", ".join(FSR_KEYS)), exc
            assert not ft.calls
            # 3 / 4 --through-report with no saved ILA occurrence stops in PRECHECK before any transport
            make_case("prof_nonarr", narrative=False)
            na_audit = Path(td) / "prof-nonarr-report"; nat = Transport(na_audit)
            try:
                run("prof_nonarr", na_audit, nat); raise AssertionError("missing ILA occurrence was not refused")
            except ReportNotReady as exc:
                assert str(exc) == "REPORT_NOT_DETERMINISTIC_READY: missing saved Engineering / Erection / ILA narrative: ila_occurrence", exc
            assert not nat.calls
            st = state(na_audit)
            assert st["PRECHECK"]["status"] == "failed" and st["P8_POLICY_DOCS"]["status"] == "not_started", st["PRECHECK"]
            ct = Transport(); code, printed = cli(["--case", "prof_nonarr", "--audit-dir", str(Path(td) / "prof-nonarr-cli"),
                "--run-real", "--authorized", "prof_nonarr", "--max-new-cost-usd", "1.0", "--through-report",
                "--report-type", "ILA"], ct)
            assert code == 4 and not ct.calls and "REPORT_NOT_DETERMINISTIC_READY" in printed, (code, printed[-300:])
            ct = Transport(); code, _ = cli(["--case", "prof_nonarr", "--audit-dir", str(Path(td) / "prof-nort"),
                "--run-real", "--authorized", "prof_nonarr", "--max-new-cost-usd", "1.0", "--through-report"], ct)
            assert code == ("exit", 2) and not ct.calls, code       # no implicit ILA / FSR
            # 6 a semantic run (no --through-report) is not blocked by the missing narrative
            sem_audit = Path(td) / "prof-nonarr-semantic"; st6 = Transport(sem_audit)
            out6 = run("prof_nonarr", sem_audit, st6, through_report=False, report_type=None)
            assert out6["DONE"]["status"] == "complete" and out6["DOCX_RENDER"] == {"skipped": True}
            assert st6.count("p8") > 0 and st6.count("p9") > 0
            # 7 the narrative is saved later (offline fixture, production's workspace report); the SAME audit resumes
            ws = Path(Report._workspace_report_path("prof_nonarr", "ILA")); ws.parent.mkdir(parents=True, exist_ok=True)
            atomic_json(ws, {"fields": {"ila_occurrence": "• Saved offline workspace occurrence."}})
            assert report_readiness("prof_nonarr", resolve_report_profile("prof_nonarr", "ILA"))["ready"]
            before = state(sem_audit); started = {n: before[n].get("started_at") for n in STAGES}
            mark, r7 = len(st6.calls), dict(renders)
            out7 = run("prof_nonarr", sem_audit, st6)
            after = state(sem_audit)
            assert out7["DONE"]["status"] == "complete" and len(st6.calls) == mark, st6.calls[mark:]
            assert renders["docx"] == r7["docx"] + 1 and renders["pdf"] == r7["pdf"] + 1
            semantic_reused = [n for n in ("P8_POLICY_DOCS", "P8_CONVERSION", "P9_MAPPING", "DERIVE_PROJECT",
                                           "INSTALL_CASE_STATE", "CACHE_PROOF") if after[n].get("started_at") == started[n]]
            assert len(semantic_reused) == 6, semantic_reused
            results["report readiness"] = "PASS"
            results["semantic then report resume P8 / P9 repeats"] = "%d / %d" % (
                sum(c["kind"] == "p8" for c in st6.calls[mark:]), sum(c["kind"] == "p9" for c in st6.calls[mark:]))
            # ---- historical unknown-cost acknowledgement (audit-bound, one policy_mapping transport) ----------
            import shutil
            import policy_validation_runner as PVR
            from datetime import datetime as _dt
            old_ledger_dir = R._LEDGER_DIR
            R._LEDGER_DIR = Path(td) / "ledger"            # the router ledger of this section stays in the temp tree
            try:
                ack_case, ack_audit = "offline_ack", Path(td) / "ack-audit"; make_case(ack_case)
                REQ_ID = "req_offlineACK000000001"

                class RefusingTransport(Transport):
                    """P9 refused before generation: empty reply, no usage (cost unknown) — the p9.4 shape."""
                    def __call__(self, prompt, prefix=None, max_tokens=None, **kw):
                        if "===== POLICY RECORDS" not in prompt:
                            return Transport.__call__(self, prompt, prefix, max_tokens, **kw)
                        self.calls.append({"kind": "p9", "op": getattr(R._call_state, "op", None), "stage": None,
                                           "request": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
                                           "output_schema": kw.get("output_schema")})
                        self.last_metadata.update({"cost_usd": None, "cost_status": "unknown"})
                        return "", False

                def ack_run(transport, version=None, ops=("policy_read", "policy_mapping")):
                    patch = unittest.mock.patch.object(MP, "MAPPING_VERSION", version) if version \
                        else contextlib.nullcontext()
                    with patch:
                        inside_temp()
                        try:
                            return run_production(ack_case, ack_audit, engine="v2", max_cost_usd=1.0,
                                                  through_report=False, authorized=True, run_real=True,
                                                  provider_transport=transport, allowed_operations=ops,
                                                  out=lambda *_a, **_k: None)
                        finally:
                            inside_temp()

                # history: a paid earlier mapping, then ONE refused attempt (unknown cost) — as on the real audit
                h0 = Transport(ack_audit); ack_run(h0, "p9.ack-hist-0")
                h1 = RefusingTransport(ack_audit)
                try:
                    ack_run(h1, "p9.ack-hist-1"); raise AssertionError("the refused mapping must stop the run")
                except PVR_MappingIncomplete:
                    pass
                assert h1.count("p9") == 1 and h1.count("p8") == 0
                acp = Checkpoints(ack_audit)
                unknown = PVR.unknown_cost_attempts(acp)
                assert len(unknown) == 1, unknown
                rel = next(iter(unknown)); rid = Path(rel).stem
                att = json.loads((ack_audit / rel).read_text(encoding="utf-8"))
                # the H3 ledger row of that refusal and the saved provider failure text (what the real run left)
                ts = _dt.fromisoformat(att["timestamp"]).timestamp()
                R._LEDGER_DIR.mkdir(parents=True, exist_ok=True)
                row = {"ts": ts, "case": ack_case, "attribution": "case", "operation": "policy_mapping",
                       "task": "classify", "status": "error", "attempt": 1, "error_class": "HTTPStatusError",
                       "http_status": 400, "usage_status": "unavailable", "cost_status": "unknown",
                       "tokens_in": None, "tokens_out": None, "cost_usd": None}
                with open(R._ledger_path(ack_case), "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(row) + "\n")
                (ack_audit / "p9x-run").mkdir()
                (ack_audit / "p9x-run" / "real_stderr.txt").write_text(
                    "Claude API [classify] failed: Client error '400 Bad Request' for url 'x' "
                    '{"type":"error","error":{"type":"invalid_request_error","message":"too many optional"},'
                    '"request_id":"%s"}\n' % REQ_ID, encoding="utf-8")
                EV = "p9x-run/real_stderr.txt"
                ledger0 = PVR.refresh_cost_ledger(acp)
                assert ledger0["unknown_cost_attempts"] == 1 and ledger0["known_cost_usd"] > 0, ledger0

                # 1 with no acknowledgement the historical unknown attempt blocks the next transport
                b1 = Transport(ack_audit)
                try:
                    ack_run(b1); raise AssertionError("an unknown-cost attempt must block")
                except ProviderGuardStop as exc:
                    assert "unknown cost" in str(exc), exc
                assert not b1.calls
                # 2 wrong request id / case / attempt / evidence / operator: refused, nothing written
                for args in ((ack_case, rid, "req_offlineWRONG", EV), ("another_case", rid, REQ_ID, EV),
                             (ack_case, "0" * 64, REQ_ID, EV), (ack_case, rid, REQ_ID, "../outside.txt"),
                             (ack_case, rid, REQ_ID, "events.json")):
                    try:
                        PVR.write_unknown_ack(acp, *args, authorized_by="offline test"); raise AssertionError(args)
                    except ValueError:
                        pass
                try:
                    PVR.write_unknown_ack(acp, ack_case, rid, REQ_ID, EV, authorized_by=" ")
                    raise AssertionError("an operator is required")
                except ValueError:
                    pass
                assert not (ack_audit / "acknowledgements").exists()
                # 3 the CLI keeps --authorized CASE mandatory, and refuses a wrong request id
                base_argv = ["--case", ack_case, "--audit-dir", str(ack_audit), "--acknowledge-unknown", rid,
                             "--evidence", EV, "--acknowledged-by", "offline test"]
                ct = Transport()
                for argv in (base_argv + ["--provider-request-id", REQ_ID],
                             base_argv + ["--provider-request-id", REQ_ID, "--authorized", "another_case"],
                             base_argv + ["--provider-request-id", REQ_ID, "--authorized", ack_case, "--run-real"]):
                    code, _ = cli(argv, ct)
                    assert code == ("exit", 2), (argv[-3:], code)
                code, printed = cli(base_argv + ["--provider-request-id", "req_offlineWRONG", "--authorized", ack_case], ct)
                assert code == 6 and "acknowledgement_refused" in printed, (code, printed)
                assert not (ack_audit / "acknowledgements").exists() and not ct.calls
                # 4 the exact acknowledgement (CLI, no provider call)
                code, printed = cli(base_argv + ["--provider-request-id", REQ_ID, "--authorized", ack_case], ct)
                assert code == 0 and "acknowledged" in printed and not ct.calls, (code, printed)
                ack_file = ack_audit / "acknowledgements" / (rid + ".ack.json")
                saved_ack = json.loads(ack_file.read_text(encoding="utf-8"))
                b = saved_ack["binding"]
                assert (b["case"], b["operation"], b["http_status"], b["provider_request_id"], b["request_identity"],
                        b["mapping_version"]) == (ack_case, "policy_mapping", 400, REQ_ID, rid, "p9.ack-hist-1"), b
                assert b["attempt_sha256"] and b["evidence_sha256"] and b["ledger_row_sha256"] and b["run_id"] \
                    and b["request_hash"] == att["request_hash"] and b["audit_dir"] == str(ack_audit.resolve())
                try:
                    PVR.write_unknown_ack(acp, ack_case, rid, REQ_ID, EV, authorized_by="again")
                    raise AssertionError("an acknowledgement is never rewritten")
                except FileExistsError:
                    pass
                assert ack_file.read_bytes() == json.dumps(saved_ack, ensure_ascii=False, indent=2,
                                                           sort_keys=True).encode("utf-8")
                assert PVR.acknowledged_unknown(acp, ack_case, "policy_mapping") == {rel: rid}
                # 5 it never authorizes another operation, case or audit
                for op in ("policy_read", "report", "report_narrative", "ocr", "embed"):
                    assert PVR.acknowledged_unknown(acp, ack_case, op) == {}, op
                assert PVR.acknowledged_unknown(acp, "another_case", "policy_mapping") == {}
                try:
                    PVR.consume_unknown_ack(acp, rid, "r", "policy_read"); raise AssertionError("policy_read")
                except ProviderGuardStop:
                    pass
                copy_audit = Path(td) / "ack-audit-copy"; shutil.copytree(ack_audit, copy_audit)
                assert PVR.acknowledged_unknown(Checkpoints(copy_audit), ack_case, "policy_mapping") == {}, \
                    "an acknowledgement copied into another audit is not that audit's"
                # 6 any changed fingerprint invalidates it (evidence, attempt, ledger row, the acknowledgement itself)
                for path, mutate in ((ack_audit / EV, lambda t: t + " "),
                                     (ack_audit / rel, lambda t: t + " "),
                                     (ack_file, lambda t: t.replace(REQ_ID, "req_offlineOTHER0000001"))):
                    keep = path.read_bytes()
                    path.write_text(mutate(keep.decode("utf-8")), encoding="utf-8")
                    assert PVR.acknowledged_unknown(acp, ack_case, "policy_mapping") == {}, path
                    path.write_bytes(keep)
                keep = R._ledger_path(ack_case).read_bytes()
                R._ledger_path(ack_case).write_text(json.dumps(dict(row, http_status=429)) + "\n", encoding="utf-8")
                assert PVR.acknowledged_unknown(acp, ack_case, "policy_mapping") == {}, "ledger row"
                R._ledger_path(ack_case).write_bytes(keep)
                assert PVR.acknowledged_unknown(acp, ack_case, "policy_mapping") == {rel: rid}
                # 7 the ledger stays truthful: still ONE unknown-cost attempt, the known spend unchanged
                assert PVR.refresh_cost_ledger(acp)["unknown_cost_attempts"] == 1
                assert PVR.refresh_cost_ledger(acp)["known_cost_usd"] == ledger0["known_cost_usd"]
                assert R.get_case_ledger(ack_case)["total"]["unknown_cost_attempts"] == 1
                # 8 a policy_read-only run is NOT excused (the acknowledgement covers policy_mapping only)
                pr = Transport(ack_audit)
                try:
                    ack_run(pr, ops=("policy_read",)); raise AssertionError("policy_read must not be excused")
                except ProviderGuardStop as exc:
                    assert "unknown cost" in str(exc), exc
                assert not pr.calls and not (ack_audit / "acknowledgements" / (rid + ".consumed.json")).exists()
                # 9 a NEW unknown attempt beside the acknowledged one: the stop holds, the acknowledgement unused
                extra = ack_audit / "p8" / "attempts" / ("f" * 64 + ".json")
                atomic_json(extra, {"raw_reply": "", "metadata": {"cost_status": "unknown", "cost_usd": None}})
                b9 = Transport(ack_audit)
                try:
                    ack_run(b9); raise AssertionError("a new unknown attempt must stop the run")
                except ProviderGuardStop as exc:
                    assert "unknown cost" in str(exc), exc
                assert not b9.calls and not (ack_audit / "acknowledgements" / (rid + ".consumed.json")).exists()
                extra.unlink()
                # 10 the ONE excused transport: the mapping completes; the acknowledgement is consumed first
                class LedgerTransport(Transport):
                    """A priced P9 reply that, like the real router, leaves its own ledger row."""
                    def __call__(self, prompt, prefix=None, max_tokens=None, **kw):
                        out = Transport.__call__(self, prompt, prefix, max_tokens, **kw)
                        if "===== POLICY RECORDS" in prompt:
                            with open(R._ledger_path(ack_case), "a", encoding="utf-8") as fh:
                                fh.write(json.dumps({"ts": _dt.now().timestamp(), "case": ack_case, "status": "ok",
                                                     "operation": "policy_mapping", "task": "classify",
                                                     "tokens_in": 10, "tokens_out": 5, "cost_usd": 0.01}) + "\n")
                        return out
                ok_t = LedgerTransport(ack_audit)
                out_ok = ack_run(ok_t)
                assert out_ok["DONE"]["status"] == "complete" and ok_t.count("p9") == 1 and ok_t.count("p8") == 0
                consumed = ack_audit / "acknowledgements" / (rid + ".consumed.json")
                assert consumed.is_file() and json.loads(consumed.read_text(encoding="utf-8"))["operation"] == "policy_mapping"
                assert any(e["event"] == "UNKNOWN_COST_ACK_CONSUMED" for e in json.loads(
                    (ack_audit / "events.json").read_text(encoding="utf-8")))
                assert PVR.acknowledged_unknown(acp, ack_case, "policy_mapping") == {}
                assert PVR.refresh_cost_ledger(acp)["unknown_cost_attempts"] == 1, "still unknown, never $0"
                assert ack_file.read_bytes() == json.dumps(saved_ack, ensure_ascii=False, indent=2,
                                                           sort_keys=True).encode("utf-8")
                # 11 consumed: the next transport is blocked again by the same historical unknown attempt
                b11 = Transport(ack_audit)
                try:
                    ack_run(b11, "p9.ack-after"); raise AssertionError("a consumed acknowledgement must not excuse again")
                except ProviderGuardStop as exc:
                    assert "unknown cost" in str(exc), exc
                assert not b11.calls
                # 12 inside ONE guard the acknowledgement excuses exactly one transport; never policy_read
                fired = []
                g = OutboundGuard("case-A", {"policy_mapping"}, 1.0, fake_out, acknowledgement=fired.append)
                with g.installed():
                    with R.case_scope("case-A", "policy_mapping"):
                        assert R._cloud_complete("one") == "fake-only"
                        try:
                            R._cloud_complete("two"); raise AssertionError("second transport after the excuse")
                        except ProviderGuardStop:
                            pass
                assert fired == ["policy_mapping"] and g.calls == 1
                g = OutboundGuard("case-A", {"policy_read"}, 1.0, fake_out,
                                  acknowledgement=lambda op: PVR.consume_unknown_ack(acp, rid, "r", op))
                with g.installed(), R.case_scope("case-A", "policy_read"):
                    try:
                        R._cloud_complete("p8"); raise AssertionError("policy_read excused")
                    except ProviderGuardStop:
                        pass
                assert g.calls == 0
                shutil.rmtree(copy_audit)
                results["historical unknown-cost acknowledgement"] = "PASS"
            finally:
                R._LEDGER_DIR = old_ledger_dir
            results["leak scan"] = "PASS"            # CLIENT_LEAK_SCAN ran on every completed run above
            results["report provider delta"] = sum(x.report_calls() for x in (t, rt_, it, dt))
            assert results["report provider delta"] == 0
    finally:
        for key, value in (("DOC_REPO_DIR", old_repo_dir), ("UPLOAD_DIR", old_upload_dir),
                           ("REPORTS_DIR", old_reports_dir)):
            if value is None: os.environ.pop(key, None)
            else: os.environ[key] = value

print()
for label in ("full production-wired fake end-to-end", "multi-document runner resume", "production-wired crash matrix",
              "completed P8 request repeats", "completed P9 repeats", "DOCX resume", "PDF resume",
              "report identity negative tests", "report provider delta", "leak scan",
              "--run-real fake transport guard", "pre-network summary ordering", "--dry-run",
              "report readiness", "semantic then report resume P8 / P9 repeats",
              "incomplete mapping never installed, no retry; p9.5 completes (P8 0, P9 1, cache 0/0)",
              "immutable install evidence (attempt-001 unchanged after attempt-002)",
              "historical unknown-cost acknowledgement"):
    print("%s = %s" % (label, results[label]))
print("runner acceptance = PASS")
