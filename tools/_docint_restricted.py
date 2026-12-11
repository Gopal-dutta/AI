"""Rules 1.11 (DOCINT extraction-first isolation): how a maintained test reads a document-wide outcome the ORIGINAL
contract asserted as authoritative.

Automatic document-wide financial verification is withdrawn (`invoice.DOCUMENT_WIDE_RESTRICTION`). A maintained
assertion that originally demanded e.g. `GRAND_TOTAL == PASS / AUTHORIZED` now asserts the RESTRICTED contract:
the check is withheld by the restriction ALONE -- every original prerequisite still holds (no other blocker; the
scope would have been AUTHORIZED) -- and the same computation is retained as its unverified diagnostic, whose relation
is returned here. This is NOT the original requirement passing: the authority is withdrawn. Any other state returns
the check's own status, so an assertion still fails on it.
"""
RESTRICT = "DOCUMENT_WIDE_AUTHORITY_RESTRICTED"


def _get(x, k):
    return x.get(k) if isinstance(x, dict) else getattr(x, k, None)


# Rules 1.19 (P1-BOUNDED-B1, FINAL CAPABILITY RESTRICTION). Consuming an item TEXT cell (a description / code / make /
# model / remarks, a wrapped continuation) is extraction, never proof that its content is financially resolved: every
# line's arithmetic is withheld (LINE_SOURCE_UNRESOLVED) and each closed item-text unit is recorded as an
# `invoice.ITEM_TEXT_RESTRICTION` entry of `authorization.unresolved_units`. A maintained line expectation reads that
# REGISTERED authority withdrawal through `item_text_restricted`: the check must be currently NOT_CHECKABLE and
# UNRESOLVED, and EVERY recorded unit must be a restriction entry -- an open unit (a pending adjustment, an open
# continuation 'assembly; rebate pending', a formula ...) is an independent blocker and the original expectation still
# fails on it. Only the NUMERICAL expectation survives (`diagnostic.computed_relation`); automatic authority does not.
ITEM_TEXT = "ITEM_TEXT_FINANCIAL_CONTENT_UNESTABLISHED"
# Rules 1.20 (DOCINT-P1 unconditional authority closure). Automatic invoice-line financial verification is withdrawn
# UNCONDITIONALLY by the one gate (`invoice.LINE_CAPABILITY_RESTRICTION` on every line check and on the scope). The
# helpers below identify the registered withdrawal by THAT code -- never by the presence of an item-text entry, which
# is a source reading and may be absent ('Signature;'). A recorded item-text entry is still not an independent
# blocker; any other recorded unit, any other blocker code, or a current AUTHORIZED / PASS / MISMATCH is.
LINE_RESTRICT = "LINE_ARITHMETIC_AUTHORITY_RESTRICTED"
_LINE_CODES = (LINE_RESTRICT, "LINE_SOURCE_UNRESOLVED")


def item_text_restricted(x):
    """Rules 1.20: a line check withheld by the line capability restriction ALONE: currently NOT_CHECKABLE and
    UNRESOLVED, the restriction among its blockers, no blocker but the restriction and LINE_SOURCE_UNRESOLVED, and
    every recorded unit (if any) an item-text entry. LINE_SOURCE_UNRESOLVED with no recorded unit is header context
    (read by the context_* helpers), never the restriction alone."""
    a = _get(x, "authorization") or {}
    units = a.get("unresolved_units") or []
    blockers = list(a.get("blockers") or [])
    ok = (_get(x, "status") == "NOT_CHECKABLE" and a.get("status") == "UNRESOLVED" and LINE_RESTRICT in blockers
          and all(b in _LINE_CODES for b in blockers)
          and all(str(u).startswith(ITEM_TEXT) for u in units)
          and ("LINE_SOURCE_UNRESOLVED" not in blockers or bool(units)))
    if ok:
        h = (_get(x, "diagnostic") or {}).get("header_context") or {}
        assert "if_confirmed" not in h, "hypothetical authorization must be absent"
    return ok


def item_text_scope_restricted(scope):
    """Rules 1.20: a LINE_ARITHMETIC scope withdrawn by the line capability restriction ALONE -- currently UNRESOLVED,
    restricted by it, no blocker but the restriction and LINE_SOURCE_UNRESOLVED, and every withheld line's recorded
    units (`unresolved_units`) item-text entries (none empty, none independent). The original AUTHORIZED expectation
    is withdrawn, not met."""
    units = scope.get("unresolved_units") or {}
    codes = [b.get("code") if isinstance(b, dict) else b for b in scope.get("blockers") or []]
    assert "if_confirmed" not in (scope.get("header_context") or {}), "hypothetical authorization must be absent"
    return (scope.get("status") == "UNRESOLVED" and scope.get("restriction") == LINE_RESTRICT
            and LINE_RESTRICT in codes and all(c in _LINE_CODES for c in codes)
            and sorted(units) == sorted(scope.get("withheld_lines") or [])
            and all(v and all(str(u).startswith(ITEM_TEXT) for u in v) for v in units.values()))


