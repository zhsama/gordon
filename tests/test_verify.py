"""Compiler-independent v1 typed IR fixtures, checked with the real Z3 library."""

import contextlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from gordon.verify import VerificationError, main, verify
from gordon.verify.solver import Solver, SolverError

MIN = -(1 << 63)
MAX = (1 << 63) - 1


def node(kind, **fields):
    return {"kind": kind, "line": 7, "column": 13, **fields}


def expr(x):
    if isinstance(x, dict):
        return x
    if isinstance(x, bool):
        return node("bool", type="bool", value=x)
    if isinstance(x, int):
        return node("int", type="i64", value=x)
    return node("var", type="i64", name=x)


def binary(left, op, right):
    typ = "bool" if op in "== != >= <= > < && ||".split() else "i64"
    return node("binary", type=typ, op=op, left=expr(left), right=expr(right))


def call(name, *args, typ="i64"):
    return node("call", type=typ, name=name, args=list(map(expr, args)))


def assertion(condition):
    return node("expr", value=call("assert", condition, typ="void"))


def ret(value):
    return node("return", value=expr(value))


def assign(name, value):
    return node("assign", target=expr(name), value=expr(value))


def branch(test, yes, no=None):
    return node("if", cond=expr(test), then=yes, **{"else": no or []})


def loop(cond, body, *invariants, decreases=None):
    return node("while", cond=expr(cond), body=body, invariants=list(map(expr, invariants)),
                decreases=expr(decreases) if decreases is not None else None)


def function(*body, name="f", params=("x",), requires=(), ensures=(), typ="i64"):
    return dict(name=name, file=name + ".gd", line=1, column=4, type=typ, body=list(body),
                params=[dict(name=p, type="i64") for p in params],
                requires=list(map(expr, requires)), ensures=list(map(expr, ensures)))


def program(*functions, globals=()):
    return dict(version=1, functions=list(functions), globals=list(globals), structs=[])


