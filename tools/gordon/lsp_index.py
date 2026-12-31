"""Name resolution and type inference across one snapshot of the open project."""

from __future__ import annotations

from .lex import Match
from .lsp_calls import (
    ARITHMETIC, ARRAYS, BOOL, BUILTINS, BUILTIN_TYPES, F64, FOLD_TYPES, I64, INTEGER_INTRINSICS, INTEGERS, KEYWORDS,
    NUMERIC, PRIMITIVES, SCALARS, STR, U64, arguments, binary_split, infer_context, is_group,
)
from .lsp_syntax import Module, Symbol, Type


class Index:
    def __init__(self, modules: list[Module]):
        self.modules = modules
        self.globals = {name: symbol for m in self.modules for name, symbol in m.globals.items()}
        self.ambiguous = {s.name for m in self.modules for s in m.declarations.values()
                          if not s.scope and not s.owner and self.globals.get(s.name) is not s}
        # A cached Module can participate in several callers' dependency graphs.
        # Resolve its imports anew for each graph and each set of unsaved buffers.
        self.aliases: dict[Module, dict[str, Symbol]] = {}
        for module in modules:
            visible = {}
            for name, item in module.aliases.items():
                if (not item or name in self.globals or name in module.locals or name in module.type_params
                        or name in KEYWORDS or name in BUILTINS):
                    continue
                target = module.word(item.target)
                if target in self.globals and target not in self.ambiguous:
                    visible[name] = self.globals[target]
            self.aliases[module] = visible
        self.inferred: dict[Symbol, Type | None] = {}
        self.contexts: dict[tuple[Module, int], dict[Symbol, Type] | None] = {}
        self.calls: dict[tuple[Module, int], dict[Symbol, Type] | None] = {}
        self.equality_slots: dict[Symbol, tuple[int, ...] | None] = {}
        self.operands: dict[tuple[Module, int, int], Type | None] = {}

    def global_symbol(self, module: Module, name: str) -> Symbol | None:
        if name in module.aliases:
            return self.aliases[module].get(name)
        return self.globals.get(name)

    def owner(self, ref: Type | None) -> Symbol | None:
        if not ref or ref.parameter or ref.name in self.ambiguous:
            return None
        decl = self.globals.get(ref.name)
        if decl and decl.kind in ("struct", "enum") and len(ref.args) == len(decl.type_params):
            return decl
        return None

    def known_type(self, ref: Type | None) -> Type | None:
        if not ref or ref.parameter or ref in PRIMITIVES:
            return ref
        # Substitution can share entire subtrees, e.g. Pair[T, T]. Count each
        # node once by identity, but charge both uses against applied_name's limit.
        sizes = {}

        def size(t: Type, depth: int) -> int | None:
            if depth > 64:
                return None
            if id(t) in sizes:
                return sizes[id(t)]
            if not (t.parameter or t in PRIMITIVES or self.owner(t)):
                return None
            length = len(t.name) + (len(t.args) + 1 if t.args else 0)
            for arg in t.args:
                nested = size(arg, depth + 1)
                if nested is None:
                    return None
                length += nested
            sizes[id(t)] = length
            return length

        length = size(ref, 0)
        return ref if length is not None and length <= 65535 else None

    def match_type(self, module: Module, head: int, variant: Symbol | None = None, depth=0) -> Type | None:
        subject = module.matches.get(head)
        if subject is None:
            return None
        matched = self.operand_type(module, *subject, depth)
        if variant and (not self.owner(matched) or matched.name != variant.type_ref.name):
            return None
        return matched

    def match_result(self, module: Module, choice: Match, depth: int) -> Type | None:
        enum = self.owner(self.match_type(module, choice.body, depth=depth))
        if not enum or enum.kind != "enum":
            return None
        remaining = set(enum.module.members[enum.name].values())
        result = None
        for arm in choice.arms:
            if arm not in module.match_arms:
                return None
            pattern, count = module.match_arms[arm]
            if pattern in module.fallbacks:
                if arm != choice.arms[-1] or not remaining:
                    return None
                remaining.clear()
            else:
                variant = self.resolve(module, pattern)
                if (variant not in remaining or variant.name in self.ambiguous
                        or len(variant.parameters) != count):
                    return None
                remaining.remove(variant)
            value = self.infer(module, arm + 1, module.pairs[arm], depth + 1)
            if not value or (result and result != value):
                return None
            result = value
        return None if remaining else result

    def binding_type(self, symbol: Symbol, depth: int) -> Type | None:
        # The match and the variant may live in different unsaved documents.
        module = symbol.module
        pattern, slot = module.bindings[symbol]
        variant = self.resolve(module, pattern)
        if not variant or variant.kind != "variant" or variant.name in self.ambiguous:
            return None
        if slot >= len(variant.parameters):
            return None
        matched = self.match_type(module, module.patterns[pattern], variant, depth)
        if not matched:
            return None
        payload = variant.parameters[slot][1]
        return self.known_type(payload.substitute(dict(zip(variant.type_params, matched.args))))

    def type_fields(self, ref: Type | None) -> dict[str, Symbol]:
        owner = self.owner(ref)
        if owner and owner.kind == "struct":
            return owner.module.members.get(owner.name, {})
        return {}

    def field_type(self, receiver: Type, field: Symbol) -> Type | None:
        owner = self.globals[field.owner]
        return self.known_type(field.type_ref.substitute(dict(zip(owner.type_params, receiver.args))))

    def detail(self, symbol: Symbol, receiver: Type | None = None) -> str:
        if receiver and symbol.kind == "field":
            if ref := self.field_type(receiver, symbol):
                return f"{symbol.name}: {ref}"
        if receiver and symbol.kind == "variant":
            return symbol.signature(receiver.args, pattern=True)[0]
        if symbol.initializer or symbol in symbol.module.bindings:
            if ref := self.value_type(symbol):
                return f"{symbol.detail}: {ref}"
        return symbol.detail

    def value_type(self, symbol: Symbol, depth=0) -> Type | None:
        if depth > 64 or (not symbol.scope and not symbol.owner and symbol.name in self.ambiguous):
            return None
        if symbol.kind == "binding" and symbol.initializer:
            seed = self.operand_type(symbol.module, *symbol.initializer, depth)
            return seed if seed in FOLD_TYPES else None
        if symbol.initializer is not None or symbol in symbol.module.bindings:
            if symbol not in self.inferred:
                self.inferred[symbol] = (self.infer(symbol.module, *symbol.initializer, depth + 1)
                                         if symbol.initializer else self.binding_type(symbol, depth))
            return self.inferred[symbol]
        if symbol.kind in ("param", "binding", "let", "var", "const", "field"):
            return self.known_type(symbol.type_ref)
        return None

    def supports_old(self, ref: Type) -> bool:
        if ref in ARRAYS:
            return True
        fields = [self.field_type(ref, f) for f in self.type_fields(ref).values()]
        return any(t in ARRAYS for t in fields) and all(t in PRIMITIVES for t in fields)

    def supports_equality(self, ref: Type) -> bool:
        # Compute which type parameters actually occur in each layout. This
        # avoids expanding a branching generic graph and permits phantom types.
        unresolved = set()
        work: list[tuple[Type | Symbol, set[Symbol]]] = [(ref, unresolved)]
        while work:
            item, required = work.pop()
            if isinstance(item, Symbol):
                # All fields have been checked. Revisit the application below
                # with the slots that still require comparable arguments.
                self.equality_slots[item] = tuple(i for i, p in enumerate(item.type_params) if p in required)
                continue
            if item.parameter:
                required.add(item.parameter)
                continue
            if item in SCALARS:
                continue
            owner = self.owner(item)
            if not owner:
                return False
            if owner in self.equality_slots:
                slots = self.equality_slots[owner]
                if slots is None:
                    return False
                work.extend((item.args[i], required) for i in slots)
                continue
            # An unfinished layout is recursive if reached again before its
            # completion marker. Unsupported layouts keep the same sentinel.
            self.equality_slots[owner] = None
            parts = (owner,) if owner.kind == "struct" else owner.module.members[owner.name].values()
            if not parts:
                return False
            used = set()
            work.append((item, required))
            work.append((owner, used))
            for part in parts:
                if part.name in self.ambiguous:
                    return False
                for _, field in part.parameters:
                    if not self.known_type(field):
                        return False
                    work.append((field, used))
        return not unresolved

    def operand_type(self, module: Module, start: int, stop: int, depth: int) -> Type | None:
        # A hover may start inside either operand. Share its result with
        # full-expression inference without re-evaluating a chain of operators.
        key = module, start, stop
        if key not in self.operands:
            self.operands[key] = None
            self.operands[key] = self.infer(module, start, stop, depth + 1)
        return self.operands[key]

    def argument_types(self, module: Module, opening: int, depth: int) -> list[Type | None]:
        return [self.operand_type(module, lo, hi, depth) for lo, hi in arguments(module, opening)]

    def call_type_args(self, module: Module, i: int, callee: Symbol) -> tuple[Type, ...] | None:
        if module.word(i + 1) == "(":
            return ()
        types = module.call_args.get(i)
        if not types or len(types) != len(callee.type_params) or not all(self.known_type(t) for t in types):
            return None
        return types

    def call_bindings(self, module: Module, i: int, callee: Symbol, depth=0) -> dict[Symbol, Type] | None:
        key = module, i
        if key in self.calls:
            return self.calls[key]
        opening = module.type_end(i) + 1
        if module.word(opening) != "(" or opening not in module.pairs:
            return None
        self.calls[key] = None
        if depth > 64 or callee.name in self.ambiguous:
            return None
        types = self.call_type_args(module, i, callee)
        if types is None:
            return None
        if types or not callee.type_params:
            bindings = dict(zip(callee.type_params, types))
        else:
            if key not in self.contexts:
                infer_context(self, module, i, depth)
            bindings = self.contexts.get(key)
            if bindings is None:
                return None
        args = self.argument_types(module, opening, depth)
        if len(args) != len(callee.parameters):
            return None
        if any(not actual or formal.substitute(bindings) != actual
               for (_, formal), actual in zip(callee.parameters, args)):
            return None
        self.calls[key] = bindings
        return bindings

    def call_signature(self, module: Module, i: int, callee: Symbol) -> tuple[str, list[str]]:
        if i in module.patterns and callee.kind == "variant":
            matched = self.match_type(module, module.patterns[i], callee)
            return callee.signature(matched.args if matched else (), pattern=True)
        # Explicit arguments remain useful even while the value list is unfinished.
        types = module.call_args.get(i)
        if callee.type_params and module.word(i + 1) == "(" and i not in module.declarations:
            if bindings := self.call_bindings(module, i, callee):
                types = tuple(bindings[p] for p in callee.type_params)
        return callee.signature(types or ())

    def call_type(self, module: Module, i: int, opening: int, depth: int) -> Type | None:
        name = module.word(i)
        callee = self.global_symbol(module, name)
        if callee and callee.kind in ("fn", "struct", "variant"):
            bindings = self.call_bindings(module, i, callee, depth)
            if bindings is None or not callee.type_ref:
                return None
            return self.known_type(callee.type_ref.substitute(bindings))
        if name in BUILTINS and i not in module.call_args and name not in self.ambiguous:
            args = self.argument_types(module, opening, depth)
            if intrinsic := INTEGER_INTRINSICS.get(name):
                if (len(args) != len(intrinsic.parameters) or args[0] not in INTEGERS
                        or any(t != args[0] for t in args[1:])):
                    return None
                return intrinsic.fixed_result or args[0]
            if name == "old":
                return args[0] if len(args) == 1 and args[0] and self.supports_old(args[0]) else None
            expected, result = BUILTIN_TYPES[name]
            if len(args) == len(expected) and all(t in options for t, options in zip(args, expected)):
                return self.known_type(result)
        return None

    def infer(self, module: Module, start: int, stop: int, depth: int) -> Type | None:
        """Infer the entire initializer. A trailing operand alone can have a different type."""
        if depth > 64 or start >= stop:
            return None
        word = module.word
        first = word(start)
        if start + 1 == stop:
            if start in module.postconditions:
                return self.known_type(module.postconditions[start].type_ref)
            kind = module.tokens[start].kind
            if kind == "number":
                return U64 if first.endswith("u64") else I64
            if kind == "char":
                return I64
            if kind == "float":
                return F64
            if kind == "string":
                return STR
            if first in ("true", "false"):
                return BOOL
            symbol = self.resolve(module, start, depth)
            return self.value_type(symbol, depth + 1) if symbol else None

        def part(lo, hi):
            return self.infer(module, lo, hi, depth + 1)

        split = binary_split(module, start, stop, depth)
        if split == stop:
            return None
        if split is not None:
            left = self.operand_type(module, start, split, depth)
            if not left or left != self.operand_type(module, split + 1, stop, depth):
                return None
            op = word(split)
            if op in ("&&", "||"):
                return BOOL if left == BOOL else None
            if op in ("==", "!="):
                return BOOL if self.supports_equality(left) else None
            if op in ARITHMETIC:
                return left if left in ARITHMETIC[op] else None
            return BOOL if left in NUMERIC else None
        if first in ("!", "-", "~"):
            operand = part(start + 1, stop)
            if first == "!":
                return BOOL if operand == BOOL else None
            return operand if operand in ARITHMETIC[first] else None
        choice = module.conditionals.get(start)
        if choice and choice.end == stop - 1:
            if isinstance(choice, Match):
                return self.match_result(module, choice, depth)
            if part(start + 1, choice.yes) != BOOL:
                return None
            yes = part(choice.yes + 1, module.pairs[choice.yes])
            no = part(choice.no, stop) if word(choice.no) == "if" else part(choice.no + 1, choice.end)
            return yes if yes == no else None
        if word(stop - 2) == ".":
            receiver = part(start, stop - 2)
            field = self.type_fields(receiver).get(word(stop - 1))
            return self.field_type(receiver, field) if field else None
        opening = module.pairs.get(stop - 1)
        if opening is None or opening < start:
            return None
        if word(opening) == "[":
            if part(opening + 1, stop - 1) != I64:
                return None
            receiver = part(start, opening)
            return I64 if receiver == STR else ARRAYS.get(receiver)
        if opening == start:
            return part(start + 1, stop - 1)
        if module.callee(opening) != start or not module.is_name(start):
            return None
        if quantifier := module.quantifiers.get(opening):
            bounds = quantifier.range_op
            if part(opening + 3, bounds) != I64 or part(bounds + 1, quantifier.bounds_end) != I64:
                return None
            if quantifier.accumulator:
                seed = self.value_type(quantifier.accumulator, depth)
                return seed if seed and part(quantifier.body_start, stop - 1) == seed else None
            if part(quantifier.body_start, stop - 1) != BOOL:
                return None
            return I64 if first == "count_if" else BOOL
        return self.call_type(module, start, opening, depth)

    def expression_type(self, module: Module, i: int, depth=0) -> Type | None:
        if depth > 64:
            return None
        if i in module.postconditions:
            return self.known_type(module.postconditions[i].type_ref)
        if i in module.conditional_starts:
            return self.infer(module, module.conditional_starts[i], i + 1, depth + 1)
        if module.word(i) == ")" and i in module.pairs:
            opening = module.pairs[i]
            callee = module.callee(opening)
            if opening in module.quantifiers:
                return self.infer(module, callee, i + 1, depth + 1)
            if is_group(module, callee):
                return self.infer(module, opening + 1, i, depth + 1)
            return self.call_type(module, callee, opening, depth)
        if module.word(i - 1) == ".":
            receiver = self.expression_type(module, i - 2, depth + 1)
            field = self.type_fields(receiver).get(module.word(i))
            return self.field_type(receiver, field) if field else None
        symbol = self.resolve(module, i, depth + 1)
        return self.value_type(symbol, depth) if symbol else None

    def type_position(self, module: Module, previous: int) -> bool:
        if module.word(previous) in (":", "->"):
            return True
        if module.word(previous) == ",":
            previous -= 1
            while previous >= 0:
                if module.word(previous) == "]" and previous in module.pairs:
                    previous = module.pairs[previous]
                elif not module.is_name(previous) and module.word(previous) != ",":
                    break
                previous -= 1
        head = previous - 1
        if module.word(previous) == "(":
            variant = module.declarations.get(head)
            return bool(variant and variant.kind == "variant")
        if module.word(previous) != "[":
            return False
        if head in module.type_uses or head in module.call_args:
            return True
        # While typing a call, the trailing ]( may not exist yet.
        if not module.is_name(head) or module.word(head - 1) == ".":
            return False
        name = module.word(head)
        decl = self.global_symbol(module, name)
        return bool(decl and decl.type_params and not module.local(name, module.start(head)))

    def resolve(self, module: Module, i: int, depth=0) -> Symbol | None:
        if not module.is_name(i) or i in module.import_keywords or i in module.fallbacks or i in module.discards:
            return None
        if i in module.declarations:
            return module.declarations[i]
        name = module.word(i)
        if module.word(i - 1) == ".":
            return self.type_fields(self.expression_type(module, i - 2, depth)).get(name)
        if i in module.type_uses:
            ref = module.type_uses[i]
            return ref.parameter if ref and ref.parameter else self.global_symbol(module, name)
        if name in module.type_params and self.type_position(module, i - 1):
            return module.type_param(name, module.start(i)) or self.global_symbol(module, name)
        if i not in module.patterns and i not in module.call_args and module.word(i + 1) != "(":
            local = module.local(name, module.start(i))
            if local:
                return local if not local.ghost or module.in_ghost(module.start(i)) else None
        return self.global_symbol(module, name)

    def function_at(self, module: Module, i: int) -> Symbol | None:
        """Resolve function declarations, imports and direct calls to a unique definition."""
        if (i not in module.declarations and i not in module.callers
                and i not in module.imports and i not in module.alias_declarations):
            return None
        if i in module.patterns or i in module.type_uses:
            return None
        symbol = self.resolve(module, i)
        if not symbol or symbol.kind != "fn" or self.ambiguous_declaration(symbol):
            return None
        if i in module.callers and self.call_type_args(module, i, symbol) is None:
            return None
        return symbol

    def references(self, symbol: Symbol, include_declaration: bool):
        modules = [symbol.module] if symbol.scope else self.modules
        for module in modules:
            names = {name for name, target in self.aliases[module].items() if target is symbol}
            names.add(symbol.name)
            for i, token in enumerate(module.tokens):
                if token.text not in names:
                    continue
                if not include_declaration and (token is symbol.token or i in module.alias_declarations):
                    continue
                if self.resolve(module, i) is symbol:
                    yield module, i

    def ambiguous_declaration(self, symbol: Symbol) -> bool:
        if symbol.scope:
            return False
        if symbol.owner:
            return symbol.owner in self.ambiguous or sum(
                s.owner == symbol.owner and s.name == symbol.name for s in symbol.module.declarations.values()
            ) != 1
        return symbol.name in self.ambiguous
