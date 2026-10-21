"""Stage 10 launch readiness, ZERO paid calls. Read-only on real storage (asserted by hash).

    venv\\Scripts\\python.exe audit\\fire_ila_hardening_20261021\\launch_check.py

1. The NORMAL backend launch (run_backend.bat's uvicorn command, no --reload) answers GET /api/health
   and GET / -- nothing case-scoped is touched -- then stops.
2. The NORMAL frontend launch (run_frontend.bat's streamlit command) serves /_stcore/health, then stops.
3. A provider-blocked backend (the same app, in process) on 127.0.0.1:8000 over a SANDBOX copy of the
   two stored Fire cases (uploads, doc repo, field cache, OCR cache, ledger, the overrides DB): every
   provider entry point, Sarvam and every non-local socket poisoned (an attempt is recorded and raises).
   Through HTTP, exactly as the Builder: the Fire ILA read of each case, the ledger, the profile; the
   REAL frontend (AppTest of frontend/app.py, its requests going to that backend) opens each case; a
   saved surveyor edit and a review record survive a reopen; a draft generation and the DOCX / PDF jobs.
Writes OUT/launch_check.json. Asserts: provider / network attempts 0, real storage unchanged."""
import glob
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

ROOT = r"D:\New_2.0"
OUT = os.path.join(ROOT, "audit", "fire_ila_hardening_20261021", "launch_check")
CASES = ["AKG_DL_26-27_04508", "AKG_DL_26-27_04516"]
PY = os.path.join(ROOT, "venv", "Scripts", "python.exe")
os.makedirs(OUT, exist_ok=True)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "frontend"))
os.chdir(ROOT)
sys.stdout.reconfigure(encoding="utf-8")
RESULT = {"steps": {}, "attempts": []}


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


WATCH = sorted(set(
    glob.glob(os.path.join(ROOT, "storage", "llm_ledger", "*.jsonl"))
    + [os.path.join(ROOT, "storage", "credit_spend.json"), os.path.join(ROOT, "storage", "chat.db")]
    + [os.path.join(ROOT, "storage", "doc_repo", c + ".json") for c in CASES]
    + [p for c in CASES for p in glob.glob(os.path.join(ROOT, "storage", "uploads", c, "**"), recursive=True)
       if os.path.isfile(p)]))
BEFORE = {p: sha(p) for p in WATCH if os.path.isfile(p)}


def get(url, timeout=60):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.status, r.read()


def wait(url, seconds=180):
    t0 = time.time()
    while time.time() - t0 < seconds:
        try:
            return get(url, 5)
        except Exception:
            time.sleep(1)
    raise RuntimeError("no answer from %s" % url)


# ── 1. the normal backend launch: health and root only ──────────────────────
p = subprocess.Popen([PY, "-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", "8000"], cwd=ROOT,
                     stdout=open(os.path.join(OUT, "backend_normal.log"), "w"), stderr=subprocess.STDOUT)
try:
    st_, body = wait("http://127.0.0.1:8000/api/health")
    health = json.loads(body)
    _, root = get("http://127.0.0.1:8000/")
    RESULT["steps"]["backend_normal_launch"] = {"health_status": st_, "health": {
        k: health.get(k) for k in ("status", "llm_available", "mode", "provider", "degraded", "policy_engine",
                                   "engine")}, "root": json.loads(root).get("status")}
finally:
    p.terminate()
    p.wait(30)
print("1 normal backend launch:", RESULT["steps"]["backend_normal_launch"])

# ── 2. the normal frontend launch: the Streamlit server serves ───────────────
p = subprocess.Popen([PY, "-m", "streamlit", "run", "frontend/app.py", "--server.port", "8501",
                      "--server.address", "127.0.0.1", "--server.headless", "true"], cwd=ROOT,
                     stdout=open(os.path.join(OUT, "frontend_normal.log"), "w"), stderr=subprocess.STDOUT)