class ScalarProofs(unittest.TestCase):
    def test_overflow_witness_and_sufficient_precondition(self):
        fn = function(ret(binary("x", "+", 1)), ensures=[binary("result", ">", "x")])
        with self.assertRaisesRegex(VerificationError, rf"f.gd:7:13: .*postcondition.*x={MAX}"):
            verify(program(fn))
        fn["requires"] = [binary("x", "<", MAX)]
        verify(program(fn))

    def test_machine_division_remainder_and_masked_arithmetic_shifts(self):
        checks = [
            (MIN, "/", -1, MIN), (MIN, "%", -1, 0), (-11, "/", 4, -2),
            (-11, "%", 4, -3), (-3, ">>", 65, -2), (1, "<<", -1, MIN),
        ]
        body = [assertion(binary(binary(a, op, b), "==", expected))
                for a, op, b, expected in checks]
        verify(program(function(*body, ret(0), params=[])))

    def test_symbolic_products_need_exact_counterexamples_and_feasibility(self):
        # A free function could return any value at (MAX, 2). The actual
        # product is -2, including in assumptions and extracted witnesses.
        term = binary("x", "*", "y")
        total = binary(term, "+", term)
        fn = function(ret(total), params=("x", "y"),
                      requires=[binary("x", "==", MAX), binary("y", "==", 2)],
                      ensures=[binary("result", "==", -4)])
        verify(program(fn))
        fn["ensures"] = [binary("result", "!=", -4)]
        with self.assertRaisesRegex(VerificationError, rf"postcondition.*x={MAX}.*y=2"):
            verify(program(fn))
        fn["requires"].append(binary(total, "!=", -4))
        with self.assertRaisesRegex(VerificationError, "vacuous"):
            verify(program(fn))

    def test_literal_remainder_range_and_quotient_product(self):
        remainder = binary("x", "%", 37)
        bounds = binary(binary("result", ">=", 0), "&&", binary("result", "<", 37))
        verify(program(function(ret(remainder), requires=[binary("x", ">=", 0)], ensures=[bounds])))
        quotient = binary("x", "/", 37)
        total = binary(binary(quotient, "*", 37), "+", "result")
        fn = function(ret(remainder), ensures=[binary(total, "==", "x")])
        verify(program(fn))
        # Using the wrong factor must still expose truncation for a negative input.
        fn["requires"] = [binary("x", "==", -38)]
        wrong = binary(binary(quotient, "*", 36), "+", "result")
        fn["ensures"] = [binary(wrong, "==", "x")]
        with self.assertRaisesRegex(VerificationError, "postcondition.*x=-38"):
            verify(program(fn))

    def test_variable_remainder_range_respects_both_signs(self):
        remainder = binary("x", "%", "y")
        bounds = [binary("result", ">=", 0), binary("result", "<", "y")]
        fn = function(ret(remainder), params=("x", "y"), ensures=bounds,
                      requires=[binary("x", ">=", 0), binary("y", ">", 0)])
        verify(program(fn))
        for x, y, value in ((-11, 4, -3), (11, -4, 3), (MIN, -1, 0)):
            with self.subTest(dividend=x, divisor=y):
                fn["requires"] = [binary("x", "==", x), binary("y", "==", y)]
                fn["ensures"] = [binary("result", "==", value)]
                verify(program(fn))
                fn["ensures"] = [binary("result", "!=", value)]
                with self.assertRaisesRegex(VerificationError, "cannot prove postcondition"):
                    verify(program(fn))

    def test_short_circuit_and_contract_definedness(self):
        for op in ("/", "%"):
            zero = binary("x", "==", 0)
            safe = binary("x", "!=", 0)
            check = binary(binary(0, op, "x"), "==", 0)
            verify(program(function(assertion(binary(zero, "||", check)), ret(0))))
            verify(program(function(ret(0), requires=[binary(safe, "&&", check)])))
            for fn in [function(ret(0), requires=[check, safe]),
                       function(ret(0), ensures=[check]),
                       function(assertion(binary(safe, "||", check)), ret(0))]:
                with self.assertRaisesRegex(VerificationError, "nonzero divisor.*x=0"):
                    verify(program(fn))

    def test_join_keeps_both_paths_and_excludes_early_return(self):
        body = [
            node("var", name="a", value=expr(0)),
            branch(binary("x", "<", 0), [assign("a", 1)], [assign("a", 2)]),
            branch(binary("x", ">=", 0), [ret(binary("a", "-", 1))]),
            assertion(binary("a", "==", 1)),
            ret("a"),
        ]
        fn = function(*body, ensures=[binary("result", "==", 1)])
        verify(program(fn))
        body[1]["else"][0]["value"] = expr(1)
        with self.assertRaisesRegex(VerificationError, "postcondition"):
            verify(program(fn))

    def test_vacuity_and_absence_of_claims_are_explicit(self):
        with self.assertRaisesRegex(VerificationError, "vacuous.*preconditions"):
            verify(program(function(ret(0), requires=[binary("x", ">", MAX)], ensures=[False])))
        with self.assertRaisesRegex(VerificationError, "vacuous.*return"):
            verify(program(function(loop(True, []), ret(0), ensures=[False])))
        report, = verify(program(function(branch(False, [assertion(False)]), ret(0))))
        self.assertEqual(report.unreachable, 1)
        self.assertIn("no proof obligations", str(report))

    def test_no_silent_success_on_unsupported_features_or_bad_ir(self):
        for fn in [function(ret(call("argc"))), function(ret(call("f", "x"))),
                   function(node("unknown", body=[]), ret(0)),
                   function(ret(0), typ="u32"),
                   function(node("let", name="n", value=node("int", type="u32", value=0)), ret(0)),
                   function(ret(node("index", type="i64", base=expr("a"), index=expr(0))))]:
            with self.assertRaisesRegex(VerificationError, "unsupported"):
                verify(program(fn))
        with self.assertRaisesRegex(VerificationError, "version"):
            verify({**program(), "version": 2})
        with self.assertRaisesRegex(VerificationError, "no functions"):
            verify(program())

    def test_mutable_globals_and_shadowed_postcondition(self):
        g = dict(name="G", type="i64", value=expr(2), mutable=False)
        fn = function(node("let", name="G", value=expr(1)), ret("G"),
                      ensures=[binary("result", "==", "G")])
        with self.assertRaisesRegex(VerificationError, "postcondition"):
            verify(program(fn, globals=[g]))
        g["mutable"] = True
        with self.assertRaisesRegex(VerificationError, "unsupported global"):
            verify(program(function(ret("G")), globals=[g]))

    def test_unknown_and_solver_errors_are_failures(self):
        with patch.object(Solver, "_eval", side_effect=["unknown", "timeout", ""]):
            with self.assertRaisesRegex(VerificationError, "inconclusive.*unknown.*timeout"):
                verify(program(function(assertion(True), ret(0))))
        with Solver(1000) as solver:
            with self.assertRaises(SolverError):
                solver.check("malformed")


