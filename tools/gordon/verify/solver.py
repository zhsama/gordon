"""Small SMT-LIB session backed by a local Z3 shared library."""

import ctypes as C
from contextlib import contextmanager, suppress
from ctypes.util import find_library
from functools import cache
import os
import re
import sys

from ..toolchain import find_z3, z3_hint


class SolverError(Exception):
    pass


class Unknown(SolverError):
    """An inconclusive optimization query may fall back to exact reasoning."""


class IncompleteTrace(Exception):
    """Restart a recording before a fallback changes the proof script."""


def library():
    try:
        return _library(find_z3())
    except (OSError, AttributeError, ValueError) as exc:
        raise SolverError(f"cannot load libz3 ({z3_hint()}): {exc}") from exc


@cache
def _library(path: str | None):
    pointer, string = C.c_void_p, C.c_char_p
    fallback = {"win32": "libz3.dll", "darwin": "libz3.dylib"}.get(sys.platform, "libz3.so.4")
    # On Windows ctypes.util.find_library indexes os.environ["PATH"] directly.
    if not path and (sys.platform != "win32" or "PATH" in os.environ):
        path = find_library("z3")
    z3 = C.CDLL(path or fallback)
    for name, result, *args in (
        ("Z3_mk_config", pointer),
        ("Z3_del_config", None, pointer),
        ("Z3_mk_context", pointer, pointer),
        ("Z3_del_context", None, pointer),
        ("Z3_set_error_handler", None, pointer, pointer),
        ("Z3_get_error_code", C.c_uint, pointer),
        ("Z3_eval_smtlib2_string", string, pointer, string),
    ):
        fn = getattr(z3, name)
        fn.restype = result
        fn.argtypes = args
    return z3


MAX_DISPLAYED_READS = 8
SORT = {"i64": "(_ BitVec 64)", "u64": "(_ BitVec 64)", "f64": "(_ BitVec 64)", "bool": "Bool"}
SCALAR_TYPES = frozenset(SORT)
ELEMENT_BITS = {"str": 8, "buf": 8, "vec32": 32, "vec": 64, "vecf": 64}
ARRAY_TYPES = ELEMENT_BITS.keys() - {"str"}
for kind, bits in ELEMENT_BITS.items():
    SORT[kind] = f"(Array (_ BitVec 64) (_ BitVec {bits}))"
# Internal prefix tables are not source-level arrays.
SORT["$bool_prefix"] = f"(Array {SORT['i64']} Bool)"


def integer(value: int) -> str:
    return f"#x{value % (1 << 64):016x}"


