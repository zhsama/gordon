"""Guarded execution of exhaustive patterns and value-producing branches."""

from . import effects
from .errors import fail
from .solver import integer
from .values import Choice, merge


def _patterns(function, state, node, variants):
    cases = {case["name"]: case for case in node["cases"]}
    unique = len(cases) == len(node["cases"])
    fallback = cases.pop("else", None)
    if fallback is None:
        covered = cases.keys() == variants.keys()
    else:
        covered = node["cases"][-1] is fallback and cases.keys() < variants.keys()
        if fallback.get("bindings") != []:
            fail(function.fn, fallback, "invalid pattern bindings in compiler IR")
    if not unique or not covered or not variants or "else" in variants:
        fail(function.fn, node, "invalid pattern coverage in compiler IR")

    for name, case in cases.items():
        bindings = case["bindings"]
        names = {b["name"] for b in bindings}
        if (len(names) != len(bindings) or not names.isdisjoint(state.env)
                or [b["type"] for b in bindings] != variants[name][1]):
            fail(function.fn, case, "invalid pattern bindings in compiler IR")

    return cases, fallback


def _match_arms(function, state, node, field, *, importing=False):
    value = function.expr(state, node["value"], importing=importing)
    if not isinstance(value, Choice) or value.kind != node["value"]["type"]:
        fail(function.fn, node, "unsupported pattern match")
    variants = function.types.choices[value.kind]
    cases, fallback = _patterns(function, state, node, variants)

    # Preserve trace order for exhaustive lists. With a fallback, visit only
    # explicit patterns, even when the enum has many more variants.
    order = variants if field == "value" else value.payloads
    if fallback is not None:
        order = cases
    matched = []
    for name in order:
        case = cases[name]
        payload = value.payloads.get(name)
        if payload is None and field == "body":
            continue
        test = f"(= {value.tag} {integer(variants[name][0])})"
        arm = function.guard(state, test)
        if payload is None:
            # Check the impossible arm, but exclude its synthetic payload from
            # the merge. A new symbol at each prefix would change a fold step.
            payload = tuple(function.types.fresh(function.s, arm, b["type"], b["name"])
                            for b in case["bindings"])
            test = None
        elif fallback is not None:
            matched.append(test)
        for binding, item in zip(case["bindings"], payload, strict=True):
            arm.env[binding["name"]] = item
        yield test, arm, case[field]

    if fallback is None:
        return
    # A constructor or join may represent only a subset of the enum.
    # Count a dead expression's obligations without merging its value.
    if len(matched) == len(value.payloads):
        if field == "value":
            yield None, function.guard(state, "false"), fallback[field]
        return
    test = "true"
    if matched:
        hit = matched[0] if len(matched) == 1 else f"(or {' '.join(matched)})"
        test = f"(not {hit})"
    yield test, function.guard(state, test), fallback[field]


def statement(function, state, node, loop):
    if any(not isinstance(case.get("body"), list) for case in node["cases"]):
        fail(function.fn, node, "invalid match statement in compiler IR")
    arms = _match_arms(function, state, node, "body")
    paths = [function.block(arm, body, loop) for _, arm, body in arms]
    return function.join(state.env, paths)


def expression(function, state, node, importing, observe):
    typ = node["type"]
    if node["kind"] == "match":
        values = (case.get("value") for case in node["cases"])
        if typ == "void" or any(value is None or value.get("type") != typ for value in values):
            fail(function.fn, node, "invalid match expression in compiler IR")
        if not function.types.supports(typ):
            fail(function.fn, node, f"unsupported match expression type {typ}")
        arms = _match_arms(function, state, node, "value", importing=importing)
    else:
        args = node["args"]
        if (len(args) != 3 or args[0]["type"] != "bool" or typ == "void"
                or args[1]["type"] != typ or args[2]["type"] != typ):
            fail(function.fn, node, "invalid if expression in compiler IR")
        if not function.types.supports(typ):
            fail(function.fn, node, f"unsupported if expression type {typ}")
        test = function.expr(state, args[0], importing=importing)
        opposite = f"(not {test})"
        arms = ((test, function.guard(state, test), args[1]),
                (opposite, function.guard(state, opposite), args[2]))

    path_changed = False
    selections = []
    results = []
    for test, arm, expr in arms:
        entry = arm.path
        value = function.expr(arm, expr, importing=importing, observe=observe)
        selections.append((expr, value))
        if test is not None:
            path_changed = path_changed or entry != arm.path
            results.append((test, arm, value))

    # Imported contracts, pure expansions and immediate reads cannot
    # retain a reference across a mutation.
    if not (importing or observe):
        effects.check_selection(function.fn, node, selections)
    if path_changed:
        paths = " ".join(arm.path for _, arm, _ in results)
        state.path = function.s.define("bool", f"(or {paths})")

    # Merge on the selector alone. Including the enclosing path in the value
    # would make a quantified fold's transition depend on its prefix bounds.
    _, last, value = results.pop()
    for name in state.env:
        state.env[name] = last.env[name]
    for test, arm, left in reversed(results):
        for name, right in state.env.items():
            if arm.env[name] is not right:
                state.env[name] = merge(function.s, test, arm.env[name], right)
        value = merge(function.s, test, left, value)
    return value
