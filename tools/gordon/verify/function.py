"""Symbolically execute one function using verified contracts at call sites."""

from collections import Counter
from dataclasses import dataclass, field, replace

from . import bitops, branches, checked, effects, floats
from .errors import fail, location
from .sequences import Sequence, size_check, size_limit
from .solver import ARRAY_TYPES, SolverError, integer
from .values import Record, State, merge
from .loops import check_loop, writes
from .quantifiers import quantify
from .permutations import permutation


@dataclass
class Report:
    name: str
    requires: int
    ensures: int
    obligations: Counter = field(default_factory=Counter)
    unreachable: int = 0
    terminates: bool = True
    models: list[str] = field(default_factory=list)
    compact_models: bool = False
    sparse_folds: bool = False
    pinned_divisions: bool = False
    propagated_divisors: bool = False

    def record(self):
        return {k: v for k, v in vars(self).items()
                if k not in ("models", "compact_models", "sparse_folds", "pinned_divisions",
                             "propagated_divisors") or v}

    def __str__(self):
        claims = ", ".join(f"{n} {kind}" for kind, n in self.obligations.items())
        status = "verified" if claims else "checked"
        termination = "termination proved" if self.terminates else "partial correctness only"
        return (f"{status} {self.name}: {claims or 'no proof obligations'}; "
                f"assumed {self.requires} requires; {self.ensures} ensures; "
                f"{self.unreachable} unreachable obligations; {termination}")


UNARY = {"!": "not", "~": "bvnot", "-": "bvneg"}
BIT_CASTS = {"u64": "i64", "i64": "u64"}
BINARY = {
    "+": "bvadd", "-": "bvsub", "*": "bvmul", "/": "bvsdiv", "%": "bvsrem",
    "&": "bvand", "|": "bvor", "^": "bvxor", "<<": "bvshl", ">>": "bvashr",
    "==": "=", "!=": "distinct", "<": "bvslt", ">": "bvsgt", "<=": "bvsle", ">=": "bvsge",
}
UNSIGNED = {
    **BINARY, "/": "bvudiv", "%": "bvurem", ">>": "bvlshr",
    "<": "bvult", ">": "bvugt", "<=": "bvule", ">=": "bvuge",
}