class Solver:
    """Each function gets a private context. Only generated symbols enter SMT."""

    def __init__(self, timeout_ms: int, trace=None, *, floating_point=False):
        self.z3 = library()
        self.types = {}
        self.labels = {}
        self.reads = []
        self.indices = []
        self.counted = set()
        self.cursor = None
        self.loop_pins = {}
        self.indexed = False
        self.calls = {}
        self.tables = {}
        self.arrays = []
        self.hints = None
        self.allow_compact = True
        self.used_compact = False
        self.allow_sparse_folds = True
        self.used_sparse_folds = False
        self.allow_pinned_divisions = True
        self.used_pinned_divisions = False
        self.allow_propagated_divisors = True
        self.used_propagated_divisors = False
        self.definitions = {}
        self.models = []
        self.replay_models = None
        self.trace = trace
        self.restart_on_unknown = False
        self.incomplete_trace = None
        self.bindings = None
        self.depth = 0
        self.count_scope = None
        self.literals = {}
        self.word_literals = {}
        self.word_constants = {}
        self.pure_calls = {}
        self.has_snapshots = False
        self.quantifiers = {}
        self.predicates = {}
        self.remainders = []
        self.bound_remainders = False
        self.products = 0
        self.divisors = {}
        self.word_inputs = []
        self.literal_width = 0
        self.comparison_width = 0
        self.unaries = {}
        self.ground_calls = []
        self.abstract_terms = {}
        self.pair_terms = {}
        self.finite_terms = {}
        self.prefixes = {}
        self.zero_inputs = []
        self.frequencies = {}
        self.float_ops = set()
        self.dependencies = {}
        logic = "ALL" if floating_point else "AUFBV"
        # Lower FP to bit-vectors before solving ground goals. Incremental SMT
        # alone can time out even on the sign of a symbolic square root.
        self.float_tactic = "(then simplify solve-eqs qffp)" if floating_point else None
        self.pending = [f"(set-logic {logic})", f"(set-option :timeout {timeout_ms})"]

    def __enter__(self):
        config = self.z3.Z3_mk_config()
        self.ctx = self.z3.Z3_mk_context(config)
        self.z3.Z3_del_config(config)
        # Z3's default handler terminates the process on an API error.
        self.z3.Z3_set_error_handler(self.ctx, None)
        return self

    def __exit__(self, *exc):
        self.z3.Z3_del_context(self.ctx)

    def _eval(self, commands: str) -> str:
        out = self.z3.Z3_eval_smtlib2_string(self.ctx, commands.encode("ascii"))
        if out is None or self.z3.Z3_get_error_code(self.ctx):
            raise SolverError(f"Z3 error: {out!r}")
        return out.decode("ascii").strip()

    def fresh(self, typ: str, label: str | None = None, path: str = "true") -> str:
        symbol = f"v{len(self.types)}"
        self.types[symbol] = typ
        if label is not None:
            self.labels[symbol] = (label, path)
        if typ in ARRAY_TYPES:
            self.arrays.append(symbol)
        if typ in ELEMENT_BITS and not self.quantifiers:
            zero = "#x" + "0" * (ELEMENT_BITS[typ] // 4)
            self.zero_inputs.append(f"(= {symbol} ((as const {SORT[typ]}) {zero}))")
        self.pending.append(f"(declare-const {symbol} {SORT[typ]})")
        return symbol

    def define(self, typ: str, term: str) -> str:
        # Closed literals have the same meaning across calls and binders.
        # Keep them global so equivalent quantified predicates share a key.
        if typ == "str" and term.startswith("(lambda "):
            self.has_snapshots = True
        literal = term.startswith("#x") or term in ("true", "false")
        if literal and (typ, term) in self.literals:
            return self.literals[typ, term]
        symbol = f"v{len(self.types)}"
        self.types[symbol] = typ
        if literal:
            self.literals[typ, term] = symbol
            if typ in ("i64", "u64", "f64"):
                value = int(term[2:], 16)
                self.word_constants[symbol] = value
                if typ == "i64":
                    self.word_literals[symbol] = value
        elif self.bindings is not None:
            self.bindings.append((symbol, term))
        else:
            if typ in SCALAR_TYPES:
                self.definitions[symbol] = term
            if typ in ("i64", "u64", "f64"):
                value = self._word_constant(term)
                if value is not None:
                    self.word_constants[symbol] = value
        if self.quantifiers:
            self.dependencies[symbol] = self.references(term)
        self.pending.append(f"(define-fun {symbol} () {SORT[typ]} {term})")
        return symbol

    def _word_constant(self, term: str) -> int | None:
        if term in self.word_constants:
            return self.word_constants[term]
        if match := re.fullmatch(r"\((bvneg|bvnot) (v\d+)\)", term):
            op, arg = match.groups()
            if arg in self.word_constants:
                val = self.word_constants[arg]
                return (-val if op == "bvneg" else ~val) % (1 << 64)
        if match := re.fullmatch(r"\((bvadd|bvsub|bvxor) (v\d+|#x[0-9a-f]{16}) (v\d+|#x[0-9a-f]{16})\)", term):
            op, left, right = match.groups()
            a = int(left[2:], 16) if left.startswith("#x") else self.word_constants.get(left)
            b = int(right[2:], 16) if right.startswith("#x") else self.word_constants.get(right)
            if a is not None and b is not None:
                if op == "bvadd":
                    return (a + b) % (1 << 64)
                if op == "bvsub":
                    return (a - b) % (1 << 64)
                return a ^ b
        return None

    def product(self, left, right):
        # Replacing multiplication with an arbitrary total function preserves
        # congruence. Only UNSAT can discharge a goal in this larger model.
        if not self.products:
            word = SORT["i64"]
            self.pending.extend(("(declare-const exact_mul Bool)",
                                 f"(declare-fun mul ({word} {word}) {word})"))
        self.products += 1
        return f"(ite exact_mul (bvmul {left} {right}) (mul {left} {right}))"

    def division(self, op, left, right):
        # Lift only literal divisors encountered under a binder. Keep the
        # same abstraction for subsequent unquantified steps of that scan.
        term = f"({op} {left} {right})"
        if self.bindings is None and right not in self.divisors:
            return term
        if not self.divisors:
            word = SORT["i64"]
            self.pending.extend(("(declare-const exact_div Bool)",
                                 f"(declare-fun divq ({word} {word}) {word})",
                                 f"(declare-fun divr ({word} {word}) {word})"))
        self.divisors[right] = self.divisors.get(right, 0) + 1
        abstract = "divq" if op == "bvsdiv" else "divr"
        return f"(ite exact_div {term} ({abstract} {left} {right}))"

    def remainder(self, left, right):
        # Ground calls only. Forget the divider in UNSAT trials, but keep
        # dependencies so exact checks also enforce quantified operands.
        result = self.fresh("i64")
        self.dependencies[result] = self.references(f"{left} {right}")
        self.remainders.append((result, left, right))
        return result

    def unary(self, name, arg, value):
        # A verified pure scalar function cannot observe mutable globals.
        # Forget its implementation only in congruence-based UNSAT trials.
        if not self.unaries:
            self.pending.append("(declare-const exact_unary Bool)")
        if name not in self.unaries:
            word = SORT["i64"]
            fn = f"unary{len(self.unaries)}"
            self.pending.append(f"(declare-fun {fn} ({word}) {word})")
            self.unaries[name] = fn
        call = f"({self.unaries[name]} {arg})"
        if self.bindings is None:
            self.ground_calls.append(f"(= {call} {value})")
        result = self.define("i64", f"(ite exact_unary {value} {call})")
        if self.bindings is not None:
            self.calls[result] = (arg, value)
        return result

    def bound_remainder(self, left, right):
        if not self.bound_remainders:
            word = SORT["i64"]
            self.pending.extend(("(declare-const exact_rem Bool)",
                                 f"(declare-fun rem64 ({word} {word}) {word})"))
            self.bound_remainders = True
        result = self.define("i64", f"(ite exact_rem (bvsrem {left} {right}) (rem64 {left} {right}))")
        if self.indexed and self.cursor and left in self.calls:
            self.tables[result] = (*self.calls[left], right)
        return result

    def congruent_remainders(self, formula):
        # Ground calls and instances of quantified terms share one function.
        facts = " ".join(f"(= {r} (rem64 {a} {b}))" for r, a, b in self.remainders)
        return f"(and {formula} {facts})"

    def exact_remainders(self, formula):
        if not self.remainders:
            return formula
        facts = " ".join(f"(= {r} (bvsrem {a} {b}))" for r, a, b in self.remainders)
        return f"(and {formula} {facts})"

    def remainder_congruences(self):
        # Limit the quadratic product only in this optional UNSAT trial.
        recent = self.remainders[-16:]
        for i, (r, a, b) in enumerate(recent):
            for s, x, y in recent[:i]:
                yield f"(=> (and (= {a} {x}) (= {b} {y})) (= {r} {s}))"

    def references(self, term):
        refs = set()
        for symbol in re.findall(r"\bv\d+\b", term):
            refs.update(self.dependencies.get(symbol, ()))
        return refs

    @contextmanager
    def capture(self, scope):
        # During definedness checks the bound index is a free witness. The
        # result must rebind all its dependent terms under the quantifier.
        outer = self.bindings
        # An expansion can reference SSA definitions local to this binder.
        calls, self.pure_calls = self.pure_calls, {}
        if outer is None:
            self.count_scope = scope
        self.bindings = []
        self.depth += 1
        read_count = len(self.reads)
        try:
            yield self.bindings
        finally:
            del self.reads[read_count:]
            self.bindings = outer
            self.pure_calls = calls
            if outer is None:
                self.count_scope = None
            self.depth -= 1

    def check(self, formula: str, *, witness=False, label="feasibility", detail=()) -> str | None:
        """Return None for UNSAT, a possibly empty witness for SAT, or raise."""
        if self.quantifiers:
            constraints = [self.quantifiers[s] for s in sorted(self.references(formula))]
            if constraints:
                from .trials import QuantifiedQuery
                return QuantifiedQuery(self, formula, constraints, witness, label, detail).check()
        tactic = self.float_tactic if self.bindings is None else None
        if self.quantifiers and not witness and self.depth > 1:
            # Solve independent nested guards in a fresh search after earlier
            # quantified goals. Keep the initial incremental checks intact.
            tactic = "smt"
        many_products = self.products > 1 and not self.quantifiers and self.bindings is None
        if many_products and not witness:
            # Eliminate scalar equalities before searching for a concrete
            # model of the full-width products in a loop invariant.
            tactic = "(then propagate-values simplify solve-eqs smt)"
        if witness and many_products:
            with suppress(Unknown):
                if self.query(formula, False, label + " (product congruence)",
                              "(then propagate-values simplify solve-eqs qfaufbv)", abstract_mul=True) is None:
                    return None
        formula = self.exact_remainders(formula)
        if not witness and not self.quantifiers and not self.depth and len(self.zero_inputs) >= 64:
            # Wide products of strings can require thousands of independent
            # mismatch witnesses. One exact model suffices for feasibility.
            zeros = " ".join(f"(= {s} {integer(0)})" for s in self.labels if self.types[s] == "i64")
            trial = f"(and {' '.join(self.zero_inputs)} {zeros} {formula})"
            with suppress(Unknown):
                answer = self.query(trial, False, label + " (zero inputs)", "(then solve-eqs smt)")
                if answer is not None:
                    return answer
        return self.query(formula, witness, label, tactic, detail=detail)

    def query(self, formula, witness, label, tactic=None, *, detail=(), abstract_fp=False, abstract_mul=False,
              abstract_div=False, abstract_rem=False, remember=False):
        if self.unaries:
            mode = "(not exact_unary)" if abstract_rem else "exact_unary"
            formula = f"(and {mode} {formula})"
        if self.bound_remainders:
            mode = "(not exact_rem)" if abstract_rem else "exact_rem"
            formula = f"(and {mode} {formula})"
        if self.divisors:
            mode = "(not exact_div)" if abstract_div else "exact_div"
            formula = f"(and {mode} {formula})"
        if self.products:
            mode = "(not exact_mul)" if abstract_mul else "exact_mul"
            formula = f"(and {mode} {formula})"
        if self.float_ops:
            mode = "(not exact_fp)" if abstract_fp else "exact_fp"
            formula = f"(and {mode} {formula})"
        check = f"(check-sat-using {tactic})" if tactic else "(check-sat)"
        self.pending.extend(("(push 1)", f"(assert {formula})", check))
        commands = "\n".join(self.pending)
        status = self._eval(commands)
        if self.trace is not None:
            self.trace.write(f"; {ascii(label)}\n{commands}\n; expected {status}\n(pop 1)\n")
        self.pending.clear()
        try:
            if status == "unknown":
                reason = "Z3 returned unknown " + self._eval("(get-info :reason-unknown)")
                if self.restart_on_unknown:
                    raise IncompleteTrace
                if self.trace is not None and self.incomplete_trace is None:
                    self.incomplete_trace = f"{label}: {reason}"
                    # Only diagnostics can survive this attempt. Fallback
                    # queries no longer follow the recorded model sequence.
                    self.replay_models = None
                raise Unknown(reason)
            if status == "unsat":
                return None
            if status == "sat":
                if remember and self.arrays:
                    from .relations import array_hints
                    from .finite import MODEL_INDICES
                    self.hints = array_hints(self, MODEL_INDICES)
                return self._model(detail) if witness else ""
            raise SolverError(f"unexpected Z3 response: {status!r}")
        finally:
            if self._eval("(pop 1)"):
                raise SolverError("unexpected Z3 response to pop")

    def _model(self, detail) -> str:
        # The diagnostic template and its operands belong only to this SAT
        # result. Never add them to labels or reads used by proof heuristics.
        operands = detail[1:]
        symbols = dict.fromkeys(self.labels)
        symbols.update(dict.fromkeys(operands))
        symbols.update(dict.fromkeys(path for _, path in self.labels.values()))
        for path, _, index, value in self.reads:
            symbols.update(dict.fromkeys((path, index, value)))
        symbols.pop("true", None)
        if not symbols:
            return ""
        raw = self._eval(f"(get-value ({' '.join(symbols)}))")
        values = dict(re.findall(r"\((v\d+) (true|false|#x[0-9a-fA-F]{16})\)", raw))
        if values.keys() != symbols.keys() and not self.quantifiers:
            raise SolverError(f"unexpected Z3 model: {raw!r}")
        for symbol, value in values.items():
            typ = self.types[symbol]
            if typ == "f64":
                values[symbol] = f"f64_from_bits(0x{value[2:]})"
            elif value.startswith("#x"):
                values[symbol] = int.from_bytes(bytes.fromhex(value[2:]), "big", signed=typ == "i64")
        # Z3 can return a quantified formula instead of a concrete truth
        # value. Do not present an unconfirmed branch as a witness.
        pairs = [f"{label}={values[sym]}" for sym, (label, path) in self.labels.items()
                 if sym in values and (path == "true" or values.get(path) == "true")]
        reads = []
        for path, name, index, value in self.reads:
            if index in values and value in values and (path == "true" or values.get(path) == "true"):
                reads.append(f"{name}[{values[index]}]={values[value]}")
        omitted = len(reads) - MAX_DISPLAYED_READS
        if omitted > 0:
            pairs.append(f"({omitted} earlier {'read' if omitted == 1 else 'reads'} omitted)")
        pairs.extend(reads[-MAX_DISPLAYED_READS:])
        if values.keys() != symbols.keys():
            pairs.append("(symbolic values omitted)")
        if detail and all(s in values for s in operands):
            context = detail[0].format(*(values[s] for s in operands))
            return context + ("; " + ", ".join(pairs) if pairs else "")
        return ", ".join(pairs)
