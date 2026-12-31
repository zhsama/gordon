"""Exact signed ranges, necessary proof instances and sufficient feasibility checks."""

from dataclasses import dataclass, replace
import re

from .counts import Prefix, ScopedCount, close_body, count, fold_left, guard_points, short_range
from .errors import fail
from .finite import MAX_LITERAL_RANGE, MODEL_INDICES, combine, covered, finite_model
from .solver import SCALAR_TYPES, SORT, integer


@dataclass(frozen=True)
class Quantifier:
    op: str
    symbol: str
    predicate: str
    witness: str
    nested: bool
    flat_predicate: str | None = None
    application: str | None = None
    expansion: tuple[str, str] | None = None
    pair: str | None = None
    choice: str | None = None
    safety: bool = False
    shape: str = ""
    bounds: tuple[str, str] | None = None
    first: frozenset[str] = frozenset()
    second: frozenset[str] = frozenset()
    array_model: str | None = None
    points: tuple[str, ...] = ()
    div_inputs: tuple[str, ...] = ()

    @property
    def finite(self):
        if self.expansion is not None:
            guard, definition = self.expansion
            return f"(and {guard} {definition})"
        return None

    def exact(self):
        return f"(= {self.symbol} ({self.op} ((j {SORT['i64']})) ({self.predicate} j)))"

    def bounded(self, limit):
        if self.bounds is None:
            return self.exact()
        guard, points = short_range(self.bounds, limit)
        value = combine(self.op, (f"({self.predicate} {point})" for point in points))
        return f"(and {guard} (= {self.symbol} {value}))"

    def instances(self, indices):
        # If a universal fails, there is a counterexample. If an existential
        # holds, there is a witness. The converse directions can be safely
        # weakened to just the indices that occur in this proof obligation.
        if self.op == "forall":
            yield f"(=> (not {self.symbol}) (not ({self.predicate} {self.witness})))"
            for index in indices:
                yield f"(=> {self.symbol} ({self.predicate} {index}))"
        else:
            yield f"(=> {self.symbol} ({self.predicate} {self.witness}))"
            for index in indices:
                yield f"(=> (not {self.symbol}) (not ({self.predicate} {index})))"


def necessary(quantifiers, reads, closed=()):
    indices = {integer(0), *(q.witness for q in quantifiers)}
    indices.update(index for _, _, index, _ in reads[-16:])
    # Imported postconditions and old(a) accesses also identify useful indices.
    indices.update(closed[-16:])
    ordered = sorted(indices)
    return " ".join(instance for q in quantifiers for instance in q.instances(ordered))


def prefix_trials(prefixes, predicates, reads, ground):
    # An induction step often needs just the preceding prefix. For other
    # goals first instantiate predicates at the latest counterexample and
    # recently read cells, before taking the full product of witnesses.
    plain = [q for q in prefixes if not isinstance(q, ScopedCount)]
    scoped = len(plain) != len(prefixes)
    if plain:
        yield "prefix steps", necessary(plain, ()), ground
    if predicates:
        goal = max(predicates, key=lambda q: int(q.symbol[1:]))
        points = sorted({integer(0), goal.witness, *(index for _, _, index, _ in reads[-2:])})
        facts = " ".join(t for q in predicates for t in q.instances(points))
        tactic = ground
        if scoped and len(prefixes) > 1:
            # Splitting on equal endpoints makes array congruence explicit
            # before bit-blasting the loop exit and the two prefix reads.
            prior, last = sorted(prefixes, key=lambda q: int(q.symbol[1:]))[-2:]
            a, b = prior.high, last.high
            if a != b:
                facts = f"(or (= {a} {b}) (distinct {a} {b})) {facts}"
                tactic = f"(then split-clause {ground})"
        yield "prefix predicates", facts, tactic
        if scoped:
            steps = " ".join(t for q in prefixes for t in q.instances([goal.witness]))
            yield "indexed prefixes", f"{facts} {steps}", tactic
            more = " ".join(q.project(f"(and {q.steps(8)})", goal.witness)
                            for q in prefixes if isinstance(q, ScopedCount))
            yield "prefix window", f"{facts} {steps} {more}", tactic