class Function:
    def __init__(self, program, fn, solver, group=()):
        self.group = group
        self.program = program
        self.types = program.types
        self.fn = fn
        self.s = solver
        self.report = Report(fn["name"], len(fn["requires"]), len(fn["ensures"]))
        self.feasible = {}
        self.returns = []
        self.params = {}
        self.measure = None
        self.argc = None
        self.literal_remainders = set()
        self.quotient_products = {}
        self.unsigned_products = {}
        self.bit_sources = {}

    def possible(self, path, node):
        if path not in self.feasible:
            try:
                self.feasible[path] = self.s.check(path) is not None
            except SolverError as exc:
                fail(self.fn, node, f"inconclusive path feasibility: {exc}")
        return self.feasible[path]

    def prove(self, state, goal, node, kind, *, detail=()):
        try:
            model = self.s.check(f"(and {state.path} (not {goal}))", witness=True,
                                 label=f"{location(self.fn, node)}: {kind}", detail=detail)
            if model is not None:
                example = f"{model} (solver model)" if model else "(no inputs)"
                fail(self.fn, node, f"cannot prove {kind}; counterexample: {example}")
            if kind == "assertion" and self.s.divisors:
                self.assume(state, goal)
            if self.possible(state.path, node):
                self.report.obligations[kind] += 1
            else:
                self.report.unreachable += 1
        except SolverError as exc:
            fail(self.fn, node, f"inconclusive {kind}: {exc}")

    def assume(self, state, condition):
        state.path = self.s.define("bool", f"(and {state.path} {condition})")

    def guard(self, state, condition):
        branch = State(state.path, state.env.copy())
        self.assume(branch, condition)
        return branch

    def join(self, scope, states):
        # Control flow splits on complementary guards. Loop abstraction keeps
        # the incoming path, so the alternatives remain pairwise disjoint.
        result = None
        for state in states:
            if state is None:
                continue
            env = {name: state.env[name] for name in scope}
            path = state.path
            if result is not None:
                for name, left in result.env.items():
                    env[name] = merge(self.s, result.path, left, env[name])
                path = self.s.define("bool", f"(or {result.path} {path})")
            result = State(path, env)
        return result

    def run(self):
        state = State("true", {})
        for param in self.fn["params"]:
            if not self.types.supports(param["type"]):
                fail(self.fn, self.fn, f"unsupported parameter type {param['type']}")
            self.params[param["name"]] = self.types.fresh(self.s, state, param["type"], param["name"])
            if param["type"] == "i64":
                self.s.word_inputs.append(self.params[param["name"]])
        result = self.fn["type"]
        if result != "void" and not self.types.supports(result):
            fail(self.fn, self.fn, f"unsupported result type {self.fn['type']}")
        self.modified = effects.entry(self.fn, self.params, self.types)
        state.env = self.params.copy()
        for clause in self.fn["requires"]:
            self.assume(state, self.expr(state, clause))
            if not self.possible(state.path, clause):
                fail(self.fn, clause, "vacuous: inconsistent preconditions (requires)")
        if self.fn.get("decreases") is not None:
            clause = self.fn["decreases"]
            if clause["type"] != "i64":
                fail(self.fn, clause, "function decreases must be i64")
            self.measure = self.expr(state, clause)
            self.prove(state, f"(bvsge {self.measure} {integer(0)})", clause, "nonnegative function measure")
        end = self.block(state, effects.resolve_aliases(self.fn["body"], self.types))
        if end is not None:
            if self.fn["type"] == "void":
                self.finish(end, None)
            else:
                self.prove(end, "false", self.fn, "absence of fallthrough")
        if not any(self.possible(path, self.fn) for path in self.returns):
            fail(self.fn, self.fn, "vacuous: no feasible normal return")
        return self.report

    def finish(self, state, value, node=None):
        effects.check_result(self.fn, node or self.fn, value)
        self.returns.append(state.path)
        if self.fn["name"] in self.program.test_entries and self.fn["type"] == "i64":
            self.prove(state, f"(= {value} {integer(0)})", node, "zero test result",
                       detail=("test returned {} (expected 0)", value))
        post = State(state.path, self.params.copy())
        for name in self.modified:
            post.env[name] = state.env[name]
        if value is not None:
            post.env["result"] = value
        for clause in self.fn["ensures"]:
            self.prove(post, self.expr(post, clause), clause, "postcondition")

    def access(self, state, node, *, importing=False, writing=False):
        # A selected array has no single root to refresh after a mutating index.
        observe = (not writing and effects.root(node["base"]) is None
                   and not any(writes(node["index"], self)))
        base = self.expr(state, node["base"], importing=importing, observe=observe)
        if not isinstance(base, Sequence):
            fail(self.fn, node, "unsupported indexed type")
        if node["index"]["type"] != "i64":
            fail(self.fn, node, "array index must be i64")
        if node["type"] != base.element_type:
            fail(self.fn, node, "invalid array element type in compiler IR")
        if writing and (effects.root(node["base"]) is None or not effects.writable(base)):
            fail(self.fn, node, "unsupported write through non-local array")
        index = self.expr(state, node["index"], importing=importing)
        # Lengths are nonnegative, so unsigned comparison rejects negative indices.
        safe = f"(bvult {index} {base.length})"
        if importing:
            self.assume(state, safe)
        else:
            action = "write" if writing else "read"
            message = f"{base.kind} {action} at index={{}}, length={{}} (need 0 <= index < length)"
            self.prove(state, safe, node, "index bounds", detail=(message, index, base.length))
        if not self.s.depth:
            self.s.indices.append(index)
        return effects.current(state, node["base"], base), index

    def expr(self, state, node, *, importing=False, observe=False, dividend=False):
        # Imported invariants and postconditions include definedness. Their
        # producers proved it at initiation/backedges or every normal return.
        kind, typ = node["kind"], node["type"]
        if kind == "quantifier":
            return quantify(self, state, node, importing)
        if kind == "match" or (kind == "call" and node["name"] == "if"):
            return branches.expression(self, state, node, importing, observe)
        if kind == "call" and node["name"] in bitops.BUILTINS:
            return bitops.call(self, state, node, importing)
        if kind == "call" and node["name"] in checked.BUILTINS:
            return checked.call(self, state, node, importing)
        if kind == "call" and node["name"] in floats.BUILTINS:
            return floats.call(self, state, node, importing)
        if kind == "call" and node["name"] in BIT_CASTS:
            name, args = node["name"], node["args"]
            if len(args) != 1 or typ != name or args[0]["type"] != BIT_CASTS[name]:
                fail(self.fn, node, f"invalid {name} call in compiler IR")
            return self.s.define(typ, self.expr(state, args[0], importing=importing))
        if kind == "call" and node["name"] == "permutation":
            return permutation(self, state, node, importing)
        if kind == "call" and node["name"] == "old":
            return effects.snapshot(self.fn, state, node)
        if kind == "call" and node["name"] == "len" and len(node["args"]) == 1:
            seq = self.expr(state, node["args"][0], importing=importing, observe=True)
            if not isinstance(seq, Sequence) or typ != "i64":
                fail(self.fn, node, "unsupported len operand")
            return seq.length
        if kind == "call":
            return self.call(state, node, importing, dividend)
        if not self.types.supports(typ):
            fail(self.fn, node, f"unsupported expression type {typ}")
        if kind in ("int", "float"):
            if kind == "float":
                expected, value = "f64", node.get("bits")
            else:
                expected, value = "u64" if typ == "u64" else "i64", node.get("value")
            low, high = (0, 1 << 64) if expected == "u64" else (-(1 << 63), 1 << 63)
            if typ != expected or type(value) is not int or not low <= value < high:
                fail(self.fn, node, f"invalid {expected} literal in compiler IR")
            term = integer(value)
        elif kind == "bool":
            if type(node["value"]) is not bool:
                fail(self.fn, node, "invalid bool literal in compiler IR")
            term = "true" if node["value"] else "false"
        elif kind == "str":
            return Sequence.literal(self.s, node["value"].encode("latin1"))
        elif kind == "field":
            record = self.expr(state, node["base"], importing=importing,
                               observe=observe or typ not in ARRAY_TYPES)
            if not isinstance(record, Record):
                fail(self.fn, node, "unsupported field access")
            return record.fields[node["name"]]
        elif kind == "index":
            base, index = self.access(state, node, importing=importing)
            value = base.read(self.s, index)
            source = node["base"]
            if not importing and ("alias" in source or source["kind"] == "var"):
                name = source.get("alias", source["name"])
                label = f"{name}@{node['line']}:{node['column']}"
                self.s.reads.append((state.path, label, index, value))
            return value
        elif kind == "var":
            name = node["name"]
            if name in state.env:
                return state.env[name]
            g = self.program.globals.get(name)
            if not g or g["mutable"] or g["value"]["kind"] not in ("int", "float", "bool", "str", "unary"):
                fail(self.fn, node, f"unsupported global access {name}")
            return self.expr(State(state.path, {}), g["value"])
        elif kind == "unary" and node["op"] in UNARY:
            arg = self.expr(state, node["arg"], importing=importing)
            if "u64" in (typ, node["arg"]["type"]) and (node["op"] == "!" or typ != node["arg"]["type"]):
                fail(self.fn, node, "invalid u64 unary operator in compiler IR")
            if "f64" in (typ, node["arg"]["type"]):
                if node["op"] != "-" or typ != node["arg"]["type"]:
                    fail(self.fn, node, "unsupported f64 unary operator")
                return self.s.define(typ, f"(bvxor {arg} {integer(1 << 63)})")
            term = f"({UNARY[node['op']]} {arg})"
        elif kind == "binary":
            op = node["op"]
            operands = node["left"]["type"], node["right"]["type"]
            unsigned = typ == "u64" or "u64" in operands
            if unsigned:
                expected = "bool" if op in ("==", "!=", "<", ">", "<=", ">=") else "u64"
                if op not in UNSIGNED or typ != expected or operands != ("u64", "u64"):
                    fail(self.fn, node, f"invalid u64 operator {op} in compiler IR")
            left = self.expr(state, node["left"], importing=importing,
                             dividend=op == "%" and not unsigned and node["right"]["kind"] != "int")
            if op in ("&&", "||"):
                rhs = self.guard(state, left if op == "&&" else f"(not {left})")
                entry = rhs.path
                right = self.expr(rhs, node["right"], importing=importing)
                for name, value in rhs.env.items():
                    if state.env[name] is not value:
                        state.env[name] = merge(self.s, entry, value, state.env[name])
                if rhs.path != entry:
                    # Contracts learned on the RHS apply only if it executes.
                    self.assume(state, f"(=> {entry} {rhs.path})")
                term = f"({'and' if op == '&&' else 'or'} {left} {right})"
            elif op in BINARY:
                right = self.expr(state, node["right"], importing=importing)
                if typ == "f64" or "f64" in operands:
                    return self.s.define(typ, floats.binary(self, node, left, right))
                if isinstance(left, Sequence):
                    if op not in ("==", "!=") or left.kind != "str":
                        fail(self.fn, node, "unsupported sequence comparison")
                    equality, witness = left.equal(self.s, right)
                    self.assume(state, witness)
                    return self.s.define("bool", equality if op == "==" else f"(not {equality})")
                if op in ("/", "%"):
                    safe = f"(distinct {right} {integer(0)})"
                    if importing:
                        self.assume(state, safe)
                    else:
                        self.prove(state, safe, node, "nonzero divisor")
                elif op in ("<<", ">>"):
                    right = f"(bvand {right} {integer(63)})"
                if unsigned:
                    return self.unsigned(state, typ, op, left, right)
                term = f"({BINARY[op]} {left} {right})"
                if op in ("/", "%") and node["right"]["kind"] == "int":
                    term = self.s.division(BINARY[op], left, right)
                if (op == "*" and not self.s.float_tactic and not self.s.quantifiers and self.s.bindings is None
                        and node["left"]["kind"] != "int" and node["right"]["kind"] != "int"):
                    term = self.s.product(left, right)
                if op == "%" and node["right"]["kind"] == "int":
                    self.literal_remainders.add((left, right))
                elif op == "/" and (left, right) in self.literal_remainders:
                    # Reuse the exact signed remainder for a matching quotient
                    # product. The identity holds modulo 2**64, even for MIN / -1.
                    quotient = self.s.define(typ, term)
                    self.quotient_products[quotient, right] = f"(bvsub {left} (bvsrem {left} {right}))"
                    return quotient
                elif op == "*":
                    term = self.quotient_products.get((left, right), term)
                if op == "%" and self.s.bindings is not None and node["right"]["kind"] != "int":
                    return self.s.bound_remainder(left, right)
                if op == "%" and self.s.bindings is None and node["right"]["kind"] != "int":
                    # Keep exact signed remainder. Make its range explicit so
                    # a simple index proof needn't expand a 64-bit divider.
                    remainder = self.s.remainder(left, right)
                    domain = f"(and (bvsge {left} {integer(0)}) (bvsgt {right} {integer(0)}))"
                    self.assume(state, f"(=> {domain} (bvult {remainder} {right}))")
                    return remainder
            else:
                fail(self.fn, node, f"unsupported operator {op}")
        else:
            fail(self.fn, node, f"unsupported expression {kind}")
        return self.s.define(typ, term)

    def unsigned(self, state, typ, op, left, right):
        # Only a quotient multiplied by its own divisor is known to fit.
        # Use the exact remainder so reconstruction needs no multiplier.
        if op == "*" and (left, right) in self.unsigned_products:
            x, d = self.unsigned_products[left, right]
            product = self.s.define(typ, f"(bvsub {x} (bvurem {x} {d}))")
            self.assume(state, f"(bvule {product} {x})")
            return product
        # Signed division trials use bvsrem even in their exact fallback.
        result = self.s.define(typ, f"({UNSIGNED[op]} {left} {right})")
        if op == "/":
            self.unsigned_products[result, right] = self.unsigned_products[right, result] = left, right
            self.assume(state, f"(bvule {result} {left})")
        elif op == "%":
            self.assume(state, f"(bvult {result} {right})")
        return result

    def allocation(self, state, node, kind, length):
        message = f"{kind} length={{}} (need 0 <= length <= {size_limit(kind)})"
        self.prove(state, size_check(kind, length), node, "allocation size", detail=(message, length))

    def arguments(self, state, node, *, importing=False):
        args = node["args"]
        values = [self.expr(state, arg, importing=importing) for arg in args]
        return [effects.current(state, arg, value) for arg, value in zip(args, values, strict=True)]

    def call(self, state, node, importing, dividend):
        name = node["name"]
        callee = self.program.functions.get(name)
        if (importing or self.fn.get("pure")) and not (callee and callee.get("pure")):
            fail(self.fn, node, f"unsupported impure call to {name}")
        if node["type"] != "void" and not self.types.supports(node["type"]):
            fail(self.fn, node, f"unsupported call result type {node['type']}")
        if name in ARRAY_TYPES and len(node["args"]) == 1:
            if node["args"][0]["type"] != "i64":
                fail(self.fn, node, "allocation length must be i64")
            length = self.expr(state, node["args"][0])
            self.allocation(state, node, name, length)
            return Sequence.zeroed(self.s, name, length)
        if name in ("slice", "text", "concat"):
            if name != "concat" and any(arg["type"] != "i64" for arg in node["args"][1:]):
                fail(self.fn, node, f"{name} bounds must be i64")
            args = self.arguments(state, node)
            base = args[0]
            if name == "concat":
                value = base.concat(self.s, args[1])
            else:
                lo, hi = args[1:] if name == "slice" else (integer(0), args[1])
                bounds = f"(and (bvule {lo} {hi}) (bvule {hi} {base.length}))"
                if name == "slice":
                    detail = ("slice start={}, stop={}, length={} (need 0 <= start <= stop <= length)",
                              lo, hi, base.length)
                else:
                    detail = ("text prefix={}, length={} (need 0 <= prefix <= length)", hi, base.length)
                self.prove(state, bounds, node, "slice bounds", detail=detail)
                bounds = node["args"][1:]
                size = None
                if all(x["kind"] == "int" for x in bounds):
                    size = bounds[-1]["value"] - (bounds[0]["value"] if name == "slice" else 0)
                value = base.snapshot(self.s, lo, hi, size)
            self.allocation(state, node, "str", value.length)
            return value
        if name in ("print", "println", "eprint", "eprintln", "read_stdin", "argc", "arg"):
            if not self.program.allow_io:
                fail(self.fn, node, f"unsupported standard I/O call to {name}. Use --allow-io only if "
                     "you can assume standard I/O succeeds and input bytes are arbitrary.")
            if name == "arg" and node["args"][0]["type"] != "i64":
                fail(self.fn, node, "argument index must be i64")
            args = self.arguments(state, node)
            if name in ("argc", "arg"):
                if self.argc is None:
                    self.argc = self.s.fresh("i64", "argc()")
                self.assume(state, f"(bvsge {self.argc} {integer(0)})")
                if name == "argc":
                    return self.argc
                self.prove(state, f"(bvult {args[0]} {self.argc})", node, "argument bounds",
                           detail=("arg index={} (need 0 <= index < argc())", args[0]))
            if name in ("read_stdin", "arg"):
                label = f"{name}@{node['line']}:{node['column']}"
                return self.types.fresh(self.s, state, "str", label)
            return None
        if name == "assert" and len(node["args"]) == 1:
            condition = self.expr(state, node["args"][0])
            self.prove(state, condition, node, "assertion")
            if self.s.cursor and not self.s.divisors:
                # An inductive step can reuse an assertion already proved on this path.
                self.assume(state, condition)
            return None
        typ = node["type"]
        if callee is None and (typ in self.types.records or typ in self.types.choices):
            if typ in self.types.choices:
                variant = self.types.choices[typ].get(name)
                if variant is None or [arg["type"] for arg in node["args"]] != variant[1]:
                    fail(self.fn, node, "invalid enum constructor in compiler IR")
            args = self.arguments(state, node)
            effects.check_constructor(self.fn, node, args)
            return self.types.construct(self.s, typ, name, args)
        recursive = name in self.group
        if callee is None or (not recursive and not self.program.published(name)):
            fail(self.fn, node, f"unsupported external or unverified call to {name}")
        modified = effects.modified_arguments(self, node)
        args = self.arguments(state, node, importing=importing)
        env = {p["name"]: a for p, a in zip(callee["params"], args, strict=True)}
        frame = State(state.path, env)
        if callee.get("pure"):
            # Look up evaluated arguments only after their writes and checks.
            key = None
            if name in self.program.shareable:
                key = name, tuple(a if isinstance(a, str) else id(a) for a in args)
                # Keep local assumptions independent of the first call's guard.
                frame.path = "true"
            if key is not None and key in self.s.pure_calls:
                _, value, frame.path = self.s.pure_calls[key]
            else:
                expansion = Function(self.program, callee, self.s)
                expansion.bit_sources = self.bit_sources
                value = expansion.expr(frame, callee["body"][0]["value"], importing=True)
                if key is None:
                    state.path = frame.path
                    return value
                # Keep the immutable SSA arguments alive to prevent id reuse.
                self.s.pure_calls[key] = args, value, frame.path
            # Every executing path needs the same definedness facts and
            # visible-byte witnesses, even when the result was already built.
            if frame.path != "true":
                self.assume(state, frame.path)
            if dividend and len(args) == 1 and callee["params"][0]["type"] == "i64":
                return self.s.unary(name, args[0], value)
            return value
        for clause in callee["requires"]:
            goal = self.expr(frame, clause)
            self.prove(frame, goal, node, f"precondition of {name} ({location(callee, clause)})")
        if recursive:
            # The induction hypothesis is available only for a strictly
            # smaller nonnegative measure, evaluated on the new arguments.
            new = self.expr(frame, callee["decreases"])
            goal = f"(and (bvsge {new} {integer(0)}) (bvslt {new} {self.measure}))"
            detail = (f"recursive call to {name}: measure={{}}, caller entry={{}}", new, self.measure)
            self.prove(frame, goal, node, "recursive decrease", detail=detail)
        effects.apply_call(self.fn, self.s, node, state, frame, modified)
        value = None
        if callee["type"] != "void":
            label = f"{name}@{node['line']}:{node['column']}"
            value = self.types.fresh(self.s, frame, callee["type"], label)
            value = effects.update_arrays(value, lambda seq: replace(seq, access="fresh"))
            frame.env["result"] = value
        for clause in callee["ensures"]:
            self.assume(frame, self.expr(frame, clause, importing=True))
        state.path = frame.path
        return value

    def block(self, state, block, loop=None):
        for stmt in block:
            kind = stmt["kind"]
            if state is None:
                fail(self.fn, stmt, "unsupported statement after unconditional control transfer")
            if kind in ("let", "var"):
                init = stmt["value"]
                value = self.expr(state, init)
                if effects.writable(value) and not effects.can_transfer(init):
                    fail(self.fn, init, "unsupported alias of writable local array")
                state.env[stmt["name"]] = value
            elif kind == "assign":
                target = stmt["target"]
                if target["kind"] == "index":
                    if stmt["value"]["type"] != target["type"]:
                        fail(self.fn, target, "invalid array write type in compiler IR")
                    base = target["base"]
                    seq, index = self.access(state, target, writing=True)
                    value = self.expr(state, stmt["value"])
                    seq = effects.current(state, base, seq)
                    effects.store(state, base, seq.write(self.s, index, value))
                elif target["kind"] != "var" or target["name"] not in state.env:
                    fail(self.fn, target, "unsupported assignment outside local variables")
                elif (isinstance(state.env[target["name"]], Sequence)
                      or any(effects.arrays(state.env[target["name"]]))):
                    fail(self.fn, target, "unsupported sequence rebinding")
                else:
                    state.env[target["name"]] = self.expr(state, stmt["value"])
            elif kind == "assert" and stmt.get("ghost"):
                goal = self.expr(state, stmt["value"])
                self.prove(state, goal, stmt, "ghost assertion")
                self.assume(state, goal)
            elif kind == "expr":
                self.expr(state, stmt["value"])
            elif kind == "if":
                test = self.expr(state, stmt["cond"])
                yes = self.block(self.guard(state, test), stmt["then"], loop)
                no = self.block(self.guard(state, f"(not {test})"), stmt["else"], loop)
                state = self.join(state.env, [yes, no])
            elif kind == "arena":
                scoped = State(state.path, state.env.copy())
                state = self.join(state.env, [self.block(scoped, stmt["body"], loop)])
            elif kind == "match":
                state = branches.statement(self, state, stmt, loop)
            elif kind == "while":
                state = check_loop(self, state, stmt)
            elif kind == "return":
                value = None if stmt["value"] is None else self.expr(state, stmt["value"])
                self.finish(state, value, stmt)
                state = None
            elif kind in ("break", "continue") and loop is not None:
                (loop.breaks if kind == "break" else loop.continues).append(state)
                state = None
            else:
                fail(self.fn, stmt, f"unsupported statement {kind}")
        return state
