"""Ground proof trials for quantified chains of word divisions."""

from contextlib import suppress

from .counts import Prefix, fold_divergences
from .quantifiers import necessary
from .solver import Unknown, integer


SMT = "(then propagate-values simplify solve-eqs smt)"
POLYNOMIAL = "(using-params simplify :som true :sort-sums true)"
NORMALIZE = f"(then propagate-values {POLYNOMIAL} solve-eqs smt)"
SPLIT = f"(then split-clause propagate-values {POLYNOMIAL} solve-eqs smt)"
STORES = "(then propagate-values (using-params simplify :blast-select-store true :som true) solve-eqs qfaufbv)"


def feasible(solver, formula, active, label):
    """A small concrete model is sufficient for reachability, never for exclusion."""
    short = " ".join(q.bounded(max(2, solver.literal_width)) for q in active)
    exact = solver.exact_remainders(formula)
    inputs = solver.word_inputs
    # A divisor is a useful first witness for a nonzero quotient.
    samples = [(integer(0),) * len(inputs)]
    if inputs:
        divisor = max(solver.divisors, key=solver.divisors.get)
        radix = solver.word_literals[divisor]
        fixed = (integer(0),) * (len(inputs) - 1)
        samples += [(*fixed, integer(radix)), (integer(1),) * len(inputs), (integer(-1),) * len(inputs),
                    (*fixed, integer(-radix)), (*fixed, integer(-1))]
    for values in samples:
        pins = " ".join(f"(= {s} {v})" for s, v in zip(inputs, values, strict=True))
        trial = f"(and {pins} {exact} {short})"
        with suppress(Unknown):
            if solver.query(trial, False, label + " (short inputs)",
                            "(then simplify propagate-values solve-eqs simplify smt)") is not None:
                return True
    return False


def pinned_feasible(solver, formula, active, label):
    """Try concrete dividend values with exact quantifiers to fold chained divisions.

    Only SAT on the full exact formula is conclusive, and only UNSAT on the
    weaker quantifier-free division-abstracted relaxation is conclusive.
    """
    if not solver.allow_pinned_divisions:
        return None
    roots = sorted({s for q in active for s in getattr(q, "div_inputs", ())},
                   key=lambda s: int(s[1:]))
    if not roots or len(roots) > 8:
        return None
    solver.used_pinned_divisions = True
    with suppress(Unknown):
        if solver.query(formula, False, label + " (free arithmetic)",
                        SMT, abstract_div=True) is None:
            return False
    divisor = max(solver.divisors, key=solver.divisors.get)
    radix = solver.word_literals.get(divisor, 2)
    k = len(roots)
    candidates = [
        (integer(0),) * k,
        (integer(radix),) * k,
        (integer(1),) * k,
        (integer(-1),) * k,
        (integer(-radix),) * k,
    ]
    if k > 1:
        fixed = (integer(0),) * (k - 1)
        candidates.extend(((*fixed, integer(-1)), (integer(-1), *fixed)))
    samples = list(dict.fromkeys(candidates))
    exact = solver.exact_remainders(formula)
    definitions = " ".join(q.exact() for q in active)
    tactic = "(then simplify propagate-values solve-eqs simplify smt)"
    for values in samples:
        pins = " ".join(f"(= {s} {v})" for s, v in zip(roots, values, strict=True))
        trial = f"(and {pins} {exact} {definitions})"
        with suppress(Unknown):
            if solver.query(trial, False, label + " (pinned inputs)", tactic) is not None:
                return True
    return "undecided"


def shrinking_range(solver, formula, label, prior, goal):
    """Try to transfer an earlier universal to the prefix left by a backward scan."""
    lo, hi = goal.bounds
    length = f"(bvsub {hi} {lo})"
    earlier = f"(bvslt {hi} {prior.bounds[1]})"

    def covers(limit):
        # Prove that any error makes goal false, prior true, and shrinks
        # the interval. Equal lower bounds were checked by the caller.
        bound = f"(or (bvsge {lo} {hi}) (bvule {length} {integer(limit)}))"
        miss = f"(or {goal.symbol} (not (and {prior.symbol} {earlier})) (not {bound}))"
        return solver.query(f"(and {formula} {miss})", False, label + " (coverage)",
                            NORMALIZE, abstract_div=True) is None

    low, high = 0, 32
    if not covers(high):
        return False
    # Keep the smallest proved window. A spare cell can cross a branch
    # in a digit selector and invalidate the stronger path-free claim.
    while low < high:
        mid = (low + high) // 2
        if covers(mid):
            high = mid
        else:
            low = mid + 1

    # A false universal must have a failing cell at one of these offsets.
    # Drop the path but retain that cell's instance of the earlier invariant.
    cases = []
    for k in range(1, high + 1):
        point = f"(bvsub {hi} {integer(k)})"
        domain = f"(and (bvslt {lo} {hi}) (bvuge {length} {integer(k)}) (bvule {length} {integer(high)}))"
        cases.append(f"(and {earlier} {domain} ({prior.predicate} {point}) (not ({goal.predicate} {point})))")
    # Bound work per query. Every batch must be UNSAT.
    for i in range(0, len(cases), 6):
        batch = cases[i:i + 6]
        # Z3 removes a unary disjunction before split-clause sees it.
        trial = batch[0] if len(batch) == 1 else f"(or {' '.join(batch)})"
        tactic = NORMALIZE if len(batch) == 1 else SPLIT
        if solver.query(trial, False, label + " (backward cells)", tactic, abstract_div=True) is not None:
            return False
    return True


def discharge(solver, formula, label, active, prefixes):
    """Use only necessary instances while treating division as an arbitrary function."""
    simple = [q for q in active if not isinstance(q, Prefix) and not q.safety]
    goal = max(simple, key=lambda q: int(q.symbol[1:]), default=None)
    light = [q for q in simple if "bvsdiv" not in q.shape]
    if goal and goal.op == "forall":
        if "bvsdiv" in goal.shape:
            if goal.bounds:
                old = [q for q in simple if q.op == "forall" and q.shape == goal.shape and q.bounds and
                       q.bounds[0] == goal.bounds[0] and q.bounds[1] != goal.bounds[1]]
                if old and shrinking_range(solver, formula, label, old[-1], goal):
                    return True
            facts = " ".join(t for q in simple for t in q.instances([goal.witness]))
            if solver.query(f"(and {formula} {facts})", False, label + " (matched quotient)",
                            NORMALIZE, abstract_div=True) is None:
                return True
        else:
            facts = [*goal.instances(())]
            facts.extend(f"(=> {q.symbol} ({q.predicate} {goal.witness}))"
                         for q in light if q.op == "forall" and q is not goal)
            if solver.query(f"(and {formula} {' '.join(facts)})", False, label + " (matching cells)",
                            STORES, abstract_div=True) is None:
                return True
    if prefixes:
        # A fold can depend only on the old accumulator and the most recent
        # write. Avoid opening the per-cell quotient chains in that case.
        weak = f"(and {formula} {necessary([*prefixes, *light], solver.reads)})"
        if solver.query(weak, False, label + " (short predicates)", SMT, abstract_div=True) is None:
            return True
        diff = " ".join(fold_divergences(solver, prefixes))
        if diff and solver.query(f"(and {weak} {diff})", False, label + " (fold quotient)",
                                 STORES, abstract_div=True) is None:
            return True
    return False
