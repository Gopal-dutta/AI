"""USER-AUTHORISED live model-assisted QA validation runner (IA-12). Never run by an offline suite.

It talks ONLY to the user's own running backend on this machine (loopback), which was started with
DOCINT_ASSISTED_QA_ENABLED=true and the user's provider configuration; the backend makes the provider call through the
project's router (ledgered, budget-guarded). The runner itself never calls a provider.

Fail-closed contract, checked BEFORE the first ask:
  * every limit is a positive finite number: --max-questions >= 1 (the TOTAL number of ask attempts, the readiness
    attempt included -- there is no uncounted probe), --max-usd > 0, 0 < --max-usd-per-request <= --max-usd;
  * the questions file is valid; a question's own `documents` are names in the manifest;
  * the session holds EXACTLY the manifest's documents (name -> sha256, read from GET /api/docint/{session});
  * the session's ledger is readable, names this session and holds no unknown-cost attempt.
Per attempt:
  * a worst-case reservation: run spend + --max-usd-per-request must fit --max-usd, else stop before the request;
  * the first attempt is the readiness check: a model must be invoked AND complete, else NOT_READY and stop;
  * after the attempt the ledger is read again: unreadable, a new unknown-cost attempt, or a model invoked with no new
    ledger row -> UNKNOWN_COST, stop; a spend above the reservation -> stop;
  * every attempt (request body, documents, HTTP status, error, answer, ledger delta) is recorded; the output is
    rewritten atomically after each attempt (a crash keeps every completed record).

usage:
  python tools/docint_live_qa_runner.py --base http://127.0.0.1:8000 --session <SID> --questions Q.json \
      --manifest MANIFEST.json --authorized-by "<person authorising paid calls>" --max-questions 10 \
      --max-usd 0.50 --max-usd-per-request 0.05 OUT.json
Q.json: [{"id": "Q1", "question": "...", "documents": ["a.pdf"]?, "expect": {...}?}, ...] or {"questions": [...]}
MANIFEST.json: {"<document name>": "<sha256>", ...}
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple

RUNNER_VERSION = "docint-live-qa-runner-1.1"
_LOOPBACK = {"127.0.0.1", "localhost", "::1"}
_NO_CALL_OK = {"SCOPE_REFUSED", "NO_EVIDENCE_TO_SEND", "EMPTY_QUESTION"}


class Refused(Exception):
    """A pre-flight refusal: nothing was asked."""


class Http:
    """The one transport: urllib against the loopback backend. Tests inject a double with the same two methods."""

    def get(self, url: str, timeout: float = 60) -> Tuple[int, Any]:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8"))

    def post(self, url: str, body: Dict[str, Any], timeout: float = 600) -> Tuple[int, Any]:
        req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, {"http_error": e.code}


def _positive(name: str, v: Any, integer: bool = False) -> None:
    ok = isinstance(v, int) if integer else isinstance(v, (int, float))
    if not ok or isinstance(v, bool) or not math.isfinite(float(v)) or v <= 0:
        raise Refused("LIMIT_INVALID: %s must be a positive finite %s, got %r" % (name, "integer" if integer else
                                                                                 "number", v))


def load_questions(path: str) -> List[Dict[str, Any]]:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    qs = data.get("questions") if isinstance(data, dict) else data
    if not isinstance(qs, list) or not qs:
        raise Refused("QUESTIONS_INVALID: no question list")
    seen = set()
    for q in qs:
        if not isinstance(q, dict) or not str(q.get("question") or "").strip() or not q.get("id") or q["id"] in seen:
            raise Refused("QUESTIONS_INVALID: every question needs a unique id and a question: %r" % (q,))
        if q.get("documents") is not None and (not isinstance(q["documents"], list)
                                               or not all(isinstance(d, str) and d for d in q["documents"])):
            raise Refused("QUESTIONS_INVALID: documents of %s must be a list of names" % q["id"])
        seen.add(q["id"])
    return qs


def _ledger(http, base: str, session: str) -> Dict[str, Any]:
    """{spent, unknown, rows} or a refusal reason; never a guessed zero."""
    try:
        status, led = http.get(base + "/api/llm/ledger/" + urllib.parse.quote(session, safe=""))
    except Exception as e:
        return dict(error="LEDGER_UNAVAILABLE: %s" % type(e).__name__)
    if status != 200 or not isinstance(led, dict) or not isinstance(led.get("total"), dict):
        return dict(error="LEDGER_UNAVAILABLE: HTTP %s" % status)
    if led.get("case") != session:
        return dict(error="LEDGER_CASE_MISMATCH: %r" % led.get("case"))
    t = led["total"]
    try:
        return dict(spent=float(t.get("cost_usd") or 0.0), unknown=int(t.get("unknown_cost_attempts") or 0),
                    rows=int(t.get("calls") or 0) + int(t.get("unknown_cost_attempts") or 0))
    except (TypeError, ValueError):
        return dict(error="LEDGER_UNREADABLE")


def preflight(args, http, questions: List[Dict[str, Any]], manifest: Dict[str, str]) -> Dict[str, Any]:
    _positive("--max-questions", args.max_questions, integer=True)
    _positive("--max-usd", args.max_usd)
    _positive("--max-usd-per-request", args.max_usd_per_request)
    if args.max_usd_per_request > args.max_usd:
        raise Refused("LIMIT_INVALID: --max-usd-per-request exceeds --max-usd")
    if not str(args.authorized_by or "").strip():
        raise Refused("AUTHORIZATION_MISSING")
    host = urllib.parse.urlparse(args.base).hostname or ""
    if urllib.parse.urlparse(args.base).scheme != "http" or host not in _LOOPBACK:
        raise Refused("BASE_NOT_LOOPBACK: the runner talks only to the local backend, got %r" % args.base)
    if not isinstance(manifest, dict) or not manifest or not all(isinstance(k, str) and isinstance(v, str) and
                                                                 len(v) == 64 for k, v in manifest.items()):
        raise Refused("MANIFEST_INVALID: {name: sha256} expected")
    for q in questions:
        extra = [d for d in q.get("documents") or [] if d not in manifest]
        if extra:
            raise Refused("QUESTION_DOCUMENTS_NOT_IN_MANIFEST: %s %s" % (q["id"], extra))
    try:
        status, case = http.get(args.base + "/api/docint/%s?persist=false" % urllib.parse.quote(args.session, safe=""))
    except Exception as e:
        raise Refused("SESSION_UNAVAILABLE: %s" % type(e).__name__)
    if status != 200 or not isinstance(case, dict) or not isinstance(case.get("cards"), list):
        raise Refused("SESSION_UNAVAILABLE: HTTP %s" % status)
    held = {str((c.get("identification") or {}).get("name")): str((c.get("identification") or {}).get("sha256") or "")
            for c in case["cards"]}
    if held != manifest:
        raise Refused("SESSION_DOCUMENTS_MISMATCH: missing %s, unexpected %s, changed %s" % (
            sorted(set(manifest) - set(held)), sorted(set(held) - set(manifest)),
            sorted(n for n in set(held) & set(manifest) if held[n] != manifest[n])))
    led = _ledger(http, args.base, args.session)
    if led.get("error"):
        raise Refused(led["error"])
    if led["unknown"]:
        raise Refused("UNKNOWN_COST: the session ledger already holds %d unknown-cost attempt(s)" % led["unknown"])
    return dict(documents=held, not_processed=case.get("not_processed") or [], ledger_start=led)


def _save(path: str, record: Dict[str, Any]) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(record, f, indent=1, ensure_ascii=False)
    os.replace(tmp, path)


def run(args, http=None, clock: Callable[[], float] = time.time) -> Dict[str, Any]:
    http = http or Http()
    record: Dict[str, Any] = dict(runner=RUNNER_VERSION, authorized_by=args.authorized_by, session=args.session,
                                  base=args.base, limits=dict(max_questions=args.max_questions, max_usd=args.max_usd,
                                                              max_usd_per_request=args.max_usd_per_request),
                                  attempts=[], ask_calls=0, stopped="", refused="")
    try:
        questions = load_questions(args.questions)
        with open(args.manifest, encoding="utf-8") as f:
            manifest = json.load(f)
        record.update(preflight(args, http, questions, manifest))
    except (Refused, OSError, ValueError) as e:
        record["refused"] = str(e)
        _save(args.out, record)
        return record
    base_spent, last = record["ledger_start"]["spent"], record["ledger_start"]
    for i, q in enumerate(questions):
        if record["ask_calls"] >= args.max_questions:
            record["stopped"] = "MAX_QUESTIONS_REACHED"
            break
        run_spent = last["spent"] - base_spent
        if run_spent + args.max_usd_per_request > args.max_usd + 1e-12:
            record["stopped"] = "BUDGET_RESERVATION_EXCEEDS_CAP: spent %.6f + reservation %.6f > cap %.6f" % (
                run_spent, args.max_usd_per_request, args.max_usd)
            break
        body = dict(question=q["question"], assisted=True)
        if q.get("documents") is not None:
            body["documents"] = q["documents"]
        att: Dict[str, Any] = dict(id=q["id"], question=q["question"], documents=q.get("documents"), request=body,
                                   expect=q.get("expect"), readiness=i == 0)
        t0 = clock()
        record["ask_calls"] += 1
        try:
            status, a = http.post(args.base + "/api/docint/%s/ask" % urllib.parse.quote(args.session, safe=""), body)
        except Exception as e:
            status, a = None, None
            att["error"] = "TRANSPORT_FAILED: %s" % type(e).__name__
        att["seconds"] = round(clock() - t0, 2)
        att["http_status"] = status
        a = a if isinstance(a, dict) else {}
        asst = a.get("assisted") or {}
        att.update(mode=a.get("mode"), status=a.get("status"), answer=a.get("answer"), citations=a.get("citations"),
                   assisted=asst, provider_calls=a.get("provider_calls"), documents_read=a.get("documents"))
        led = _ledger(http, args.base, args.session)
        att["ledger_after"] = led
        record["attempts"].append(att)
        stop = ""
        if att.get("error") or status != 200:
            stop = att.get("error") or "HTTP_%s" % status
        elif led.get("error"):
            stop = "UNKNOWN_COST: " + led["error"]
        elif led["unknown"] > last["unknown"]:
            stop = "UNKNOWN_COST: a new unknown-cost attempt was ledgered"
        elif asst.get("invoked") and led["rows"] <= last["rows"]:
            stop = "UNKNOWN_COST: a model was invoked but no ledger row was written for this session"
        elif led["spent"] - last["spent"] > args.max_usd_per_request + 1e-12:
            stop = "REQUEST_EXCEEDED_RESERVATION: %.6f" % (led["spent"] - last["spent"])
        elif (i == 0 and not (asst.get("invoked") and asst.get("provider_complete"))) or \
                (asst.get("invoked") and not asst.get("provider_complete")) or \
                (not asst.get("invoked") and asst.get("reason") not in _NO_CALL_OK):
            # readiness needs a completed model call; later, only a question the backend rightly sends to no model
            # (refused scope, no evidence) continues without one
            stop = ("NOT_READY" if i == 0 else "PROVIDER_INCOMPLETE" if asst.get("invoked") else "NOT_INVOKED") + \
                ": invoked=%s complete=%s reason=%s" % (asst.get("invoked"), asst.get("provider_complete"),
                                                        asst.get("reason") or asst.get("failure") or "")
        if not led.get("error"):
            att["spend_usd"] = round(led["spent"] - last["spent"], 6)
            last = led
        _save(args.out, record)
        if stop:
            record["stopped"] = stop
            break
    record["run_spend_usd"] = round(last["spent"] - base_spent, 6)
    _save(args.out, record)
    return record


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    for a in ("--base", "--session", "--questions", "--manifest", "--authorized-by"):
        ap.add_argument(a, required=True)
    ap.add_argument("--max-questions", type=int, required=True)
    ap.add_argument("--max-usd", type=float, required=True)
    ap.add_argument("--max-usd-per-request", type=float, required=True)
    ap.add_argument("out")
    rec = run(ap.parse_args(argv))
    print(json.dumps(dict(refused=rec["refused"], stopped=rec["stopped"], ask_calls=rec["ask_calls"],
                          run_spend_usd=rec.get("run_spend_usd")), ensure_ascii=False))
    return 2 if rec["refused"] else (1 if rec["stopped"] and not rec["stopped"].startswith("MAX_QUESTIONS") else 0)


if __name__ == "__main__":
    sys.exit(main())