def line_reading(x):
    """Rules 1.19: a line check's (status, authorization) as a maintained assertion reads it. Withdrawn by the
    registered item-text restriction alone -> (its numerical diagnostic relation, 'ITEM_TEXT_WITHDRAWN'); otherwise the
    current pair, unchanged. 'ITEM_TEXT_WITHDRAWN' is never an authority state: the original AUTHORIZED is withdrawn."""
    if item_text_restricted(x):
        return ((_get(x, "diagnostic") or {}).get("computed_relation"), "ITEM_TEXT_WITHDRAWN")
    return (_get(x, "status"), (_get(x, "authorization") or {}).get("status"))


def restricted_relation(x):
    if item_text_restricted(x):
        return (_get(x, "diagnostic") or {}).get("computed_relation") or _get(x, "status")
    a = _get(x, "authorization") or {}
    d = _get(x, "diagnostic") or {}
    if _get(x, "status") != "NOT_CHECKABLE" or a.get("status") != "UNRESOLVED" or RESTRICT not in (a.get("blockers") or []):
        return _get(x, "status")
    other = [b for b in a["blockers"] if b != RESTRICT]
    rel, under = d.get("computed_relation"), d.get("underlying_authorization")
    if rel and not other and under in ("AUTHORIZED", "NOT_APPLICABLE"):
        return rel
    # the original gate let a CONTRADICTED scope keep MISMATCH (it withdrew PASS only)
    if rel == "MISMATCH" and under == "CONTRADICTED" and set(other) <= {"UPSTREAM_CONTRADICTED",
                                                                         "TAX_TREATMENT_CONTRADICTED"}:
        return rel
    return _get(x, "status")


def scope_restricted(scope, underlying):
    """A calculation-authorization scope withdrawn by the restriction whose own (unrestricted) status was
    `underlying` -- the original contract's expected scope status."""
    return (scope.get("status") == "UNRESOLVED" and scope.get("restriction") == RESTRICT
            and scope.get("unrestricted_status") == underlying)


# Rules 1.18 (DOCINT-P1 final counterfactual removal). A row under UNRESOLVED header context is a CANDIDATE line whose
# own comparison is withheld (LINE_SOURCE_UNRESOLVED) and kept as an UNVERIFIED_DIAGNOSTIC. NO hypothetical outcome
# exists any more (`header_context.if_confirmed` was withdrawn: predicted authority after a simulated confirmation is
# not a P1 capability). These helpers read ONLY the CURRENT record:
#   * a header-context-withheld check must be currently NOT_CHECKABLE and currently NOT authorized (asserted -- an
#     authorized one raises), its header_context record UNRESOLVED and free of any hypothetical outcome;
#   * an INDEPENDENT dependency the parser recorded (a pending adjustment, an open cell, a formula ...) makes the
#     helper return the check's own status, so the original expectation fails on it;
#   * otherwise the NUMERICAL comparison (`diagnostic.computed_relation`) is returned. It is a diagnostic reading:
#     the historical numerical expectation is preserved, the historical AUTHORITY expectation is withdrawn.
def _ctx(x):
    h = (_get(x, "diagnostic") or {}).get("header_context") or {}
    if not h.get("withheld"):
        return None
    a = (_get(x, "authorization") or {}).get("status")
    assert "if_confirmed" not in h, "hypothetical authorization must be absent"
    assert h.get("status") == "UNRESOLVED" and a != "AUTHORIZED", ("header-context check carries authority", a, h)
    return h


def context_relation(x):
    if item_text_restricted(x):        # rules 1.19: the registered restriction alone; the numerical reading
        return restricted_relation(x)
    h = _ctx(x)
    if h is None or _get(x, "status") != "NOT_CHECKABLE":
        return restricted_relation(x)
    d = _get(x, "diagnostic") or {}
    if (_get(x, "authorization") or {}).get("status") != "UNRESOLVED" or d.get("kind") != "UNVERIFIED_DIAGNOSTIC":
        return _get(x, "status")
    other = [b for b in context_blockers(x) if b not in (RESTRICT, LINE_RESTRICT)]
    rel = d.get("computed_relation")
    if rel and not other:
        return rel
    # the original gate let a CONTRADICTED scope keep MISMATCH (it withdrew PASS only)
    if rel == "MISMATCH" and set(other) <= {"UPSTREAM_CONTRADICTED", "TAX_TREATMENT_CONTRADICTED"}:
        return rel
    return _get(x, "status")


