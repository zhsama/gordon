"""Finite immutable products and tagged sums, encoded with scalar SMT terms."""

from dataclasses import dataclass, replace

from .sequences import Join, Sequence, size_check
from .solver import ELEMENT_BITS, SCALAR_TYPES, Solver, integer


@dataclass(frozen=True)
class Record:
    kind: str
    fields: dict


@dataclass(frozen=True)
class Choice:
    kind: str
    tag: str
    payloads: dict[str, tuple]


@dataclass
class State:
    path: str
    env: dict[str, str | Sequence | Record | Choice]


class Types:
    MAX_WIDTH = 4096

    def __init__(self, ir):
        self.records = {d["name"]: {f["name"]: f["type"] for f in d["fields"]}
                        for d in ir.get("structs", ())}
        self.choices = {d["name"]: {v["name"]: (i, v["payload"])
                                    for i, v in enumerate(d["variants"])}
                        for d in ir.get("enums", ())}
        self.widths = {}

    def supports(self, kind):
        if kind in self.records:
            fields = self.records[kind].values()
            # Top-level records can own direct array fields. Their contents
            # remain visible to the same exclusivity checks as bare arrays.
            if all(t in SCALAR_TYPES or t in ELEMENT_BITS for t in fields):
                return len(fields) + 1 <= self.MAX_WIDTH
        return kind in ELEMENT_BITS or self.immutable(kind)

    def immutable(self, kind):
        return self._width(kind, set()) <= self.MAX_WIDTH

    def _width(self, kind, visiting):
        # Keep mutable arrays out of nested records and tagged payloads.
        if kind in SCALAR_TYPES or kind == "str":
            return 1
        if kind in self.widths:
            return self.widths[kind]
        if kind in visiting or kind not in self.records and kind not in self.choices:
            return self.MAX_WIDTH + 1
        visiting.add(kind)
        if kind in self.records:
            nested = self.records[kind].values()
        else:
            nested = (typ for _, fields in self.choices[kind].values() for typ in fields)
        width = 1 + len(self.choices.get(kind, ()))
        for child in nested:
            width += self._width(child, visiting)
            if width > self.MAX_WIDTH:
                break
        visiting.remove(kind)
        self.widths[kind] = width
        return width

    def construct(self, solver, kind, name, args):
        if kind in self.records:
            if kind != name:
                raise ValueError(f"invalid constructor name: {name}")
            return Record(kind, dict(zip(self.records[kind], args, strict=True)))
        index, fields = self.choices[kind][name]
        if len(fields) != len(args):
            raise ValueError(f"invalid constructor arguments: {name}")
        return Choice(kind, solver.define("i64", integer(index)), {name: tuple(args)})

    def fresh(self, solver, state, kind, label, path=None):
        if path is None:
            path = state.path
        if kind in self.records:
            return Record(kind, {
                key: self.fresh(solver, state, t, f"{label}.{key}", path)
                for key, t in self.records[kind].items()
            })
        if kind in self.choices:
            variants = self.choices[kind]
            tag = solver.fresh("i64", f"{label}.tag", path)
            state.path = solver.define("bool", f"(and {state.path} (bvult {tag} {integer(len(variants))}))")
            payloads = {}
            for name, (i, fields) in variants.items():
                active = solver.define("bool", f"(and {path} (= {tag} {integer(i)}))")
                payloads[name] = tuple(
                    self.fresh(solver, state, t, f"{label}.{name}[{j}]", active)
                    for j, t in enumerate(fields)
                )
            return Choice(kind, tag, payloads)
        if kind in ELEMENT_BITS:
            length = solver.fresh("i64", f"len({label})", path)
            # Mutable arrays can only originate in the runtime allocator.
            # Strings can also be literals and external input.
            valid = (f"(bvult {length} {integer(1 << 63)})" if kind == "str"
                     else size_check(kind, length))
            state.path = solver.define("bool", f"(and {state.path} {valid})")
            return Sequence(kind, length, solver.fresh(kind))
        return solver.fresh(kind, label, path)


def merge(solver: Solver, guard, left, right):
    """Only the selected tag's payload is observable after a control-flow join."""
    if left == right:
        return left

    def select(a, b):
        return merge(solver, guard, a, b)

    if isinstance(left, Sequence):
        size = left.known_size if left.known_size == right.known_size else None
        return replace(left, data=select(left.data, right.data),
                       length=select(left.length, right.length), known_size=size, origin=Join(left, right, guard))
    if isinstance(left, Record):
        return Record(left.kind, {k: select(v, right.fields[k]) for k, v in left.fields.items()})
    if isinstance(left, Choice):
        payloads = left.payloads.copy()
        for key, fields in right.payloads.items():
            if key not in payloads:
                payloads[key] = fields
            else:
                payloads[key] = tuple(select(a, b) for a, b in zip(payloads[key], fields, strict=True))
        return Choice(left.kind, select(left.tag, right.tag), payloads)
    return solver.define(solver.types[left], f"(ite {guard} {left} {right})")
