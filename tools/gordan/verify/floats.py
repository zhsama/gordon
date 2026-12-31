"""IEEE binary64 operations on raw Gordan words."""

from .errors import fail
from .solver import SORT


BUILTINS = {
    "f64_bits": ("f64", "i64"),
    "f64_from_bits": ("i64", "f64"),
    "to_f64": ("i64", "f64"),
    "to_i64": ("f64", "i64"),
    "sqrt": ("f64", "f64"),
}
_ARITHMETIC = {"+": "fp.add", "-": "fp.sub", "*": "fp.mul", "/": "fp.div"}
_COMPARISON = {"==": "fp.eq", "!=": "fp.eq", "<": "fp.lt", ">": "fp.gt",
               "<=": "fp.leq", ">=": "fp.geq"}


def uses_float(node, functions):
    # Even an integer-only signature can import FP terms through contracts
    # or any number of nested pure calls.
    pending = [node]
    seen = set()
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            if item.get("type") == "f64":
                return True
            if item.get("kind") == "call" and item["name"] not in seen:
                seen.add(item["name"])
                callee = functions.get(item["name"])
                if callee:
                    pending.extend((callee["requires"], callee["ensures"]))
                    if callee.get("pure"):
                        pending.append(callee["body"])
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    return False


def _fp(word):
    return f"((_ to_fp 11 53) {word})"


def _arithmetic(solver, op, *args):
    term = f"({op} RNE {' '.join(map(_fp, args))})"
    # Arithmetic canonicalizes NaNs. Bit casts and negation do not.
    bits = (f"(let ((r {term})) "
            "(ite (fp.isNaN r) #x7ff8000000000000 (fp.to_ieee_bv r)))")
    if not solver.quantifiers and not solver.depth:
        return bits
    if op not in solver.float_ops:
        if not solver.float_ops:
            solver.pending.append("(declare-const exact_fp Bool)")
        solver.float_ops.add(op)
        word = SORT["f64"]
        sorts = " ".join(word for _ in args)
        solver.pending.append(f"(declare-fun raw_{op} ({sorts}) {word})")
    return f"(ite exact_fp {bits} (raw_{op} {' '.join(args)}))"


def binary(function, node, left, right):
    op = node["op"]
    if node["left"]["type"] == node["right"]["type"] == "f64":
        if op in _ARITHMETIC and node["type"] == "f64":
            return _arithmetic(function.s, _ARITHMETIC[op], left, right)
        if op in _COMPARISON and node["type"] == "bool":
            term = f"({_COMPARISON[op]} {_fp(left)} {_fp(right)})"
            return f"(not {term})" if op == "!=" else term
    fail(function.fn, node, f"unsupported f64 operator {op}")


def call(function, state, node, importing):
    name, args = node["name"], node["args"]
    if len(args) != 1 or (args[0]["type"], node["type"]) != BUILTINS[name]:
        fail(function.fn, node, f"invalid {name} call in compiler IR")
    arg = function.expr(state, args[0], importing=importing)
    if name in ("f64_bits", "f64_from_bits"):
        term = arg
    elif name == "to_f64":
        term = f"(fp.to_ieee_bv ((_ to_fp 11 53) RNE {arg}))"
    elif name == "sqrt":
        term = _arithmetic(function.s, "fp.sqrt", arg)
    elif name == "to_i64":
        # fp.to_sbv is unspecified outside the runtime's half-open interval.
        x = _fp(arg)
        low, high = _fp("#xc3e0000000000000"), _fp("#x43e0000000000000")
        safe = f"(and (fp.geq {x} {low}) (fp.lt {x} {high}))"
        if importing:
            function.assume(state, safe)
        else:
            function.prove(state, safe, node, "to_i64 range",
                           detail=("to_i64({}) (need -2^63 <= x < 2^63)", arg))
        term = f"((_ fp.to_sbv 64) RTZ {x})"
    else:
        fail(function.fn, node, f"unsupported f64 builtin {name}")
    return function.s.define(node["type"], term)
