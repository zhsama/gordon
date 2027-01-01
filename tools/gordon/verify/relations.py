"""Ground instances and candidate models for related array predicates."""

from dataclasses import replace
import re

from .counts import close_body
from .finite import compact_model
from .solver import ELEMENT_BITS, SORT, SolverError, integer


def indexed_trials(active, cursor, cells):
    relevant = sorted((q for q in active if not q.safety), key=lambda q: int(q.symbol[1:]))
    simple = [q for q in relevant if not q.nested]
    choices = [q for q in relevant if q.choice]
    sources = [q for q in choices if not q.first and q.second]
    if cells:
        facts = [t for q in simple for t in q.instances(cells)]
        facts.extend(negative_choices(choices, cells))
        yield "counted cells", " ".join(facts), "qfaufbv"

    if not sources:
        return
    goal = relevant[-1]
    # A failed universal supplies an input. Earlier witnesses can be
    # counterexamples to the inner quantifier of a different predicate.
    points = {goal.witness, *(q.witness for q in simple if q.op == "exists")}
    pairs = {f"{q.witness} {q.pair}" for q in relevant if q.pair}
    # Composing choices grows the candidate set at every link. Limit
    # both the copy chain and its origins to the last two predicates.
    links = [q for q in choices if q.first and q.second and q.first.isdisjoint(q.second)][-2:]
    facts = []
    for q in links:
        for x in sorted(points):
            points.add(choose(facts, q, x))
    points.update(q.witness for q in choices)
    for q in sources[-2:]:
        for x in (goal.witness, cursor):
            y = choose(facts, q, x)
            points.add(y)
            for link in links:
                if link.first & q.second:
                    points.add(choose(facts, link, y))
    facts.extend(negative_choices(choices, sorted(points)))
    facts.extend(t for q in simple for t in q.instances(sorted(points)))
    paired = [replace(q, predicate="pair" + q.symbol, witness=f"{q.witness} {q.pair}")
              for q in relevant if q.pair]
    for q in paired:
        facts.extend(q.instances(sorted(pairs)))
    yield "linked witnesses", " ".join(facts), "smt"

    # When both variables read the same array, test the chosen pair
    # against a universal on that array. A previous choice can provide
    # a witness directly or preserve the output of a disjoint copy.
    comparisons = [q for q in choices if q.first & q.second]
    if not comparisons:
        return
    last = comparisons[-1]
    prior = [q for q in comparisons[:-1] if last.first & q.first]
    facts = []
    candidates = {q.witness for q in prior}
    for source in sources[-2:]:
        y = choose(facts, source, cursor)
        if source.second & last.first:
            candidates.add(y)
        for link in links:
            if link.first & source.second and any(q.first & link.second for q in prior):
                candidates.add(choose(facts, link, y))
    facts.extend(negative_choices(prior, sorted(candidates)))
    witnesses = [q.witness for q in simple if q.op == "exists"]
    facts.extend(t for q in simple for t in q.instances(witnesses))
    for q in paired:
        facts.extend(q.instances([u.witness for u in paired if u.first & q.first]))
    for x in sorted(candidates):
        y = choose(facts, last, x)
        for q in paired:
            if q.op == "forall" and last.first & q.first:
                facts.append(f"(=> {q.symbol} ({q.predicate} {x} {y}))")
    yield "chosen pairs", " ".join(facts), "qfaufbv"


def choose(facts, q, x):
    y = f"({q.choice} {x})"
    facts.append(f"(=> {q.symbol} (pair{q.symbol} {x} {y}))")
    return y


def negative_choices(choices, points):
    for q in choices:
        for x in points:
            yield f"(=> (not {q.symbol}) (not (pair{q.symbol} {q.witness} {x})))"


