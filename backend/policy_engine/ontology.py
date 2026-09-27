"""Policy ontology — the ONE vocabulary source (backend/data/policy_ontology.json).

Rule: close the CONTROL vocabulary, keep the DOMAIN vocabulary extensible.

    kind=control  code branches on these exact values -> an unlisted value is an error
    kind=domain   descriptive insurance vocabulary -> an unseen value is kept VERBATIM
                  as UnknownTerm(value, recognition="unknown"); it is never coerced to
                  the nearest known term.

Reference data only: nothing in the ontology is a fact about a policy or a claim.
"""
from __future__ import annotations

import io
import json
import os
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Dict, Union

ONTOLOGY_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                             "data", "policy_ontology.json")


class OntologyError(ValueError):
    """A value outside a closed vocabulary, or a domain term in the wrong shape."""


@dataclass(frozen=True)
class UnknownTerm:
    """An unseen domain value, preserved exactly as the document states it."""
    value: str
    recognition: str = "unknown"

    def to_dict(self) -> Dict[str, str]:
        return {"value": self.value, "recognition": self.recognition}


Term = Union[str, UnknownTerm]


@lru_cache(maxsize=1)
def load() -> Dict[str, Dict[str, Any]]:
    with io.open(ONTOLOGY_PATH, encoding="utf-8") as fh:
        raw = json.load(fh)
    return {k: v for k, v in raw.items() if isinstance(v, dict) and "values" in v}


def values(key: str) -> tuple:
    return tuple(load()[key]["values"])


def kind(key: str) -> str:
    return load()[key]["kind"]


def check_control(key: str, value: Any, where: str = "") -> str:
    if kind(key) != "control":
        raise OntologyError("%s is a domain vocabulary; use parse_term" % key)
    if value not in values(key):
        raise OntologyError("%s%r is not in the closed vocabulary %s"
                            % (where + ": " if where else "", value, key))
    return value


def parse_term(key: str, raw: Any, where: str = "") -> Term:
    """JSON -> Term for a DOMAIN vocabulary. A listed value is a plain string; an
    unseen value must arrive as {"value": ..., "recognition": "unknown"}. A bare
    unseen string is rejected (it would silently pose as a known term), and a listed
    value dressed as unknown is rejected (it must be written plainly)."""
    if kind(key) != "domain":
        raise OntologyError("%s is a control vocabulary; use check_control" % key)
    loc = where + ": " if where else ""
    if isinstance(raw, str):
        if raw in values(key):
            return raw
        raise OntologyError("%s%r is not a listed %s value; record it as "
                            "{'value': ..., 'recognition': 'unknown'}" % (loc, raw, key))
    if isinstance(raw, dict) and set(raw) == {"value", "recognition"} \
            and raw["recognition"] == "unknown" and isinstance(raw["value"], str) and raw["value"]:
        if raw["value"] in values(key):
            raise OntologyError("%s%r is a listed %s value; write it plainly" % (loc, raw["value"], key))
        return UnknownTerm(raw["value"])
    raise OntologyError("%s%r is not a valid %s term" % (loc, raw, key))


def term(key: str, value: str) -> Term:
    """Build a Term from a verbatim string: listed -> str, unseen -> UnknownTerm.
    The one constructor extraction code uses; never guesses a nearest match."""
    return value if value in values(key) else UnknownTerm(value)


def term_to_json(t: Term) -> Any:
    return t.to_dict() if isinstance(t, UnknownTerm) else t


def is_known(t: Term) -> bool:
    return not isinstance(t, UnknownTerm)
