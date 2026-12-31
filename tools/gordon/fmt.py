"""Deterministic, whitespace-only formatting for Gordon source files."""

import argparse
import sys
from pathlib import Path

from . import project
from .artifacts import staged
from .lex import Match, Token, conditionals, error, import_prefix, matching, skip_comments, tokens

_WIDTH = 100
_CONTRACTS = {"requires", "ensures", "invariant", "decreases", "modifies"}
_BEFORE_EXPRESSION = _CONTRACTS | {"if", "while", "return", "match", "in"}


def _space(previous: Token, unary: bool, word: str) -> bool:
    left = previous.text
    if left in {".", ".."}:
        return word in {".", ".."}
    if word in {")", "]", ",", ";", ":", ".", ".."} or left in {"(", "["}:
        return False
    if unary:
        # Don't combine separate symbols into an arrow or comparison.
        return left + word in {"->", "!="}
    if word in {"(", "["} and left not in _BEFORE_EXPRESSION:
        return previous.kind == "symbol" and left not in {")", "]", "}"}
    return not (left == "{" and word == "}")


def _inline(stream: list[Token]) -> tuple[list[str], list[int]]:
    """Compute horizontal spacing and prefix sums for constant-time group widths."""
    parts = []
    widths = [0]
    previous = None
    unary = False
    for token in stream:
        word = token.text
        if token.kind == "comment":
            parts.append("  " + word)
        else:
            space = previous and _space(previous, unary, word)
            parts.append((" " if space else "") + word)
            unary = word in {"!", "~"} or word == "-" and (
                previous is None or previous.text in _BEFORE_EXPRESSION
                or previous.kind == "symbol" and previous.text not in {")", "]", "}"}
            )
            previous = token
        # A line comment or match expression forces every enclosing group to break.
        multiline = token.kind == "comment" or word == "match"
        widths.append(widths[-1] + (_WIDTH + 1 if multiline else len(parts[-1])))
    return parts, widths


class _Lines:
    def __init__(self):
        self.indent = 0
        self.width = 0
        self.line = []
        self.lines = []

    def add(self, part: str) -> None:
        if not self.line:
            part = "    " * self.indent + part.lstrip(" ")
        self.line.append(part)
        self.width += len(part)

    def finish(self, blank: bool = False) -> None:
        if self.line:
            self.lines.append("".join(self.line))
            self.line.clear()
            self.width = 0
        if blank and self.lines and self.lines[-1]:
            self.lines.append("")


def _render(text: str, stream: list[Token]) -> str:
    imports = import_prefix(text, stream, tolerant=True)
    import_end = imports[-1].end if imports else 0
    pairs = matching(text, stream)
    choices = conditionals(stream, pairs)
    value_ends = set()
    match_arms = set()
    split_arms = {}
    parts, widths = _inline(stream)
    out = _Lines()
    multiline = []
    contract = False
    type_body = False
    pending = None
    end = 0
    for i, token in enumerate(stream):
        word = token.text
        comment = token.kind == "comment"
        gap = text[end:token.start].replace("\r\n", "\n").replace("\r", "\n")
        end = token.end

        # Delay statement breaks so a trailing comment stays on its original line.
        if comment and out.line and "\n" not in gap:
            out.add(parts[i])
            out.finish()
            continue
        joins = word in {";", ","}
        if word == "else":
            after = skip_comments(stream, i + 1)
            joins = after == len(stream) or stream[after].text != "=>"
        if pending and not (pending == "}" and joins):
            separate = out.indent == 0 and i >= import_end and (
                pending in {"}", "use"}
                or pending == ";" and (word in {"extern", "pure", "fn", "struct", "enum"} or comment)
            )
            out.finish(blank=separate)
        pending = None
        if not out.line and gap.count("\n") >= 2 and i and word not in {"}", ")", "]"}:
            previous = stream[i - 1]
            if previous.kind == "comment" or previous.text in {";", "}"}:
                out.finish(blank=True)
        if comment:
            out.finish()
            out.add(parts[i])
            out.finish()
            continue

        if word == "ghost":
            after = skip_comments(stream, i + 1)
            clause = after < len(stream) and stream[after].text in _CONTRACTS
        else:
            clause = word in _CONTRACTS and (not i or stream[i - 1].text != "ghost")
        if clause:
            out.finish()
            if not contract:
                out.indent += 1
                contract = True
        elif word == "{" and contract and i not in split_arms and i not in match_arms:
            out.finish()
            out.indent -= 1
            contract = False
        if word in {"struct", "enum"}:
            type_body = True
        if word in {")", "]", "}"} and multiline.pop():
            out.finish()
            out.indent -= 1

        out.add(parts[i])
        if i in choices:
            choice = choices[i]
            value_ends.add(choice.end)
            if isinstance(choice, Match):
                split_arms[choice.body] = True
                match_arms.update(choice.arms)
                continue
            # Keep all arms of an else-if chain in the same layout.
            value_ends.add(pairs[choice.yes])
            last = choice.end
            if last + 1 < len(stream) and stream[last + 1].text in {";", ","}:
                last += 1
            width = out.width + widths[last + 1] - widths[i + 1]
            split_arms[choice.yes] = split_arms[choice.no] = split_arms.get(i, width > _WIDTH)
        elif i in pairs:
            close = pairs[i]
            block = word == "{" and not type_body and i not in match_arms
            if word == "{":
                type_body = False
            last = close
            if i in match_arms and close + 1 < len(stream) and stream[close + 1].text == ",":
                last += 1
            elif (word == "(" and close + 2 < len(stream) and stream[close + 1].text == "->"
                  and stream[close + 2].kind == "name"):
                # Break a long signature at its parameters before splitting a nested return type.
                last = close + 2
                if last + 1 < len(stream) and stream[last + 1].text == "[":
                    last = pairs[last + 1]
            width = out.width + widths[last + 1] - widths[i + 1]
            split = close > i + 1 and split_arms.get(i, block or width > _WIDTH)
            multiline.append(split)
            if split:
                pending = word
                out.indent += 1
        elif (word == ";" or word == "}" and i not in value_ends
              or word == "," and multiline and multiline[-1]):
            pending = "use" if i + 1 == import_end else word
    out.finish()
    return "\n".join(out.lines) + ("\n" if out.lines else "")


