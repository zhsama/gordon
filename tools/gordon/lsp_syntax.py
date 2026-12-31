"""A tolerant declaration index for editor buffers, including unfinished code."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache

from .lex import C_ABI, DECLARATIONS, Import, Match, Token, conditionals, import_prefix, tokens
from .lsp_document import Document


def fold_signature(result: Type | None = None) -> str:
    return f"(i in low..high, acc = seed, expression) -> {result or 'i64|u64|f64|bool'}"


QUANTIFIERS = {
    "forall": "(i in low..high, predicate) -> bool",
    "exists": "(i in low..high, predicate) -> bool",
    "count_if": "(i in low..high, predicate) -> i64",
    "fold_left": fold_signature(),
}


@dataclass(frozen=True, slots=True)
class Type:
    name: str
    args: tuple[Type, ...] = ()
    # A parameter belongs to one declaration, even when a global type has the same spelling.
    parameter: Symbol | None = None

    def __str__(self):
        if not self.args:
            return self.name
        return f"{self.name}[{', '.join(map(str, self.args))}]"

    def substitute(self, bindings: dict[Symbol, Type]) -> Type:
        if self.parameter:
            return bindings.get(self.parameter, self)
        if not self.args or not bindings:
            return self
        return Type(self.name, tuple(arg.substitute(bindings) for arg in self.args))

    def match(self, actual: Type, bindings: dict[Symbol, Type]) -> bool:
        """Extend one call's bindings in place. Discard them on any mismatch."""
        if self.parameter:
            return bindings.setdefault(self.parameter, actual) == actual
        return (not actual.parameter and self.name == actual.name and len(self.args) == len(actual.args)
                and all(t.match(arg, bindings) for t, arg in zip(self.args, actual.args)))


@dataclass(eq=False)
class Symbol:
    module: Module
    token: Token
    kind: str
    start: int
    end: int
    type_ref: Type | None = None
    scope: tuple[int, int] | None = None
    owner: str = ""
    initializer: tuple[int, int] | None = None
    type_params: tuple[Symbol, ...] = ()
    parameters: tuple[tuple[str, Type], ...] = ()
    pure: bool = False
    external: bool = False
    ghost: bool = False

    @property
    def name(self):
        return self.token.text

    def visible(self, offset: int) -> bool:
        return self.scope is None or self.scope[0] <= offset < self.scope[1]

    def signature(self, args: tuple[Type, ...] = (), *, pattern=False) -> tuple[str, list[str]]:
        if len(args) != len(self.type_params):
            args = tuple(Type(p.name, parameter=p) for p in self.type_params)
        bindings = dict(zip(self.type_params, args))
        name = self.name if pattern else str(Type(self.name, args))
        if self.kind != "variant":
            name = f"{self.kind} {name}"
        if self.pure:
            name = f"pure {name}"
        elif self.external:
            name = f'extern "C" {name}'
        params = [(f"{key}: " if key else "") + str(t.substitute(bindings)) for key, t in self.parameters]
        if self.kind != "enum":
            name += f"({', '.join(params)})"
        if self.kind in ("fn", "variant") and self.type_ref:
            name += f" -> {self.type_ref.substitute(bindings)}"
        return name, params

    @property
    def detail(self):
        if self.kind in ("fn", "struct", "enum", "variant"):
            return self.signature()[0]
        if self.kind == "type_param":
            return f"type parameter {self.name}"
        prefix = f"{self.kind} " if self.kind in ("let", "var", "const") else ""
        if self.ghost:
            prefix = "ghost " + prefix
        return prefix + self.name + (f": {self.type_ref}" if self.type_ref else "")


@dataclass(frozen=True, slots=True)
class Quantifier:
    range_op: int
    bounds_end: int
    body_start: int
    accumulator: Symbol | None


def recover_lines(doc: Document) -> list[Token]:
    # A broken literal can't continue on the following line in Gordon.
    result = []
    for line, start in enumerate(doc.lines):
        try:
            for t in tokens(doc.line_text(line), recover_numbers=True):
                result.append(Token(t.kind, t.text, start + t.start, start + t.end))
        except ValueError:
            continue
    return result


