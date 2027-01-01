"""Decision procedure for obligations containing ranges, folds or permutations.

A weaker query may discharge an obligation only on UNSAT. A restricted
model may establish feasibility only on SAT. Inconclusive trials always
fall back to the original definitions and full arithmetic.
"""

from contextlib import suppress

from . import division
from .counts import (Fold, Prefix, ScopedCount, fold_divergences, prefix_congruences, short_range,
                     signed_word, sparse_candidate, sparse_fold_induction, sparse_points)
from .finite import MAX_LITERAL_RANGE, covered, finite_contracts, finite_prefixes, literal_cells
from .permutations import Frequencies, table_trials
from .quantifiers import (flat_instances, focused_trials, necessary, pair_trials,
                          prefix_trials, split_indices)
from .relations import indexed_trials, short_models
from .solver import SORT, Unknown, integer


# Both None (UNSAT) and the empty string (SAT without a witness) are decisions.
_UNDECIDED = object()
_SIMPLIFIED_ARRAYS = "(then propagate-values simplify solve-eqs qfaufbv)"


def _legacy_sparse_folds(solver, prefixes):
    """Preserve the original literal-only sparse candidate for old trace replay."""
    literals = solver.word_literals
    points = set(solver.indices).intersection(literals)
    if len(points) > MAX_LITERAL_RANGE:
        return ""
    indices = sorted(points, key=literals.get, reverse=True)
    pins = []
    for q in prefixes:
        low, high = literals.get(q.low, -1), literals.get(q.high, -1)
        if (not isinstance(q, Fold) or q.seed not in solver.literals.values()
                or not 0 <= low < high < 1 << 63 or high - low <= MAX_LITERAL_RANGE):
            return ""
        body = "a"
        for i in indices:
            if low <= literals[i] < 1 << 63:
                body = f"(ite (bvsle j {i}) a (let ((a ({q.transition} {i} a))) {body}))"
        pins.append(f"(= {q.array} (lambda ((j {SORT['i64']})) (let ((a {q.seed})) {body})))")
    return " ".join(pins)


def _sparse_folds(solver, prefixes, active):
    """Guess a prefix that changes only at constant array accesses (SAT-only)."""
    tactic = "(then simplify reduce-args solve-eqs smt)"
    candidates = []
    seen_pins = set()
    if legacy := _legacy_sparse_folds(solver, prefixes):
        candidates.append(("sparse folds", legacy, tactic, False))
        seen_pins.add(legacy)
    if not solver.allow_sparse_folds:
        return candidates

    constants = solver.word_constants
    extra = [p for q in active if hasattr(q, "points") for p in q.points]
    by_value = sparse_points(solver, extra)
    if len(by_value) > MAX_LITERAL_RANGE:
        return candidates
    pinned = []
    has_missing_low = False
    for q in prefixes:
        if not isinstance(q, Fold):
            return candidates
        low = signed_word(constants[q.low]) if q.low in constants else None
        if low is not None and q.high in constants:
            high = signed_word(constants[q.high])
            if high <= low:
                continue
        pinned.append(q)
        if low is not None and low not in by_value:
            has_missing_low = True
    if not pinned or all(
        q.low in constants and q.high in constants
        and signed_word(constants[q.high]) - signed_word(constants[q.low]) <= 8
        for q in pinned
    ):
        return candidates

    def build(include_low):
        # Folds with the same origin and seed share their table even across
        # different upper bounds. Include all candidate steps before j.
        pins = []
        for q in pinned:
            body, _ = sparse_candidate(q, by_value, constants, include_low=include_low)
            pins.append(f"(= {q.array} (lambda ((j {SORT['i64']})) {body}))")
        return " ".join(pins)

    for kind, include_low in (("sparse folds", False), ("sparse folds from start", True)):
        if include_low and not has_missing_low:
            continue
        pins = build(include_low)
        if pins not in seen_pins:
            seen_pins.add(pins)
            # Assert the lambda pins before the exact recurrence so solve-eqs
            # substitutes the prefix table instead of a symbolic seed first.
            candidates.append((kind, pins, tactic, True))
    return candidates


