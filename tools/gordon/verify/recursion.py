"""Dependency-first proof groups for concrete functions in typed IR."""

from collections import defaultdict

from . import bitops
from .errors import fail


def _callees(fn, functions):
    # Number calls in proof traversal order, visiting arguments before their callee.
    pending = [(fn["ensures"], True), (fn["body"], False),
               (fn.get("decreases"), True), (fn["requires"], True)]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            yield item
            continue
        node, contract = item
        if isinstance(node, list):
            pending.extend((child, contract) for child in reversed(node))
        elif isinstance(node, dict):
            # Parents can inspect the result type before evaluating a call.
            if node.get("kind") == "call" and node["name"] in bitops.BUILTINS:
                bitops.validate(fn, node)
            if node.get("kind") == "call" and node["name"] in functions:
                name = node["name"]
                if contract and not functions[name].get("pure"):
                    fail(fn, node, f"unsupported impure call to {name} in a contract or quantifier")
                pending.append(name)
            contract = contract or node.get("ghost") or node.get("kind") == "quantifier"
            pending.extend((child, contract or key in ("invariants", "decreases"))
                           for key, child in reversed(node.items()) if isinstance(child, (dict, list)))


def proof_groups(functions, root, verified):
    """Yield each SCC's trace indices and external dependencies, callees first."""
    # Kosaraju's two passes visit only the root's unverified closure. A
    # previously verified group cannot reach any unverified function.
    calls = {}
    callers = defaultdict(list)
    indices = {}
    finished = []
    stack = [(root, False)]
    while stack:
        name, done = stack.pop()
        if done:
            finished.append(name)
        elif name not in verified and name not in indices:
            indices[name] = len(verified) + len(indices) + 1
            calls[name] = dict.fromkeys(_callees(functions[name], functions))
            stack.append((name, True))
            for callee in reversed(calls[name]):
                callers[callee].append(name)
                stack.append((callee, False))

    groups = []
    for root in reversed(finished):
        if root not in indices:
            continue
        group = {}
        pending = [root]
        while pending:
            name = pending.pop()
            if name in indices:
                group[name] = indices.pop(name)
                pending.extend(callers[name])
        groups.append(group)

    for group in reversed(groups):
        for name in group:
            if len(group) > 1 or name in calls[name]:
                fn = functions[name]
                measure = fn.get("decreases")
                if fn.get("pure"):
                    fail(fn, fn, "unsupported recursive call in a pure function")
                if not isinstance(measure, dict) or measure.get("type") != "i64":
                    fail(fn, fn, "unsupported recursive call: each function needs an i64 decreases clause")
        dependencies = {callee for name in group for callee in calls[name] if callee not in group}
        yield group, dependencies
