"""Shared offline fixture helpers for the verification suites.

`make_repo` builds a doc_repo blob in the SAME shape `doc_repo.build_repo`
produces (documents + the by_field inversion, with doc_type and pages), so a
suite can exercise repo_fill / the report pipeline without a provider call. The
structured extraction itself is a model call and is therefore NOT covered by
anything built here — the blob stands in for its OUTPUT only.
"""
from __future__ import annotations

from typing import Any, Dict


def make_repo(documents: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """documents: {filename: {"doc_type": str, "fields": {...},
                              "field_pages": {key: "p"} (optional)}}"""
    by_field: Dict[str, list] = {}
    doc_types: Dict[str, str] = {}
    for fn, data in documents.items():
        doc_types[fn] = data.get("doc_type", "GENERAL")
        fp = data.get("field_pages") or {}
        for k, v in (data.get("fields") or {}).items():
            by_field.setdefault(k, []).append(
                {"value": v, "source": fn, "pages": fp.get(k, ""),
                 "doc_type": data.get("doc_type", "GENERAL")})
    return {"documents": documents, "by_field": by_field,
            "doc_types": doc_types, "_cache_bundle": {},
            "built_at": "2026-01-01T00:00:00", "elapsed_s": 0.0}
