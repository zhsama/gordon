"""Lossless Gordon tokens for the formatter, documentation tools and LSP."""

import math
import re
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Token:
    """Offsets are half-open Python character indices into the original text."""

    kind: str
    text: str
    start: int
    end: int


def error(text: str, offset: int, message: str) -> ValueError:
    """Use the compiler's one-based UTF-8 byte columns for diagnostics only."""
    prefix = text[:offset].replace("\r\n", "\n").replace("\r", "\n")
    line = prefix.count("\n") + 1
    column = len(prefix.rpartition("\n")[2].encode("utf-8")) + 1
    return ValueError(f"{line}:{column}: error: {message}")


FITS_PREDICATES = ("add_fits", "sub_fits", "mul_fits")
CHECKED_ARITHMETIC = ("checked_add", "checked_sub", "checked_mul")
BIT_COUNTS = ("count_ones", "leading_zeros", "trailing_zeros")
BIT_REVERSALS = ("swap_bytes", "reverse_bits")
ROTATIONS = ("rotl", "rotr")
DECLARATIONS = ("extern", "pure", "fn", "struct", "enum", "const", "var")
# The compiler compares the decoded byte, but source tools retain literal spelling.
C_ABI = ('"C"', r'"\x43"')
EXTERN_PARAMS = ("i64", "u64", "f64", "str", "buf", "vec", "vecf", "vec32")
EXTERN_RESULTS = ("i64", "u64", "f64", "void")

IDENTIFIER = r"[a-zA-Z_][a-zA-Z_0-9]*"
QUALIFIED = rf"{IDENTIFIER}(?:::{IDENTIFIER})*"
_DECIMAL = r"[0-9]+(?:_[0-9]+)*"
_EXPONENT = rf"[eE][+-]?{_DECIMAL}"
_FLOAT = rf"{_DECIMAL}(?:\.{_DECIMAL}(?:{_EXPONENT})?|{_EXPONENT})"
_INTEGER = rf"(?:0x[0-9a-fA-F]+(?:_[0-9a-fA-F]+)*|{_DECIMAL})(?:u64)?"
_INVALID_SUFFIX = r"(?:[eE][+-]?|[a-zA-Z_0-9]|\.(?!\.))[a-zA-Z_0-9]*"
_TOKEN = re.compile(
    r"(?P<space>[ \t\n\r]+)"
    r"|(?P<comment>//[^\r\n]*)"
    rf"|(?P<name>{QUALIFIED})"
    rf"|(?:(?P<float>{_FLOAT})|(?P<number>{_INTEGER}))(?P<invalid_suffix>{_INVALID_SUFFIX})?"
    r"|(?P<invalid_float>\.[0-9][a-zA-Z_0-9]*)"
    r"|(?P<quote>['\"])"
    r"|(?P<symbol>->|=>|\.\.|&&|\|\||==|!=|<=|>=|<<|>>|[(){}\[\].,:;=+*/%~!<>&|^-])"
)
_HEX_BYTE = re.compile(r"[0-9a-fA-F]{2}")


def _literal_end(text: str, start: int, kind: str) -> int:
    quote = text[start]
    pos = start + 1
    while pos < len(text) and text[pos] not in "\r\n":
        if text[pos] == quote:
            if kind == "char" and pos == start + 1:
                raise error(text, start, "empty character literal")
            return pos + 1
        if kind == "char" and (pos > start + 1 or not text[pos].isascii()):
            raise error(text, start, "character literal must contain exactly one byte")
        if text[pos] == "\\":
            pos += 1
            if pos == len(text) or text[pos] in "\r\n":
                break
            if text[pos] == "x":
                if not _HEX_BYTE.match(text, pos + 1):
                    raise error(text, pos - 1, "expected two hexadecimal digits after \\x")
                pos += 2
            elif text[pos] not in "ntr0\\\"'":
                raise error(text, pos - 1, "unknown escape sequence")
        pos += 1
    raise error(text, start, f"unterminated {kind} literal")


def _integer_error(digits: str, unsigned: bool) -> str | None:
    # Compare significant digits without imposing Python's decimal conversion limit.
    digits = digits.replace("_", "")
    if digits.startswith("0x"):
        if len(digits[2:].lstrip("0")) > 16:
            return "hexadecimal literal exceeds 64 bits"
    else:
        digits = digits.lstrip("0")
        # The parser decides whether the magnitude 2**63 follows a unary minus.
        limit = "18446744073709551615" if unsigned else "9223372036854775808"
        if (len(digits), digits) > (len(limit), limit):
            return "decimal literal exceeds u64 range" if unsigned else "decimal literal exceeds i64 range"
    return None


def tokens(text: str, *, recover_numbers: bool = False) -> list[Token]:
    """Return spelling-preserving tokens, including comments, without whitespace or EOF."""
    result = []
    match_token = _TOKEN.match
    size = len(text)
    pos = 0
    while pos < size:
        match = match_token(text, pos)
        if not match:
            raise error(text, pos, f"unexpected character {text[pos]!r}")
        kind = match.lastgroup
        end = match.end()
        if kind == "space":
            pos = end
            continue
        problem = None
        if kind == "quote":
            kind = "string" if text[pos] == '"' else "char"
            end = _literal_end(text, pos, kind)
        word = text[pos:end]
        if kind == "float":
            # Without a positive exponent, overflow requires at least 309 digits.
            if len(word) >= 309 or ("-" not in word and ("e" in word or "E" in word)):
                if not math.isfinite(float(word)):
                    problem = "decimal literal exceeds f64 range"
        elif kind == "number" and len(word) > 18:
            # Up to 18 decimal digits or 0x plus 16 hex digits always fit.
            unsigned = word.endswith("u64")
            problem = _integer_error(word[:-3] if unsigned else word, unsigned)
        elif kind == "invalid_suffix":
            suffix = match.start(kind)
            integer = match.start("number") >= 0 and (
                text[suffix] not in ".eE" or text.endswith("u64", pos, suffix)
            )
            problem = "invalid integer literal" if integer else "invalid floating-point literal"
        elif kind == "invalid_float":
            problem = "invalid floating-point literal"
        if problem:
            if not recover_numbers:
                raise error(text, pos, problem)
            # Keep an unfinished suffix or exponent in one token for signature help.
            kind = "invalid_number"
        result.append(Token(kind, word, pos, end))
        pos = end
    return result


