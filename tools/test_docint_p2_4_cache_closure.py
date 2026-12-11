"""DOCINT-P2.4 final mutable ownership closure -- no locator index outlives its operation.

Offline maintained suite (no provider, no network, no case storage). The locator cache is gone: an index is built
fresh outside an operation and reused only inside one operation scope (`units.locator_scope`, used by `verify_card`
and GEF's `to_evidence`), whose dict is emptied and closed when the operation ends. Retention is measured
INDEPENDENTLY of the implementation: tracemalloc residuals after the caller releases its objects and the identity-
deduplicated object graph reachable from the docint modules' own state (globals, class attributes, function defaults /
closures, the scope ContextVar) -- never a counter the implementation reports about itself.

  A  the independent reviewer's EXACT mutation witness (native.docx card, caller grows items[0]['description'] to
     the budget + 1,024 characters): nothing retained while the caller holds it, after hits, after release
  B  the EXACT subsequent-admission witness (A, B read; A grown; D read): nothing retained, no admission needed
  C  actual retained memory after caller release (tracemalloc), including the original P24-R1 60,000-row witness
  D  supported source mutation: a changed card is validated afresh (memberships, source support, GEF evidence)
  E  operation-scoped reuse: one index per card per operation, released at the end, nested scopes share
  F  exception cleanup          G  concurrent / copied-context isolation (the original P24-R2 schedule included)
  H  oversized source processed in a scope without persistent retention
  I  genuine source-supported facts preserved           J  scoped == unscoped validation equivalence
Usage: venv\\Scripts\\python.exe tools\\test_docint_p2_4_cache_closure.py [A|B|C|...]
"""
import asyncio
import contextvars
import copy
import gc
import inspect
import sys
import threading
import tracemalloc
import types
import unittest
import weakref
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
import test_docint_p2_3_common_validation as cv  # noqa: E402  (exact witnesses)
from backend.docint import gef, units  # noqa: E402

BUDGET, MAXN = 32 * 1024 * 1024, 8          # the mandatory ceiling (upper bounds, not a retention target)
SMALL = 256 * 1024                           # allowance for interpreter caches; every witness is >= 32 MiB


def graph_bytes(roots):
    """sys.getsizeof over the identity-deduplicated graph of `roots` (dict keys + values, sequences, sets, instance
    attribute dicts); modules, classes and functions are not descended (they are walked by `module_state`)."""
    seen, total, todo = set(), 0, list(roots)
    while todo:
        x = todo.pop()
        if id(x) in seen or isinstance(x, (types.ModuleType, type, types.FunctionType, types.BuiltinFunctionType)):
            continue
        seen.add(id(x))
        total += sys.getsizeof(x)
        if isinstance(x, dict):
            todo.extend(x)
            todo.extend(x.values())
        elif isinstance(x, (list, tuple, set, frozenset)):
            todo.extend(x)
        elif hasattr(x, "__dict__"):
            todo.append(vars(x))
    return total


def module_state():
    """Bytes reachable from the docint modules' own long-lived state: every global, every class attribute, every
    function's defaults / closure cells, and the scope ContextVar's value in this context."""
    roots = []
    for mod in (units, gef):
        for v in vars(mod).values():
            if isinstance(v, types.FunctionType):
                roots += [v.__defaults__, v.__kwdefaults__] + [c.cell_contents for c in v.__closure__ or ()
                                                               if not isinstance(c.cell_contents, types.ModuleType)]
            elif isinstance(v, type) and v.__module__ == mod.__name__:
                roots += [x for x in vars(v).values() if not isinstance(x, (types.FunctionType, property,
                                                                             classmethod, staticmethod))]
            elif isinstance(v, contextvars.ContextVar):
                roots.append(v.get(None))
            elif not isinstance(v, (types.ModuleType, type, types.FunctionType, types.BuiltinFunctionType)):
                roots.append(v)
    return graph_bytes(roots)