class Module:
    def __init__(self, doc: Document):
        self.doc = doc
        self.valid = True
        try:
            stream = tokens(doc.text)
        except ValueError:
            self.valid = False
            stream = recover_lines(doc)
        self.literals = [t for t in stream if t.kind in ("comment", "string", "char")]
        self.tokens = [t for t in stream if t.kind != "comment"]
        self.starts = [t.start for t in self.tokens]
        self.imports = {item.target: item for item in import_prefix(doc.text, self.tokens, tolerant=True)}
        self.aliases: dict[str, Import | None] = {}
        self.import_keywords = set()
        self.alias_declarations = set()
        self.import_end = 0
        self.broken_import = False
        for item in self.imports.values():
            name = item.name(self.tokens)
            # Keep duplicate names ambiguous even if a third import follows.
            self.aliases[name] = None if name in self.aliases else item
            self.import_keywords.add(item.start)
            if item.alias is not None:
                self.import_keywords.add(item.alias - 1)
                self.alias_declarations.add(item.alias)
            self.import_end = item.end
        self.declarations: dict[int, Symbol] = {}
        self.postconditions: dict[int, Symbol] = {}
        self.ghost_ranges: list[tuple[int, int]] = []
        self.globals: dict[str, Symbol] = {}
        self.members: dict[str, dict[str, Symbol]] = defaultdict(dict)
        # A match is keyed by its opening brace, a single-pattern test by
        # its let token. The latter also identifies its only pattern arm.
        self.matches: dict[int, tuple[int, int] | None] = {}
        self.patterns: dict[int, int] = {}
        self.fallbacks: set[int] = set()
        self.discards: set[int] = set()
        self.match_arms: dict[int, tuple[int, int]] = {}
        self.bindings: dict[Symbol, tuple[int, int]] = {}
        self.quantifiers: dict[int, Quantifier] = {}
        self.locals: dict[str, list[Symbol]] = defaultdict(list)
        self.type_params: dict[str, list[Symbol]] = defaultdict(list)
        self.type_uses: dict[int, Type | None] = {}
        self.call_args: dict[int, tuple[Type, ...] | None] = {}
        self.callers: dict[int, Symbol] = {}
        self.initializer_types: dict[int, Type] = {}
        self.argument_slots: dict[int, tuple[int, int]] = {}
        self.pairs = self.match_delimiters()
        self.conditionals = conditionals(self.tokens, self.pairs)
        # In an else-if chain all heads share the same end. Use the outermost receiver.
        self.conditional_starts = {c.end: i for i, c in self.conditionals.items() if self.word(i - 1) != "else"}
        # Signature help can skip an entire value even when starting inside
        # its last arm. Commas between patterns belong to no enclosing call.
        self.signature_heads = {}
        for head, choice in self.conditionals.items():
            if isinstance(choice, Match):
                braces = (choice.body, *choice.arms)
            else:
                braces = (choice.yes, self.pairs[choice.end])
            for brace in braces:
                close = self.pairs[brace]
                self.signature_heads[brace] = self.signature_heads[close] = head
                if close != choice.end and self.word(close + 1) == ",":
                    self.signature_heads[close + 1] = head
        self.collect()

    def word(self, i: int) -> str:
        return self.tokens[i].text if 0 <= i < len(self.tokens) else ""

    def is_name(self, i: int) -> bool:
        return 0 <= i < len(self.tokens) and self.tokens[i].kind == "name"

    def name_at(self, offset: int) -> int | None:
        i = bisect_right(self.starts, offset) - 1
        if self.is_name(i) and self.tokens[i].end > offset:
            return i
        i = bisect_left(self.starts, offset) - 1
        if self.is_name(i) and self.tokens[i].end == offset:
            return i
        return None

    def in_literal(self, offset: int) -> bool:
        i = bisect_left(self.literals, offset, key=lambda t: t.start) - 1
        if i < 0:
            return False
        token = self.literals[i]
        return offset < token.end or token.kind == "comment" and offset == token.end

    def match_delimiters(self):
        # Keep matched subexpressions useful while a surrounding block is still open.
        closing = {")": "(", "}": "{", "]": "["}
        stack = []
        pairs = {}
        for i, token in enumerate(self.tokens):
            if token.text in ("(", "{", "["):
                stack.append((i, 0))
            elif token.text == "," and stack and self.word(stack[-1][0]) == "(":
                # A nested call can request its own context without scanning its siblings.
                opening, slot = stack[-1]
                self.argument_slots[i] = stack[-1] = opening, slot + 1
            elif token.text in closing:
                if stack and self.word(stack[-1][0]) == closing[token.text]:
                    start, _ = stack.pop()
                    pairs[start] = i
                    pairs[i] = start
                else:
                    self.valid = False
        if stack:
            self.valid = False
        return pairs

    def find(self, i: int, stops: tuple[str, ...], *, stop_at_unclosed=False) -> int:
        while i < len(self.tokens) and self.word(i) not in stops:
            if i in self.conditionals:
                i = self.conditionals[i].end
            elif self.word(i) in ("(", "["):
                if stop_at_unclosed and i not in self.pairs:
                    break
                i = self.pairs.get(i, i)
            i += 1
        return i

    def start(self, i: int) -> int:
        return self.starts[i] if i < len(self.tokens) else len(self.doc.text)

    def end(self, i: int) -> int:
        return self.tokens[i].end if i < len(self.tokens) else len(self.doc.text)

    def block_end(self, opening: int) -> int:
        close = self.pairs.get(opening)
        return self.end(close) if close is not None else len(self.doc.text) + 1

    def type_param(self, name: str, offset: int) -> Symbol | None:
        return next((s for s in self.type_params.get(name, ()) if s.visible(offset)), None)

    def read_type(self, i: int, depth=0) -> Type | None:
        if not self.is_name(i) or depth > 64:
            return None
        name = self.word(i)
        # Types escape their declaring file through signatures and fields. Retain
        # the canonical spelling there, and the original token for editor ranges.
        parameter = self.type_param(name, self.start(i))
        if not parameter and (imported := self.aliases.get(name)):
            name = self.word(imported.target)
        if self.word(i + 1) != "[":
            item = Type(name, parameter=parameter)
        else:
            args = self.read_types(i + 1, depth + 1)
            item = Type(name, args) if args else None
        self.type_uses[i] = item
        return item

    def read_types(self, opening: int, depth=0) -> tuple[Type, ...] | None:
        close = self.pairs.get(opening, len(self.tokens))
        i = opening + 1
        result = []
        while i < close:
            item = self.read_type(i, depth)
            if not item:
                return None
            result.append(item)
            i = self.type_end(i) + 1
            if i < close and self.word(i) != ",":
                return None
            i += 1
        return tuple(result) if opening in self.pairs else None

    def type_end(self, i: int) -> int:
        return self.pairs.get(i + 1, i) if self.word(i + 1) == "[" else i

    def callee(self, opening: int) -> int:
        if self.word(opening - 1) == "]":
            return self.pairs.get(opening - 1, 0) - 1
        return opening - 1

    def collect(self):
        blocks = []
        for i in range(self.import_end, len(self.tokens)):
            word = self.word(i)
            if word == "use" and (not blocks and self.word(i - 1) in ("", "}", ";")
                                  or self.is_name(i + 1) and "::" in self.word(i + 1)):
                # An unfinished or misplaced import must not bind to a function named use.
                self.broken_import = True
                self.import_keywords.add(i)
                if self.word(i + 2) == "as":
                    self.import_keywords.add(i + 2)
            if word == "{":
                blocks.append(i)
            elif word == "}" and blocks:
                blocks.pop()
            elif word == "ghost" and blocks:
                if self.word(i + 1) == "invariant":
                    self.collect_ghost(i + 1)
                elif self.word(i + 1) == "assert" and self.word(i + 2) == "(":
                    self.collect_ghost(i + 2)
            elif word == "match":
                body = self.find(i + 1, ("{", "}", ";"))
                if self.word(body) == "{":
                    self.matches[body] = i + 1, body
            elif word == "=>" and self.word(i + 1) == "{" and blocks:
                self.collect_pattern(blocks[-1], i + 1, i, (self.end(i + 1), self.block_end(i + 1)))
            elif word == "let" and blocks and self.word(i - 1) != "ghost":
                self.collect_let(i, blocks)
            elif word == "[" and self.is_name(i - 1) and i - 1 not in self.declarations:
                # Without the following call, xs[index] is an ordinary value expression.
                if self.word(self.pairs.get(i, len(self.tokens)) + 1) == "(":
                    self.call_args[i - 1] = self.read_types(i) or None
            elif word in QUANTIFIERS and self.word(i + 1) == "(":
                self.collect_quantifier(i + 1)
            elif self.is_name(i + 1):
                if not blocks and word in ("fn", "struct", "enum"):
                    self.collect_type_or_function(i)
                elif word == "for" and self.word(i + 2) == "in":
                    header, body = self.loop_header(i + 3)
                    if self.word(body) == "{":
                        self.bind(i + 1, (self.end(header), self.block_end(body)), Type("i64"))
                elif word in ("let", "var", "const"):
                    self.collect_variable(i, blocks)

    def collect_variants(self, enum: Symbol, body: int, close: int):
        j = body + 1
        while j < close and self.is_name(j):
            variant = self.word(j)
            has_payload = self.word(j + 1) == "("
            last = self.pairs.get(j + 1, close) if has_payload else j
            payload = self.read_types(j + 1) if has_payload else ()
            symbol = Symbol(self, self.tokens[j], "variant", self.start(j), self.end(last),
                            enum.type_ref, type_params=enum.type_params,
                            parameters=tuple(("", t) for t in payload or ()))
            self.members[enum.name][variant] = self.declarations[j] = self.globals[variant] = symbol
            j = last + 1
            if self.word(j) == ",":
                j += 1

    def bind(self, i: int, scope: tuple[int, int], type_ref=None) -> Symbol:
        name = self.word(i)
        symbol = Symbol(self, self.tokens[i], "binding", self.start(i), self.end(i), type_ref, scope=scope)
        self.declarations[i] = symbol
        self.locals[name].append(symbol)
        return symbol

    def loop_header(self, start: int) -> tuple[int, int]:
        header = self.find(start, ("{", "}", ";", "ghost", "invariant", "decreases"))
        body = header
        if self.word(header) in ("ghost", "invariant", "decreases"):
            body = self.find(header + 1, ("{", "}", *DECLARATIONS, "let", "for", "while"))
        return header, body

    def collect_let(self, head: int, blocks: list[int]):
        control = self.word(head - 1)
        conditional = control in ("if", "while")
        if conditional and self.word(head - 2) not in ("{", "}", ";", "else"):
            return
        name = head + 1
        equal = name + 1 if self.is_name(name) else name
        # An unfinished namespace prefix ends in two separate colon tokens.
        if self.word(equal) == ":" and self.word(equal + 1) == ":":
            equal += 2
        if self.word(equal) == "(":
            equal = self.pairs.get(equal, equal) + 1
        elif not conditional:
            if self.is_name(name):
                self.collect_variable(head, blocks)
            return
        if self.word(equal) != "=":
            self.matches[head] = None
            return
        if control == "while":
            stop, body = self.loop_header(equal + 1)
        else:
            stop = body = self.find(equal + 1, ("else", "{", "}", ";", "let", *DECLARATIONS))
        self.matches[head] = equal + 1, stop
        # Keep the payload declaration useful while typing, without exposing
        # it in an unfinished initializer, loop contract or failure block.
        scope = (0, 0)
        if conditional:
            if self.word(body) == "{":
                scope = self.end(body), self.block_end(body)
        elif self.word(stop) == "else" and self.word(stop + 1) == "{" and stop + 1 in self.pairs:
            semi = self.pairs[stop + 1] + 1
            if self.word(semi) == ";":
                scope = self.end(semi), self.block_end(blocks[-1])
        if self.is_name(name):
            self.collect_pattern(head, head, equal, scope)

    def collect_pattern(self, head: int, arm: int, stop: int, scope: tuple[int, int]):
        opening = self.pairs.get(stop - 1, stop) if self.word(stop - 1) == ")" else stop
        if not self.is_name(opening - 1):
            return
        if self.word(opening - 1) == "else":
            self.fallbacks.add(opening - 1)
            if opening != stop or self.word(stop) != "=>":
                # A malformed else(x) must neither introduce x nor allow a rename
                # to rewrite it as a reference to an outer declaration.
                self.valid = False
                return
            self.match_arms[arm] = opening - 1, 0
            return
        self.patterns[opening - 1] = head
        names = range(opening + 1, stop - 1, 2)
        for slot, i in enumerate(names):
            if not self.is_name(i) or self.word(i + 1) not in (",", ")"):
                return
            if self.word(i) == "_":
                self.discards.add(i)
                continue
            binding = self.bind(i, scope)
            self.bindings[binding] = opening - 1, slot
        self.match_arms[arm] = opening - 1, len(names)

    def collect_quantifier(self, opening: int):
        if not self.is_name(opening + 1) or self.word(opening + 2) != "in":
            return
        # A comma in a partially typed nested call still belongs to that call.
        stops = (",", ")", ";", "}")
        bounds = self.find(opening + 3, ("..", *stops), stop_at_unclosed=True)
        if self.word(bounds) != "..":
            return
        comma = self.find(bounds + 1, stops, stop_at_unclosed=True)
        if self.word(comma) != ",":
            return
        last = comma
        if self.word(opening - 1) == "fold_left":
            if not self.is_name(comma + 1) or self.word(comma + 2) != "=":
                return
            last = self.find(comma + 3, stops, stop_at_unclosed=True)
            if self.word(last) != ",":
                return
        # Both fold names become visible together, after the seed.
        end = self.block_end(opening)
        if opening not in self.pairs:
            stop = self.find(last + 1, (";", "}", *DECLARATIONS))
            if stop < len(self.tokens):
                end = self.start(stop)
        scope = self.end(last), end
        self.bind(opening + 1, scope, Type("i64"))
        accumulator = None
        if last != comma:
            accumulator = self.bind(comma + 1, scope)
            accumulator.initializer = comma + 3, last
        self.quantifiers[opening] = Quantifier(bounds, comma, last + 1, accumulator)

    def collect_type_params(self, decl: Symbol, opening: int, scope_end: int) -> int:
        end = self.pairs.get(opening)
        if end is None:
            end = self.find(opening + 1, ("(", "{", *DECLARATIONS))
        type_params = []
        for j in range(opening + 1, end, 2):
            if not self.is_name(j):
                break
            item = Symbol(self, self.tokens[j], "type_param", self.start(j), self.end(j),
                          scope=(self.end(opening), scope_end))
            self.declarations[j] = item
            self.type_params[item.name].append(item)
            type_params.append(item)
            if self.word(j + 1) != ",":
                break
        decl.type_params = tuple(type_params)
        return end + 1 if self.word(end) == "]" else end

    def collect_type_or_function(self, i: int):
        kind, name = self.word(i), self.word(i + 1)
        opening = i + 2
        is_fn = kind == "fn"
        pure = is_fn and self.word(i - 1) == "pure"
        external = is_fn and self.word(i - 2) == "extern" and self.word(i - 1) in C_ABI
        if external:
            if "::" in name or self.word(opening) == "[":
                return
            body = self.find(opening, (";", "{", *DECLARATIONS))
            close = body if self.word(body) == ";" else body - 1
            scope_end = self.end(close)
            start = self.start(i - 2)
        else:
            body = self.find(opening, ("{", *DECLARATIONS))
            close = self.pairs.get(body, len(self.tokens))
            scope_end = self.start(body) if self.is_name(body) else self.block_end(body)
            start = self.start(i - 1 if pure else i)
        decl = Symbol(self, self.tokens[i + 1], kind, start, self.end(close), pure=pure, external=external)
        self.declarations[i + 1] = self.globals[name] = decl
        if self.word(opening) == "[":
            opening = self.collect_type_params(decl, opening, scope_end)

        # A missing type at the end of a signature must not consume the next declaration.
        last = self.pairs.get(opening, body) if is_fn else close
        if is_fn:
            if self.word(last + 1) != "->":
                decl.type_ref = Type("void")
            elif last + 2 < body:
                decl.type_ref = self.read_type(last + 2)
        else:
            decl.type_ref = Type(name, tuple(Type(p.name, parameter=p) for p in decl.type_params))
            if kind == "enum":
                if self.word(body) == "{":
                    self.collect_variants(decl, body, close)
                return

        params = []
        if self.word(opening) == ("(" if is_fn else "{"):
            for j in range(opening + 1, last - 2):
                if not self.is_name(j) or self.word(j + 1) != ":":
                    continue
                type_ref = self.read_type(j + 2)
                if not type_ref:
                    continue
                param = Symbol(self, self.tokens[j], "param" if is_fn else "field",
                               self.start(j), self.end(self.type_end(j + 2)), type_ref)
                params.append((param.name, type_ref))
                self.declarations[j] = param
                if is_fn:
                    param.scope = self.end(opening if external else last), scope_end
                    self.locals[param.name].append(param)
                else:
                    param.owner = name
                    self.members[name][param.name] = param
        decl.parameters = tuple(params)
        if is_fn and not external:
            ensures = False
            for j in range(last + 1, body):
                if self.word(j) in ("ensures", ";"):
                    ensures = self.word(j) == "ensures"
                if ensures and self.word(j) == "result" and self.word(j - 1) != ".":
                    self.postconditions[j] = decl
            # Include contracts, but never let a missing body absorb a later declaration.
            if last < body and close < len(self.tokens):
                for j in range(last + 1, close):
                    if self.tokens[j].text != "(" or j not in self.pairs:
                        continue
                    head = self.callee(j)
                    if self.is_name(head) and self.word(head - 1) not in (".", ":"):
                        self.callers[head] = decl

    def collect_variable(self, i: int, blocks: list[int]):
        kind, name = self.word(i), self.word(i + 1)
        type_ref = self.read_type(i + 3) if self.word(i + 2) == ":" else None
        equal = self.type_end(i + 3) + 1 if type_ref else i + 2
        ghost = bool(blocks and kind == "let" and self.word(i - 1) == "ghost")
        if ghost and self.word(equal) == "=":
            last = self.collect_ghost(equal)
        else:
            last = self.find(i + 2, (";", "}", "{", "let", *DECLARATIONS))
        start = self.start(i - 1 if ghost else i)
        decl = Symbol(self, self.tokens[i + 1], kind, start, self.end(last), type_ref, ghost=ghost)
        self.declarations[i + 1] = decl
        if blocks:
            # A partial initializer still includes the cursor at EOF or in an unfinished arm.
            start = self.block_end(last) if self.word(last) in ("{", "") else self.end(last)
            decl.scope = start, self.block_end(blocks[-1])
            if kind in ("let", "var") and self.word(i + 2) == "=" and self.word(last) == ";":
                decl.initializer = i + 3, last
            elif type_ref and kind in ("let", "var"):
                self.initializer_types[equal] = type_ref
            self.locals[name].append(decl)
        else:
            self.globals[name] = decl

    def collect_ghost(self, head: int) -> int:
        # Include whitespace at both ends for completion in an empty or unfinished expression.
        stop = self.pairs.get(head)
        if stop is None:
            stops = (";", "}", "ghost", "let", "assert", "invariant", "decreases", "return", *DECLARATIONS)
            stop = self.find(head + 1, stops)
            # An unfinished if or match can already have complete earlier arms.
            while self.word(stop) == "}" and self.pairs.get(stop, -1) > head:
                stop = self.find(stop + 1, stops)
        self.ghost_ranges.append((self.end(head), self.start(stop)))
        return stop

    def in_ghost(self, offset: int) -> bool:
        i = bisect_right(self.ghost_ranges, offset, key=lambda span: span[0]) - 1
        return i >= 0 and offset <= self.ghost_ranges[i][1]

    def local(self, name: str, offset: int) -> Symbol | None:
        return next((s for s in reversed(self.locals.get(name, ())) if s.visible(offset)), None)


@lru_cache(maxsize=64)
def parse(doc: Document) -> Module:
    return Module(doc)
