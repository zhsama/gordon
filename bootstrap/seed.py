"""Translate the trusted Gordan compiler sources to a single GNU C11 file."""

import re
import sys
from dataclasses import dataclass
from graphlib import TopologicalSorter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from gordan.lex import Token, error, tokens

TYPES = {"i64": "int64_t", "f64": "double", "bool": "bool", "str": "seed_str",
         "buf": "seed_buffer", "vec": "seed_vector", "vec32": "seed_vector32", "void": "void"}
BUILTINS = {
    "print", "println", "eprint", "eprintln", "exit", "panic", "assert",
    "argc", "arg", "read_file", "read_stdin", "write_file", "write_exe", "same_file",
    "buf", "vec", "vec32", "len", "text", "slice", "concat", "str_int", "parse_int",
    "f64_bits", "f64_from_bits", "to_f64", "to_i64", "sqrt",
}
PRECEDENCE = {
    op: level
    for level, group in enumerate(("||", "&&", "|", "^", "&", "== !=",
                                   "< <= > >=", "<< >>", "+ -", "* / %"), 1)
    for op in group.split()
}
ESCAPES = {b"n": b"\n", b"t": b"\t", b"r": b"\r", b"0": b"\0",
           b"\\": b"\\", b'"': b'"', b"'": b"'"}


def unescape(match: re.Match[bytes]) -> bytes:
    char = match[1]
    if char.startswith(b"x"):
        return bytes([int(char[1:], 16)])
    return ESCAPES[char]


def literal(token: Token) -> str:
    if token.kind == "number":
        n = int(token.text, 16 if token.text.startswith("0x") else 10)
        if n >= 1 << 64:
            raise ValueError("integer literal exceeds 64 bits")
        return f"((int64_t)UINT64_C({n}))"
    if token.kind in ("string", "char"):
        data = re.sub(rb"\\(x..|.)", unescape, token.text[1:-1].encode())
        if token.kind == "char":
            return f"((int64_t){data[0]})"
        escaped = "".join(f"\\x{byte:02x}" for byte in data)
        return f'SEED_STR("{escaped}")'
    return f"((bool){token.text})"


def ordered(args: list[str], body: str) -> str:
    # Each declaration is a separate full expression, including global reads.
    setup = " ".join(f"__auto_type t{i} = {arg};" for i, arg in enumerate(args))
    return f"({{ {setup} {body}; }})"


def binary(op: str, left: str, right: str) -> str:
    if op in ("||", "&&"):
        return f"((bool)({left} {op} {right}))"
    if op in ("+", "-", "*"):
        body = f"SEED_ARITH(t0, {op}, t1)"
    elif op in ("&", "|", "^"):
        body = f"(int64_t)((uint64_t)t0 {op} (uint64_t)t1)"
    elif op in ("<", "<=", ">", ">="):
        body = f"(bool)(t0 {op} t1)"
    else:
        body = {"==": "seed_eq(t0, t1)", "!=": "(bool)!seed_eq(t0, t1)",
                "/": "seed_quot(t0, t1)", "%": "seed_mod(t0, t1)",
                "<<": "seed_shl(t0, t1)", ">>": "seed_shr(t0, t1)"}[op]
    return ordered([left, right], body)


@dataclass
class Expr:
    code: str
    address: str | None = None


@dataclass
class Definition:
    ctype: str
    declarator: str
    body: str
    dependencies: set[str] | None = None


