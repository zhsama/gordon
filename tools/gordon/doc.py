"""Generate Markdown from top-level declarations without executing a package."""

import argparse
import sys
from pathlib import Path

from .artifacts import staged
from .fmt import format_source, read_source, source_paths
from .lex import (C_ABI, DECLARATIONS, EXTERN_PARAMS, EXTERN_RESULTS, Token, conditionals, error,
                  import_prefix, matching, skip_comments, tokens)

_TYPES = {"struct", "enum"}


def _description(text: str, stream: list[Token], index: int) -> str:
    """Only attach consecutive, standalone /// lines directly above a declaration."""
    lines = []
    while index > 0:
        token = stream[index - 1]
        if not token.text.startswith("///"):
            break
        if text[token.end:stream[index].start].count("\n") != 1:
            break
        if index > 1 and "\n" not in text[stream[index - 2].end:token.start]:
            break
        lines.append(token.text[3:].removeprefix(" "))
        index -= 1
    return "\n".join(reversed(lines)).strip("\n")


def _member_docs(text: str, stream: list[Token], pairs: dict[int, int], opening: int) -> str:
    items = []
    i = opening + 1
    first = True
    while i < pairs[opening]:
        token = stream[i]
        if first and token.kind == "name":
            description = _description(text, stream, i)
            if description:
                body = description.replace("\n", "\n  ")
                items.append(f"- `{token.text}` — {body}")
        if token.kind != "comment":
            first = token.text == ","
        # Commas inside type arguments and variant payloads do not start new members.
        i = pairs.get(i, i) + 1
    return "\n".join(items)


def _extern(text: str, stream: list[Token], i: int) -> tuple[str, int]:
    """Read through the terminating semicolon without consuming a following declaration."""
    def take(*words: str) -> str:
        nonlocal i
        token = stream[i] if i < len(stream) else Token("eof", "", len(text), len(text))
        if words:
            if token.text not in words:
                raise error(text, token.start, f"expected {' or '.join(words)} in extern declaration")
        elif token.kind != "name" or "::" in token.text:
            raise error(text, token.start, "expected an unqualified name in extern declaration")
        i = skip_comments(stream, i + 1)
        return token.text

    take(*C_ABI)
    take("fn")
    name = take()
    take("(")
    while i < len(stream) and stream[i].text != ")":
        take()
        take(":")
        take(*EXTERN_PARAMS)
        if i == len(stream) or stream[i].text != ",":
            break
        take(",")
    take(")")
    if i < len(stream) and stream[i].text == "->":
        take("->")
        take(*EXTERN_RESULTS)
    end = i + 1
    take(";")
    return name, end


def _signature(header: list[Token], aliases: dict[str, str]) -> str:
    words = [token.text for token in header if token.kind != "comment"]
    # Only fields can share a name with an import, including across line comments.
    for i in range(1, len(words)):
        if words[i - 1] == "." or (i + 1 < len(words) and words[i + 1] == ":"):
            continue
        words[i] = aliases.get(words[i], words[i])
    return format_source(" ".join(words))


def sections(text: str) -> list[str]:
    """Extract API sections in source order, omitting implementation blocks."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    stream = tokens(text)
    pairs = matching(text, stream)
    choices = conditionals(stream, pairs)
    aliases = {}
    i = 0
    for item in import_prefix(text, stream):
        alias = item.name(stream)
        if alias in aliases:
            raise error(text, stream[item.alias or item.target].start, f"duplicate import name: {alias}")
        aliases[alias] = stream[item.target].text
        i = item.end
    result = []
    i = skip_comments(stream, i)
    while i < len(stream):
        declaration = stream[i]
        if declaration.text not in DECLARATIONS:
            raise error(text, declaration.start, "expected a top-level declaration")
        start = i
        i = skip_comments(stream, i + 1)
        if declaration.text == "pure":
            if i == len(stream) or stream[i].text != "fn":
                offset = stream[i].start if i < len(stream) else len(text)
                raise error(text, offset, "expected fn after pure")
            declaration = stream[i]
            i = skip_comments(stream, i + 1)
        if declaration.text == "extern":
            name, end = _extern(text, stream, i)
        else:
            if i == len(stream) or stream[i].kind != "name":
                raise error(text, declaration.end, "expected a declaration name")
            name = stream[i].text
            terminator = ";" if declaration.text in {"const", "var"} else "{"
            while i < len(stream) and stream[i].text != terminator:
                if stream[i].text in DECLARATIONS or stream[i].text == "{":
                    break
                i = (choices[i].end if i in choices else pairs.get(i, i)) + 1
            if i == len(stream) or stream[i].text != terminator:
                raise error(text, declaration.start, f"expected {terminator!r} in {name}")
            end = pairs[i] + 1 if terminator == "{" else i + 1

        header = stream[start:i if declaration.text == "fn" else end]
        signature = _signature(header, aliases)
        parts = [f"## `{name}`", _description(text, stream, start), f"```gordon\n{signature}```"]
        if declaration.text in _TYPES:
            parts.append(_member_docs(text, stream, pairs, i))
        result.append("\n\n".join(part for part in parts if part))
        i = skip_comments(stream, end)
    return result


def argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="gordon doc", description="Generate Markdown API documentation.",
                                     allow_abbrev=False)
    parser.add_argument("-o", "--output", type=Path, help="write a Markdown file (default: stdout)")
    parser.add_argument("paths", nargs="*", help=".gd files or packages (default: current package), or - for stdin")
    return parser


def main(argv: list[str]) -> int:
    parser = argument_parser()
    args = parser.parse_args(argv)
    if "-" in args.paths and args.paths != ["-"]:
        parser.error("stdin cannot be combined with paths")

    try:
        paths = [None] if args.paths == ["-"] else source_paths(args.paths)
        parts = ["# Gordon API"]
        for path in paths:
            try:
                parts.extend(sections(read_source(path)))
            except ValueError as exc:
                print(f"{path or '<stdin>'}:{exc}", file=sys.stderr)
                return 1
        markdown = "\n\n".join(parts) + "\n"
        if args.output is None or args.output == Path("-"):
            sys.stdout.write(markdown)
        else:
            if args.output.resolve() in paths:
                raise ValueError(f"refusing to overwrite a source file: {args.output}")
            with staged(args.output) as output:
                output.write_bytes(markdown.encode("utf-8"))
    except (OSError, ValueError) as exc:
        print(f"gordon doc: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
