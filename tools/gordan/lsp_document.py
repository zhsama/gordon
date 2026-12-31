"""Immutable editor snapshots and conversions between LSP and compiler positions."""

import os
import re
from bisect import bisect_right
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from urllib.parse import unquote, urlsplit


def file_path(uri: str) -> Path:
    if not isinstance(uri, str):
        raise TypeError("Expected a file URI")
    parts = urlsplit(uri)
    if parts.scheme != "file" or parts.netloc not in ("", "localhost") or not parts.path.startswith("/"):
        raise ValueError("Expected a local file URI")
    path = unquote(parts.path, errors="strict")
    # A drive URI starts with /C:/ or /c%3A/. The leading slash is not part of the Windows path.
    if os.name == "nt" and re.match(r"/[A-Za-z]:/", path):
        path = path[1:]
    return Path(path).resolve()


@dataclass(frozen=True)
class Document:
    uri: str
    text: str
    version: int | None = None

    def __post_init__(self):
        if not isinstance(self.text, str):
            raise TypeError("Expected document text")
        self.text.encode("utf-8")

    @cached_property
    def lines(self) -> list[int]:
        return [0, *(match.end() for match in re.finditer(r"\r\n?|\n", self.text))]

    def line_text(self, line: int) -> str:
        end = self.lines[line + 1] if line + 1 < len(self.lines) else len(self.text)
        return self.text[self.lines[line]:end].rstrip("\r\n")

    def offset(self, position: dict) -> int:
        line, column = position["line"], position["character"]
        if any(type(n) is not int or n < 0 for n in (line, column)):
            raise ValueError("Invalid document position")
        if line >= len(self.lines):
            return len(self.text)
        encoded = self.line_text(line).encode("utf-16-le")
        # Strict decoding rejects edits splitting a surrogate pair.
        return self.lines[line] + len(encoded[:column * 2].decode("utf-16-le"))

    def offsets(self, span: dict) -> tuple[int, int]:
        start, end = self.offset(span["start"]), self.offset(span["end"])
        if start > end:
            raise ValueError("Reversed document range")
        return start, end

    def line_column(self, offset: int, *, column_from: int = 0) -> tuple[int, int]:
        """Measure the UTF-16 column from an earlier offset on the same line, or from line start."""
        line = bisect_right(self.lines, offset) - 1
        prefix = self.text[max(self.lines[line], column_from):offset].rstrip("\r\n")
        return line, len(prefix.encode("utf-16-le")) // 2

    def position(self, offset: int) -> dict:
        line, column = self.line_column(offset)
        return {"line": line, "character": column}

    def span(self, start: int, end: int) -> dict:
        return {"start": self.position(start), "end": self.position(end)}

    def compiler_span(self, line: int, column: int) -> dict:
        # The compiler counts UTF-8 bytes from 1, even within a multibyte token.
        if line > len(self.lines):
            return self.span(len(self.text), len(self.text))
        row = max(0, line - 1)
        text = self.line_text(row)
        prefix = text.encode("utf-8")[:max(0, column - 1)].decode("utf-8", "ignore")
        start = self.lines[row] + len(prefix)
        name = re.match(r"[a-zA-Z_][a-zA-Z_0-9]*", text[len(prefix):])
        end = start + (len(name[0]) if name else int(len(prefix) < len(text)))
        return self.span(start, end)

    def changed(self, changes: list, version: int) -> "Document":
        if not isinstance(changes, list) or not changes:
            raise ValueError("Expected a non-empty change list")
        doc = self
        for change in changes:
            text = change["text"]
            if "range" in change:
                start, end = doc.offsets(change["range"])
                text = doc.text[:start] + text + doc.text[end:]
            doc = Document(self.uri, text, version)
        return doc
