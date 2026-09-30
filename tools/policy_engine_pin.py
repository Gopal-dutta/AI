"""P11-B validation harness: run a comparison step under an EXPLICIT engine (H4).

A v1 vs v2 comparison must never rely on the environment default (POLICY_ENGINE is
read at call time and defaults to v1): a v2 snapshot rendered with the variable unset
is a v1 run, and its v2 derived stamp then reads as stale. Every comparison step runs
inside `pinned_engine(version)`, which sets the variable, ASSERTS
`engine_version() == version` before the step runs, and restores the previous value
afterwards. It changes no production default.

    from policy_engine_pin import pinned_engine
    with pinned_engine("v2"):
        ...derive / render the v2 snapshot...
"""
import contextlib
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.policy_engine import engine_version  # noqa: E402

VERSIONS = ("v1", "v2")


@contextlib.contextmanager
def pinned_engine(version: str):
    if version not in VERSIONS:
        raise ValueError("pinned_engine: %r is not an engine version %s" % (version, VERSIONS))
    before = os.environ.get("POLICY_ENGINE")
    os.environ["POLICY_ENGINE"] = version
    try:
        got = engine_version()
        if got != version:
            raise RuntimeError("pinned_engine: requested %s but engine_version() is %s" % (version, got))
        yield version
        got = engine_version()
        if got != version:
            raise RuntimeError("pinned_engine: POLICY_ENGINE changed to %s during a %s step" % (got, version))
    finally:
        if before is None:
            os.environ.pop("POLICY_ENGINE", None)
        else:
            os.environ["POLICY_ENGINE"] = before
