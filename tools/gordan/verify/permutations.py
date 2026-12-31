"""Exact multiset equality on fixed-width arrays, including duplicate elements."""

from dataclasses import dataclass

from .counts import Count
from .errors import fail
from .sequences import Sequence, Write
from .solver import ARRAY_TYPES, ELEMENT_BITS, SORT, integer


ZERO, ONE = integer(0), integer(1)
EMPTY = f"((as const {SORT['vec']}) {ZERO})"


def key(kind, bits):
    width = ELEMENT_BITS[kind]
    return bits if width == 64 else f"((_ zero_extend {64 - width}) {bits})"


def add(counts, value, op="bvadd"):
    return f"(store {counts} {value} ({op} (select {counts} {value}) {ONE}))"


@dataclass(frozen=True)
class Frequencies:
    """A symbolic input's exact histogram is the final value of a prefix recurrence."""

    symbol: str
    kind: str
    data: str
    length: str

    def step(self, i):
        before = f"(prefix{self.symbol} {i})"
        after = f"(prefix{self.symbol} (bvadd {i} {ONE}))"
        value = key(self.kind, f"(select {self.data} {i})")
        return f"(=> (bvult {i} {self.length}) (= {after} {add(before, value)}))"

    def recurrence(self, steps):
        prefix = f"prefix{self.symbol}"
        return (f"(and (= ({prefix} {ZERO}) {EMPTY}) {steps} "
                f"(= {self.symbol} ({prefix} {self.length})))")

    def bounded(self, limit):
        # This model is admissible only when all visible elements were counted.
        steps = " ".join(self.step(integer(i)) for i in range(limit))
        return f"(and (bvule {self.length} {integer(limit)}) {self.recurrence(steps)})"

    def exact(self):
        # Every real allocation is shorter than 2^63, so no counter can wrap.
        return self.recurrence(f"(forall ((pos {SORT['i64']})) {self.step('pos')})")


def frequencies(solver, seq, *, simplify_swaps):
    # Replay the SSA history lazily. Joining branches chooses the entire table
    # of the executed branch. Havoc always has a new, unconstrained input.
    pending = [seq]
    tables = solver.frequencies
    while pending:
        item = pending[-1]
        name = item.data
        if name in tables:
            pending.pop()
            continue
        origin = item.origin
        if origin is None:
            table = solver.fresh("vec")
            solver.pending.append(f"(declare-fun prefix{table} ({SORT['i64']}) {SORT['vec']})")
            solver.quantifiers[table] = Frequencies(table, item.kind, name, item.length)
            solver.dependencies[table] = {table} | solver.references(f"{name} {item.length}")
        elif origin == "zero":
            table = solver.define("vec", f"(store {EMPTY} {ZERO} {item.length})")
        else:
            parent = origin.source if isinstance(origin, Write) else origin.left
            if parent.data not in tables:
                pending.append(parent)
                continue
            before = tables[parent.data]
            if isinstance(origin, Write):
                # A write removes the previous value and inserts the stored
                # bits (after any narrowing). The second read sees the first
                # update even when both keys are equal.
                index = origin.index
                old = key(item.kind, f"(select {parent.data} {index})")
                removed = solver.define("vec", add(before, old, "bvsub"))
                updated = add(removed, key(item.kind, origin.value))
                value = f"(ite (bvult {index} {item.length}) {updated} {before})"
                # Cancel a pair of opposite updates before asking the solver
                # to compare whole tables. If the indices coincide, both
                # stores must still write the original value.
                first = parent.origin
                if simplify_swaps and isinstance(first, Write):
                    data = first.source.data
                    swap = (f"(and (bvult {first.index} {item.length}) (bvult {index} {item.length}) "
                            f"(= {first.value} (select {data} {index})) "
                            f"(= {origin.value} (select {data} {first.index})))")
                    value = f"(ite {swap} {tables[data]} {value})"
            else:
                if origin.right.data not in tables:
                    pending.append(origin.right)
                    continue
                value = f"(ite {origin.guard} {before} {tables[origin.right.data]})"
            table = solver.define("vec", value)
        tables[name] = table
        pending.pop()
    return tables[seq.data]


def permutation(function, state, node, importing):
    solver = function.s
    if solver.depth or len(node["args"]) != 2 or node["type"] != "bool":
        fail(function.fn, node, "invalid permutation expression")
    a, b = function.arguments(state, node, importing=importing)
    if not (isinstance(a, Sequence) and isinstance(b, Sequence) and a.kind in ARRAY_TYPES and a.kind == b.kind):
        fail(function.fn, node, "permutation expects two arrays of the same type")
    # Imported contracts feed later, unrelated proofs. Keep their tables
    # compact instead of carrying a conditional exchange through each one.
    left = frequencies(solver, a, simplify_swaps=not importing)
    right = frequencies(solver, b, simplify_swaps=not importing)
    return solver.define("bool", f"(and (= {a.length} {b.length}) (= {left} {right}))")