def traced(fn):
    """(bytes still allocated after `fn` ran and gc collected, peak) -- tracemalloc, independent of the code."""
    gc.collect()
    tracemalloc.start()
    try:
        start = tracemalloc.get_traced_memory()[0]
        fn()
        gc.collect()
        now, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return now - start, peak - start


def read(card):
    return [units.membership(card, f) for f in card["facts"]]


def memberships(card):
    return [[(m["unit_id"], m["status"]) for m in units.membership(card, f)] for f in card["facts"]]


def evidence(card):
    return [f.to_dict() for f in gef.to_evidence(card, "ownership-closure")[0]]


def blank_source(card):
    for p in card["full_extraction"]["pages"]:
        p["text"] = ""
    for t in card["full_extraction"]["tables"]:
        for row in t.get("rows") or []:
            for x in row:
                x["text"], x["raw_text"] = "", ""


def geometry(rows):
    """The independent reviewer's P24-R1 construction (sparse locator rows, three cell triples each)."""
    lu = dict(units=[], spans=[dict(page=1, memberships=[])], locator_index=dict(line_cells={'1': {
        str(i): [['A' + str(i), 1, 'x' + str(i)], ['B' + str(i), 2, 'y' + str(i)], ['C' + str(i), 3, 'z' + str(i)]]
        for i in range(1, rows + 1)}}))
    return lu, dict(full_extraction=dict(logical_units=lu, pages=[], tables=[]))