def split_indices(quantifiers, closed):
    """Cover a failed universal at either recently accessed cell or elsewhere."""
    last = max(quantifiers, key=lambda q: int(q.symbol[1:]))
    indices = list(dict.fromkeys(reversed(closed[-16:])))[:2]
    if not indices or getattr(last, "op", None) != "forall":
        return ()
    cases = [f"(= {last.witness} {i})" for i in indices]
    rest = " ".join(f"(not {case})" for case in cases)
    cases.append(f"(and {rest})")
    facts = " ".join(term for q in quantifiers
                     for term in q.instances([last.witness, *indices]))
    return [f"(and {case} {facts})" for case in cases]


def predicate_application(solver, op, body):
    """Forget a predicate's definition while retaining congruence of its applications."""
    captures = {}

    def argument(match):
        return "a" + str(captures.setdefault(match[0], len(captures)))

    shape = re.sub(r"\bv\d+\b", argument, body)
    sorts = tuple(SORT[solver.types[name]] for name in captures)
    key = op, shape, sorts
    if key not in solver.predicates:
        symbol = f"abstract{len(solver.predicates)}"
        solver.predicates[key] = symbol
        solver.pending.append(f"(declare-fun {symbol} ({' '.join(sorts)}) Bool)")
    symbol = solver.predicates[key]
    return f"({symbol} {' '.join(captures)})" if captures else symbol


def choice_instances(quantifiers, goal, indices):
    """Instantiate a short chain of forall-exists facts at the goal's indices."""
    if goal.pair:
        indices.add(goal.pair)
    prior = sorted((q for q in quantifiers if q is not goal and q.choice),
                   key=lambda q: int(q.symbol[1:]), reverse=True)
    # Each existential can choose a different index for each outer input.
    # A fresh function per predicate represents all such choices at once.
    for q in prior[:2 if goal.choice else 1]:
        for x in (sorted(indices) if goal.choice else [goal.witness]):
            y = f"({q.choice} {x})"
            yield f"(=> {q.symbol} (pair{q.symbol} {x} {y}))"
            indices.add(y)
    if goal.choice:
        # If forall x exists y fails, one x fails for every trial y.
        # A failed comparison over a previous range supplies a concrete
        # mismatch. The first and last indices also catch endpoint guards.
        points = {integer(0), *indices}
        for q in quantifiers:
            if not q.nested:
                points.add(q.witness)
                if q.bounds:
                    points.add(f"(bvsub {q.bounds[1]} {integer(1)})")
        for y in sorted(points):
            yield f"(=> (not {goal.symbol}) (not (pair{goal.symbol} {goal.witness} {y})))"
    for q in quantifiers:
        if not q.nested:
            yield from q.instances(sorted(indices))
        elif q.pair and goal.pair:
            pair = replace(q, predicate="pair" + q.symbol, witness=f"{q.witness} {q.pair}")
            yield from pair.instances([f"{x} {goal.pair}" for x in sorted(indices)])


def dual_choices(quantifiers, indices, extra=()):
    # Under negation, the goal can supply choices and an imported predicate
    # can supply the failed outer index. Try both polarities, without forming
    # chains of nested choice terms across all the predicates.
    choices = sorted((q for q in quantifiers if q.choice),
                     key=lambda q: int(q.symbol[1:]), reverse=True)[:8]
    indices.update(q.witness for q in choices)
    points = sorted(indices)
    for q in choices:
        for x in points:
            y = f"({q.choice} {x})"
            yield f"(=> {q.symbol} (pair{q.symbol} {x} {y}))"
            indices.add(y)
    indices.update(extra)
    for q in choices:
        for y in sorted(indices):
            yield f"(=> (not {q.symbol}) (not (pair{q.symbol} {q.witness} {y})))"
    for q in quantifiers:
        if not q.nested:
            yield from q.instances(sorted(indices))


