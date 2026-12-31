"""Finite expansions for short ranges, with explicit coverage obligations."""

from .counts import Prefix, close_body, short_range
from .solver import SORT, integer


# Expansions are exact only when their guards cover all nonempty ranges.
_MODEL_SIZE = 16
MODEL_INDICES = tuple(integer(i) for i in range(_MODEL_SIZE))
MAX_LITERAL_RANGE = 2 * _MODEL_SIZE


def covered(bounds, limit=_MODEL_SIZE):
    low, high = bounds
    return (f"(or (bvsge {low} {high}) (and (bvsge {low} {integer(0)}) "
            f"(bvsle {high} {integer(limit)})))")


def combine(op, terms):
    connector = "and" if op == "forall" else "or"
    return f"({connector} {' '.join(terms)})"


def finite_prefixes(solver, active, label, *, witness_only=False):
    # Prefixes use offsets from their own lower bound. Predicates use
    # absolute indices, including those for imported definedness checks.
    limit = 2 * _MODEL_SIZE if witness_only else 64
    guards = []
    for q in active:
        if isinstance(q, Prefix):
            if q.nested:
                return None
            guards.append(f"(not {q.longer_than(limit)})")
        elif q.bounds is not None:
            guards.append(covered(q.bounds, limit))
        else:
            return None
    if witness_only:
        # Pin a read just beyond a prefix to the last cell in the window.
        # This avoids symbolic aliasing across steps. Require coverage in
        # the query itself and only accept SAT.
        ends = {q.high for q in active if isinstance(q, Prefix)}
        cursor = next((i for _, _, i, _ in reversed(solver.reads) if i in ends), None)
        if cursor is None:
            return None
        facts = [f"(= {cursor} {integer(limit - 1)})", *guards]
    else:
        # Only a proof of coverage independent of the goal makes both
        # SAT and UNSAT conclusive after finite expansion.
        outside = f"(not (and {' '.join(guards)}))"
        if solver.query(outside, False, label + " (check finite ranges)", "smt") is not None:
            return None
        facts = []
    for q in active:
        if isinstance(q, Prefix):
            facts.append(q.bounded(limit))
        else:
            # Only expand the outer range. The original predicate keeps
            # every inner quantifier exact even beyond the short model.
            terms = (f"({q.predicate} {integer(j)})" for j in range(limit))
            facts.append(f"(= {q.symbol} {combine(q.op, terms)})")
    return " ".join(facts)


def literal_cells(active, width):
    # A universal entails every concrete instance, including the cells
    # compared with a literal. Each predicate already guards its range.
    facts = []
    for q in active:
        if not isinstance(q, Prefix) and q.op == "forall" and not q.safety:
            cells = " ".join(f"({q.predicate} {integer(i)})" for i in range(width))
            facts.append(f"(=> {q.symbol} (and {cells}))")
    return " ".join(facts)


def finite_contracts(solver, active, formula, label):
    # The obligation itself can bound a symbolic range, e.g. via a
    # postcondition on the length of a returned slice. Check coverage
    # before using a finite model for UNSAT, including dependent ranges.
    guards, facts = [], []
    for q in active:
        if isinstance(q, Prefix):
            if q.nested:
                return None
            guards.append(f"(not {q.longer_than(_MODEL_SIZE)})")
            facts.append(q.bounded(_MODEL_SIZE))
        elif q.expansion is not None:
            guard, definition = q.expansion
            guards.append(guard)
            facts.append(definition)
        else:
            return None
    outside = f"(and {formula} (not (and {' '.join(guards)})))"
    if solver.query(outside, False, label + " (check contract ranges)", "smt") is None:
        return " ".join(facts)
    return None


def finite_model(solver, op, symbol, predicate, index, raw, bindings, bounds, nested):
    if bounds is None:
        return None
    indices = MODEL_INDICES
    if not nested:
        # A fixed frame may extend beyond the short model even when all
        # folds are tiny. Keep nested and symbolic ranges on the cheap path.
        upper = solver.word_literals.get(bounds[1], 0)
        if _MODEL_SIZE < upper <= MAX_LITERAL_RANGE:
            indices = tuple(integer(i) for i in range(upper))
    guard = covered(bounds, len(indices))
    if nested and bounds[0] in solver.loop_pins:
        guard, points = short_range(bounds, len(indices))
        indices = tuple(points)
    if nested:
        # An inner range may depend on the outer index. Rebind both its
        # endpoints and the predicate at each index. Checking even unused
        # ranges only strengthens this trial. Deeper nesting stays exact.
        checks = [solver.finite_terms[s][0] for s, _ in bindings if s in solver.finite_terms]
        if not checks:
            return None
        terms = [(s, solver.finite_terms.get(s, (None, t))[1]) for s, t in bindings]
        body, _ = close_body(index, raw, terms, "bi", "bt")
        valid, _ = close_body(index, combine("forall", checks), terms, "bi", "bt")
        if "(exists ((" in body or "(forall ((" in body:
            return None
        predicate = "b" + predicate
        for name, term in ((predicate, body), ("g" + predicate, valid)):
            solver.pending.append(f"(define-fun {name} ((bi {SORT['i64']})) Bool {term})")
    return _expansion(op, symbol, predicate, indices, guard, nested)


def _expansion(op, symbol, predicate, indices, guard, nested):
    if nested:
        constraints = " ".join(f"(g{predicate} {i})" for i in indices)
        guard = f"(and {guard} {constraints})"
    result = combine(op, (f"({predicate} {i})" for i in indices))
    return guard, f"(= {symbol} {result})"


def compact_model(q):
    # Keep the entire inner expansion and its coverage proof at each
    # outer index. The outer guard makes this exact for any accepted SAT.
    if not q.nested:
        return q.finite
    indices = MODEL_INDICES[:3]
    guard, term = _expansion(q.op, q.symbol, "b" + q.predicate, indices, covered(q.bounds, len(indices)), True)
    return f"(and {guard} {term})"
