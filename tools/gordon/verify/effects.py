"""Exclusive array arguments, fresh returns and frame-local entry snapshots."""

from dataclasses import replace

from .errors import fail
from .sequences import Sequence
from .solver import ARRAY_TYPES
from .values import Record


def is_array(value):
    return isinstance(value, Sequence) and value.kind in ARRAY_TYPES


def arrays(value):
    if is_array(value):
        yield value
    elif isinstance(value, Record):
        yield from (field for field in value.fields.values() if is_array(field))


def update_arrays(value, update):
    if is_array(value):
        return update(value)
    if isinstance(value, Record):
        return Record(value.kind, {name: update(field) if is_array(field) else field
                                   for name, field in value.fields.items()})
    return value


def writable(value):
    return any(seq.access != "shared" for seq in arrays(value))


def havoc(solver, value):
    # Lengths and non-array fields are immutable even across arbitrary calls.
    return update_arrays(value, lambda seq: replace(seq, data=solver.fresh(seq.kind), origin=None))


def modified_parameters(fn):
    if "modifies" not in fn:
        return ()
    names = fn["modifies"]
    if isinstance(names, str):
        names = (names,)
    elif not isinstance(names, list) or len(names) < 2:
        fail(fn, fn, "invalid modifies clause in compiler IR")
    params = {p["name"] for p in fn["params"]}
    if (len(params) != len(fn["params"])
            or any(not isinstance(name, str) or not name or name not in params for name in names)
            or len(set(names)) != len(names)):
        fail(fn, fn, "modifies requires distinct parameter names in compiler IR")
    return tuple(names)


def entry(fn, params, types):
    if "pure" in fn:
        body = fn["body"]
        if (fn["pure"] is not True or not types.immutable(fn["type"])
                or fn["requires"] or fn["ensures"] or "modifies" in fn or fn.get("decreases") is not None
                or len(body) != 1 or body[0]["kind"] != "return" or body[0]["value"] is None
                or body[0]["value"]["type"] != fn["type"]):
            fail(fn, fn, "invalid pure function in compiler IR: expected one return expression and no contracts")
    modified = modified_parameters(fn)
    for name in modified:
        value = params[name]
        if not any(arrays(value)):
            fail(fn, fn, "modifies requires an array or flat record containing arrays")
        params["$old:" + name] = value
        params[name] = update_arrays(value, lambda seq: replace(seq, access="borrowed"))
    return modified


def snapshot(fn, state, node):
    args = node["args"]
    if len(args) == 1 and args[0]["kind"] == "var":
        value = state.env.get("$old:" + args[0]["name"])
        if isinstance(value, (Sequence, Record)) and value.kind == node["type"] == args[0]["type"]:
            return value
    fail(fn, node, "old expects a parameter declared by modifies")


def can_transfer(node):
    # Calls returning arrays must produce fresh storage. Both kinds of
    # selection enforce the same requirement on every writable alternative.
    return node["kind"] in ("call", "match")


def check_selection(fn, node, arms):
    access = None
    for arm, value in arms:
        if not can_transfer(arm) and writable(value):
            fail(fn, arm, "unsupported conditional alias of writable array")
        current = tuple(seq.access for seq in arrays(value))
        if access is not None and access != current:
            kind = "match" if node["kind"] == "match" else "if"
            fail(fn, node, f"unsupported mix of fresh and shared arrays in {kind} expression")
        access = current


def check_constructor(fn, node, args):
    # A named array would still be live after construction. A verified
    # call returning an array transfers a new, unaliased allocation.
    for arg, value in zip(node["args"], args, strict=True):
        if is_array(value) and (not can_transfer(arg) or value.access != "fresh"):
            fail(fn, arg, "array fields require fresh, unnamed allocations")


def check_result(fn, node, value):
    if any(seq.access != "fresh" for seq in arrays(value)):
        fail(fn, node, "cannot return an array borrowed from a parameter")


def root(node):
    if node["kind"] == "field":
        node = node["base"]
    return node["name"] if node["kind"] == "var" else None


def resolve_aliases(body, types):
    """Normalize immutable bindings of named storage before computing loop writes.

    Gordon forbids shadowing an active local, and proof mode rejects rebinding
    an array or its containing record. A direct load can therefore name the
    original storage throughout this lexical scope. Never substitute a call,
    an index expression, a conditional choice or a snapshot of a scalar.
    """
    def rewrite(node, aliases):
        if isinstance(node, list):
            out = []
            local = aliases
            for stmt in node:
                item = rewrite(stmt, local)
                if isinstance(item, dict) and item.get("kind") == "let":
                    init = item["value"]
                    kind = init["type"]
                    if root(init) is not None and (kind in ARRAY_TYPES or
                            any(t in ARRAY_TYPES for t in types.records.get(kind, {}).values())):
                        if local is aliases:
                            local = aliases.copy()
                        local[item["name"]] = init
                        # Still validate the original load, even if it is unused.
                        item = {**item, "kind": "expr"}
                out.append(item)
            return out
        if not isinstance(node, dict):
            return node
        if node.get("kind") == "var" and "value" not in node and node["name"] in aliases:
            return {**aliases[node["name"]], "line": node["line"], "column": node["column"],
                    "alias": node["name"]}
        # With no aliases in scope, descend only into statement blocks.
        return {key: rewrite(value, aliases) if aliases or key in ("then", "else", "body", "cases") else value
                for key, value in node.items()}

    return rewrite(body, {})


def current(state, node, value):
    # Later arguments or an index expression may change the contents observed
    # by an earlier array reference, but never an already-read scalar.
    name = root(node)
    if name is None or not writable(value):
        return value
    latest = state.env[name]
    return latest.fields[node["name"]] if node["kind"] == "field" else latest


def store(state, node, value):
    name = root(node)
    if node["kind"] == "field":
        record = state.env[name]
        value = Record(record.kind, {**record.fields, node["name"]: value})
    state.env[name] = value


def modified_arguments(function, node):
    callee = function.program.functions.get(node["name"], {})
    names = modified_parameters(callee)
    if not names:
        return {}
    params, args = callee["params"], node["args"]
    if len(args) != len(params) or any(p["type"] != a["type"] for p, a in zip(params, args)):
        fail(function.fn, node, "invalid arguments to modifying call in compiler IR")
    actuals = {p["name"]: arg for p, arg in zip(params, args, strict=True)}
    return {name: actuals[name] for name in names}


def apply_call(fn, solver, node, state, frame, modified):
    if not modified:
        return
    # Read-only arguments may overlap. Check all writable fields against the
    # same pre-call identities before replacing any of them with fresh data.
    used = {id(seq) for name, value in frame.env.items() if name not in modified for seq in arrays(value)}
    for name, actual in modified.items():
        before = frame.env[name]
        parts = tuple(arrays(before))
        if root(actual) is None or not parts or any(seq.access == "shared" for seq in parts):
            fail(fn, node, f"{node['name']} requires a named writable array or record for {name}")
        if before.kind != actual["type"]:
            fail(fn, actual, "invalid writable argument type in compiler IR")
        for seq in parts:
            if id(seq) in used:
                fail(fn, node, f"aliased writable argument to {node['name']}")
            used.add(id(seq))

    for name in modified:
        before = frame.env[name]
        frame.env["$old:" + name] = update_arrays(before, lambda seq: replace(seq, access="shared"))
        frame.env[name] = havoc(solver, before)
    # store merges field writes into the latest record, including siblings.
    for name, actual in modified.items():
        store(state, actual, frame.env[name])