class Parser:
    def __init__(self, source: str):
        self.source = source
        self.stream = [t for t in tokens(source) if t.kind != "comment"]
        self.stream.append(Token("end", "", len(source), len(source)))
        self.pos = 0
        self.dependencies = None

    @property
    def word(self) -> str:
        return self.stream[self.pos].text

    def fail(self, message: str):
        raise error(self.source, self.stream[self.pos].start, message)

    def accept(self, word: str) -> bool:
        if self.word != word:
            return False
        self.pos += 1
        return True

    def expect(self, word: str):
        if not self.accept(word):
            self.fail(f"expected {word!r}")

    def name(self) -> str:
        if self.stream[self.pos].kind != "name":
            self.fail("expected identifier")
        self.pos += 1
        return self.stream[self.pos - 1].text

    def type(self) -> str:
        if self.word not in TYPES:
            self.fail("unsupported seed type")
        return TYPES[self.name()]

    def call(self, name: str) -> str:
        if self.dependencies is not None and name not in ("buf", "vec", "vec32"):
            self.fail("unsupported global initializer")
        args = []
        while not self.accept(")"):
            args.append(self.expression().code)
            if not self.accept(","):
                self.expect(")")
                break
        if len(args) > 6:
            self.fail("too many arguments")
        fn = ("seed_" if name in BUILTINS else "fn_") + name
        if len(args) < 2:
            return f"{fn}({''.join(args)})"
        params = ", ".join(f"t{i}" for i in range(len(args)))
        return ordered(args, f"{fn}({params})")

    def arm(self) -> str:
        self.expect("{")
        result = self.expression().code
        self.expect("}")
        return result

    def prefix(self) -> Expr:
        token = self.stream[self.pos]
        op = token.text
        if self.accept("("):
            expr = self.expression()
            self.expect(")")
            return expr
        if self.accept("if"):
            test = self.expression().code
            yes = self.arm()
            self.expect("else")
            no = self.prefix().code if self.word == "if" else self.arm()
            return Expr(f"SEED_CHOICE({test}, {yes}, {no})")
        if op in ("!", "~", "-"):
            self.pos += 1
            arg = self.expression(11).code
            if op == "!":
                return Expr(f"((bool)!({arg}))")
            if op == "-":
                return Expr(f"seed_neg({arg})")
            return Expr(f"((int64_t)(~(uint64_t)({arg})))")
        if token.kind in ("number", "char", "string") or op in ("true", "false"):
            self.pos += 1
            return Expr(literal(token))
        name = self.name()
        if self.accept("("):
            return Expr(self.call(name))
        if self.dependencies is not None:
            self.dependencies.add(name)
        return Expr(f"gd_{name}", f"&gd_{name}")

    def expression(self, minimum: int = 1) -> Expr:
        expr = self.prefix()
        while self.accept("["):
            index = self.expression().code
            self.expect("]")
            address = ordered([expr.code, index], "&t0.data[seed_index(t0.len, t1)]")
            expr = Expr(f"((int64_t)*{address})", address)
        while PRECEDENCE.get(self.word, 0) >= minimum:
            op = self.word
            self.pos += 1
            rhs = self.expression(PRECEDENCE[op] + 1)
            expr = Expr(binary(op, expr.code, rhs.code))
        return expr

    def block(self) -> str:
        self.expect("{")
        lines = ["{"]
        while not self.accept("}"):
            lines.append(self.statement())
        return "\n".join([*lines, "}"])

    def statement(self) -> str:
        kind = self.word
        if self.accept("arena"):
            # The seed keeps its bounded compiler inputs until process exit.
            return self.block()
        if kind in ("while", "if"):
            self.pos += 1
            test = self.expression().code
            code = f"{kind} ({test}) {self.block()}"
            if kind == "if" and self.accept("else"):
                code += " else " + (self.statement() if self.word == "if" else self.block())
            return code
        if self.accept("let") or self.accept("var"):
            name = self.name()
            if self.accept(":"):
                self.type()
            self.expect("=")
            # __auto_type introduces the name only after its initializer.
            code = f"__auto_type gd_{name} = {self.expression().code};"
        elif self.accept("return"):
            code = "return;" if self.word == ";" else f"return {self.expression().code};"
        elif self.accept("break") or self.accept("continue"):
            code = f"{kind};"
        else:
            lhs = self.expression()
            if self.accept("="):
                if lhs.address is None:
                    self.fail("invalid assignment target")
                rhs = self.expression().code
                code = f"{{ __auto_type dest = {lhs.address}; *dest = {rhs}; }}"
            else:
                code = f"(void)({lhs.code});"
        self.expect(";")
        return code

    def definition(self) -> tuple[str, Definition]:
        if self.accept("fn"):
            name = self.name()
            self.expect("(")
            params = []
            while not self.accept(")"):
                param = self.name()
                self.expect(":")
                params.append(f"{self.type()} gd_{param}")
                if not self.accept(","):
                    self.expect(")")
                    break
            if len(params) > 6:
                self.fail("too many parameters")
            result = self.type() if self.accept("->") else "void"
            if name == "main" and (params or result not in ("void", "int64_t")):
                self.fail("expected main() returning void or i64")
            decl = f"fn_{name}({', '.join(params) or 'void'})"
            return name, Definition(result, decl, self.block())
        if not (self.accept("var") or self.accept("const")):
            self.fail("expected fn, var or const in seed sources")
        name = self.name()
        self.expect(":")
        ctype = self.type()
        self.expect("=")
        self.dependencies = set()
        value = self.expression().code
        self.expect(";")
        dependencies, self.dependencies = self.dependencies, None
        return name, Definition(ctype, f"gd_{name}", f"gd_{name} = {value};", dependencies)


def translate(paths: list[str]) -> str:
    definitions = {}
    for path in paths:
        try:
            parser = Parser(Path(path).read_text(encoding="utf-8"))
            while parser.word:
                name, definition = parser.definition()
                if name in definitions:
                    parser.fail(f"duplicate definition of {name}")
                definitions[name] = definition
        except ValueError as exc:
            raise ValueError(f"{path}:{exc}") from exc

    if "main" not in definitions or definitions["main"].dependencies is not None:
        raise ValueError("seed requires fn main")
    lines = ['#include "seed.h"']
    initializers = TopologicalSorter()
    functions = []
    for name, definition in sorted(definitions.items()):
        decl = f"static {definition.ctype} {definition.declarator}"
        lines.append(decl + ";")
        if definition.dependencies is None:
            functions.append(f"{decl} {definition.body}")
        else:
            initializers.add(name, *sorted(definition.dependencies))
    lines.extend(functions)
    lines += ["int main(int argc, char **argv) {", "seed_init(argc, argv);"]
    for name in initializers.static_order():
        if name not in definitions or definitions[name].dependencies is None:
            raise ValueError(f"unknown global {name}")
        lines.append(definitions[name].body)
    if definitions["main"].ctype == "void":
        lines += ["fn_main();", "return 0;"]
    else:
        lines.append("return (int)(uint8_t)fn_main();")
    return "\n".join([*lines, "}"])


if __name__ == "__main__":
    try:
        print(translate(sys.argv[1:]))
    except (OSError, ValueError) as exc:
        sys.exit(f"seed: {exc}")
