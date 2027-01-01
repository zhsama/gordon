"""Call signatures and the types supplied by a call's enclosing expression."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from .lex import BIT_COUNTS, BIT_REVERSALS, CHECKED_ARITHMETIC, DECLARATIONS, FITS_PREDICATES, ROTATIONS, Match
from .lsp_syntax import QUANTIFIERS, Module, Symbol, Type

if TYPE_CHECKING:
    from .lsp_index import Index

I64, U64, F64 = Type("i64"), Type("u64"), Type("f64")
STR, BOOL = Type("str"), Type("bool")
INTEGERS = (I64, U64)
NUMERIC = (*INTEGERS, F64)
FOLD_TYPES = (*NUMERIC, BOOL)
SCALARS = (*NUMERIC, STR, BOOL)
ARRAYS = {Type("buf"): I64, Type("vec32"): I64, Type("vec"): I64, Type("vecf"): F64}
PRIMITIVES = (*SCALARS, *ARRAYS)
_ARRAY_NAMES = "|".join(t.name for t in ARRAYS)
KEYWORDS = (
    *DECLARATIONS, "let", "requires", "ensures", "invariant", "decreases", "ghost",
    "match", "for", "in", "if", "else", "while", "return", "break", "continue",
    "arena", "true", "false", "result", *QUANTIFIERS, "modifies",
    *(t.name for t in PRIMITIVES), "void",
)


@dataclass(frozen=True, slots=True)
class IntegerIntrinsic:
    parameters: tuple[str, ...]
    fixed_result: Type | None = None

    def signature(self, operand: Type | None = None) -> str:
        same = operand or "same type"
        types = (operand or "i64|u64", same)
        params = ", ".join(f"{p}: {t}" for p, t in zip(self.parameters, types))
        return f"({params}) -> {self.fixed_result or same}"


INTEGER_INTRINSICS = {
    **{name: IntegerIntrinsic(("a", "b"), BOOL) for name in FITS_PREDICATES},
    **{name: IntegerIntrinsic(("a", "b")) for name in CHECKED_ARITHMETIC},
    **{name: IntegerIntrinsic(("x",), I64) for name in BIT_COUNTS},
    **{name: IntegerIntrinsic(("x",)) for name in BIT_REVERSALS},
    **{name: IntegerIntrinsic(("x", "k")) for name in ROTATIONS},
}


BUILTINS = {
    **{name: "(value: str|i64|u64|f64|bool) -> void" for name in ("print", "println", "eprint", "eprintln")},
    "exit": "(status: i64) -> void",
    "panic": "(message: str) -> void",
    "assert": "(condition: bool) -> void",
    "argc": "() -> i64",
    "monotonic_ns": "() -> i64",
    "arg": "(index: i64) -> str",
    "read_file": "(path: str) -> str",
    "same_file": "(first: str, second: str) -> bool",
    "read_stdin": "() -> str",
    "write_file": "(path: str, data: str) -> void",
    "write_exe": "(path: str, data: str) -> void",
    **{t.name: f"(n: i64) -> {t}" for t in ARRAYS},
    "len": f"(value: str|{_ARRAY_NAMES}) -> i64",
    "permutation": f"(a: {_ARRAY_NAMES}, b: same array type) -> bool",
    "old": f"(value: {_ARRAY_NAMES}|flat struct containing arrays) -> same type",
    "text": "(data: buf, size: i64) -> str",
    "slice": "(s: str, lo: i64, hi: i64) -> str",
    "concat": "(a: str, b: str) -> str",
    "str_int": "(n: i64) -> str",
    "parse_int": "(s: str) -> i64",
    "str_uint": "(n: u64) -> str",
    "parse_uint": "(s: str) -> u64",
    "u64": "(n: i64) -> u64",
    "i64": "(n: u64) -> i64",
    **{name: op.signature() for name, op in INTEGER_INTRINSICS.items()},
    "to_f64": "(n: i64) -> f64",
    "to_i64": "(x: f64) -> i64",
    "f64_bits": "(x: f64) -> i64",
    "f64_from_bits": "(bits: i64) -> f64",
    "sqrt": "(x: f64) -> f64",
    "str_float": "(x: f64) -> str",
    "parse_float": "(s: str) -> f64",
}


def builtin_types(signature: str) -> tuple[list[tuple[Type, ...]], Type]:
    params, _, result = signature.partition(") -> ")
    return [tuple(map(Type, p.partition(": ")[2].split("|"))) for p in params[1:].split(", ") if p], Type(result)


BUILTIN_TYPES = {name: builtin_types(signature) for name, signature in BUILTINS.items()}
ARITHMETIC = {
    **{op: NUMERIC for op in ("+", "-", "*", "/")},
    **{op: INTEGERS for op in ("%", "<<", ">>", "|", "^", "&", "~")},
}
PRECEDENCE = {
    op: level for level, group in enumerate((
        "||", "&&", "|", "^", "&", "== !=", "< <= > >=", "<< >>", "+ -", "* / %",
    )) for op in group.split()
}


def binary_split(module: Module, start: int, stop: int, depth: int) -> int | None:
    """Return the outermost binary operator, or stop for an incomplete or over-deep span."""
    word = module.word
    split = None
    chain = 0
    i = start
    while i < stop:
        op = word(i)
        if i in module.conditionals:
            i = module.conditionals[i].end
            if i >= stop:
                return stop
        elif op in ("(", "["):
            i = module.pairs.get(i, stop)
            if i >= stop:
                return stop
        elif (op in PRECEDENCE and i > start and word(i - 1) not in PRECEDENCE
              and word(i - 1) not in ("!", "~")):
            if split is None or PRECEDENCE[op] <= PRECEDENCE[word(split)]:
                # Each left-associative split costs a level. Stop before
                # rescanning long prefixes that cannot fit the depth limit.
                same = split is not None and PRECEDENCE[op] == PRECEDENCE[word(split)]
                chain = chain + 1 if same else 1
                if depth + chain > 64:
                    return stop
                split = i
        i += 1
    return split


def arguments(module: Module, opening: int) -> list[tuple[int, int]]:
    close = module.pairs[opening]
    args = []
    i = begin = opening + 1
    while i < close:
        if module.word(i) == ",":
            args.append((begin, i))
            begin = i + 1
        i = module.pairs.get(i, i) + 1
    if begin < close:
        args.append((begin, close))
    return args


def parameter_type(index: Index, module: Module, opening: int, slot: int) -> Type | None:
    head = module.callee(opening)
    name = module.word(head)
    if head in module.declarations or head in module.patterns or module.word(head - 1) == ".":
        return None
    if name in BUILTINS and head not in module.call_args:
        params, _ = BUILTIN_TYPES[name]
        if slot < len(params) and len(params[slot]) == 1:
            return index.known_type(params[slot][0])
        return None
    callee = index.global_symbol(module, name)
    if not callee or callee.kind not in ("fn", "struct", "variant") or slot >= len(callee.parameters):
        return None
    types = index.call_type_args(module, head, callee)
    if types is None or len(types) != len(callee.type_params) or callee.name in index.ambiguous:
        return None
    return index.known_type(callee.parameters[slot][1].substitute(dict(zip(callee.type_params, types))))


def assignment_type(index: Index, module: Module, equal: int, depth: int) -> Type | None:
    target = equal - 1
    while module.word(target) == ")" and target in module.pairs:
        if module.is_name(module.pairs[target] - 1):
            return None
        target -= 1
    if module.word(target) == "]" and target in module.pairs:
        receiver = index.expression_type(module, module.pairs[target] - 1, depth + 1)
        return ARRAYS.get(receiver)
    if module.is_name(target) and module.word(target - 1) in ("{", "}", ";", "("):
        symbol = index.resolve(module, target, depth + 1)
        if symbol and symbol.kind == "var":
            return index.value_type(symbol, depth + 1)
    return None


def is_group(module: Module, head: int) -> bool:
    # Some type names also introduce calls, e.g. u64(x) and vec(n).
    name = module.word(head)
    return not module.is_name(head) or (name in KEYWORDS and name not in BUILTINS)


def context_bounds(index: Index, module: Module, i: int) -> tuple[int, int, int | None, int] | None:
    """Find the connected expression and any comparison or logical operator at its edge."""
    word = module.word
    start, end = i, module.pairs[i + 1]
    for levels in range(65):
        left, right = start - 1, end + 1
        before, after = word(left), word(right)
        if before == "{" and module.pairs.get(left) == right and left in module.signature_heads:
            head = module.signature_heads[left]
            choice = module.conditionals[head]
            start, end = module.conditional_starts.get(choice.end, head), choice.end
            continue
        if before == "(" and module.pairs.get(left) == right and is_group(module, module.callee(left)):
            start, end = left, right
            continue
        if after == "." and module.is_name(right + 1):
            end = right + 1
            continue
        if after in ("[", ".") or before in ("!", "."):
            break
        if before == "~" or unary_minus(module, left):
            start = left
            continue
        if before in PRECEDENCE or after in PRECEDENCE:
            op = left if PRECEDENCE.get(before, -1) >= PRECEDENCE.get(after, -1) else right
            if word(op) not in ARITHMETIC:
                return left, right, op, levels
            if op == left:
                start = operand_edge(module, op, -1)
            else:
                end = operand_edge(module, op, 1) - 1
            continue
        if before == "=" and after == ",":
            # A fold's seed accepts context from outside. The step can only
            # receive the already inferred seed type, via fixed_context.
            opening, slot = module.argument_slots.get(right, (-1, 0))
            if slot != 2 or opening not in module.quantifiers or word(opening - 1) != "fold_left":
                break
        elif before in ("(", ",") and after in (")", ","):
            opening, _ = module.argument_slots.get(left, (left, 0))
            name = word(opening - 1)
            if name in BIT_COUNTS:
                # The count's i64 result never determines the input's signedness.
                break
            callee = index.global_symbol(module, name)
            if name not in INTEGER_INTRINSICS and not (callee and callee.type_params):
                break
        else:
            break
        if opening not in module.pairs:
            break
        start, end = opening - 1, module.pairs[opening]
    else:
        return None
    return left, right, None, levels


def operand_atom(module: Module, i: int) -> bool:
    if not 0 <= i < len(module.tokens):
        return False
    if module.is_name(i):
        return module.word(i) not in ("return", "if", "while", "match", "in", "requires", "ensures",
                                      "invariant", "decreases", "modifies", "ghost")
    return module.tokens[i].kind in ("number", "float", "char", "string")


def unary_minus(module: Module, i: int) -> bool:
    return (module.word(i) == "-" and module.word(i - 1) not in (")", "]", "}")
            and not operand_atom(module, i - 1))


def operand_edge(module: Module, op: int, step: int) -> int:
    """Find the other operand's outer edge, including tighter operators and postfixes."""
    # Equal-precedence operators associate to the left.
    minimum = PRECEDENCE[module.word(op)] + (step > 0)
    delimiters = ("(", "[") if step > 0 else (")", "]")
    i = op + step
    while 0 <= i < len(module.tokens):
        word = module.word(i)
        if step > 0 and i in module.conditionals:
            i = module.conditionals[i].end
        elif step < 0 and i in module.conditional_starts:
            i = module.conditional_starts[i]
        elif word in delimiters and i in module.pairs:
            i = module.pairs[i]
        elif word in PRECEDENCE:
            if PRECEDENCE[word] < minimum and not unary_minus(module, i):
                break
        elif word not in ("!", "~", ".") and not operand_atom(module, i):
            break
        i += step
    return i if step > 0 else i + 1