def tabulate(solver, index, raw, bindings, body, binder, guard, indices):
    # In the short SAT model, tabulate a pure scalar calculation followed
    # by a remainder. Require every argument to lie in the table, even
    # for an unused cell. No restriction enters the quantified fallback.
    if not solver.cursor or not solver.tables or "(bvsrem " not in body:
        return guard, body
    base = f"(bvsub {solver.cursor} {integer(len(indices) // 2)})"
    terms, checks = [], []
    for symbol, term in bindings:
        if symbol in solver.tables:
            arg, value, divisor = solver.tables[symbol]
            local = [(s, t) for s, t in bindings if s != arg]
            expr, _ = close_body(arg, value, local, "tabarg", "tab")
            if set(re.findall(r"\bv\d+\b", expr)) <= set(solver.literals.values()):
                name = f"eval{symbol}b{len(solver.types)}"
                word = SORT["i64"]
                solver.pending.append(f"(define-fun {name} ((tabarg {word}) (divisor {word})) "
                                      f"{word} (bvsrem {expr} divisor))")
                term = f"({name} {base} {divisor})"
                for offset in indices[1:]:
                    point = f"(bvadd {base} {offset})"
                    term = f"(ite (= {arg} {point}) ({name} {point} {divisor}) {term})"
                checks.append(f"(bvult (bvsub {arg} {base}) {integer(len(indices))})")
        terms.append((symbol, term))
    if checks:
        body, _ = close_body(index, raw, terms, binder, "q1t")
        check, dependent = close_body(index, f"(and {' '.join(checks)})", bindings, binder, "q1t")
        if dependent:
            check = " ".join(f"(let (({binder} {i})) {check})" for i in indices)
        guard = f"(and {guard} {check})"
    return guard, body


def pointwise_model(solver, index, predicate, bindings):
    """Suggest a fresh array for a pointwise equality in either direction."""
    terms = dict(bindings)
    conjuncts = {predicate}
    for symbol, term in reversed(bindings):
        if symbol not in conjuncts:
            continue
        relation = re.fullmatch(r"\((and|=) (v\d+) (v\d+)\)", term)
        if not relation:
            continue
        op, left, right = relation.groups()
        if op == "and":
            conjuncts.update((left, right))
            continue
        for cell, value in ((left, right), (right, left)):
            read = re.fullmatch(rf"\(select (v\d+) {index}\)", terms.get(cell, ""))
            if not read or read[1] not in solver.arrays:
                continue
            array = read[1]
            body, _ = close_body(index, value, bindings, "j", "t")
            if not re.search(rf"\b{array}\b", body):
                return f"(= {array} (lambda ((j {SORT['i64']})) {body}))"
    return None


def short_models(solver, active, formula, witness, indexed):
    """Propose sufficient SAT conditions. A failed candidate proves nothing."""
    short = " ".join(q.finite for q in active)
    ground = "(then simplify solve-eqs smt)"
    pinned = "(then propagate-values simplify solve-eqs simplify smt)"
    remember = solver.bound_remainders and not witness
    prior = cached_cells(solver) if solver.hints and (indexed or remember) else ""
    if indexed:
        # Endpoints and the previous model are suggestions only. The
        # unpinned query below uses the same exact arithmetic and ranges.
        pins = " ".join(f"(= {x} {y})" for x, y in solver.loop_pins.items())
        for hint in ([prior, ""] if prior else [""]):
            kind = "cached cells" if hint else "loop endpoints"
            tactic = pinned if hint else "(then propagate-values simplify solve-eqs simplify qfaufbv)"
            yield kind, f"(and {pins} {hint} {formula} {short})", tactic, not witness
    # For symbolic integer inputs, try the window spanned by the trial
    # divisors. Its own guard must still cover every outer range. Keep
    # the larger cache first for closed callers with fixed capacities.
    narrow = short
    if (solver.allow_compact and solver.word_inputs and not indexed and not witness
            and solver.remainders and any(q.nested for q in active)):
        solver.used_compact = True
        narrow = " ".join(compact_model(q) for q in active)
    if remember and prior:
        # Cached models already contain the inputs. Try them before
        # proposing new inputs, which can conflict with a branch guard.
        yield "cached cells", f"(and {prior} {formula} {narrow})", pinned, True
    paired = any(q.pair for q in active)
    chain = (remember and not solver.loop_pins and paired and
             sum(bool(q.choice) for q in active) >= 2)
    if chain and solver.word_inputs:
        # Distinct inputs can satisfy disequalities. Start at two so even
        # the smallest one admits a pair of different array indices.
        pins = " ".join(f"(= {x} {integer(i)})" for i, x in enumerate(solver.word_inputs, 2))
        units = " ".join(f"(= {d} {integer(2)})" for _, _, d in solver.remainders)
        if units:
            yield "short inputs", f"(and {pins} {units} {formula} {narrow})", pinned, True
    if solver.remainders and not indexed:
        # A paired predicate can admit a single cell or require the
        # smallest nontrivial odd size when an even size is impossible.
        divisors = (1, 2, 3) if chain else (2 if paired else 1,)
        # Propagate fixed divisors through larger conjunctions. Record this
        # capability so new traces match normal verification and old proofs replay.
        tactic = ground
        if solver.allow_propagated_divisors and len(active) >= 4:
            solver.used_propagated_divisors = True
            tactic = pinned
        for divisor in divisors:
            units = " ".join(f"(= {d} {integer(divisor)})" for _, _, d in solver.remainders)
            yield f"divisor {divisor}", f"(and {units} {formula} {narrow})", tactic, remember
    # Larger models can still reuse the cached cells before the
    # unpinned expansion and the full quantified fallback.
    if remember and prior and narrow != short:
        yield "wide cells", f"(and {prior} {formula} {short})", pinned, True
    if chain and solver.word_inputs:
        yield "distinct inputs", f"(and {pins} {formula} {short})", pinned, True
    yield "finite ranges", f"(and {formula} {short})", ground, remember


