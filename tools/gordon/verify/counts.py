"""Exact prefixes for count_if and ordered scalar fold_left."""

from dataclasses import dataclass
import re

from .solver import SORT, integer


_SYMBOL = re.compile(r"\bv\d+\b")
_ZERO = integer(0)
_ONE = integer(1)


def signed_word(value):
    return value - (1 << 64) if value >= 1 << 63 else value


def guard_points(body, binder):
    """Extract constant SSA symbols compared directly against a bound index."""
    return tuple(dict.fromkeys(a or b for a, b in re.findall(
        rf"\((?:=|distinct) (?:{binder} (v\d+)|(v\d+) {binder})\)", body)))


def close_body(index, predicate, bindings, binder, prefix, *, accumulator=None):
    """Alpha-rename local SSA terms, retaining the identity of every captured value."""
    # Safety checks may have introduced unrelated path terms. Keep only
    # definitions used by the predicate so induction can reuse a prefix
    # at successive bounds, even after the source index has been renamed.
    used = set(_SYMBOL.findall(predicate))
    needed = []
    for name, term in reversed(bindings):
        if name in used:
            needed.append((name, term))
            used.update(_SYMBOL.findall(term))
    names = {index: binder}
    if accumulator is not None:
        names[accumulator] = "fa"

    def rename(term):
        return _SYMBOL.sub(lambda m: names.get(m[0], m[0]), term)

    lets = []
    # Inlining a pure min/max reuses the evaluated argument. Its equivalent
    # conditional may select the same array cell twice in one transition.
    locals_by_term = {}
    for name, term in reversed(needed):
        term = rename(term)
        if term not in locals_by_term:
            local = f"{prefix}{len(lets)}"
            lets.append(f"(let (({local} {term})) ")
            locals_by_term[term] = local
        names[name] = locals_by_term[term]
    return "".join(lets) + rename(predicate) + ")" * len(lets), index in used


@dataclass(frozen=True)
class Prefix:
    symbol: str
    array: str
    path: str
    low: str
    high: str
    nested: bool

    @property
    def witness(self):
        return f"(bvsub {self.high} {_ONE})"

    def longer_than(self, limit):
        return (f"(and {self.path} (bvslt {self.low} {self.high}) "
                f"(bvugt (bvsub {self.high} {self.low}) {integer(limit)}))")

    def steps(self, limit):
        return " ".join(self.step(f"(bvadd {self.low} {integer(k)})") for k in range(limit))

    def exact(self):
        # Let simplification discharge short constant intervals without
        # having to synthesize a model of the whole prefix function.
        limit = 8
        full = f"(forall ((j {SORT['i64']})) {self.step('j')})"
        rest = f"(=> {self.longer_than(limit)} {full})"
        return f"(and {self.bound()} {self.steps(limit)} {rest})"

    def bounded(self, limit):
        # This is exact under the additional short-range constraint.
        # A satisfying model is a witness, never a proof.
        return f"(and (not {self.longer_than(limit)}) {self.steps(limit)})"

    def instances(self, _indices):
        yield self.bound()
        yield self.step(self.low)
        yield self.step(self.witness)


@dataclass(frozen=True)
class Count(Prefix):
    predicate: str

    def step(self, index):
        domain = f"(and {self.path} (bvsle {self.low} ci) (bvslt ci {self.high}))"
        mark = f"(ite ({self.predicate} ci) {_ONE} {_ZERO})"
        before = f"(select {self.array} ci)"
        after = f"(select {self.array} (bvadd ci {_ONE}))"
        return f"(let ((ci {index})) (=> {domain} (= {after} (bvadd {before} {mark}))))"

    def bound(self):
        # Even the widest half-open signed range contains at most 2^64-1
        # elements. Both the length and the count fit as unsigned words.
        return f"(=> {self.path} (bvule {self.symbol} (bvsub {self.high} {self.low})))"


def short_range(bounds, limit):
    # The unsigned distance also covers ranges crossing zero. The predicate's
    # own signed guard ignores unused points, including any wrapped offsets.
    lo, hi = bounds
    covered = f"(or (bvsge {lo} {hi}) (bvule (bvsub {hi} {lo}) {integer(limit)}))"
    return covered, (f"(bvadd {lo} {integer(i)})" for i in range(limit))