def fixed_context(index: Index, module: Module, i: int, left: int, right: int, depth: int) -> Type | None:
    before, after = module.word(left), module.word(right)
    if before in ("(", ",") and after in (")", ","):
        opening, slot = module.argument_slots.get(left, (left, 0))
        if opening in module.pairs:
            if quantifier := module.quantifiers.get(opening):
                return index.value_type(quantifier.accumulator, depth + 1) if quantifier.accumulator else BOOL
            return parameter_type(index, module, opening, slot)
    if after == ";":
        if before == "=":
            if left in module.initializer_types:
                return index.known_type(module.initializer_types[left])
            return assignment_type(index, module, left, depth)
        if before == "return" and i in module.callers:
            return index.known_type(module.callers[i].type_ref)
        if before in ("requires", "ensures", "invariant"):
            return BOOL
        if before == "decreases":
            return I64
    loop_body = ("{", "invariant", "decreases", "ghost")
    if before in ("if", "while") and after in loop_body:
        return BOOL
    if before == "[" and module.pairs.get(left) == right:
        return I64
    if (before == "in" and after == "..") or (before == ".." and after in (",", *loop_body)):
        return I64
    return BOOL if before == "!" and after not in ("[", ".") else None


class Inference:
    """Solve only the connected calls. Index still checks the complete expressions."""

    def __init__(self, index: Index, module: Module):
        self.index = index
        self.module = module
        self.sites: dict[int, dict[Symbol, Type]] = {}
        self.links: dict[Symbol, Type | None] = {}
        self.resolved: dict[int, Type | None] = {}
        self.allowed: list[tuple[Type, tuple[Type, ...]]] = []
        self.conflict = False

    def follow(self, t: Type) -> Type:
        while target := self.links.get(t.parameter):
            if parent := self.links.get(target.parameter):
                self.links[t.parameter] = target = parent
            t = target
        return t

    def merge(self, left: Type | None, right: Type | None) -> Type | None:
        if not left or not right:
            return left or right
        pending = [(left, right)]
        seen = set()
        while pending:
            a, b = pending.pop()
            a, b = self.follow(a), self.follow(b)
            if a is b or (id(a), id(b)) in seen:
                continue
            if a.parameter in self.links:
                self.links[a.parameter] = b
            elif b.parameter in self.links:
                self.links[b.parameter] = a
            elif a.parameter is not b.parameter or a.name != b.name or len(a.args) != len(b.args):
                self.conflict = True
                break
            else:
                seen.add((id(a), id(b)))
                pending.extend(zip(a.args, b.args))
        return left

    def resolve(self, t: Type, depth=0) -> Type | None:
        # A cycle such as T = Box[T] has no finite solution. Memoize shared
        # subtrees too, before checking the length of any applied name.
        t = self.follow(t)
        if t.parameter in self.links or depth > 64:
            return None
        if not t.args:
            return t
        key = id(t)
        if key not in self.resolved:
            self.resolved[key] = None
            args = tuple(self.resolve(a, depth + 1) for a in t.args)
            if all(args):
                self.resolved[key] = Type(t.name, args)
        return self.resolved[key]

    def restrict(self, t: Type | None, allowed: tuple[Type, ...]) -> Type | None:
        if t:
            self.allowed.append((t, allowed))
        return t

    def expression(self, start: int, stop: int, depth: int) -> Type | None:
        m = self.module
        if depth > 64:
            return None
        while m.word(start) == "(" and m.pairs.get(start) == stop - 1:
            start, stop = start + 1, stop - 1
        if start >= stop:
            return None
        if start + 1 == stop:
            return self.index.infer(m, start, stop, depth)
        split = binary_split(m, start, stop, depth)
        if split == stop:
            return None
        if split is not None:
            op = m.word(split)
            if op not in ARITHMETIC:
                return self.index.operand_type(m, start, stop, depth)
            a = self.expression(start, split, depth + 1)
            b = self.expression(split + 1, stop, depth + 1)
            return self.restrict(self.merge(a, b), ARITHMETIC[op])
        if m.word(start) in ("-", "~"):
            return self.restrict(self.expression(start + 1, stop, depth + 1), ARITHMETIC[m.word(start)])
        if m.word(stop - 2) == ".":
            receiver = self.expression(start, stop - 2, depth + 1)
            if not receiver:
                return None
            receiver = self.follow(receiver)
            field = self.index.type_fields(receiver).get(m.word(stop - 1))
            return self.index.field_type(receiver, field) if field else None
        choice = m.conditionals.get(start)
        if choice and choice.end == stop - 1:
            if isinstance(choice, Match):
                result = None
                for arm in choice.arms:
                    result = self.merge(result, self.expression(arm + 1, m.pairs[arm], depth + 1))
                return result
            yes = self.expression(choice.yes + 1, m.pairs[choice.yes], depth + 1)
            no = (choice.no, stop) if m.word(choice.no) == "if" else (choice.no + 1, choice.end)
            return self.merge(yes, self.expression(*no, depth + 1))
        if m.word(start + 1) == "(" and m.pairs.get(start + 1) == stop - 1:
            opening = start + 1
            name = m.word(start)
            if (q := m.quantifiers.get(opening)) and q.accumulator:
                seed = self.expression(*q.accumulator.initializer, depth + 1)
                return self.restrict(seed, FOLD_TYPES)
            if intrinsic := INTEGER_INTRINSICS.get(name):
                args = arguments(m, opening)
                if len(args) != len(intrinsic.parameters):
                    return None
                word = None
                for lo, hi in args:
                    word = self.merge(word, self.expression(lo, hi, depth + 1))
                self.restrict(word, INTEGERS)
                return intrinsic.fixed_result or word
            callee = self.index.global_symbol(m, name)
            if callee and callee.type_params and callee.name not in self.index.ambiguous:
                args = arguments(m, opening)
                if len(args) != len(callee.parameters):
                    return None
                # Every use has fresh variables, even nested calls of the same
                # declaration. Type parameters from the caller stay rigid.
                params = {p: Type(p.name, parameter=replace(p)) for p in callee.type_params}
                self.sites[start] = params
                self.links.update((t.parameter, None) for t in params.values())
                for (_, formal), (lo, hi) in zip(callee.parameters, args):
                    self.merge(formal.substitute(params), self.expression(lo, hi, depth + 1))
                return callee.type_ref.substitute(params) if callee.type_ref else None
        return self.index.operand_type(m, start, stop, depth)

    def publish(self):
        if any((actual := self.resolve(t)) and actual not in allowed for t, allowed in self.allowed):
            self.conflict = True
        for i, params in self.sites.items():
            bindings = {p: self.index.known_type(self.resolve(t)) for p, t in params.items()}
            self.index.contexts[self.module, i] = bindings if not self.conflict and all(bindings.values()) else None


