"""Verify callees before callers and discharge recursive groups atomically."""

from contextlib import nullcontext
import os

from . import floats
from .errors import VerificationError, fail
from .function import Function, Report
from .recursion import proof_groups
from .solver import IncompleteTrace, Solver, library
from .values import Types


def _quantified(node):
    pending = [node]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            if item.get("kind") == "quantifier":
                return True
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    return False


def _start_worker(program, owner, finished):
    # Each worker receives the IR once. Only the coordinator publishes flags,
    # and each such write precedes submission of every dependent job.
    global _worker
    _worker = program
    program.progress = owner, finished


def _prove(group, dependencies_terminate):
    return _worker._check_group(group, dependencies_terminate)


class Program:
    def __init__(self, ir, timeout_ms, allow_io, trace, replay_models=None, compact_models=True,
                 sparse_folds=True, pinned_divisions=True, propagated_divisors=True):
        if ir["version"] != 1:
            raise VerificationError("unsupported Gordon IR version")
        self.types = Types(ir)
        self.functions = {fn["name"]: fn for fn in ir["functions"]}
        self.shareable = set()
        self.templates = {t["name"] for t in ir.get("templates", ()) if t["kind"] == "fn"}
        self.globals = {g["name"]: g for g in ir["globals"]}
        if len(self.functions) != len(ir["functions"]) or len(self.globals) != len(ir["globals"]):
            raise VerificationError("duplicate name in Gordon IR")
        self.reports = {}
        self.progress = None
        self.test_entries = frozenset()
        self.timeout_ms = timeout_ms
        self.allow_io = allow_io
        self.trace = trace
        self.replay_models = replay_models or {}
        self.compact_models = compact_models
        self.sparse_folds = sparse_folds
        self.pinned_divisions = pinned_divisions
        self.propagated_divisors = propagated_divisors

    def published(self, name):
        if name in self.reports:
            return True
        if self.progress is None:
            return False
        owner, finished = self.progress
        return name in owner and bool(finished[owner[name]])

    def _groups(self, targets):
        # Number traces by the same depth-first walk for every worker count.
        scheduled = set(self.reports)
        for name in targets:
            if name not in self.functions:
                if name in self.templates:
                    concrete = [n for n in self.functions if n.startswith(name + "[")]
                    hint = ", ".join(concrete) or "add a call with concrete type arguments"
                    raise VerificationError(f"generic function {name} requires a concrete instance: {hint}")
                raise VerificationError(f"unknown function: {name}")
            if name in scheduled:
                continue
            for group, dependencies in proof_groups(self.functions, name, scheduled):
                # Quantified prefixes record the execution path outside the
                # call frame, so keep those calls and all their callers local.
                for member in group:
                    fn = self.functions[member]
                    if fn.get("pure") and dependencies <= self.shareable and not _quantified(fn["body"]):
                        self.shareable.add(member)
                scheduled.update(group)
                yield group, dependencies

    def verify(self, name):
        self.run([name], 1)
        return self.reports[name]

    def _check_group(self, group, dependencies_terminate):
        # Recursive edges evaluate the callee's measure in the caller's solver.
        floating_point = len(group) > 1 and floats.uses_float(
            [self.functions[n]["decreases"] for n in group], self.functions)
        reports = {n: self._check(n, group, floating_point) for n in group}
        # An induction hypothesis is discharged only once every body succeeds.
        terminates = dependencies_terminate and all(r.terminates for r in reports.values())
        for report in reports.values():
            report.terminates = terminates
        return reports

    def _total(self, dependencies):
        return all(self.reports[n].terminates for n in dependencies)

    def _serial(self, plan):
        for group, dependencies in plan:
            self.reports.update(self._check_group(group, self._total(dependencies)))

    def run(self, targets, jobs):
        import __main__

        plan = self._groups(targets)
        # Spawn must be able to re-import the main module. Inline Python
        # clients and interactive shells have no such entry point.
        entry = getattr(__main__, "__file__", "")
        if jobs == 1 or (not __main__.__spec__ and (not entry or entry.startswith("<"))):
            self._serial(plan)
            return list(self.reports.values())

        from concurrent.futures.process import BrokenProcessPool

        groups = []
        failure = None
        try:
            groups.extend(plan)
        except VerificationError as exc:
            # A later invalid group must not mask an earlier failed proof.
            failure = exc
        owner = {name: i for i, (group, _) in enumerate(groups) for name in group}
        # A chain has only one ready group at every step.
        if all(any(owner.get(n) == i - 1 for n in groups[i][1]) for i in range(1, len(groups))):
            self._serial(groups)
        else:
            try:
                self._parallel(groups, owner, jobs)
            except BrokenProcessPool as exc:
                raise VerificationError("verification worker exited unexpectedly") from exc
        if failure:
            raise failure
        return [self.reports[name] for name in owner]

    def _parallel(self, groups, owner, jobs):
        from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
        from graphlib import TopologicalSorter
        from heapq import heappop, heappush
        from multiprocessing import get_context

        graph = TopologicalSorter()
        for i, (_, deps) in enumerate(groups):
            graph.add(i, *(owner[name] for name in deps if name not in self.reports))
        graph.prepare()
        ready, running = [], {}
        failure = None
        # Z3 can select tactics by process-wide memory use. Separate address
        # spaces keep unrelated contexts from changing each other's strategy.
        library()
        ctx = get_context("spawn")
        jobs = min(jobs, len(groups))
        if os.name == "nt":
            jobs = min(jobs, 61)
        finished = ctx.RawArray("B", len(groups))
        with ProcessPoolExecutor(max_workers=jobs, mp_context=ctx, initializer=_start_worker,
                                 initargs=(self, owner, finished)) as pool:
            while graph.is_active():
                for i in graph.get_ready():
                    heappush(ready, i)
                while ready and len(running) < jobs:
                    i = heappop(ready)
                    if failure is None or i < failure[0]:
                        group, deps = groups[i]
                        running[pool.submit(_prove, group, self._total(deps))] = i
                if not running:
                    break
                done, _ = wait(running, return_when=FIRST_COMPLETED)
                for future in done:
                    i = running.pop(future)
                    if future.exception() is not None:
                        # Prefer the earliest failed proof in plan order.
                        # A failed group must never release its callers.
                        if failure is None or i < failure[0]:
                            failure = i, future.exception()
                        continue
                    self.reports.update(future.result())
                    finished[i] = 1
                    graph.done(i)
        if failure:
            raise failure[1]

    def _check(self, name, group, floating_point):
        fn = self.functions[name]
        if "extern" in fn:
            fail(fn, fn, "cannot verify an external C function without a Gordon body")
        floating_point = floating_point or floats.uses_float(fn, self.functions)
        log = nullcontext()
        if self.trace is not None:
            filename = "".join(c if c.isalnum() else "_" for c in name[:80])
            log = (self.trace / f"{group[name]:04d}-{filename}.smt2").open("x", encoding="ascii", newline="\n")
        with log as stream:
            for attempt in range(2):
                with Solver(self.timeout_ms, stream, floating_point=floating_point) as solver:
                    # Retry a transient timeout in a fresh context. On the last
                    # attempt, let fallbacks report any real counterexample.
                    solver.restart_on_unknown = stream is not None and attempt == 0
                    solver.replay_models = self.replay_models.get(name)
                    solver.allow_compact = self.compact_models
                    solver.allow_sparse_folds = self.sparse_folds
                    solver.allow_pinned_divisions = self.pinned_divisions
                    solver.allow_propagated_divisors = self.propagated_divisors
                    try:
                        report = Function(self, fn, solver, group).run()
                    except IncompleteTrace:
                        stream.seek(0)
                        stream.truncate()
                        continue
                    if solver.incomplete_trace is not None:
                        raise VerificationError(f"{name}: cannot record SMT trace: {solver.incomplete_trace}")
                    report.models = solver.models
                    report.compact_models = solver.used_compact
                    report.sparse_folds = solver.used_sparse_folds
                    report.pinned_divisions = solver.used_pinned_divisions
                    report.propagated_divisors = solver.used_propagated_divisors
                    return report


def verify(ir: dict, function: str | None = None, timeout_ms: int = 5000, *,
           allow_io: bool = False, roots=None, trace=None, jobs=1, tests=False, replay_models=None,
           compact_models=True, sparse_folds=True, pinned_divisions=True,
           propagated_divisors=True) -> list[Report]:
    if type(timeout_ms) is not int or not 0 < timeout_ms <= 2**31 - 1:
        raise VerificationError("timeout must be a positive 32-bit integer in milliseconds")
    program = Program(ir, timeout_ms, allow_io, trace, replay_models, compact_models, sparse_folds,
                      pinned_divisions, propagated_divisors)
    if not program.functions:
        raise VerificationError("no functions to verify")
    targets = program.functions if roots is None else roots
    if function is not None:
        targets = [function]
    if not targets:
        raise VerificationError("no functions to verify in the root package")
    if type(jobs) is not int or jobs < 1:
        raise VerificationError("jobs must be a positive integer")
    if tests:
        program.test_entries = frozenset(targets)
    return program.run(targets, min(jobs, os.cpu_count() or 1))
