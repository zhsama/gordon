"""Bounded views of SMT arrays. No reference can mutate another live binding."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Literal

from .solver import ELEMENT_BITS, SORT, Solver, integer


def size_limit(kind: str) -> int:
    # Reserve the length word, 16-byte rounding, block header and page rounding
    # from runtime/arena.s even when this allocation might fit the current block.
    max_bytes = (((1 << 63) - 1 - 32 - 4095) & -16) - 8
    return max_bytes // (ELEMENT_BITS[kind] // 8)


def size_check(kind: str, length: str) -> str:
    return f"(bvule {length} {integer(size_limit(kind))})"


@dataclass(frozen=True)
class Write:
    source: Sequence
    index: str
    value: str


@dataclass(frozen=True)
class Join:
    left: Sequence
    right: Sequence
    guard: str


@dataclass(frozen=True)
class Sequence:
    kind: str
    length: str
    data: str
    access: Literal["shared", "borrowed", "fresh"] = "shared"
    known_size: int | None = None
    # The SSA data symbol identifies the value. Never compare histories recursively.
    origin: Write | Join | Literal["zero"] | None = field(default=None, compare=False, repr=False)

    @classmethod
    def zeroed(cls, solver: Solver, kind: str, length: str):
        if not solver.depth:
            size = solver.word_literals.get(length, 0)
            if size <= 64:
                solver.literal_width = max(solver.literal_width, size)
        zero = "#x" + "0" * (ELEMENT_BITS[kind] // 4)
        data = solver.define(kind, f"((as const {SORT[kind]}) {zero})")
        return cls(kind, length, data, "shared" if kind == "str" else "fresh", origin="zero")

    @classmethod
    def literal(cls, solver: Solver, data: bytes):
        seq = cls.zeroed(solver, "str", solver.define("i64", integer(len(data))))
        for index, byte in enumerate(data):
            if byte:
                term = f"(store {seq.data} {integer(index)} #x{byte:02x})"
                seq = replace(seq, data=solver.define("str", term))
        return replace(seq, known_size=len(data))

    @property
    def element_type(self):
        return "f64" if self.kind == "vecf" else "i64"

    def read(self, solver: Solver, index: str) -> str:
        term = f"(select {self.data} {index})"
        bits = ELEMENT_BITS[self.kind]
        if bits < 64:
            term = f"((_ zero_extend {64 - bits}) {term})"
        return solver.define(self.element_type, term)

    def write(self, solver: Solver, index: str, value: str):
        bits = ELEMENT_BITS[self.kind]
        if bits < 64:
            value = f"((_ extract {bits - 1} 0) {value})"
        term = f"(store {self.data} {index} {value})"
        return replace(self, data=solver.define(self.kind, term), origin=Write(self, index, value))

    def snapshot(self, solver: Solver, start: str, stop: str, known_size=None):
        length = solver.define("i64", f"(bvsub {stop} {start})")
        read = f"(select {self.data} (bvadd pos {start}))"
        return self._string(solver, length, read, known_size)

    def concat(self, solver: Solver, other: "Sequence"):
        length = solver.define("i64", f"(bvadd {self.length} {other.length})")
        read = (f"(ite (bvult pos {self.length}) (select {self.data} pos) "
                f"(select {other.data} (bvsub pos {self.length})))")
        size = None
        if self.known_size is not None and other.known_size is not None:
            size = self.known_size + other.known_size
        return self._string(solver, length, read, size)

    @classmethod
    def _string(cls, solver: Solver, length: str, read: str, known_size: int | None):
        # A new immutable snapshot has its own zero padding. Aliasing the
        # original data term would expose bytes past a shortened prefix.
        term = f"(lambda ((pos {SORT['i64']})) (ite (bvult pos {length}) {read} #x00))"
        return cls("str", length, solver.define("str", term), known_size=known_size)

    def equal(self, solver: Solver, other: "Sequence") -> tuple[str, str]:
        same_length = f"(= {self.length} {other.length})"
        # A known short string admits exact bytewise comparison. This avoids
        # asking Z3 for extensionality of a lambda array against a literal.
        size = self.known_size if self.known_size is not None else other.known_size
        if size is not None and 0 <= size <= 128:
            if not solver.depth:
                solver.comparison_width = max(size, solver.comparison_width)
            checks = [same_length]
            for idx in range(size):
                a = f"(select {self.data} {integer(idx)})"
                b = f"(select {other.data} {integer(idx)})"
                checks.append(f"(= {a} {b})")
            return f"(and {' '.join(checks)})", "true"
        if solver.depth:
            # A conditional string can differ at a different byte for each
            # bound index. A single free mismatch witness would exclude inputs.
            same = f"(= (select {self.data} pos) (select {other.data} pos))"
            visible = f"(forall ((pos {SORT['i64']})) (=> (bvult pos {self.length}) {same}))"
            return f"(and {same_length} {visible})", "true"
        # Every concrete string has a representation with zero padding. If two
        # equal-length arrays differ, require a witness within the visible bytes.
        # Thus differences in arbitrary symbolic padding cannot decide equality.
        same_data = f"(= {self.data} {other.data})"
        i = solver.fresh("i64")
        mismatch = f"(distinct (select {self.data} {i}) (select {other.data} {i}))"
        witness = (f"(=> (and {same_length} (not {same_data})) "
                   f"(and (bvult {i} {self.length}) {mismatch}))")
        return f"(and {same_length} {same_data})", witness