class _Base(cv._Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.native = cv.card(cv.witness("native.docx"))
        read(copy.deepcopy(cls.native))          # interpreter / regex caches warmed before any measurement
        evidence(copy.deepcopy(cls.native))
        cls.baseline = module_state()

    def assertNothingRetained(self, msg=""):
        self.assertLess(module_state() - self.baseline, 4096, msg)
        self.assertEqual(units.loc_cache_bytes(), 0, msg)
        self.assertIsNone(units._open_scope(), msg)


class A_MutationWitness(_Base):
    def test_a01_exact_independent_mutation_witness(self):
        stages = {}

        def witness():
            c = copy.deepcopy(self.native)
            read(c)
            stages["valid read"] = module_state() - self.baseline
            c["items"][0]["description"] = "retained caller change " + "x" * (BUDGET + 1024)   # supported mutation
            stages["owner grows stored item"] = module_state() - self.baseline
            read(c)
            stages["ordinary reads"] = module_state() - self.baseline
            del c                                                                            # caller releases
        residual, peak = traced(witness)
        stages["caller released"] = module_state() - self.baseline
        self.assertGreater(peak, BUDGET)                       # the grown card really existed
        # every stage at once (the earlier cache kept 33,758,550 bytes reachable after growth, hits and release)
        self.assertEqual({s: x for s, x in stages.items() if x >= 4096}, {})
        self.assertLess(residual, SMALL)                       # the grown card is freed with the caller's reference
        self.assertNothingRetained("caller released")


class B_SubsequentAdmission(_Base):
    def test_b01_exact_dirty_key_subsequent_admission_witness(self):
        stages = {}

        def witness():
            a, b = copy.deepcopy(self.native), copy.deepcopy(self.native)
            read(a)
            read(b)
            a["items"][0]["description"] = "x" * (BUDGET + 1024)      # grown without another read of it
            d = copy.deepcopy(self.native)
            read(d)                                                     # the later "admission"
            stages["after a later read"] = module_state() - self.baseline
            del a, b, d
        residual, peak = traced(witness)
        self.assertGreater(peak, BUDGET)
        self.assertLess(stages["after a later read"], 4096)            # was 34,017,133 reachable
        self.assertLess(residual, SMALL)
        self.assertNothingRetained()


class C_RetainedAfterRelease(_Base):
    def test_c01_reads_retain_nothing_after_release(self):
        def work():
            for base in (self.native, self.single, self.lanes, self.docx):
                c = copy.deepcopy(base)
                read(c)
                evidence(c)
                units.verify_card(c)
        residual, _ = traced(work)
        self.assertLess(residual, SMALL)
        self.assertNothingRetained()

    def test_c02_original_r1_geometry_witness_not_retained(self):
        holder = []

        def work():
            lu, a = geometry(60000)
            b = dict(full_extraction=a["full_extraction"])
            la, _ = units._locator_of(lu, a)
            lb, _ = units._locator_of(lu, b)
            holder.append((len(la.line_cells[1]), len(lb.line_cells[1])))   # the full index is answered
        residual, peak = traced(work)
        self.assertEqual(holder, [(60000, 60000)])
        self.assertGreater(peak, BUDGET)                       # really built ...
        self.assertLess(residual, SMALL)                       # ... and nothing of it kept (was 65 MB)
        self.assertNothingRetained()

    def test_c03_entry_and_byte_ceiling_at_every_step(self):
        for i in range(40):
            c = copy.deepcopy((self.single, self.lanes, self.docx, self.native)[i % 4])
            units.membership(c, c["facts"][-1])
            self.assertLessEqual(units.loc_cache_bytes(), BUDGET)
            self.assertLess(module_state() - self.baseline, 4096)


class D_SourceMutation(_Base):
    def test_d01_changed_source_is_validated_afresh(self):
        s = copy.deepcopy(self.native)
        before, ev_before = memberships(s), evidence(s)
        self.assertEqual(memberships(s), before)                    # unchanged source: equivalent validation
        self.assertEqual(evidence(s), ev_before)
        blank_source(s)                                             # same object, changed content
        fresh = copy.deepcopy(s)
        self.assertEqual(memberships(s), memberships(fresh))
        ev = evidence(s)
        self.assertEqual(ev, evidence(fresh))
        self.assertEqual(sum(x["verification_state"] == "SOURCE_EXACT" for x in ev), 0)   # was 18 stale
        self.assertGreater(sum(x["verification_state"] == "SOURCE_EXACT" for x in ev_before), 0)

    def test_d02_mutation_inside_an_operation_never_outlives_it(self):
        s = copy.deepcopy(self.docx)
        with units.locator_scope():
            first = memberships(s)
            blank_source(s)                                         # the caller changes its card mid-operation
        self.assertEqual(memberships(s), memberships(copy.deepcopy(s)))   # the next operation reads it as it is
        self.assertNotEqual(memberships(s), first)

    def test_d03_equal_content_objects_never_share_an_index(self):
        a, b = copy.deepcopy(self.docx), copy.deepcopy(self.docx)
        with units.locator_scope():
            la = units._locator_of(a["full_extraction"]["logical_units"], a)[0]
            lb = units._locator_of(b["full_extraction"]["logical_units"], b)[0]
            self.assertIsNot(la, lb)
            blank_source(b)
            self.assertEqual(memberships(a), memberships(copy.deepcopy(self.docx)))

    def test_d04_forged_scope_entry_for_another_object_is_never_served(self):
        lu = self.docx["full_extraction"]["logical_units"]
        other = copy.deepcopy(self.single)
        with units.locator_scope():
            stale = units._locator_of(other["full_extraction"]["logical_units"], other)
            units._open_scope()[(id(lu), id(self.docx))] = (stale[0], stale[1], other)   # same key, other objects
            loc, _ = units._locator_of(lu, self.docx)
            self.assertIs(loc.lu, lu)
            self.assertIsNot(loc, stale[0])

    def test_d05_enforce_writes_touch_no_index_input(self):
        for base in (self.single, self.lanes, self.docx, self.native):
            c = copy.deepcopy(base)
            lu = c["full_extraction"]["logical_units"]
            for m in (lu.get("memberships") or {}).values():         # forge every stored claim ESTABLISHED
                for x in m:
                    x["status"] = units.ESTABLISHED
            ref = copy.deepcopy(c)
            scoped = units.verify_card(c, enforce=True)
            with patch.object(units, "locator_scope", _no_scope):  # a fresh index for every lookup
                fresh = units.verify_card(ref, enforce=True)
            self.assertEqual(scoped, fresh)
            self.assertEqual(c, ref)


class _no_scope:
    def __init__(self, *a):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class E_ScopedReuse(_Base):
    def _count_builds(self):
        builds, real = [], units.Locator.from_card

        def counting(lu):
            builds.append(1)
            return real(lu)
        return builds, patch.object(units.Locator, "from_card", counting)

    def test_e01_one_index_per_card_per_operation(self):
        builds, p = self._count_builds()
        with p:
            for c in (self.single, self.lanes, self.docx, self.native):
                b0 = len(builds)
                evidence(c)
                self.assertLessEqual(len(builds) - b0, 1)
                b0 = len(builds)
                units.verify_card(copy.deepcopy(c))
                self.assertLessEqual(len(builds) - b0, 1)
            b0 = len(builds)
            memberships(self.docx)                                    # outside an operation: fresh every call
            self.assertEqual(len(builds) - b0, len(self.docx["facts"]))
        self.assertNothingRetained()

    def test_e02_scope_released_and_closed_at_the_end(self):
        with units.locator_scope():
            loc, _ = units._locator_of(self.docx["full_extraction"]["logical_units"], self.docx)
            ref, scope = weakref.ref(loc), units._open_scope()
            with units.locator_scope():                               # nested: the outer scope's index
                self.assertIs(units._locator_of(self.docx["full_extraction"]["logical_units"], self.docx)[0], loc)
            self.assertIs(units._open_scope(), scope)
        del loc
        gc.collect()
        self.assertIsNone(ref())
        self.assertEqual(list(scope), [units._SCOPE_CLOSED])
        self.assertNothingRetained()


class F_ExceptionCleanup(_Base):
    def test_f01_exception_releases_the_scope(self):
        try:
            with units.locator_scope():
                loc, _ = units._locator_of(self.docx["full_extraction"]["logical_units"], self.docx)
                ref, scope = weakref.ref(loc), units._open_scope()
                raise ValueError("synthetic")
        except ValueError:
            pass
        del loc
        gc.collect()
        self.assertIsNone(ref())
        self.assertEqual(list(scope), [units._SCOPE_CLOSED])
        self.assertNothingRetained()

    def test_f02_failing_operation_retains_nothing(self):
        c = copy.deepcopy(self.docx)
        with patch.object(units, "contain", side_effect=RuntimeError("synthetic")):
            with self.assertRaises(RuntimeError):
                evidence(c)                         # the GEF operation's scope is open when the check fails
        self.assertNothingRetained()


class G_Concurrency(_Base):
    def test_g01_original_r2_schedule_retains_nothing(self):
        """Seven held cards read, then two threads paused together after building, before returning (where the
        earlier cache admitted): nothing is ever retained, by any interleaving."""
        hold = [copy.deepcopy(self.docx) for _ in range(7)]
        for c in hold:
            read(c)
        new = [copy.deepcopy(self.docx), copy.deepcopy(self.docx)]
        src, first = inspect.getsourcelines(units._locator_of)
        line = first + next(i for i, s in enumerate(src) if "parts = parts_index(c, lu)" in s)
        barrier, errors, peak = threading.Barrier(2), [], [0]

        def trace(frame, event, arg):
            if frame.f_code is not units._locator_of.__code__:
                return None
            if event == "line" and frame.f_lineno == line:
                barrier.wait(timeout=30)
                peak[0] = max(peak[0], module_state() - self.baseline)
            return trace

        def worker(c):
            try:
                units._locator_of(c["full_extraction"]["logical_units"], c)
            except BaseException as e:
                errors.append(repr(e))
        threading.settrace(trace)
        try:
            ts = [threading.Thread(target=worker, args=(c,)) for c in new]
            for t in ts:
                t.start()
            for t in ts:
                t.join(60)
        finally:
            threading.settrace(None)
        self.assertEqual(errors, [])
        self.assertFalse(any(t.is_alive() for t in ts))
        self.assertLess(peak[0], 4096)
        self.assertNothingRetained()

    def test_g02_concurrent_operations_have_their_own_scopes(self):
        ids, results, gate = {}, {}, threading.Barrier(4)

        def op(i, base):
            c = copy.deepcopy(base)
            with units.locator_scope():
                ids[i] = id(units._open_scope())
                gate.wait(timeout=30)
                results[i] = evidence(c)
            results[i, "after"] = units._open_scope()
        ts = [threading.Thread(target=op, args=(i, b)) for i, b in enumerate((self.single, self.lanes,
                                                                               self.docx, self.native))]
        for t in ts:
            t.start()
        for t in ts:
            t.join(60)
        self.assertEqual(len(set(ids.values())), 4)
        for i, b in enumerate((self.single, self.lanes, self.docx, self.native)):
            self.assertEqual(results[i], evidence(copy.deepcopy(b)))
            self.assertIsNone(results[i, "after"])
        self.assertNothingRetained()

    def test_g03_async_tasks_and_copied_contexts_never_outlive_the_operation(self):
        c = copy.deepcopy(self.docx)

        async def run():
            gate = asyncio.Event()

            async def child():
                await gate.wait()
                scope = units._open_scope()
                units._locator_of(c["full_extraction"]["logical_units"], c)    # builds fresh, keeps nothing
                return scope, dict(units._LOC_SCOPE.get() or {})
            with units.locator_scope():
                units._locator_of(c["full_extraction"]["logical_units"], c)
                t = asyncio.create_task(child())
                ctx = contextvars.copy_context()
            gate.set()
            return await t, ctx.run(units._open_scope)
        (child_scope, inherited), copied = asyncio.run(run())
        self.assertIsNone(child_scope)
        self.assertEqual(list(inherited), [units._SCOPE_CLOSED])   # the inherited dict holds no index
        self.assertIsNone(copied)
        self.assertNothingRetained()


class H_Oversized(_Base):
    def test_h01_oversized_source_in_a_scope_not_retained(self):
        holder = []

        def work():
            lu, a = geometry(60000)
            with units.locator_scope():
                l1, _ = units._locator_of(lu, a)
                l2, _ = units._locator_of(lu, a)
                holder.append((l1 is l2, len(l1.line_cells[1])))       # built once in the operation, complete
        residual, peak = traced(work)
        self.assertEqual(holder, [(True, 60000)])
        self.assertGreater(peak, BUDGET)
        self.assertLess(residual, SMALL)
        self.assertNothingRetained()


class I_GenuineFacts(_Base):
    def test_i01_source_supported_facts_preserved(self):
        for base in (self.single, self.lanes, self.docx, self.native):
            c = copy.deepcopy(base)
            ev = evidence(c)
            exact = [x for x in ev if x["verification_state"] == "SOURCE_EXACT"]
            self.assertTrue(exact, base["identification"]["name"])
            self.assertEqual(units.verify_card(c), [])
        self.assertNothingRetained()


class J_Equivalence(_Base):
    def test_j01_scoped_equals_unscoped(self):
        for base in (self.single, self.lanes, self.docx, self.native):
            c = copy.deepcopy(base)
            unscoped = memberships(c)
            sup_unscoped = [units.source_support(c, f) for f in c["facts"]]
            with units.locator_scope():
                scoped = memberships(c)
                sup_scoped = [units.source_support(c, f) for f in c["facts"]]
                ev_scoped = evidence(c)
            with patch.object(units, "locator_scope", _no_scope):
                ev_unscoped = evidence(c)
            self.assertEqual(scoped, unscoped)
            self.assertEqual(sup_scoped, sup_unscoped)
            self.assertEqual(ev_scoped, ev_unscoped)
        self.assertNothingRetained()


if __name__ == "__main__":
    groups = {g.__name__[0]: g for g in (A_MutationWitness, B_SubsequentAdmission, C_RetainedAfterRelease,
                                          D_SourceMutation, E_ScopedReuse, F_ExceptionCleanup, G_Concurrency,
                                          H_Oversized, I_GenuineFacts, J_Equivalence)}
    picked = [a for a in sys.argv[1:] if a in groups] or list(groups)
    suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(groups[g]) for g in picked)
    r = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if r.wasSuccessful() else 1)