@dataclass(frozen=True)
class ScopedCount(Count):
    index: str
    bounds: tuple[str, str]
    bindings: tuple[tuple[str, str], ...]

    def project(self, term, point=None):
        # Rebind the entire observation, including path and both endpoints.
        # An existential still needs the correct count at every candidate.
        body, _ = close_body(self.index, term, self.bindings, "si", "st")
        if point is None:
            return f"(forall ((si {SORT['i64']})) {body})"
        return f"(let ((si {point})) {body})"

    def exact(self):
        return self.project(super().exact())

    def bounded(self, limit):
        if limit == 1:
            # The singleton result is computed directly, without a prefix read.
            return self.project(f"(not {self.longer_than(1)})")
        guard, points = short_range(self.bounds, limit)
        short = super().bounded(limit)
        terms = " ".join(self.project(short, point) for point in points)
        return f"(and {guard} {terms})"

    def instances(self, indices):
        facts = " ".join(super().instances(indices))
        for point in dict.fromkeys([*indices, self.index]):
            yield self.project(f"(and {facts})", point)


@dataclass(frozen=True)
class Fold(Prefix):
    seed: str
    transition: str
    points: tuple[str, ...] = ()

    def bound(self):
        return f"(=> {self.path} (= (select {self.array} {self.low}) {self.seed}))"

    def step(self, index):
        domain = f"(and {self.path} (bvsle {self.low} fi) (bvslt fi {self.high}))"
        before = f"(select {self.array} fi)"
        after = f"(select {self.array} (bvadd fi {_ONE}))"
        return f"(let ((fi {index})) (=> {domain} (= {after} ({self.transition} fi {before}))))"

    def bounded(self, limit):
        return f"(and {self.bound()} {super().bounded(limit)})"


def fold_left(solver, path, low, high, index, accumulator, seed, step, bindings):
    typ = solver.types[accumulator]
    if solver.types[seed] != typ or solver.types[step] != typ:
        raise ValueError("invalid fold_left in compiler IR")
    # Floating-point prefix cells hold raw words, including NaN payloads and signed zero.
    table = "$bool_prefix" if typ == "bool" else "vec"
    body, _ = close_body(index, step, bindings, "fi", "ft", accumulator=accumulator)
    # The initial index and seed are arguments, so different SSA names with
    # equal values share a prefix. The upper bound only selects an entry.
    key = ("fold_left", typ, body)
    if key not in solver.prefixes:
        name = f"fl{len(solver.prefixes)}"
        solver.prefixes[key] = name
        word, value = SORT["i64"], SORT[typ]
        solver.pending.append(f"(define-fun {name} ((fi {word}) (fa {value})) {value} {body})")
        solver.pending.append(f"(declare-fun p{name} ({word} {value}) {SORT[table]})")
    name = solver.prefixes[key]
    array = solver.define(table, f"(p{name} {low} {seed})")
    result = f"(ite (bvslt {low} {high}) (select {array} {high}) {seed})"
    symbol = solver.define(typ, result)
    nested = "(exists ((" in body or "(forall ((" in body
    solver.quantifiers[symbol] = Fold(symbol, array, path, low, high, nested, seed, name,
                                      guard_points(body, "fi"))
    solver.dependencies[symbol] = solver.references(f"{path} {low} {high} {seed} {body}") | {symbol}
    return symbol


def prefix_congruences(prefixes):
    # Make the equality of the endpoints explicit. Otherwise deciding when
    # two selects coincide may require an expensive bitwise case split.
    for i, a in enumerate(prefixes):
        for b in prefixes[i + 1:]:
            pairs = [(a.low, b.low), (a.high, b.high)]
            if isinstance(a, Fold) and isinstance(b, Fold) and a.transition == b.transition:
                pairs.append((a.seed, b.seed))
            elif type(a) is not Count or type(b) is not Count or a.predicate != b.predicate:
                continue
            keys = " ".join(f"(= {x} {y})" for x, y in pairs if x != y)
            same = f"(= {a.symbol} {b.symbol})"
            yield f"(=> (and {keys}) {same})" if keys else same