def congruent_instances(relevant, goal, closed, *, reverse=False):
    # Try matching predicates on the counterexample pair and replace either
    # coordinate with a recent access, such as the source of a copy.
    recent = list(dict.fromkeys(reversed(closed)))[:4]
    related = [q for q in relevant if q.pair and q.shape == goal.shape]
    pairs = [f"{q.witness} {q.pair}" for q in related]
    if not reverse and len(related) > 3:
        pairs.extend(f"{goal.witness} {i}" for i in recent[-1:])
    else:
        pairs.extend(f"{goal.witness} {i}" for i in recent)
        pairs.extend(f"{i} {goal.pair}" for i in recent)
    if reverse:
        pairs.extend(f"{goal.pair} {i}" for i in recent)
        pairs.extend(f"{i} {goal.witness}" for i in recent)
    for q in related:
        pair = replace(q, predicate="pair" + q.symbol, witness=f"{q.witness} {q.pair}")
        yield from pair.instances(pairs if q is not goal else ())
    indices = [goal.witness, *(q.witness for q in relevant if not q.nested and q.op == "exists")]
    if reverse:
        indices.extend([goal.pair, *recent])
    for q in relevant:
        if not q.nested:
            yield from q.instances(indices)


def focused_trials(quantifiers, reads, closed, ground, *, congruent=False):
    # Omitting imported definedness facts weakens only the UNSAT trial.
    relevant = [q for q in quantifiers if not q.safety]
    if not relevant:
        return
    goal = max(relevant, key=lambda q: int(q.symbol[1:]))
    w = goal.witness
    indices = {w, *(index for _, _, index, _ in reads[-3:])}
    if congruent and not goal.nested and goal.op == "forall":
        related = (q for q in relevant if not q.nested and q.shape == goal.shape)
        yield "matching", " ".join(t for q in related for t in q.instances([w])), ground
    if (goal.choice or goal.pair) and sum(bool(q.choice) for q in relevant) >= 3:
        # A later universal pair may follow the relevant choice in the
        # same imported contract. Include ordinary existential witnesses
        # and two distinct cells. A single exception cannot cover both.
        extra = {integer(0), integer(1), *(q.witness for q in relevant if not q.nested and q.op == "exists")}
        facts = dual_choices(relevant, indices.copy(), extra)
        yield "chained choice", " ".join(facts), "(then simplify solve-eqs smt)"
    if congruent and goal.pair:
        yield "matching", " ".join(congruent_instances(relevant, goal, closed)), ground
        yield "reversed", " ".join(congruent_instances(relevant, goal, closed, reverse=True)), ground
    if goal.op == "forall" and not goal.nested and any(q.pair for q in relevant):
        # Re-use counterexample pairs across prior and current predicates.
        recent = list(dict.fromkeys(reversed(closed)))[:4]
        pairs = [f"{q.witness} {q.pair}" for q in relevant if q.pair]
        pairs.extend(f"{w} {x}" for x in recent)
        facts = []
        for q in relevant:
            if q.pair:
                pair = replace(q, predicate="pair" + q.symbol, witness=f"{q.witness} {q.pair}")
                facts.extend(pair.instances(pairs))
            elif not q.nested:
                facts.extend(q.instances([w, *recent]))
        yield "paired access", " ".join(facts), ground
    if goal.op == "exists" and not goal.nested and any(q.nested for q in relevant):
        # A stronger existential in an imported contract can supply a
        # witness even if that cell has never been read by the caller.
        prior = [q for q in relevant if q is not goal and q.op == "exists" and not q.nested]
        facts = [t for q in prior for t in q.instances(())]
        points = list(dict.fromkeys(reversed(closed)))[:16]
        facts.extend(goal.instances([*points, *(q.witness for q in prior)]))
        yield "accessed", " ".join(facts), ground
    if goal.nested:
        if goal.choice or goal.pair:
            if goal.choice and any(not q.nested for q in relevant):
                yield "prior choice", " ".join(choice_instances(relevant, goal, {w})), ground
            yield "choice", " ".join(choice_instances(relevant, goal, indices.copy())), ground
        if goal.choice:
            indices.update(list(dict.fromkeys(reversed(closed[-16:])))[:3])
            yield "dual choice", " ".join(dual_choices(relevant, indices)), ground
        return
    simple = [q for q in relevant if not q.nested]
    if goal.op != "forall" or len(simple) < 2:
        return

    # Matching shapes only suggest indices. Each instance uses the original
    # predicate with its own bounds and captures, even when shapes coincide.
    def instances(points):
        for q in simple:
            extra = [u.witness for u in simple if u is not q and q.shape == u.shape]
            yield from q.instances([*points, *extra])

    facts = " ".join(instances(sorted(indices)))
    recent = list(dict.fromkeys(reversed(closed[-12:])))[:3]
    if recent:
        # Even a single store needs the equal-index case to simplify its
        # payload before bit-blasting, e.g. a weighted sum of byte channels.
        # Split the counterexample by the first matching access. Make the
        # alternatives disjoint even if several indices alias at runtime.
        cases, other = [], []
        for index in reversed(recent):
            cases.append(f"(and {' '.join(other)} (= {w} {index}))")
            other.append(f"(distinct {w} {index})")
        split = f"(or {' '.join(cases)} (and {' '.join(other)}))"
        yield "index", f"{split} {facts}", f"(then split-clause {ground})"
    else:
        yield "read", facts, ground

    # A false universal over a finite signed domain has a least failing w.
    # Its predicate includes the range guard. A wrapped index never counts
    # as an induction step unless it really is smaller in signed order.
    parent = f"(bvashr (bvsub {w} {integer(1)}) {integer(1)})"
    step = f"(=> (bvslt {parent} {w}) ({goal.predicate} {parent}))"
    yield "least", f"{' '.join(instances([w, parent]))} {step}", ground