class QuantifiedQuery:
    def __init__(self, solver, formula, constraints, witness, label, detail):
        self.solver = solver
        self.formula = formula
        self.constraints = constraints
        self.witness = witness
        self.label = label
        self.detail = detail
        self.active = [q for q in constraints if not isinstance(q, Frequencies)]
        self.histograms = len(self.active) < len(constraints)
        self.prefixes = [q for q in self.active if isinstance(q, Prefix)]
        self.float_fold = bool(solver.float_ops) and any(solver.types[q.symbol] == "f64" for q in self.prefixes)
        self.scoped = any(isinstance(q, ScopedCount) for q in self.prefixes)
        self.nested = any(q.nested for q in self.active)
        self.indexed = solver.indexed and bool(solver.loop_pins) and solver.bound_remainders
        # A nested contract imports both predicates and definedness obligations.
        # Only the former consume the focused instantiation budget.
        small = bool(self.prefixes) or sum(not q.safety for q in self.active) <= 32
        self.bounded = (len(self.active) <= 64 and small) or (self.indexed and len(self.active) <= 96)
        self.pinned_tried = False

    def check(self):
        solver, active, label = self.solver, self.active, self.label
        if (solver.tables and not self.prefixes and not self.histograms
                and all(q.nested and q.bounds for q in active)):
            # For short outer ranges, propagating equalities can be cheaper
            # than expanding a table at every pair of indices. The span
            # check only selects a strategy. Keep both quantifiers exact.
            spans = " ".join(short_range(q.bounds, 4)[0] for q in active)
            outside = f"(and {self.formula} (not (and {spans})))"
            tactic = "(then propagate-values simplify solve-eqs simplify smt)"
            with suppress(Unknown):
                if solver.query(outside, False, label + " (check loop spans)", tactic) is None:
                    terms = " ".join(q.exact() for q in active)
                    formula = solver.exact_remainders(self.formula)
                    return solver.query(f"(and {formula} {terms})", self.witness,
                                        label + " (short loop ranges)", tactic, detail=self.detail)
        # Literal endpoints suggest a short model. Only a separate
        # coverage proof can justify expanding the other ranges.
        choices = (self.witness and not self.indexed and not self.histograms
                   and solver.remainders and not self.prefixes
                   and sum(bool(q.choice) for q in active) >= 2)
        short = (self.nested and not self.indexed and not self.histograms and not self.scoped
                 and (choices or any(not isinstance(q, Prefix) and q.bounds
                                     and q.bounds[1] in solver.literals.values() for q in active)))
        chained = (not self.nested and not self.histograms and not solver.float_ops
                   and max(solver.divisors.values(), default=0) >= 8)
        if chained and not self.witness:
            if division.feasible(solver, self.formula, active, label):
                return ""
            if not self.prefixes:
                decision = division.pinned_feasible(solver, self.formula, active, label)
                if isinstance(decision, bool):
                    return "" if decision else None
                self.pinned_tried = decision is not None
        if (self.witness or self.histograms or self.prefixes or short) and (self.bounded or choices or chained):
            with suppress(Unknown):
                answer = self._instances(short, chained)
                if answer is not _UNDECIDED:
                    return answer
        self.formula = solver.exact_remainders(self.formula)
        answer = self._models()
        if answer is not _UNDECIDED:
            return answer
        return self._exact()

    def _instances(self, short_nested, chained):
        solver, active, label = self.solver, self.active, self.label
        formula, prefixes = self.formula, self.prefixes
        ground = solver.float_tactic or "qfaufbv"
        # Index bounds often follow from scalar facts alone.
        # Prefixes with equal endpoints also agree without
        # expanding any quantified step or witness.
        if prefixes and (facts := " ".join(prefix_congruences(prefixes))):
            self.formula = formula = f"(and {facts} {formula})"
        # A snapshot is a lambda array. Use SMT before attempting
        # extensional equality under a quantifier-free tactic.
        first = "smt" if solver.has_snapshots and not solver.float_tactic else ground
        if chained and solver.query(formula, False, label + " (free arithmetic)",
                                  division.SMT, abstract_div=True) is None:
            return None
        if solver.query(formula, False, label + " (free predicates)", first) is None:
            return None
        if short_nested or (chained and not prefixes):
            expanded = finite_contracts(solver, active, formula, label)
            if expanded is not None:
                trial = solver.exact_remainders(f"(and {formula} {expanded})")
                if solver.bound_remainders:
                    weak = solver.congruent_remainders(trial)
                    calls = " ".join(solver.ground_calls)
                    if solver.query(f"(and {calls} {weak})", False, label + " (ground calls)",
                                  "(then propagate-values simplify solve-eqs simplify smt)",
                                  abstract_rem=True) is None:
                        return None
                return solver.query(trial, self.witness, label + " (finite contracts)",
                                  "(then simplify solve-eqs smt)", detail=self.detail)
        if solver.remainders and (facts := " ".join(solver.remainder_congruences())):
            self.formula = formula = f"(and {facts} {formula})"
        # Passing a lambda array to an uninterpreted predicate
        # can force extensional array equality, outside Z3's
        # ground tactic. Keep the exact select expressions.
        needed = active
        if self.witness and chained:
            if solver.comparison_width:
                cells = literal_cells(active, solver.comparison_width)
                if cells and solver.query(f"(and {formula} {cells})", False, label + " (literal cells)",
                                        division.SMT) is None:
                    return None
            if division.discharge(solver, formula, label, active, prefixes):
                return None
        if self.witness and prefixes:
            # Induction often needs only that identical input bits produce
            # identical output bits. A model still needs exact FP arithmetic.
            if self.float_fold:
                steps = necessary(prefixes, ())
                if solver.query(f"(and {formula} {steps})", False, label + " (float fold congruence)",
                                "(then simplify solve-eqs smt)", abstract_fp=True) is None:
                    return None
            # Definedness still belongs to every exact query. It
            # can be omitted in these weaker UNSAT-only trials.
            predicates = [q for q in active if not isinstance(q, Prefix) and not q.safety]
            needed = [q for q in active if isinstance(q, Prefix) or not q.safety]
            for kind, facts, tactic in prefix_trials(prefixes, predicates, solver.reads, ground):
                # Only scoped trials need their split clause first.
                trial = f"(and {facts} {formula})" if self.scoped else f"(and {formula} {facts})"
                if solver.query(trial, False, f"{label} ({kind})", tactic) is None:
                    return None

        if self.witness and not solver.has_snapshots and not prefixes:
            answer = self._arrays(ground)
            if answer is not _UNDECIDED:
                return answer
        if self.witness and self.histograms:
            for kind, facts, tactic in table_trials(solver, self.constraints, active, prefixes, ground):
                if solver.query(f"(and {formula} {facts})", False, f"{label} ({kind})", tactic) is None:
                    return None
        if self.witness and active and self.histograms and not self.nested:
            cases = split_indices(active, solver.indices)
            if cases and all(solver.query(f"(and {formula} {case})", False,
                                       f"{label} (index case {i})",
                                       "(then simplify solve-eqs smt)") is None
                             for i, case in enumerate(cases)):
                return None
        if self.witness and active and not (chained and not prefixes):
            closed = solver.indices if self.histograms or solver.remainders else ()
            weak = f"(and {formula} {necessary(needed, solver.reads, closed)})"
            tactic = "smt" if self.nested or self.histograms else ground
            if solver.query(weak, False, label + " (necessary instances)", tactic) is None:
                return None
            if prefixes and (diff := " ".join(fold_divergences(solver, prefixes))):
                # Keep the witnesses local to the UNSAT trials. In
                # particular they never constrain the exact model.
                starts = " ".join(q.bound() for q in prefixes)
                if solver.query(f"(and {formula} {starts} {diff})", False,
                              label + " (fold divergence)", first) is None:
                    return None
                if predicates and solver.query(f"(and {weak} {diff})", False,
                                             label + " (fold predicates)", first) is None:
                    return None
        return _UNDECIDED

    def _arrays(self, ground):
        solver, active, label = self.solver, self.active, self.label
        formula = self.formula
        if solver.float_ops and not self.nested and not self.histograms:
            # Every concrete operation is a function of its raw words.
            # Only UNSAT transfers from arbitrary functions to IEEE arithmetic.
            weak = f"(and {formula} {necessary(active, solver.reads)})"
            if solver.query(weak, False, label + " (float congruence)",
                          _SIMPLIFIED_ARRAYS,
                          abstract_fp=True) is None:
                return None
            if all(q.bounds for q in active):
                # A failed universal often has a one-cell counterexample.
                # Coverage makes the single instance exact even for an empty range.
                short = " ".join(f"(and {covered(q.bounds, 1)} "
                                 f"(= {q.symbol} ({q.predicate} {integer(0)})))"
                                 for q in active)
                trial = solver.exact_remainders(f"(and {formula} {short})")
                answer = solver.query(trial, True, label + " (single cell)",
                                    solver.float_tactic, detail=self.detail)
                if answer is not None:
                    return answer
        if self.indexed or (solver.counted and solver.bound_remainders):
            cells = sorted(solver.counted)[:16]
            equalities = " ".join(f"(= {r} (rem64 {a} {b}))" for r, a, b in solver.remainders)
            cursor = solver.cursor or next(reversed(solver.loop_pins), integer(0))
            for kind, facts, tactic in indexed_trials(active, cursor, cells):
                if solver.query(f"(and {formula} {facts} {equalities})", False,
                              f"{label} ({kind})",
                              f"(then propagate-values simplify solve-eqs {tactic})",
                              abstract_rem=True) is None:
                    return None
            if self.indexed and solver.hints and not self.histograms and all(q.finite for q in active):
                # An incorrect update may already fail on the preceding model.
                exact = solver.exact_remainders(formula)
                kind, trial, tactic, _ = next(short_models(solver, active, exact, True, self.indexed))
                answer = solver.query(trial, True, f"{label} ({kind})", tactic, detail=self.detail)
                if answer is not None:
                    return answer
        for kind, facts, tactic in focused_trials(active, solver.reads, solver.indices, ground,
                                                  congruent=solver.bound_remainders):
            trial = f"(and {facts} {formula})"
            if solver.bound_remainders:
                trial = solver.congruent_remainders(trial)
                tactic = (_SIMPLIFIED_ARRAYS if kind in ("matching", "dual choice")
                          else "(then propagate-values simplify solve-eqs smt)")
                if kind == "matching" and solver.indices and solver.used_compact:
                    # Split the counterexample at recent array accesses.
                    # Include the case where it aliases none of them.
                    goal = max((q for q in active if not q.safety), key=lambda q: int(q.symbol[1:]))
                    if not goal.nested:
                        recent = list(dict.fromkeys(reversed(solver.indices)))[:2]
                        cases = [f"(= {goal.witness} {i})" for i in recent]
                        rest = " ".join(f"(not {x})" for x in cases)
                        trial = f"(and (or {' '.join(cases)} (and {rest})) {trial})"
                        tactic = "(then split-clause propagate-values simplify solve-eqs qfaufbv)"
            try:
                answer = solver.query(trial, False, f"{label} ({kind} instances)", tactic,
                                      abstract_rem=solver.bound_remainders)
            except Unknown:
                if kind != "least" or tactic != "qfaufbv":
                    raise
                # Preserve the induction step before falling back to full
                # quantification. Simplify the same ground facts first.
                answer = solver.query(trial, False, f"{label} (simplified least instances)",
                                      _SIMPLIFIED_ARRAYS, abstract_rem=solver.bound_remainders)
            if answer is None:
                return None
        for kind, facts in pair_trials(active, solver.reads):
            trial = f"(and {formula} {facts})"
            if solver.query(trial, False, f"{label} ({kind} instances)", ground) is None:
                return None
        flat = flat_instances(active, solver.reads)
        if flat and solver.query(f"(and {formula} {flat})", False,
                               label + " (predicate congruence)", ground) is None:
            return None
        return _UNDECIDED

    def _models(self):
        solver, active, label = self.solver, self.active, self.label
        formula, prefixes = self.formula, self.prefixes
        if (prefixes or solver.float_ops) and not self.histograms:
            expanded = finite_prefixes(solver, active, label)
            if expanded is not None:
                return solver.query(f"(and {formula} {expanded})", self.witness,
                                  label + " (finite expansion)", "(then simplify solve-eqs smt)",
                                  detail=self.detail)
        if solver.allow_sparse_folds and self.witness and prefixes and not self.histograms and not self.scoped:
            axioms, points = sparse_fold_induction(solver, prefixes, active, MAX_LITERAL_RANGE)
            if axioms:
                solver.used_sparse_folds = True
                simple = [q for q in active if not isinstance(q, Prefix) and not q.safety and not q.nested]
                needed = [q for q in active if isinstance(q, Prefix) or not q.safety]
                inst_points = sorted({integer(0), *(q.witness for q in needed),
                                      *(index for _, _, index, _ in solver.reads[-16:]), *points})
                facts = " ".join(t for q in simple for t in q.instances(inst_points))
                other = " ".join(t for q in prefixes if not isinstance(q, Fold) and not q.nested
                                 for t in q.instances(inst_points))
                ground = solver.float_tactic or "qfaufbv"
                first = "smt" if solver.has_snapshots and not solver.float_tactic else ground
                parts = [formula, *(p for p in (facts, other, axioms) if p)]
                with suppress(Unknown):
                    if solver.query(f"(and {' '.join(parts)})", False,
                                    label + " (sparse fold induction)", first) is None:
                        return None
        # A conjunction of several imported contracts can make model
        # construction much harder than proving the obligations.
        if self.histograms:
            # Many goals need all the indexed facts but only the algebra
            # of exchanges, not the prefixes of an arbitrary input.
            if self.witness and active:
                facts = " ".join(q.exact() for q in active)
                with suppress(Unknown):
                    if solver.query(f"(and {formula} {facts})", False,
                                  label + " (free tables)", "(then simplify solve-eqs smt)") is None:
                        return None
            for limit in (3, 8):
                short = " ".join(q.bounded(limit) if isinstance(q, (Prefix, Frequencies))
                                 else q.finite or q.exact() for q in self.constraints)
                with suppress(Unknown):
                    answer = solver.query(f"(and {formula} {short})", self.witness,
                                        f"{label} (short tables {limit})",
                                        "(then simplify solve-eqs smt)", detail=self.detail)
                    if answer is not None:
                        return answer
        elif (solver.remainders or (not self.witness and not solver.float_ops and len(active) >= 4)) and all(
                not isinstance(q, Prefix) and q.finite for q in active):
            if self.witness and solver.bound_remainders and not self.nested:
                # Propagate scalar equalities into the exact remainders before
                # expanding the arrays. Free predicates can only prove UNSAT.
                with suppress(Unknown):
                    if solver.query(formula, False, label + " (ground remainders)",
                                    "(then propagate-values simplify solve-eqs simplify smt)") is None:
                        return None
            for kind, trial, tactic, remember in short_models(solver, active, formula, self.witness, self.indexed):
                with suppress(Unknown):
                    answer = solver.query(trial, self.witness, f"{label} ({kind})", tactic,
                                        detail=self.detail, remember=remember)
                    if answer is not None:
                        return answer
        if not self.histograms and prefixes:
            # Seeking a concrete counterexample or a feasible path only
            # needs one model. Avoid asking for a giant prefix array.
            if self.scoped and not self.witness:
                # Try a singleton prefix on zero inputs. Keep the full
                # outer range even when it exceeds the finite model.
                pins = " ".join(f"(= {q.high} (bvadd {q.low} {integer(1)}))" for q in prefixes)
                one = " ".join(q.bounded(1) if isinstance(q, Prefix) else q.exact() for q in active)
                trial = f"(and {' '.join(solver.zero_inputs)} {pins} {formula} {one})"
                with suppress(Unknown):
                    answer = solver.query(trial, False, label + " (one step)", "(then simplify solve-eqs smt)")
                    if answer is not None:
                        return answer
            short = " ".join(q.bounded(3) if self.scoped or isinstance(q, Prefix) else q.finite or q.exact()
                             for q in active)
            tactic = solver.float_tactic if self.float_fold else "(then simplify solve-eqs smt)"
            with suppress(Unknown):
                answer = solver.query(f"(and {formula} {short})", self.witness,
                                      label + " (short prefixes)", tactic, detail=self.detail)
                if answer is not None:
                    return answer
            if self.scoped and not self.witness and self.bounded:
                weak = f"(and {formula} {necessary(active, solver.reads)})"
                with suppress(Unknown):
                    if solver.query(weak, False, label + " (necessary instances)", "smt") is None:
                        return None
        return _UNDECIDED

    def _exact(self):
        solver, active, label = self.solver, self.active, self.label
        formula, prefixes = self.formula, self.prefixes
        definitions = " ".join(q.exact() for q in self.constraints)
        exact = f"(and {formula} {definitions})"
        tactic = "(then simplify solve-eqs simplify smt)" if self.pinned_tried else "(then simplify solve-eqs smt)"
        # A lambda extends the pointwise equality beyond its range. Like
        # small inputs it can only suggest a model of the full exact query.
        models = []
        if not self.nested:
            arrays = " ".join(q.array_model for q in active if not isinstance(q, Prefix) and q.array_model)
            if not prefixes:
                models.append(("pointwise arrays", arrays, tactic, False))
            elif not self.histograms and (folds := _sparse_folds(solver, prefixes, active)):
                # Specialize the prefix function at constant or shared (low, seed)
                # so solve-eqs can substitute the lambda throughout the recurrence.
                for kind, pins, method, pins_first in folds:
                    joined = (f"{arrays} {pins}" if arrays else pins) if pins_first else f"{arrays} {pins}"
                    models.append((kind, joined, method, pins_first))
        small = " ".join(f"(bvule (bvadd {s} {integer(4)}) {integer(8)})"
                         for s in solver.labels if solver.types[s] == "i64")
        models.append(("small model", small, tactic, False))
        for kind, pins, method, pins_first in models:
            if not pins:
                continue
            if pins_first:
                solver.used_sparse_folds = True
            trial = f"(and {pins} {exact})" if pins_first else f"(and {exact} {pins})"
            with suppress(Unknown):
                answer = solver.query(trial, self.witness, f"{label} ({kind})", method, detail=self.detail)
                if answer is not None:
                    return answer
        try:
            return solver.query(exact, self.witness, label, tactic, detail=self.detail)
        except Unknown:
            if not self.witness or not prefixes or self.histograms:
                raise
            trial = finite_prefixes(solver, active, label, witness_only=True)
            if trial is None:
                raise
            answer = solver.query(f"(and {formula} {trial})", True,
                                label + " (bounded witness)", tactic, detail=self.detail)
            if answer is None:
                # No model in the window says nothing about larger ranges.
                raise
            return answer