def table_trials(solver, constraints, active, prefixes, ground):
    # Only the last few observations take part in these UNSAT-only trials.
    tables = sorted((q for q in constraints if isinstance(q, Frequencies)),
                    key=lambda q: int(q.symbol[1:]))[-4:]
    if prefixes:
        simple = [q for q in active if getattr(q, "op", None) == "forall" and not q.nested and not q.safety]
        if facts := " ".join(rank_instances(solver, tables, prefixes, simple)):
            yield "rank instances", facts, ground
    elif any(q.pair for q in active):
        if facts := " ".join(order_instances(solver, tables, active)):
            yield "order instances", facts, ground
        yield "table instances", " ".join(short_instances(constraints)), "(then simplify solve-eqs smt)"


def short_instances(constraints, limit=8):
    """Use ground consequences of short prefixes without restricting lengths."""
    points = [integer(i) for i in range(limit)]
    for q in constraints:
        if isinstance(q, Frequencies):
            yield f"(=> (bvule {q.length} {integer(limit)}) {q.bounded(limit)})"
        elif not q.safety:
            if not q.nested:
                yield from q.instances(points)
            elif q.pair and q.op == "forall":
                for x, y in zip(points, points[1:]):
                    yield f"(=> {q.symbol} (pair{q.symbol} {x} {y}))"


def order_instances(solver, tables, active):
    """Witness an inversion when equal multisets disagree at a visible index."""
    if len(solver.reads) < 2 or solver.reads[-2][2] != solver.reads[-1][2]:
        return
    index = solver.reads[-1][2]
    predicates = [q for q in active if q.op == "forall" and not q.safety]
    ordered = [q for q in predicates if q.pair]
    if len(ordered) < 2:
        return

    def inversion(q, j):
        # Compare the same zero-extended words as ordinary buf and vec32 reads.
        x = key(q.kind, f"(select {q.data} {index})")
        y = key(q.kind, f"(select {q.data} {j})")
        return (f"(or (and (bvult {j} {index}) (bvsgt {y} {x})) "
                f"(and (bvult {index} {j}) (bvsgt {x} {y})))")

    # For a[i] < b[i], in the absence of an inversion, a[0..i] has
    # i+1 values below b[i] but b has at most i. Equal multiplicities
    # give equal totals below every threshold. The reverse is symmetric.
    # Conversely, different tables at equal length require a differing
    # element by the prefix recurrence. These cases are disjoint, so one
    # fresh index per pair suffices. No predicate is presumed to mean order.
    for n, a in enumerate(tables):
        for b in tables[:n]:
            if a.kind != b.kind:
                continue
            j = solver.fresh("i64")
            same = f"(= {a.symbol} {b.symbol})"
            length = f"(= {a.length} {b.length})"
            mismatch = f"(distinct (select {a.data} {index}) (select {b.data} {index}))"
            yield (f"(=> (and {length} {same} (bvult {index} {a.length}) {mismatch}) "
                   f"(and (bvult {j} {a.length}) (or {inversion(a, j)} {inversion(b, j)})))")
            yield (f"(=> (and {length} (not {same})) (and (bvult {j} {a.length}) "
                   f"(distinct (select {a.data} {j}) (select {b.data} {j}))))")
            for q in predicates:
                if not q.nested:
                    yield f"(=> {q.symbol} ({q.predicate} {j}))"
            for q in ordered:
                yield f"(=> {q.symbol} (and (pair{q.symbol} {index} {j}) (pair{q.symbol} {j} {index})))"


def rank_instances(solver, tables, prefixes, simple):
    """Compare the count of a value predicate with a partition boundary."""
    if not simple:
        return
    # Choose a candidate threshold from the captured words. No syntactic
    # match supplies a fact: an arbitrary count can disagree with the
    # threshold predicate, and an arbitrary cut can split the wrong way.
    latest = max(simple, key=lambda q: int(q.symbol[1:]))
    counts = sorted((p for p in prefixes if type(p) is Count), key=lambda p: int(p.symbol[1:]))
    for count in counts[-4:]:
        args = count.predicate.split()[1:]
        keys = [x for x in args if solver.types[x] == "i64"]
        for a in tables:
            if a.data not in args:
                continue
            for b in tables:
                if b is a or a.kind != b.kind:
                    continue
                for pivot in keys[:2]:
                    for cut in latest.bounds or ():
                        yield from rank_mismatch(solver, count, a, b, pivot, cut, simple)


def rank_mismatch(solver, count, a, b, pivot, cut, simple):
    # Equal multisets have equal sums of multiplicities over all keys
    # below pivot. A different count thus requires a disagreement with
    # that comparison at some input cell or with the cut on the output.
    i = solver.fresh("i64")
    n = a.length
    x = key(a.kind, f"(select {a.data} {i})")
    y = key(b.kind, f"(select {b.data} {i})")
    guard = (f"(and {count.path} (= {count.low} {ZERO}) (= {count.high} {n}) (bvsge {n} {ZERO}) "
             f"(= {n} {b.length}) (= {a.symbol} {b.symbol}) (bvule {cut} {n}) (distinct {count.symbol} {cut}))")
    mismatch = (f"(or (distinct ({count.predicate} {i}) (bvslt {x} {pivot})) "
                f"(distinct (bvult {i} {cut}) (bvslt {y} {pivot})))")
    yield f"(=> {guard} (and (bvult {i} {n}) {mismatch}))"
    for q in simple:
        yield f"(=> {q.symbol} ({q.predicate} {i}))"