try:
    st_, body = wait("http://127.0.0.1:8501/_stcore/health", 240)
    RESULT["steps"]["frontend_normal_launch"] = {"status": st_, "body": body.decode()[:20]}
finally:
    p.terminate()
    p.wait(30)
print("2 normal frontend launch:", RESULT["steps"]["frontend_normal_launch"])

# ── 3. the provider-blocked backend over a sandbox copy ─────────────────────
tmp = tempfile.mkdtemp(prefix="launch_check_")
for c in CASES:
    shutil.copytree(os.path.join(ROOT, "storage", "uploads", c), os.path.join(tmp, "uploads", c))
for sub in ("doc_repo", "field_cache", "ocr_cache", "llm_ledger", "reports", "photos"):
    os.makedirs(os.path.join(tmp, sub), exist_ok=True)
for c in CASES:
    shutil.copy2(os.path.join(ROOT, "storage", "doc_repo", c + ".json"), os.path.join(tmp, "doc_repo"))
    for f in glob.glob(os.path.join(ROOT, "storage", "field_cache", c + "*.json")):
        shutil.copy2(f, os.path.join(tmp, "field_cache"))
    lp = os.path.join(ROOT, "storage", "llm_ledger", c + ".jsonl")
    if os.path.exists(lp):
        shutil.copy2(lp, os.path.join(tmp, "llm_ledger"))
for f in glob.glob(os.path.join(ROOT, "storage", "ocr_cache", "*.json")):
    shutil.copy2(f, os.path.join(tmp, "ocr_cache"))
shutil.copy2(os.path.join(ROOT, "storage", "chat.db"), os.path.join(tmp, "chat.db"))

_real_connect = socket.socket.connect


def guarded_connect(self, addr):
    host = addr[0] if isinstance(addr, tuple) else str(addr)
    if host in ("127.0.0.1", "localhost", "::1"):
        return _real_connect(self, addr)
    RESULT["attempts"].append({"edge": "socket", "host": str(host)})
    raise RuntimeError("non-local network attempted (launch check)")


socket.socket.connect = guarded_connect
import backend.env_loader as EL  # noqa: E402
EL.load_project_env()
EL.load_project_env = lambda *a, **k: None
os.environ.update(UPLOAD_DIR=os.path.join(tmp, "uploads"), DOC_REPO_DIR=os.path.join(tmp, "doc_repo"),
                  FIELD_CACHE_DIR=os.path.join(tmp, "field_cache"), REPORTS_DIR=os.path.join(tmp, "reports"),
                  OCR_CACHE_DIR=os.path.join(tmp, "ocr_cache"))
from pathlib import Path  # noqa: E402
from backend.llm import router as RT  # noqa: E402


def boom(*a, **k):
    RESULT["attempts"].append({"edge": "provider", "op": getattr(RT._call_state, "op", "")})
    raise RuntimeError("provider call attempted (launch check)")


for n in ("_cloud_complete", "_openai_complete", "_claude_complete"):
    setattr(RT, n, boom)
RT._LEDGER_DIR = Path(tmp) / "llm_ledger"
RT._SPEND_FILE = Path(tmp) / "credit_spend.json"
try:
    from backend.ocr import sarvam_ocr as SO
    SO.sarvam_ocr_pdf = SO.sarvam_prepass = SO.sarvam_ocr_image_bytes = boom
except Exception:
    pass
import backend.db.user_overrides_db as UO  # noqa: E402
import backend.db.chat_db as CDB  # noqa: E402
import backend.db.report_jobs_db as RJ  # noqa: E402
UO._DB_PATH = CDB._DB_PATH = RJ._DB_PATH = os.path.join(tmp, "chat.db")
import backend.rag.report_prefetch as RP  # noqa: E402
RP._report_count_dir = lambda sid: os.path.join(tmp, "report_count", sid)
import uvicorn  # noqa: E402
from backend.main import app  # noqa: E402
server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=8000, log_level="warning"))
threading.Thread(target=server.run, daemon=True).start()
wait("http://127.0.0.1:8000/api/health")
API = "http://127.0.0.1:8000/api"
import requests  # noqa: E402