def pair_trials(quantifiers, reads):
    """Try a small set of indices before expanding the whole quantified goal."""
    if not any(q.pair for q in quantifiers):
        return

    # The most recently introduced predicate often belongs to the goal.
    # A single instance can discharge an unrelated one-dimensional bound.
    simple = [q for q in quantifiers if not q.nested]
    if simple:
        witness = max(simple, key=lambda q: int(q.symbol[1:])).witness
        yield "single", " ".join(term for q in simple for term in q.instances([witness]))

    # Matching adjacent binders quantify over pairs. Never force the
    # two coordinates of a counterexample or witness to be equal.
    last = max(quantifiers, key=lambda q: int(q.symbol[1:]))
    indices = {last.witness}
    if last.pair:
        indices.add(last.pair)
    indices.update(index for _, _, index, _ in reads[-2:])
    indices = sorted(indices)
    pairs = [f"{x} {y}" for x in indices for y in indices]
    facts = []
    for q in quantifiers:
        if not q.nested:
            facts.extend(q.instances(indices))
        elif q.pair:
            paired = replace(q, predicate="pair" + q.symbol, witness=f"{q.witness} {q.pair}")
            facts.extend(paired.instances(pairs))
    yield "paired", " ".join(facts)


def flat_instances(quantifiers, reads):
    # In an exact model the uninterpreted functions can be assigned the
    # corresponding predicates for every tuple of captured values. Thus
    # these constraints discard no exact model, even for negated quantifiers.
    ground = []
    outer = []
    for q in quantifiers:
        if q.application:
            ground.append(f"(= {q.symbol} {q.application})")
        elif q.flat_predicate:
            outer.append(replace(q, predicate=q.flat_predicate))
    if not outer:
        return None
    return " ".join([*ground, necessary(outer, reads)])