def comparison_count(low, high, index, predicate, bindings):
    # A signed comparison with a fixed pivot partitions [low, high) into
    # less, equal and greater. Never form pivot + 1 at the signed maximum.
    term = dict(bindings).get(predicate, "")
    match = re.fullmatch(r"\((=|distinct|bvslt|bvsle|bvsgt|bvsge) (v\d+) (v\d+)\)", term)
    if not match:
        return None
    op, left, right = match.groups()
    if right == index:
        left, right = right, left
        op = {"bvslt": "bvsgt", "bvsgt": "bvslt", "bvsle": "bvsge", "bvsge": "bvsle"}.get(op, op)
    if left != index:
        return None
    pivot, varies = close_body(index, right, bindings, "ci", "ct")
    if varies:
        return None
    length = f"(bvsub {high} {low})"
    hit = f"(ite (and (bvsle {low} cp) (bvslt cp {high})) {_ONE} {_ZERO})"
    less = (f"(ite (bvsle cp {low}) {_ZERO} "
            f"(ite (bvsle {high} cp) {length} (bvsub cp {low})))")
    ge = (f"(ite (bvsle cp {low}) {length} "
          f"(ite (bvsle {high} cp) {_ZERO} (bvsub {high} cp)))")
    result = {"=": hit, "distinct": f"(bvsub {length} {hit})",
              "bvslt": less, "bvsle": f"(bvadd {less} {hit})",
              "bvsge": ge, "bvsgt": f"(bvsub {ge} {hit})"}
    return f"(let ((cp {pivot})) {result[op]})"


def count(solver, path, low, high, index, predicate, bindings):
    body, varies = close_body(index, predicate, bindings, "ci", "ct")
    nonempty = f"(bvslt {low} {high})"
    if not varies:
        if solver.bindings is not None:
            # Rebind any outer-index uses hidden in the inner definitions.
            predicate = body
        return solver.define("i64", f"(ite (and {nonempty} {predicate}) (bvsub {high} {low}) {_ZERO})")

    if comparison := comparison_count(low, high, index, predicate, bindings):
        return solver.define("i64", f"(ite {nonempty} {comparison} {_ZERO})")

    # A small literal range needs no symbolic prefix array. Its cells
    # also identify useful instances of quantified frame conditions.
    literals = solver.word_literals
    if solver.bindings is None and low in literals and high in literals:
        start, end = (literals[s] if literals[s] < 1 << 63 else literals[s] - (1 << 64) for s in (low, high))
        if end - start <= 16:
            result = _ZERO
            for i in range(start, end):
                bit = f"(let ((ci {integer(i)})) (ite {body} {_ONE} {_ZERO}))"
                result = f"(bvadd {result} {bit})"
                solver.counted.add(integer(i))
            return solver.define("i64", result)

    # A prefix depends on the values captured by its predicate. Use one
    # argument per occurrence so projecting an index onto an existing
    # capture (including a literal) preserves the same function signature.
    captures = _SYMBOL.findall(body)
    sorts = tuple(SORT[solver.types[v]] for v in captures)
    args = (f"ca{i}" for i in range(len(captures)))
    shape = _SYMBOL.sub(lambda _: next(args), body)
    key = ("count_if", shape, sorts)
    if key not in solver.prefixes:
        name = f"ctab{len(solver.prefixes)}"
        solver.prefixes[key] = name
        params = "".join(f"(ca{i} {t}) " for i, t in enumerate(sorts))
        solver.pending.append(f"(define-fun p{name} ({params}(ci {SORT['i64']})) Bool {shape})")
        solver.pending.append(f"(declare-fun {name} ({' '.join(sorts)}) {SORT['vec']})")
    name = solver.prefixes[key]
    call = " ".join([name, *captures])
    array = solver.define("vec", f"({call})" if captures else call)
    # Prefix origins are arbitrary. Only differences on observed intervals
    # matter. Evaluate singleton observations directly so a feasibility
    # check need not synthesize a prefix array for every outer index.
    delta = f"(bvsub (select {array} {high}) (select {array} {low}))"
    if solver.bindings is not None:
        mark = f"(ite (p{call} {low}) {_ONE} {_ZERO})"
        delta = f"(ite (= {high} (bvadd {low} {_ONE})) {mark} {delta})"
    symbol = solver.define("i64", f"(ite {nonempty} {delta} {_ZERO})")
    if solver.bindings is None:
        nested = "(exists ((" in body or "(forall ((" in body
        q = Count(symbol, array, path, low, high, nested, "p" + call)
    else:
        q = ScopedCount(symbol, array, path, low, high, True, "p" + call,
                        *solver.count_scope, tuple(solver.bindings))
    solver.quantifiers[symbol] = q
    solver.dependencies[symbol] = solver.references(f"{path} {low} {high} {body}") | {symbol}
    return symbol