reads = {}
for c in CASES:
    q = "report_type=ILA&sub_type=Fire&department=Fire"
    pf = requests.get("%s/report/prefetch/%s?%s" % (API, c, q), timeout=600).json()["prefetch"]
    led = requests.get("%s/llm/ledger/%s" % (API, c), timeout=60).json()
    prof = requests.get("%s/report/profile/%s" % (API, c), timeout=60).json()
    items = pf.get("review_items") or []
    reads[c] = {"status": pf.get("status"), "narrative_status": pf.get("narrative_status"),
                "revision_enabled": pf.get("revision_enabled"),
                "review_items": [{k: i.get(k) for k in ("code", "severity", "section", "status")} for i in items],
                "material_conflicts": [{k: x.get(k) for k in ("tag", "critical")} for x in
                                       pf.get("material_conflicts") or []],
                "ledger_total_usd": (led.get("total") or {}).get("cost_usd"),
                "ledger_calls": (led.get("total") or {}).get("calls"),
                "ledger_unknown": (led.get("total") or {}).get("unknown_cost_attempts"),
                "ocr": led.get("ocr"), "profile": prof.get("status"), "fields": pf.get("fields") or {}}
RESULT["steps"]["builder_reads"] = {c: {k: v for k, v in r.items() if k != "fields"} for c, r in reads.items()}
print("3 reads:", json.dumps(RESULT["steps"]["builder_reads"], indent=1)[:3000])

# ── 4. the REAL frontend opens each case (AppTest; its requests reach the backend above) ──
from streamlit.testing.v1 import AppTest  # noqa: E402
fe = {}
for c in CASES:
    at = AppTest.from_file(os.path.join(ROOT, "frontend", "app.py"), default_timeout=600)
    at.session_state["session_id"] = c
    for k, v in {"page": "report", "rb_step": 3, "rb_department": "Fire", "rb_report_type": "ILA",
                 "rb_sub_type": "Fire"}.items():
        at.session_state[k] = v
    n0 = len(RESULT["attempts"])
    at.run()
    labels = [str(e.label) for e in at.expander]
    fe[c] = {"exception": [str(e.value)[:200] for e in at.exception],
             "prefetch_status": at.session_state["rb_prefetch_status"] if "rb_prefetch_status" in at.session_state
             else None,
             "release_review_panel": [l for l in labels if l.startswith("Release review")],
             "review_items": len(at.session_state["rb_review_items"]) if "rb_review_items" in at.session_state else 0,
             "attempts_during_open": len(RESULT["attempts"]) - n0}
RESULT["steps"]["frontend_open"] = fe
print("4 frontend:", fe)

# ── 5. a saved surveyor edit and a review record survive a reopen ────────────
c = CASES[1]
Q = "report_type=ILA&sub_type=Fire&department=Fire"


def read(case):
    return requests.get("%s/report/prefetch/%s?%s" % (API, case, Q), timeout=600).json()["prefetch"]


def save(case, rb_fields):
    """What the Builder's save does (workspace.save_overrides): the whole field set, the profile."""
    return requests.post("%s/overrides/%s" % (API, case), json={"field_overrides": rb_fields, "department": "Fire",
                                                                "report_type": "ILA"}, timeout=60)


