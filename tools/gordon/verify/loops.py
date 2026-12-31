"""Loop exits, write sets and candidate inductive bounds for byte scans and ranges."""

from dataclasses import dataclass, field

from .effects import arrays, havoc, modified_arguments, root
from .errors import fail
from .sequences import Sequence
from .solver import integer
from .values import Record, State


@dataclass
class Loop:
    breaks: list[State] = field(default_factory=list)
    continues: list[State] = field(default_factory=list)


def writes(node, function):
    """Include mutations inside argument lists, conditions and target indices."""
    if isinstance(node, list):
        for child in node:
            yield from writes(child, function)
    elif isinstance(node, dict):
        targets = ()
        if node.get("kind") == "assign":
            target = node["target"]
            targets = (target["base"] if target["kind"] == "index" else target,)
        elif node.get("kind") == "call":
            targets = modified_arguments(function, node).values()
        for target in targets:
            if (name := root(target)) is not None:
                yield name, target["name"] if target["kind"] == "field" else None
        for child in node.values():
            yield from writes(child, function)


def scan_bound(state, stmt, modified):
    """Propose an invariant for a single-step scan. Check both induction obligations."""
    test = stmt["cond"]
    while test.get("op") == "&&":
        test = test["left"]
    # Explicit range invariants supplement the frozen cursor bounds. A
    # handwritten while loop may need a different invariant altogether.
    if stmt["invariants"] and not stmt.get("range"):
        return None
    if test.get("op") != "<" or test["left"]["kind"] != "var":
        return None
    counter = test["left"]["name"]
    limit = test["right"]
    if len(modified.get(counter, ())) != 1 or counter not in state.env:
        return None
    if stmt.get("range") and limit["kind"] == "var" and limit["name"] not in modified:
        high = state.env[limit["name"]]
    elif limit["kind"] == "call" and limit["name"] == "len":
        # Alias normalization can expose a named record field. Its array
        # length is stable even when the loop changes the element values.
        base = limit["args"][0]
        seq = state.env.get(root(base))
        if base["kind"] == "field" and isinstance(seq, Record):
            if None in modified.get(root(base), ()) and not any(arrays(seq)):
                return None
            seq = seq.fields.get(base["name"])
        if not isinstance(seq, Sequence):
            return None
        high = seq.length
    else:
        return None
    for step in stmt["body"]:
        if step["kind"] != "assign" or step["target"].get("name") != counter:
            continue
        add = step["value"]
        if (add.get("op") == "+" and add["left"].get("name") == counter
                and add["right"].get("value") == 1):
            start = state.env[counter]

            def bound(env):
                # An empty range may start past the upper bound.
                i = env[counter]
                return f"(and (bvsge {i} {start}) (or (= {i} {start}) (bvsle {i} {high})))"

            return bound
    return None


def check_loop(function, state, stmt):
    invariants = stmt["invariants"]
    measure = stmt["decreases"]
    if measure is not None and measure["type"] != "i64":
        fail(function.fn, measure, "loop decreases must be i64")
    if stmt.get("range") and any(stmt["cond"][side]["type"] != "i64" for side in ("left", "right")):
        fail(function.fn, stmt, "range bounds must be i64")
    test_writes = list(writes(stmt["cond"], function))
    modified = {}
    for name, part in test_writes + list(writes(stmt["body"], function)):
        modified.setdefault(name, []).append(part)
    bound = scan_bound(state, stmt, modified)
    if bound:
        function.prove(state, bound(state.env), stmt, "inferred invariant initiation")
    for inv in invariants:
        function.prove(state, function.expr(state, inv), inv, "invariant initiation")

    # Before abstraction we may be able to prove that there is no backedge
    # at all. The first test still evaluates checked expressions and calls.
    probe = State(state.path, state.env.copy())
    first = function.expr(probe, stmt["cond"])
    if not function.possible(function.guard(probe, first).path, stmt):
        return probe

    # Forget every local the body can change, including writes in nested loops.
    head = State(state.path, state.env.copy())
    for name, parts in modified.items():
        if name in head.env:
            value = head.env[name]
            # A whole-record write subsumes field writes. Otherwise sibling
            # arrays outside the loop's write set retain their contents.
            if isinstance(value, Record) and None not in parts:
                changed = set(parts)
                head.env[name] = Record(value.kind, {
                    k: havoc(function.s, v) if k in changed else v for k, v in value.fields.items()
                })
            elif any(arrays(value)):
                head.env[name] = havoc(function.s, value)
            else:
                typ = function.s.types[value] if isinstance(value, str) else value.kind
                display = name
                if stmt.get("range") and stmt["cond"]["left"]["name"] == name:
                    display = stmt["body"][0]["name"]
                label = f"{display}@loop:{stmt['line']}"
                head.env[name] = function.types.fresh(function.s, head, typ, label)
    if bound:
        function.assume(head, bound(head.env))
    cursor = stmt["cond"]["left"]["name"] if stmt.get("range") and bound else None
    previous = function.s.cursor
    if cursor:
        function.s.cursor = head.env[cursor]
        function.s.loop_pins[head.env[cursor]] = state.env[cursor]
    for inv in invariants:
        function.assume(head, function.expr(head, inv, importing=True))
    test = function.expr(head, stmt["cond"])
    body = function.guard(head, test)
    if measure is not None:
        old = function.expr(body, measure)
        function.prove(body, f"(bvsge {old} {integer(0)})", measure, "nonnegative decreases")

    loop = Loop()
    end = function.block(body, stmt["body"], loop)
    back = function.join(head.env, [end, *loop.continues])
    if back is not None:
        if bound:
            function.prove(back, bound(back.env), stmt, "inferred invariant preservation")
        for inv in invariants:
            function.prove(back, function.expr(back, inv), inv, "invariant preservation")
        if measure is not None:
            new = function.expr(back, measure)
            function.prove(back, f"(bvslt {new} {old})", measure, "strict decrease")
            if test_writes:
                # The next condition can undo the decrease made by the body.
                # Compare consecutive body entries when the loop continues.
                again = function.expr(back, stmt["cond"])
                next_body = function.guard(back, again)
                next_value = function.expr(next_body, measure)
                function.prove(next_body, f"(bvslt {next_value} {old})", measure,
                               "strict decrease across loop condition")
        elif cursor is not None:
            # Signed i64 is finite. Comparing the two cursors avoids overflow
            # even when the mathematical distance exceeds INT64_MAX.
            progress = f"(bvsgt {back.env[cursor]} {head.env[cursor]})"
            function.prove(back, progress, stmt, "range progress")
        elif function.possible(back.path, stmt):
            function.report.terminates = False
    function.s.cursor = previous
    if cursor and stmt["cond"]["right"]["kind"] == "var":
        function.s.loop_pins[head.env[cursor]] = state.env[stmt["cond"]["right"]["name"]]
    exit_state = function.guard(head, f"(not {test})")
    return function.join(head.env, [exit_state, *loop.breaks])