class LoopProofs(unittest.TestCase):
    def test_empty_loop_preserves_entry_facts_but_checks_first_test_and_invariants(self):
        init = node("var", name="i", value=expr(5))
        empty = loop(binary("x", ">", 0), [assign("i", -1)])
        fn = function(init, empty, ret("i"), requires=[binary("x", "<=", 0)],
                      ensures=[binary("result", "==", 5)])
        report, = verify(program(fn))
        self.assertTrue(report.terminates)
        empty["invariants"] = [expr(False)]
        with self.assertRaisesRegex(VerificationError, "invariant initiation"):
            verify(program(fn))
        empty["invariants"] = []
        empty["cond"] = binary(binary(0, "/", "x"), "!=", 0)
        with self.assertRaisesRegex(VerificationError, "nonzero divisor"):
            verify(program(fn))

    def test_induction_unbounded_by_test_size(self):
        inv = binary(binary("i", ">=", 0), "&&", binary("i", "<=", "x"))
        step = assign("i", binary("i", "+", 1))
        count = loop(binary("i", "<", "x"), [step], inv, decreases=binary("x", "-", "i"))
        fn = function(node("var", name="i", value=expr(0)), count, ret("i"),
                      requires=[binary("x", ">=", 0)], ensures=[binary("result", "==", "x")])
        report, = verify(program(fn))
        self.assertTrue(report.terminates)
        count["decreases"] = None
        report, = verify(program(fn))
        self.assertFalse(report.terminates)
        count["invariants"] = []
        with self.assertRaisesRegex(VerificationError, "postcondition.*i@loop"):
            verify(program(fn))

    def test_init_preservation_and_continue(self):
        inv = binary("i", ">=", 0)
        cond = binary("i", "<", 10)
        count = loop(cond, [assign("i", -1), node("continue")], inv)
        init = node("var", name="i", value=expr(-1))
        fn = function(init, count, ret(0))
        with self.assertRaisesRegex(VerificationError, "invariant initiation"):
            verify(program(fn))
        init["value"] = expr(0)
        with self.assertRaisesRegex(VerificationError, "invariant preservation"):
            verify(program(fn))
        count["body"] = [branch(binary("x", "<", 0), [node("continue")]),
                         assign("i", binary("i", "+", 1))]
        count["decreases"] = binary(10, "-", "i")
        with self.assertRaisesRegex(VerificationError, "strict decrease"):
            verify(program(fn))
        count["decreases"] = expr(-1)
        with self.assertRaisesRegex(VerificationError, "nonnegative decreases"):
            verify(program(fn))

    def test_break_bypasses_backedge_but_reaches_postcondition(self):
        count = loop(True, [assign("i", -1), node("break")], binary("i", "==", 0), decreases=0)
        fn = function(node("var", name="i", value=expr(0)), count, ret("i"),
                      ensures=[binary("result", "==", -1)])
        verify(program(fn))
        fn["ensures"] = [binary("result", "==", 0)]
        with self.assertRaisesRegex(VerificationError, "postcondition"):
            verify(program(fn))

    def test_nested_writes_invalidate_outer_loop_entry_facts(self):
        inner = loop(True, [assign("i", 2), node("break")])
        outer = loop(binary("i", "<", 2), [inner], binary("i", "<=", 2))
        fn = function(node("var", name="i", value=expr(0)), outer, ret("i"),
                      ensures=[binary("result", "==", 2)])
        verify(program(fn))
        fn["ensures"] = [expr(False)]
        with self.assertRaisesRegex(VerificationError, "postcondition"):
            verify(program(fn))