def matching(text: str, stream: list[Token]) -> dict[int, int]:
    """Map opening token indices to their closers, rejecting unbalanced input."""
    pairs = {"(": ")", "[": "]", "{": "}"}
    stack = []
    result = {}
    for index, token in enumerate(stream):
        if token.text in pairs:
            stack.append(index)
        elif token.text in (")", "]", "}"):
            if not stack or pairs[stream[stack[-1]].text] != token.text:
                raise error(text, token.start, f"unmatched {token.text!r}")
            result[stack.pop()] = index
    if stack:
        token = stream[stack[-1]]
        raise error(text, token.start, f"unclosed {token.text!r}")
    return result


def skip_comments(stream: list[Token], i: int) -> int:
    while i < len(stream) and stream[i].kind == "comment":
        i += 1
    return i


@dataclass(frozen=True, slots=True)
class Import:
    """Token indices, with end immediately after the terminating semicolon."""

    start: int
    target: int
    alias: int | None
    end: int

    def name(self, stream: list[Token]) -> str:
        if self.alias is not None:
            return stream[self.alias].text
        return stream[self.target].text.rsplit("::", 1)[-1]


def import_prefix(text: str, stream: list[Token], *, tolerant: bool = False) -> list[Import]:
    """Keep complete declarations while an editor is still typing the next one."""
    def invalid(index, message):
        offset = stream[index].start if index < len(stream) else len(text)
        return error(text, offset, message)

    def declaration(start):
        target = skip_comments(stream, start + 1)
        if target == len(stream) or stream[target].kind != "name" or "::" not in stream[target].text:
            raise invalid(target, "expected a qualified name after use")
        i = skip_comments(stream, target + 1)
        alias = None
        if i < len(stream) and stream[i].text == "as":
            alias = skip_comments(stream, i + 1)
            if alias == len(stream) or stream[alias].kind != "name" or "::" in stream[alias].text:
                raise invalid(alias, "expected an unqualified alias after as")
            i = skip_comments(stream, alias + 1)
        if i == len(stream) or stream[i].text != ";":
            raise invalid(i, "expected ';' after use declaration")
        return Import(start, target, alias, i + 1)

    imports = []
    start = skip_comments(stream, 0)
    while start < len(stream) and stream[start].text == "use":
        try:
            item = declaration(start)
        except ValueError:
            if tolerant:
                break
            raise
        imports.append(item)
        start = skip_comments(stream, item.end)
    return imports


@dataclass(frozen=True, slots=True)
class Conditional:
    """Token indices of the first '{', the alternative ('{' or 'if') and the final '}'."""

    yes: int
    no: int
    end: int


@dataclass(frozen=True, slots=True)
class Match:
    """Indices of the outer '{', each '{' after '=>', and the final '}'."""

    body: int
    arms: tuple[int, ...]
    end: int


def conditionals(stream: list[Token], pairs: dict[int, int]) -> dict[int, Conditional | Match]:
    """Index complete if and match expressions, leaving ordinary statement blocks alone."""
    result = {}
    ends = set()

    def value_arm(i):
        if i not in pairs or stream[i].text != "{":
            return False
        # A nonempty statement block ends with ';' or another statement block.
        last = pairs[i] - 1
        while stream[last].kind == "comment":
            last -= 1
        return last > i and (stream[last].text not in {";", "}"} or last in ends)

    def match_value(body):
        arms = []
        i = skip_comments(stream, body + 1)
        while i < pairs[body]:
            if stream[i].kind != "name":
                return None
            i = skip_comments(stream, i + 1)
            if stream[i].text == "(" and i in pairs:
                i = skip_comments(stream, pairs[i] + 1)
            if stream[i].text != "=>":
                return None
            arm = skip_comments(stream, i + 1)
            if not value_arm(arm):
                return None
            arms.append(arm)
            i = skip_comments(stream, pairs[arm] + 1)
            if stream[i].text == ",":
                i = skip_comments(stream, i + 1)
        return Match(body, tuple(arms), pairs[body]) if arms else None

    def if_value(yes):
        if not value_arm(yes):
            return None
        other = skip_comments(stream, pairs[yes] + 1)
        if other >= len(stream) or stream[other].text != "else":
            return None
        no = skip_comments(stream, other + 1)
        if isinstance(result.get(no), Conditional):
            end = result[no].end
        elif value_arm(no):
            end = pairs[no]
        else:
            return None
        return Conditional(yes, no, end)

    # Right to left so nested subjects, value arms and else-if tails are already indexed.
    for i in reversed(range(len(stream))):
        if stream[i].text not in {"if", "match"}:
            continue
        start = body = skip_comments(stream, i + 1)
        while body < len(stream):
            word = stream[body].text
            if body in result:
                body = result[body].end
            elif word in {"(", "["}:
                if body not in pairs:
                    break
                body = pairs[body]
            elif word in {"if", "match", "{", "}", ";", ")", "]", ","}:
                break
            body += 1
        if body == start or body not in pairs or stream[body].text != "{":
            continue
        choice = if_value(body) if stream[i].text == "if" else match_value(body)
        if choice is not None:
            result[i] = choice
            ends.add(choice.end)
    return result