def array_hints(solver, indices):
    # Capture the shape now. More arrays and loop cursors may be declared
    # between this satisfiable query and the next use of its model.
    arrays = tuple(solver.arrays)
    words = tuple(s for s in solver.labels if solver.types[s] == "i64" and s not in solver.loop_pins)
    cells = " ".join(f"(select {a} {i})" for a in arrays for i in indices)
    raw = solver._eval(f"(get-value ({' '.join(words)} {cells}))")
    values = re.findall(r"\(\(select (v\d+) (#x[0-9a-f]+)\) #x([0-9a-f]+)\)", raw)
    table = {(a, i): v for a, i, v in values}
    scalars = dict(re.findall(r"\((v\d+) #x([0-9a-f]+)\)", raw))
    try:
        data = "".join(table[a, i] for a in arrays for i in indices) + "".join(scalars[x] for x in words)
    except KeyError:
        # A partial model cannot be a portable candidate.
        return None
    return arrays, indices, words, data


def cached_cells(solver):
    # Z3 can choose different valid inputs. Record only proposals actually
    # tried. These values can restrict a SAT search, never prove UNSAT.
    arrays, indices, words, data = solver.hints
    if solver.replay_models is not None:
        if len(solver.models) >= len(solver.replay_models):
            raise SolverError("missing model candidate in report")
        data = solver.replay_models[len(solver.models)]
    size = 16 * len(words) + len(indices) * sum(ELEMENT_BITS[solver.types[a]] // 4 for a in arrays)
    if not isinstance(data, str) or len(data) != size or not re.fullmatch("[0-9a-f]+", data):
        raise SolverError("invalid model candidate in report")
    if solver.trace is not None:
        solver.models.append(data)

    # Only fixed-width hexadecimal digits come from the record. Generate
    # all names, types, indices and constraints in this verification run.
    pins = []
    offset = 0
    for a in arrays:
        kind = solver.types[a]
        width = ELEMENT_BITS[kind] // 4
        zero = "0" * width
        term = f"((as const {SORT[kind]}) #x{zero})"
        for i in indices:
            cell = data[offset:offset + width]
            offset += width
            if cell != zero:
                term = f"(store {term} {i} #x{cell})"
        pins.append(f"(= {a} {term})")
    for word in words:
        pins.append(f"(= {word} #x{data[offset:offset + 16]})")
        offset += 16
    return " ".join(pins)