class CallProofs(unittest.TestCase):
    def test_counterexample_hides_calls_not_taken(self):
        one = function(ret(1), name="one", ensures=[binary("result", "==", 1)])
        test = binary("x", "!=", 0)
        fn = function(branch(test, [assertion(binary(call("one", "x"), "==", 1))]),
                      assertion(test), ret(0))
        with self.assertRaisesRegex(VerificationError, "x=0") as error:
            verify(program(fn, one))
        self.assertNotIn("one@", str(error.exception))

    def test_filter_checks_transitive_callee_and_requires(self):
        successor = function(ret(binary("x", "+", 1)), name="succ",
                             requires=[binary("x", "<", MAX)], ensures=[binary("result", ">", "x")])
        caller = function(ret(call("succ", "x")), ensures=[binary("result", ">", "x")])
        ir = program(caller, successor, function(ret(call("argc")), name="outside"))
        with self.assertRaisesRegex(VerificationError, rf"precondition of succ.*x={MAX}"):
            verify(ir, "f")
        caller["requires"] = [binary("x", "<", MAX)]
        self.assertEqual([r.name for r in verify(ir, "f")], ["succ", "f"])
        successor["body"] = [ret("x")]
        with self.assertRaisesRegex(VerificationError, "succ.gd.*postcondition"):
            verify(ir, "f")

    def test_short_circuit_cannot_leak_verified_callee_facts(self):
        # This partial function returns only for x != 0. Calling it on a
        # skipped RHS must not eliminate caller states where x == 0.
        zero = binary("x", "==", 0)
        spin = function(loop(zero, []), ret(True), name="spin", typ="bool",
                        ensures=[binary("x", "!=", 0)])
        test = binary(zero, "||", call("spin", "x", typ="bool"))
        caller = function(node("let", name="ok", value=test), ret("x"), ensures=[binary("result", "!=", 0)])
        with self.assertRaisesRegex(VerificationError, "postcondition.*x=0"):
            verify(program(caller, spin))

    def test_missing_contract_does_not_imply_behavior(self):
        caller = function(ret(call("identity", "x")), ensures=[binary("result", "==", "x")])
        with self.assertRaisesRegex(VerificationError, "postcondition.*identity@"):
            verify(program(caller, function(ret("x"), name="identity")))

    def test_imported_postcondition_includes_proved_definedness(self):
        post = binary(binary(0, "/", "result"), "==", 0)
        callee = function(ret(1), name="one", ensures=[post])
        caller = function(ret(binary(17, "%", call("one", "x"))))
        verify(program(caller, callee))
        callee["body"] = [ret("x")]
        with self.assertRaisesRegex(VerificationError, "one.gd.*nonzero divisor.*x=0"):
            verify(program(caller, callee))

    def test_void_fallthrough_checks_postconditions_and_propagates_partiality(self):
        callee = function(loop(binary("x", "==", 0), []), name="check", typ="void",
                          ensures=[binary("x", "!=", 0)])
        caller = function(node("expr", value=call("check", "x", typ="void")),
                          ret(binary(1, "/", "x")))
        reports = verify(program(caller, callee))
        self.assertTrue(all(not report.terminates for report in reports))
        callee["body"].clear()
        with self.assertRaisesRegex(VerificationError, "check.gd.*postcondition.*x=0"):
            verify(program(caller, callee))


class VerifyCLI(unittest.TestCase):
    def test_project_and_files_use_compiler_ir(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "src").mkdir()
            (root / "gordon.toml").write_text('[package]\nname = "example"\nversion = "1.0.0"\n')
            files = [root / "src/lib.gd", root / "src/other.gd"]
            for path in files:
                path.touch()
            data = program(function(ret("x"), ensures=[binary("result", "==", "x")]))
            with patch("gordon.verify._compiler", return_value="gordonc"), \
                 patch("gordon.verify.subprocess.run") as run, \
                 contextlib.redirect_stdout(io.StringIO()) as out, \
                 contextlib.redirect_stderr(io.StringIO()) as err:
                run.return_value = subprocess.CompletedProcess([], 0, json.dumps(data).encode())
                for paths in ([root], files):
                    self.assertEqual(main(["--function", "f", *map(str, paths)]), 0, err.getvalue())
                    self.assertEqual(run.call_args.args[0], ["gordonc", "--dump-ir", "--lib", *files])
                self.assertIn("verified f", out.getvalue())
                self.assertEqual(main([str(root), "--function", "unknown"]), 1)
                self.assertIn("unknown function", err.getvalue())
                run.return_value = subprocess.CompletedProcess([], 1, b"")
                self.assertEqual(main([str(root)]), 1)


if __name__ == "__main__":
    unittest.main()