def fold_divergences(solver, prefixes):
    """Witness a first differing transition on a shared suffix."""
    folds = sorted((q for q in prefixes if isinstance(q, Fold)),
                   key=lambda q: int(q.symbol[1:]))
    if len(folds) < 2:
        return

    def follows(x, y):
        # The signed successor is valid because x has a first step.
        return (f"(and (bvslt {x.low} {x.high}) (= (bvadd {x.low} {_ONE}) {y.low}) "
                f"(= ({x.transition} {x.low} {x.seed}) {y.seed}))")

    # Compare the latest fold with a few recent ones in this UNSAT-only trial.
    a = folds[-1]
    typ = solver.types[a.symbol]
    for b in folds[-5:-1]:
        if solver.types[b.symbol] != typ:
            continue
        index, value = solver.fresh("i64"), solver.fresh(typ)
        same = f"(and (= {a.low} {b.low}) (= {a.seed} {b.seed}))"
        aligned = f"(or {same} {follows(a, b)} {follows(b, a)})"
        # An equal state before the suffix and distinct final states
        # imply a first differing step on a common input accumulator.
        guard = (f"(and {a.path} {b.path} (= {a.high} {b.high}) {aligned} "
                 f"(distinct {a.symbol} {b.symbol}))")
        mismatch = (f"(and (bvsle {a.low} {index}) (bvsle {b.low} {index}) (bvslt {index} {a.high}) "
                    f"(distinct ({a.transition} {index} {value}) ({b.transition} {index} {value})))")
        yield f"(=> {guard} {mismatch})"


def sparse_points(solver, extra=()):
    """Collect distinct constant indices, preferring literal SSA symbols."""
    constants = solver.word_constants
    by_value = {}
    for symbol in (*solver.indices, *extra):
        if symbol in constants:
            value = signed_word(constants[symbol])
            if value not in by_value or symbol in solver.word_literals:
                by_value[value] = symbol
    return by_value


def sparse_candidate(q, by_value, constants, *, include_low=False, bounded_high=False):
    """Build a piecewise-constant candidate prefix expression in bound variable j."""
    low_val = signed_word(constants[q.low]) if q.low in constants else None
    high_val = signed_word(constants[q.high]) if q.high in constants else None
    points = dict(by_value)
    if include_low and low_val is not None and low_val not in points:
        points[low_val] = q.low
    selected = []
    for value, symbol in sorted(points.items(), reverse=True):
        if low_val is not None and value < low_val:
            continue
        if bounded_high and high_val is not None and value >= high_val:
            continue
        selected.append(symbol)
    body = "a"
    for symbol in selected:
        step = f"({q.transition} {symbol} a)"
        if low_val is None:
            step = f"(ite (bvsle {q.low} {symbol}) {step} a)"
        body = f"(ite (bvsle j {symbol}) a (let ((a {step})) {body}))"
    return f"(let ((a {q.seed})) {body})", selected


def sparse_fold_induction(solver, prefixes, active, limit):
    """Witness the earliest deviation of each fold from a sparse candidate prefix.

    Sound for UNSAT only: on any finite signed interval [low, high], the full
    recurrence guarantees that if select(array, high) != cand(high), there is a
    least m in [low, high] where select(array, m) != cand(m). Either m == low
    (so cand(low) != seed), or d = m - 1 satisfies low <= d < high and
    transition(d, cand(d)) != cand(d + 1).
    """
    folds = [q for q in prefixes if isinstance(q, Fold) and not q.nested]
    if not folds:
        return "", ()
    extra = [p for q in active if hasattr(q, "points") for p in q.points]
    by_value = sparse_points(solver, extra)
    if len(by_value) > limit:
        return "", ()
    constants = solver.word_constants
    axioms, points = [], set()
    for q in folds:
        low_val = signed_word(constants[q.low]) if q.low in constants else None
        high_val = signed_word(constants[q.high]) if q.high in constants else None
        if low_val is not None and high_val is not None and high_val <= low_val:
            continue
        body, selected = sparse_candidate(q, by_value, constants, include_low=True, bounded_high=True)
        d = solver.fresh("i64")
        cand = f"cf{d}"
        typ = solver.types[q.symbol]
        solver.pending.append(f"(define-fun {cand} ((j {SORT['i64']})) {SORT[typ]} {body})")
        next_d = f"(bvadd {d} {_ONE})"
        axioms.append(
            f"(=> (and {q.path} (bvslt {q.low} {q.high}) (distinct {q.symbol} ({cand} {q.high}))) "
            f"(or (distinct ({cand} {q.low}) {q.seed}) "
            f"(and (bvsle {q.low} {d}) (bvslt {d} {q.high}) "
            f"(distinct ({q.transition} {d} ({cand} {d})) ({cand} {next_d})))))"
        )
        points.update(selected)
        points.add(d)
    return " ".join(axioms), tuple(sorted(points))