def _ite_branches(term):
    """Return the then/else portion of a top-level (ite cond then else) term."""
    if not (term.startswith("(ite ") and term.endswith(")")):
        return None
    i, depth = 5, 0
    while i < len(term) - 1:
        ch = term[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return term[i + 1:-1]
        elif ch == " " and depth == 0:
            return term[i + 1:-1]
        i += 1
    return None


def _division_inputs(solver, index, raw, bindings):
    """Collect free 64-bit integer constants feeding quantified literal-divisor terms."""
    used = set(re.findall(r"\bv\d+\b", raw))
    local = {}
    pending = []
    for name, term in reversed(bindings):
        if name in used:
            local[name] = term
            used.update(re.findall(r"\bv\d+\b", term))
            if "(bvsdiv " in term or "(bvsrem " in term:
                pending.extend(re.findall(r"\((?:bvsdiv|bvsrem) (v\d+) ", term))
    seen, roots = set(), set()
    while pending:
        sym = pending.pop()
        if sym in seen or sym == index:
            continue
        seen.add(sym)
        term = local.get(sym, solver.definitions.get(sym))
        if term is None:
            if sym in solver.labels and solver.types.get(sym) in ("i64", "u64"):
                roots.add(sym)
            continue
        if "(select " in term:
            continue
        if branches := _ite_branches(term):
            pending.extend(re.findall(r"\bv\d+\b", branches))
            continue
        pending.extend(re.findall(r"\bv\d+\b", term))
    return tuple(sorted(roots, key=lambda s: int(s[1:])))


def bind(solver, op, index, body, bindings, bounds=None, direct=None, *, safety=False, array_model=None):
    # Bind each level in its own namespace. A surrounding predicate can
    # rename captured SSA values without capturing these local variables.
    binder = f"q{solver.depth}i"
    raw = body
    body, _ = close_body(index, raw, bindings, binder, f"q{solver.depth}t")
    nested = "(exists ((" in body or "(forall ((" in body
    application = None
    if not nested:
        normalized, _ = close_body(index, raw, bindings, "qi", "qt")
        application = predicate_application(solver, op, normalized)
    if solver.bindings is not None:
        # Nested witnesses can depend on the enclosing index. Keep them bound.
        inner = solver.define("bool", f"({op} (({binder} {SORT['i64']})) {body})")
        if application:
            solver.abstract_terms[inner] = application
            if solver.depth == 1:
                solver.pair_terms[inner] = op, body
        if solver.depth == 1 and bounds and not nested:
            from .relations import tabulate
            guard, short = tabulate(solver, index, raw, bindings, body, binder, covered(bounds), MODEL_INDICES)
            terms = (f"(let (({binder} {i})) {short})" for i in MODEL_INDICES)
            solver.finite_terms[inner] = guard, combine(op, terms)
        return inner
    symbol = solver.fresh("bool")
    predicate = "p" + symbol
    solver.pending.append(f"(define-fun {predicate} (({binder} {SORT['i64']})) Bool {body})")
    pair = choice = None
    first = second = frozenset()
    if direct in solver.pair_terms:
        inner_op, inner_body = solver.pair_terms[direct]
        terms = [(s, inner_body if s == direct else t) for s, t in bindings]
        form, _ = close_body(index, raw, terms, binder, "q0t")
        if "(exists ((" not in form and "(forall ((" not in form:
            v = SORT["i64"]
            if op == inner_op:
                # Equal adjacent binders quantify over independent pairs.
                pair = solver.fresh("i64")
            elif op == "forall":
                choice = "choose" + symbol
                solver.pending.append(f"(declare-fun {choice} ({v}) {v})")
            if pair or choice:
                first = frozenset(re.findall(r"\(select (v[0-9]+) q0i\)", form))
                second = frozenset(re.findall(r"\(select (v[0-9]+) q1i\)", form))
                if choice and not first and second:
                    solver.indexed = True
                solver.pending.append(f"(define-fun pair{symbol} ((q0i {v}) (q1i {v})) Bool {form})")
    flat = None
    if nested:
        terms = [(s, solver.abstract_terms.get(s, t)) for s, t in bindings]
        weak, _ = close_body(index, raw, terms, binder, f"q{solver.depth}t")
        if "(exists ((" not in weak and "(forall ((" not in weak:
            flat = "f" + predicate
            solver.pending.append(f"(define-fun {flat} (({binder} {SORT['i64']})) Bool {weak})")
    expansion = finite_model(solver, op, symbol, predicate, index, raw, bindings, bounds, nested)
    shape = "" if nested and not pair else re.sub(r"\bv\d+\b", "a", body)
    points = guard_points(body, binder) if not nested and op == "forall" and "(select " in body else ()
    div_inputs = _division_inputs(solver, index, raw, bindings) if ("bvsdiv" in body or "bvsrem" in body) else ()
    solver.quantifiers[symbol] = Quantifier(op, symbol, predicate, solver.fresh("i64"),
                                            nested, flat, application, expansion, pair, choice, safety, shape, bounds,
                                            first, second, array_model, points, div_inputs)
    # Closing the body replaces local count symbols with prefix selects.
    # Keep their recurrences as dependencies of the enclosing predicate.
    solver.dependencies[symbol] = solver.references(f"{raw} {body}") | {symbol}
    return symbol


def quantify(function, state, node, importing):
    op, result = node["op"], node["type"]
    if op == "fold_left":
        if (node["accumulator"] == node["name"] or result not in SCALAR_TYPES
                or node["seed"]["type"] != result or node["body"]["type"] != result):
            raise ValueError("invalid fold_left in compiler IR")
    elif op not in ("forall", "exists", "count_if") or result != ("i64" if op == "count_if" else "bool"):
        raise ValueError("invalid quantifier in compiler IR")
    if node["low"]["type"] != "i64" or node["high"]["type"] != "i64":
        fail(function.fn, node, "quantifier bounds must be i64")
    solver = function.s
    scoped = op == "count_if" and solver.depth == 1 and solver.count_scope is not None
    if op in ("count_if", "fold_left") and solver.bindings is not None and not scoped:
        fail(function.fn, node, f"{op} inside a quantified predicate is not supported")
    low = function.expr(state, node["low"], importing=importing)
    high = function.expr(state, node["high"], importing=importing)
    if op == "fold_left":
        seed = function.expr(state, node["seed"], importing=importing)
        accumulator = solver.fresh(result, f"{node['accumulator']}@{op}:{node['line']}")
    path = state.path
    index = solver.fresh("i64")
    domain = f"(and (bvsle {low} {index}) (bvslt {index} {high}))"
    name = node["name"]

    # Any iteration may be evaluated. Prove the predicate safe for an
    # arbitrary index, even if a prior iteration could have short-circuited.
    solver.labels[index] = (f"{name}@{op}:{node['line']}", "true")
    scope = (index, (low, high)) if op in ("forall", "exists") else None
    with solver.capture(scope) as bindings:
        inner = function.guard(state, domain)
        entry = inner.path
        inner.env[name] = index
        if op == "fold_left":
            # Step safety must hold for every value of the accumulator type.
            inner.env[node["accumulator"]] = accumulator
        predicate = function.expr(inner, node["body"], importing=importing)
    del solver.labels[index]
    if op == "fold_left":
        del solver.labels[accumulator]
        symbol = fold_left(solver, path, low, high, index, accumulator, seed, predicate, bindings)
        # Imported definedness belongs to the actual incoming accumulator of
        # each iteration. Do not leave the symbolic test value free in it.
        bindings.insert(0, (accumulator, f"(select {solver.quantifiers[symbol].array} {index})"))

    # Visible string differences and imported definedness apply at every
    # evaluated index, even for an existential or a negated quantifier.
    if inner.path != entry:
        safety = bind(solver, "forall", index, f"(=> {entry} {inner.path})", bindings, (low, high), safety=True)
        if op == "fold_left":
            solver.dependencies[safety].update(solver.dependencies[symbol])
        function.assume(state, safety)
    if op == "fold_left":
        return symbol
    if op == "count_if":
        return count(solver, path, low, high, index, predicate, bindings)
    connector = "=>" if op == "forall" else "and"
    inner_node = node["body"]
    direct = predicate if inner_node["kind"] == "quantifier" else None
    model = None
    if (importing and op == "forall" and not solver.depth
            and MAX_LITERAL_RANGE < solver.word_literals.get(high, 0) < 1 << 63):
        from .relations import pointwise_model
        model = pointwise_model(solver, index, predicate, bindings)
    return bind(solver, op, index, f"({connector} {domain} {predicate})", bindings, (low, high), direct,
                array_model=model)