def infer_context(index: Index, module: Module, i: int, depth: int) -> Type | None:
    """Find the same connected expression whether a request starts at a leaf or the root."""
    word = module.word
    bounds = context_bounds(index, module, i)
    if not bounds:
        return None
    left, right, op, levels = bounds
    # Inlay hints can reach a leaf through the entire expression. Avoid
    # charging those same levels again. Count the root once, including
    # when a hover starts directly on an inner call.
    depth = max(1, depth - levels)
    group = Inference(index, module)
    result = group.expression(left + 1, right, depth)
    if op is None:
        hint = fixed_context(index, module, i, left, right, depth)
    elif word(op) in ("&&", "||"):
        hint = BOOL
    elif op == left:
        hint = group.expression(operand_edge(module, left, -1), left, depth)
    else:
        hint = group.expression(right + 1, operand_edge(module, right, 1), depth)
    group.merge(result, hint)
    group.publish()
    # Only a directly contextualized intrinsic can use the outer hint as a
    # fallback when neither operand in the editor buffer has a known type.
    return group.resolve(hint) if hint and not group.conflict and not group.sites else None


def integer_operand(index: Index, module: Module, i: int) -> Type | None:
    name, opening = module.word(i), i + 1
    intrinsic = INTEGER_INTRINSICS.get(name)
    if not intrinsic or module.word(opening) != "(":
        return None
    if opening not in module.pairs:
        end = module.find(opening + 1, (",", ")", ";", "}"), stop_at_unclosed=True)
        operand = index.operand_type(module, opening + 1, end, 0)
    else:
        args = index.argument_types(module, opening, 0)
        known = {t for t in args if t}
        if len(args) > len(intrinsic.parameters) or len(known) > 1:
            return None
        operand = next(iter(known), None)
        if not operand and intrinsic.fixed_result is None:
            operand = infer_context(index, module, i, 0)
    return operand if operand in INTEGERS else None