def format_source(text: str) -> str:
    """Format a buffer, raising ValueError on invalid tokens or unbalanced delimiters."""
    original = tokens(text)
    formatted = _render(text, original)
    # Never offer a destructive edit if a spacing rule changed token boundaries.
    check = tokens(formatted)
    if len(original) != len(check) or any(
        a.kind != b.kind or a.text != b.text for a, b in zip(original, check)
    ):
        raise ValueError("formatting would change source tokens")
    return formatted


def source_paths(paths: list[str], *, include_suites: bool = False) -> list[Path]:
    """Select only files owned by the requested package, never its dependencies."""
    files = []
    for name in paths or ["."]:
        path = Path(name)
        if path.is_file():
            files.extend(project.sources(path))
        else:
            root = project.find_root(path)
            files.extend(project.read_package(root).files)
            if include_suites:
                for directory in ("tests", "benches"):
                    files.extend(project.source_files(root / directory))
    return list(dict.fromkeys(files))


def read_source(path: Path | None) -> str:
    """Keep CRLF visible to --check and reject invalid UTF-8 before any edits."""
    if path is None and not hasattr(sys.stdin, "buffer"):
        return sys.stdin.read()
    data = path.read_bytes() if path else sys.stdin.buffer.read()
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        prefix = data[:exc.start].decode("utf-8")
        raise error(prefix, len(prefix), "invalid UTF-8") from exc


def argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="gordon fmt", description="Format Gordon source in place.",
                                     allow_abbrev=False)
    parser.add_argument("--check", action="store_true", help="list unformatted paths and exit 1 without writing")
    parser.add_argument("--stdin", action="store_true", help="read stdin and write stdout")
    parser.add_argument("paths", nargs="*", help=".gd files or packages (default: current package), or - for stdin")
    return parser


def main(argv: list[str]) -> int:
    parser = argument_parser()
    args = parser.parse_args(argv)
    if (args.stdin and args.paths) or ("-" in args.paths and args.paths != ["-"]):
        parser.error("stdin cannot be combined with paths")

    try:
        paths = [None] if args.stdin or args.paths == ["-"] else source_paths(args.paths, include_suites=True)
        changes = {}
        for path in paths:
            try:
                source = read_source(path)
                formatted = format_source(source)
            except ValueError as exc:
                print(f"{path or '<stdin>'}:{exc}", file=sys.stderr)
                return 1
            if path is None and not args.check:
                sys.stdout.write(formatted)
            elif source != formatted:
                changes[path] = formatted
        if args.check:
            for path in changes:
                print(path or "<stdin>")
            return int(bool(changes))
        for path, formatted in changes.items():
            with staged(path) as output:
                output.write_bytes(formatted.encode("utf-8"))
                output.chmod(path.stat().st_mode & 0o777)
    except (OSError, ValueError) as exc:
        print(f"gordon fmt: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