def context_authorized(x):
    """The original `authorization == AUTHORIZED` of a line check, read under rules 1.18: currently authorized, or
    (authority WITHDRAWN) currently withheld by unresolved header context with no independent dependency recorded.
    Never reads a hypothetical outcome."""
    a = (_get(x, "authorization") or {}).get("status")
    if a == "AUTHORIZED" or item_text_restricted(x):     # rules 1.19: authority withdrawn by the restriction alone
        return True
    h = _ctx(x)
    return bool(h) and a == "UNRESOLVED" and not [b for b in context_blockers(x) if b != LINE_RESTRICT]


def context_coverage(inv):
    """The original `item_coverage == COMPLETE` read under rules 1.17: complete, or PARTIAL only because rows under
    unresolved header context are CANDIDATE lines (every retained row is one). Any other unresolved row fails."""
    cov = (inv or {}).get("item_coverage") or {}
    if cov.get("status") == "COMPLETE":
        return "COMPLETE"
    rows = cov.get("unresolved_rows") or []
    if cov.get("status") == "PARTIAL" and rows and all(r.get("candidate") for r in rows):
        return "COMPLETE"
    return cov.get("status")


def context_scope_restricted(scope, underlying):
    """`scope_restricted`, or (rules 1.18, authority withdrawn) a scope currently UNRESOLVED whose header_context
    record is UNRESOLVED and carries no hypothetical outcome, whose CURRENT blockers less the codes header context
    alone explains (`context_blockers`) and the restriction match `underlying`: none for AUTHORIZED / NOT_APPLICABLE,
    a contradiction code for CONTRADICTED, some blocker otherwise. No status is predicted."""
    if scope_restricted(scope, underlying):
        return True
    if underlying in ("AUTHORIZED", "NOT_APPLICABLE") and item_text_scope_restricted(scope):   # rules 1.19
        return True
    h = scope.get("header_context") or {}
    assert "if_confirmed" not in h, "hypothetical authorization must be absent"
    if not (scope.get("status") == "UNRESOLVED" and h.get("withheld") and h.get("status") == "UNRESOLVED"):
        return False
    other = [b for b in context_blockers(scope) if b not in (RESTRICT, LINE_RESTRICT)]
    if underlying in ("AUTHORIZED", "NOT_APPLICABLE"):
        return not other
    if underlying == "CONTRADICTED":
        return any("CONTRADICTED" in b for b in other)
    return bool(other)


def context_diagnostic(x):
    """The check's own (current) diagnostic. Rules 1.18: there is no counterfactual diagnostic to read."""
    _ctx(x)
    return _get(x, "diagnostic") or {}




def context_blockers(x):
    """Rules 1.18: the CURRENT blockers of a check (or of a calculation scope) with only the codes unresolved header
    context alone explains removed -- ITEM_COVERAGE_PARTIAL while no unresolved row other than the candidate rows is
    recorded (`other_unresolved_rows` == 0), LINE_SOURCE_UNRESOLVED while no candidate line lists an independent
    dependency. Read from the current record, never a hypothetical gate; the remainder is compared with the ORIGINAL
    prerequisite blockers. A check with no header-context record returns its blockers unchanged."""
    if isinstance(x, dict) and "header_context" in x and "authorization" not in x:      # a scope
        h, blockers = x.get("header_context") or {}, [b.get("code") if isinstance(b, dict) else b
                                                       for b in x.get("blockers") or []]
    else:
        h = (_get(x, "diagnostic") or {}).get("header_context") or {}
        blockers = list((_get(x, "authorization") or {}).get("blockers") or [])
    assert "if_confirmed" not in h, "hypothetical authorization must be absent"
    if not h.get("withheld"):
        return blockers
    deps = h.get("independent_dependencies") or []
    deps = [r for v in deps.values() for r in v] if isinstance(deps, dict) else deps
    # rules 1.19: a registered item-text restriction entry is not an independent dependency (read by item_text_*)
    deps = [r for r in deps if not str(r).startswith(ITEM_TEXT)]
    drop = set() if deps else {"LINE_SOURCE_UNRESOLVED"}
    if h.get("other_unresolved_rows") == 0:
        drop.add("ITEM_COVERAGE_PARTIAL")
    return [b for b in blockers if b not in drop]
