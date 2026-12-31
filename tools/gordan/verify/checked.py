"""Overflow predicates and checked arithmetic for i64 and u64."""

from .errors import fail
from .solver import integer


BUILTINS = {name: op for op in ("add", "sub", "mul") for name in (f"{op}_fits", f"checked_{op}")}


def _fits(op, a, b, unsigned):
    if unsigned:
        # Canonicalize the symmetric predicate after evaluating both arguments.
        # A reversed guard then needs no second 64-bit multiplier.
        if op == "mul" and a > b:
            a, b = b, a
        return f"(not (bvu{op}o {a} {b}))"
    if op != "mul":
        return f"(not (bvs{op}o {a} {b}))"

    # Magnitudes let Z3 discard high bits for bounded negative factors.
    # Even abs(MIN) fits in an unsigned word. Only a negative product may
    # have magnitude 2^63, and unsigned wrap must be ruled out first.
    zero = integer(0)
    x = f"(ite (bvslt {a} {zero}) (bvneg {a}) {a})"
    y = f"(ite (bvslt {b} {zero}) (bvneg {b}) {b})"
    opposite = f"(bvslt (bvxor {a} {b}) {zero})"
    limit = f"(ite {opposite} {integer(1 << 63)} {integer((1 << 63) - 1)})"
    # Z3 4.13.3 can bit-blast both multipliers to prove commutativity.
    # Include both orders so a reversed guard discharges by simplification.
    return (f"(let ((x {x}) (y {y})) "
            f"(and (not (bvumulo x y)) (not (bvumulo y x)) (bvule (bvmul x y) {limit})))")


def call(function, state, node, importing):
    name, args = node["name"], node["args"]
    op = BUILTINS[name]
    word = args[0]["type"] if len(args) == 2 else None
    result = "bool" if name.endswith("_fits") else word
    if word not in ("i64", "u64") or args[1]["type"] != word or node["type"] != result:
        fail(function.fn, node, f"invalid {name} call in compiler IR")
    left, right = function.arguments(state, node, importing=importing)
    unsigned = word == "u64"
    safe = _fits(op, left, right, unsigned)
    if result == "bool":
        return function.s.define("bool", safe)
    if importing:
        function.assume(state, safe)
    else:
        domain = "unsigned u64" if unsigned else "signed i64"
        function.prove(state, safe, node, f"{name} overflow check",
                       detail=(f"{name}({{}}, {{}}) exceeds the {domain} range", left, right))
    value = function.s.define(word, f"(bv{op} {left} {right})")
    if op == "mul" and not unsigned and function.s.bindings is None:
        # Once overflow is excluded, the sign follows directly from the
        # operands. Reconstructing that fact from the modular product can
        # otherwise require reasoning about every bit of both factors.
        zero = integer(0)
        for sign, opposite in (("bvsgt", "bvslt"), ("bvslt", "bvsgt")):
            positive = f"(and (bvsgt {left} {zero}) ({sign} {right} {zero}))"
            negative = f"(and (bvslt {left} {zero}) ({opposite} {right} {zero}))"
            function.assume(state, f"(= ({sign} {value} {zero}) (or {positive} {negative}))")
    return value
