# benchmark.py

from __future__ import annotations

import json
import logging
import os

import time
from typing import Any, Dict, List

from backend.rag.query_engine import query_documents

log = logging.getLogger(__name__)


def _norm(text: str) -> str:
    return " ".join((text or "").lower().strip().split())


def _score_answer(pred: str, expected: str) -> float:
    p = _norm(pred)
    e = _norm(expected)
    if not p or not e:
        return 0.0
    if e in p:
        return 1.0

    pe = set(p.split())
    ee = set(e.split())
    if not pe or not ee:
        return 0.0

    overlap = len(pe.intersection(ee))
    return overlap / max(1, len(ee))


def run_rag_benchmark(session_id: str, dataset_path: str, selected_documents: List[str] | None = None) -> Dict[str, Any]:
    if not os.path.exists(dataset_path):
        return {"error": f"dataset not found: {dataset_path}"}

    with open(dataset_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    tests = data.get("tests") if isinstance(data, dict) else data
    if not isinstance(tests, list) or not tests:
        return {"error": "benchmark dataset must contain a non-empty list under 'tests'"}

    rows: List[Dict[str, Any]] = []
    total_score = 0.0
    total_ms = 0.0

    for t in tests:
        q = str(t.get("question", "")).strip()
        expected = str(t.get("expected", "")).strip()
        if not q:
            continue

        t0 = time.perf_counter()
        result = query_documents(session_id, q, selected_documents)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        answer = result.get("answer", "")
        score = _score_answer(answer, expected) if expected else 0.0
        total_score += score
        total_ms += elapsed_ms

        rows.append(
            {
                "question": q,
                "expected": expected,
                "answer": answer,
                "score": round(score, 3),
                "latency_ms": round(elapsed_ms, 2),
            }
        )

    n = len(rows)
    avg_score = (total_score / n) if n else 0.0
    avg_latency = (total_ms / n) if n else 0.0

    return {
        "session_id": session_id,
        "total_tests": n,
        "avg_score": round(avg_score, 3),
        "avg_latency_ms": round(avg_latency, 2),
        "pass_rate_0_7": round(sum(1 for r in rows if r["score"] >= 0.7) / max(1, n), 3),
        "results": rows,
    }
