"""Cross-check binary64 proofs, runtime traps and replay against native Gordon."""

import json
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

from gordon.verify import VerificationError, verify
from gordon.verify.solver import Solver


CLI = Path(__file__).resolve().parents[1] / "bin/gordon"


class FloatProofs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name) / "float.gd"
        self.binary = self.source.with_suffix("")
        self.trace = self.source.parent / "trace"

    def cli(self, *args, status=0):
        run = subprocess.run([CLI, *args], capture_output=True, timeout=20, text=True)
        self.assertEqual(run.returncode, status, run.stderr + run.stdout)
        return run.stderr if status else run.stdout

    def check(self, source, *flags):
        self.source.write_text(source)
        self.cli("verify", self.source, "-o", self.binary, *flags)
        return subprocess.run([self.binary], capture_output=True, check=True, timeout=3)

    def failure(self, source, reason, *flags):
        self.source.write_text(source)
        error = self.cli("verify", self.source, *flags, status=1)
        self.assertIn(reason, error)
        return error

    def test_bit_patterns_arithmetic_and_ieee_comparisons(self):
        self.check("""
            const NEG_ZERO: f64 = -0.0;
            fn words(n: i64, x: f64) {
                assert(f64_bits(f64_from_bits(n)) == n);
                assert(f64_bits(-x) == (f64_bits(x) ^ 0x8000000000000000));
                assert(f64_bits(f64_from_bits(f64_bits(x))) == f64_bits(x));
            }
            fn main() {
                let snan = f64_from_bits(0xfff000000000002a);
                words(0xfff000000000002a, snan);
                assert(f64_bits(-snan) == 0x7ff000000000002a);
                assert(snan != snan && !(snan == snan));
                assert(!(snan < 1.0 || snan <= 1.0 || 1.0 > snan || 1.0 >= snan));
                assert(NEG_ZERO == 0.0 && NEG_ZERO >= 0.0 && NEG_ZERO <= 0.0);
                assert(f64_bits(sqrt(NEG_ZERO)) == 0x8000000000000000);
                let inf = 1.0 / 0.0;
                assert(1.0 / NEG_ZERO == -inf && inf > 1.0 && -inf < -1.0);
                let canonical = 0x7ff8000000000000;
                assert(f64_bits(snan + 1.0) == canonical);
                assert(f64_bits(inf - inf) == canonical);
                assert(f64_bits(0.0 * inf) == canonical);
                assert(f64_bits(0.0 / 0.0) == canonical);
                assert(f64_bits(sqrt(-1.0)) == canonical);
                assert(f64_bits(sqrt(2.0)) == 0x3ff6a09e667f3bcd);
                assert(0.1 + 0.2 != 0.3);
                assert(1.0 + f64_from_bits(0x3ca0000000000000) == 1.0);
                assert(f64_bits(f64_from_bits(3) / 2.0) == 2);
                assert(f64_bits(f64_from_bits(1) / 2.0) == 0);
                assert(f64_from_bits(0x7fefffffffffffff) * 2.0 == inf);
            }
        """)

    def test_conversions_and_half_open_trap_boundary(self):
        self.check("""
            fn cast(x: f64) -> i64
                requires -9223372036854775808.0 <= x && x < 9223372036854775808.0;
                ensures result == to_i64(x);
            { return to_i64(x); }
            fn main() {
                assert(cast(-1.9) == -1 && cast(1.9) == 1);
                assert(cast(-9223372036854775808.0) == -9223372036854775808);
                assert(cast(f64_from_bits(0x43dfffffffffffff)) == 9223372036854774784);
                assert(to_f64(9007199254740993) == 9007199254740992.0);
                assert(to_f64(-9007199254740995) == -9007199254740996.0);
            }
        """)
        for value in ("to_f64(9223372036854775807)", "f64_from_bits(0xc3e0000000000001)",
                      "0.0 / 0.0", "1.0 / 0.0", "-1.0 / 0.0"):
            with self.subTest(value=value):
                error = self.failure("fn main(){ let i = to_i64(" + value + "); }",
                                     "cannot prove to_i64 range")
                self.assertIn("to_i64(f64_from_bits(0x", error)
                self.cli("build", self.source, "-o", self.binary)
                run = subprocess.run([self.binary], capture_output=True, timeout=3)
                self.assertEqual(run.returncode, 101)

    def test_contract_definedness_short_circuit_and_missing_facts(self):
        self.check("""
            fn clipped(x: f64) -> f64
                ensures to_i64(result) == 0;
            { if x > -1.0 && x < 1.0 { return x; } return 0.0; }
            fn check(x: f64) {
                assert(!(x > -1.0 && x < 1.0) || to_i64(x) == 0);
                assert(to_i64(clipped(x)) == 0);
            }
            fn main() { check(0.0 / 0.0); }
        """)
        for clause in ("requires to_i64(x) == 0;", "ensures to_i64(x) == 0;"):
            self.failure("fn unsafe(x: f64) " + clause + " {}", "cannot prove to_i64 range")
        self.failure("fn bad(x: f64) requires x < x; {}", "inconsistent preconditions")
        error = self.failure("""
            fn opaque() -> f64 { return 0.0; }
            fn main() { let n = to_i64(opaque()); }
        """, "cannot prove to_i64 range")
        self.assertRegex(error, r"opaque@\d+:\d+=f64_from_bits\(0x[0-9a-f]{16}\)")
        error = self.failure("""
            fn fail(x: f64) requires f64_bits(x) == 0xfff000000000002a;
            { assert(x == x); }
        """, "cannot prove assertion")
        self.assertIn("x=f64_from_bits(0xfff000000000002a)", error)

    def test_nested_payload_and_control_flow_preserve_raw_words(self):
        self.check("""
            struct Box { value: f64 }
            enum Item { Empty, Number(Box) }
            fn check(p: Item, flip: bool) {
                match p {
                    Empty => {}
                    Number(box) => {
                        var x = box.value;
                        if flip { x = -x; }
                        if flip { x = -x; }
                        assert(f64_bits(x) == f64_bits(box.value));
                    }
                }
            }
            fn main() { check(Number(Box(f64_from_bits(0xfff000000000002a))), true); }
        """)

    def test_loop_havoc_and_quantified_conversions(self):
        self.check("""
            fn main() {
                var x = -0.0;
                for i in 0..3 invariant to_i64(x) == 0; { x = -x; }
                assert(to_i64(x) == 0);
                assert(forall(i in -2..3, to_i64(to_f64(i)) == i));
                assert(count_if(i in 0..3, to_f64(i) < 2.0) == 2);
            }
        """)
        error = self.failure("""
            fn main() {
                var x = 0.0;
                for i in 0..3 invariant x == 0.0; { x = -x; }
                assert(f64_bits(x) == 0);
            }
        """, "cannot prove assertion")
        self.assertRegex(error, r"x@loop:\d+=f64_from_bits\(0x8000000000000000\)")
        error = self.failure("""
            fn main() {
                assert(forall(i in 0..2, to_i64(f64_from_bits(0x43dfffffffffffff + i)) >= 0));
            }
        """, "cannot prove to_i64 range")
        self.assertRegex(error, r"i@forall:\d+=1")

    def test_vecf_initialization_copy_snapshots_and_imported_predicates(self):
        self.check("""
            fn copy(a: vecf) -> vecf
                ensures len(result) == len(a);
                ensures forall(i in 0..len(a), f64_bits(result[i]) == f64_bits(a[i]));
            {
                let b = vecf(len(a));
                for i in 0..len(a)
                    invariant forall(j in 0..i, f64_bits(b[j]) == f64_bits(a[j]));
                { b[i] = a[i]; }
                return b;
            }
            fn swap(a: vecf)
                requires len(a) == 2;
                modifies a;
                ensures f64_bits(a[0]) == f64_bits(old(a)[1]);
                ensures f64_bits(a[1]) == f64_bits(old(a)[0]);
            {
                let t = a[0];
                a[0] = a[1];
                a[1] = t;
            }
            fn main() {
                let a = vecf(2);
                assert(f64_bits(a[0]) == 0);
                a[0] = -0.0;
                a[1] = f64_from_bits(0xfff000000000002a);
                let b = copy(a);
                swap(b);
                assert(f64_bits(b[0]) == 0xfff000000000002a);
                assert(f64_bits(b[1]) == 0x8000000000000000);
                assert(f64_bits(a[0]) == 0x8000000000000000);
            }
        """, "--emit-smt", self.trace)
        self.cli("replay", self.trace, "--binary", self.binary)

    def test_affine_preserves_raw_float_contract_and_rejects_wrong_sign(self):
        source = (CLI.parents[1] / "examples/proofs/affine.gd").read_text()
        self.check(source, "--total", "--erase-contracts", "--emit-smt", self.trace)
        self.cli("replay", self.trace, "--source", self.source, "--binary", self.binary)

        wrong = source.replace("scale * values[i] + bias", "scale * values[i] - bias")
        error = self.failure(wrong, "cannot prove invariant preservation", "--total")
        self.assertIn("counterexample", error)

    def test_vecf_witnesses_and_safety(self):
        error = self.failure("""
            fn bump(a: vecf)
                requires len(a) > 0;
                modifies a;
                ensures a[0] == old(a)[0] + 1.0;
            { a[0] = a[0] + 1.0; }
        """, "cannot prove postcondition")
        self.assertRegex(error, r"a@\d+:\d+\[0\]=f64_from_bits\(0x[7f]ff[0-9a-f]{13}\)")
        self.failure("fn main() { let a = vecf(1); a[1] = 0.0; }", "vecf write at index=1")
        self.failure("fn main() { let a = vecf(1 << 60); }", "cannot prove allocation size")
        self.failure("fn bad(a: vecf) { a[0] = 0.0; }", "unsupported write")

    def test_replay_of_integer_json_and_fp_queries(self):
        source = """
            const NEG_ZERO: f64 = -0.0;
            fn root(x: f64) -> f64
                requires x >= 0.0;
                ensures result >= 0.0 && f64_bits(result) == f64_bits(sqrt(x));
            { return sqrt(x); }
            fn main() {
                print(NEG_ZERO); println(root(4.0));
                eprint(1.0); eprintln(2.0);
            }
        """
        self.check(source, "--allow-io", "--emit-smt", self.trace, "--erase-contracts")
        self.cli("replay", self.trace, "--binary", self.binary)
        for file in self.trace.glob("*.smt2"):
            script = file.read_text()
            with Solver(5000) as solver:
                self.assertEqual(solver._eval(script).splitlines(),
                                 re.findall(r"^; expected (.+)$", script, re.M))
        ir = json.loads((self.trace / "program.json").read_bytes())
        literal = ir["globals"][0]["value"]
        self.assertEqual(literal["bits"], -(1 << 63))
        for value in (False, 0.5, -(1 << 63) - 1, 1 << 63):
            literal["bits"] = value
            with self.assertRaisesRegex(VerificationError, "invalid f64 literal"):
                verify(ir, function="main", allow_io=True)

    def test_io_policy_excludes_unmodeled_text_conversions(self):
        for name in ("print", "println", "eprint", "eprintln"):
            self.failure("fn main(){ " + name + "(1.0); }", "unsupported")
        for op in ('parse_float("1.0")', "str_float(1.0)"):
            self.failure("fn main(){ let x = " + op + "; }", "unsupported", "--allow-io")
        self.failure("fn main(){ print(to_i64(1.0 / 0.0)); }", "to_i64 range", "--allow-io")