edit_key, note = "fire_status", "A surveyor note added for the launch check."
rb = dict(read(c)["fields"])
rb[edit_key] = (str(rb.get(edit_key) or "") + " " + note).strip()
r1 = save(c, rb)                                     # 1. the edit is saved
pf1 = read(c)                                        # 2. reopen: the review of the SAVED state
open_items = [i for i in pf1.get("review_items") or [] if i.get("status") == "open"]
rec = [{"conflict_id": i["id"], "readings": i.get("note", ""), "confirmed_value": "",
        "basis": "ACKNOWLEDGED_AS_WRITTEN" if i.get("severity") == "major" else "EVIDENCE_LOCATED",
        "basis_note": "launch check (sandbox only)", "confirmed_by": "Launch Check",
        "confirmed_at": "2026-10-21T12:00:00"} for i in open_items[:1]]
rb = dict(pf1["fields"], **{edit_key: rb[edit_key], "_conflict_confirmations": json.dumps(rec)})
r2 = save(c, rb)                                     # 3. a review record is saved
pf2 = read(c)                                        # 4. reopen again
st2 = {i["id"]: i.get("status") for i in pf2.get("review_items") or []}
gen = requests.post("%s/report/generate" % API, json={"session_id": c, "department": "Fire", "report_type": "ILA",
                                                      "sub_type": "Fire", "manual_fields": rb}, timeout=900).json()
rep = gen.get("report") or {}
status_txt = json.dumps((rep.get("fire_ila") or {}).get("sections") or [], ensure_ascii=False)
rel = rep.get("release") or {}
RESULT["steps"]["reopen_and_generate"] = {
    "saves": [r1.status_code, r2.status_code],
    "edit_saved_and_reopened": note in str(pf2["fields"].get(edit_key) or "") or note in status_txt,
    "edit_printed": note in status_txt,
    "record_shown_resolved_on_reopen": bool(rec) and st2.get(rec[0]["conflict_id"]) == "resolved",
    "record_counted_at_generation": bool(rec) and any(
        x.get("id") == rec[0]["conflict_id"] and x.get("status") == "resolved" for x in rel.get("review_items") or []),
    "release_state": rel.get("state"),
    "open_after": sum(1 for x in rel.get("review_items") or [] if x.get("status") == "open")}
print("5 reopen:", RESULT["steps"]["reopen_and_generate"])

# ── 6. DOCX + PDF through the job API (zero AI) ──────────────────────────────
jobs = {}
for fmt in ("docx", "pdf"):
    j = requests.post("%s/report/jobs/start" % API, json={"request": {
        "session_id": c, "department": "Fire", "report_type": "ILA", "sub_type": "Fire", "manual_fields": rb},
        "output_format": fmt}, timeout=60).json()
    jid, t0, st = j.get("job_id"), time.time(), {}
    while jid and time.time() - t0 < 600:
        st = requests.get("%s/report/jobs/%s" % (API, jid), timeout=60).json()
        if st.get("status") in ("completed", "failed"):
            break
        time.sleep(2)
    jobs[fmt] = {"job": bool(jid), "status": st.get("status"), "error": str(st.get("error") or "")[:200]}
    if st.get("status") == "completed":
        d = requests.get("%s/report/jobs/%s/download" % (API, jid), timeout=120)
        path = os.path.join(OUT, "%s_launch.%s" % (c, fmt))
        open(path, "wb").write(d.content)
        jobs[fmt]["bytes"] = len(d.content)
RESULT["steps"]["jobs"] = jobs
print("6 jobs:", jobs)

server.should_exit = True
time.sleep(2)
AFTER = {p: sha(p) for p in WATCH if os.path.isfile(p)}
RESULT["real_storage_unchanged"] = BEFORE == AFTER
RESULT["changed"] = sorted(p for p in set(BEFORE) | set(AFTER) if BEFORE.get(p) != AFTER.get(p))
RESULT["provider_or_network_attempts"] = len(RESULT["attempts"])
json.dump(RESULT, open(os.path.join(OUT, "launch_check.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False,
          default=str)
print("attempts:", len(RESULT["attempts"]), "| real storage unchanged:", RESULT["real_storage_unchanged"],
      RESULT["changed"][:5])
shutil.rmtree(tmp, ignore_errors=True)
