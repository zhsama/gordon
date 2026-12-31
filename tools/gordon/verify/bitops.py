"""Exact bit counts, permutations and rotations of 64-bit words."""

from .errors import fail
from .solver import integer


_COUNTS = {"count_ones", "leading_zeros", "trailing_zeros"}
_ROTATIONS = {"rotl", "rotr"}
BUILTINS = _COUNTS | _ROTATIONS | {"swap_bytes", "reverse_bits"}


def validate(fn, node):
    name, args = node["name"], node.get("args")
    arity = 2 if name in _ROTATIONS else 1
    if not isinstance(args, list) or len(args) != arity or not all(isinstance(a, dict) for a in args):
        fail(fn, node, f"invalid {name} call in compiler IR")
    word = args[0].get("type")
    result = "i64" if name in _COUNTS else word
    if word not in ("i64", "u64") or any(a.get("type") != word for a in args) or node.get("type") != result:
        fail(fn, node, f"invalid {name} call in compiler IR")


def _ones(x):
    # Pair opposite positions so fixed rotations only exchange siblings
    # in the sum tree. Each level needs one more bit for its partial sums.
    sums = [f"((_ extract {i} {i}) {x})" for i in range(64)]
    while len(sums) > 1:
        half = len(sums) // 2
        sums = [f"(bvadd ((_ zero_extend 1) {a}) ((_ zero_extend 1) {b}))"
                for a, b in zip(sums[:half], sums[half:], strict=True)]
    return f"((_ zero_extend 57) {sums[0]})"


def _zeros(x, leading):
    result = integer(64)
    for distance in reversed(range(64)):
        i = 63 - distance if leading else distance
        result = f"(ite (= ((_ extract {i} {i}) {x}) #b1) {integer(distance)} {result})"
    return result


def _reverse(x, width):
    chunks = (f"((_ extract {i + width - 1} {i}) {x})" for i in range(0, 64, width))
    return f"(concat {' '.join(chunks)})"


def _rotate(x, k, left):
    # Both shifts are logical, even for signed words. At multiples of 64
    # the two masked amounts are both zero and the OR returns x.
    a, b = ("bvshl", "bvlshr") if left else ("bvlshr", "bvshl")
    mask = integer(63)
    return f"(bvor ({a} {x} (bvand {k} {mask})) ({b} {x} (bvand (bvneg {k}) {mask})))"


def call(function, state, node, importing):
    name = node["name"]
    args = function.arguments(state, node, importing=importing)
    word = node["args"][0]["type"]
    if any(not isinstance(arg, str) or function.s.types[arg] != word for arg in args):
        fail(function.fn, node, f"invalid {name} call in compiler IR")
    x = args[0]
    # Permutations reorder the summands of popcount. Sum the original
    # bits after evaluating every argument, including a dynamic rotation.
    source = function.bit_sources.get(x, x)
    if name in _COUNTS:
        term = _ones(source) if name == "count_ones" else _zeros(x, name == "leading_zeros")
        return function.s.define("i64", term)
    if name in _ROTATIONS:
        term = _rotate(x, args[1], name == "rotl")
    else:
        term = _reverse(x, 8 if name == "swap_bytes" else 1)
    symbol = function.s.define(word, term)
    function.bit_sources[symbol] = source
    return symbol
