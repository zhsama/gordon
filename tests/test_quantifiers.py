"""Cross-check bounded quantifiers in the native compiler, verifier and SMT trace."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from gordon.verify import main as verify_main
from gordon.verify.quantifiers import bind
from gordon.verify.solver import Solver

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/gordon"


class QuantifiedProgram(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="gordon quantified ")
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.file = self.directory / "main.gd"
        self.binary = self.directory / "a.out"

    def cli(self, *args, status=0):
        result = subprocess.run([CLI, *args], cwd=self.directory, capture_output=True,
                                timeout=25, text=True)
        self.assertEqual(result.returncode, status, result.stderr)
        return result.stdout if status == 0 else result.stderr

    def check_failure(self, source, message, *, trap=None):
        self.file.write_text(source)
        error = self.cli("verify", self.file, "--total", status=1)
        self.assertIn(message, error)
        if trap is not None:
            self.cli("build", self.file, "-o", self.binary)
            run = subprocess.run([self.binary], capture_output=True, timeout=3, text=True)
            self.assertEqual(run.returncode, 101)
            self.assertIn(trap, run.stderr)
        return error


class Quantifiers(QuantifiedProgram):
    def test_symbolic_array_prefix_and_first_match_are_inductive(self):
        trace = self.directory / "trace"
        out = self.cli("verify", ROOT / "examples/proofs/quantified.gd",
                       "-o", self.binary, "--emit-smt", trace)
        self.assertIn("verified first_negative", out)
        self.assertIn("verified fill", out)
        self.assertIn("invariant preservation", out)
        subprocess.run([self.binary], check=True, timeout=3)
        for script in trace.glob("*.smt2"):
            commands = script.read_text()
            with Solver(5000) as z3:
                answers = z3._eval(commands).splitlines()
            self.assertEqual(answers, re.findall(r"^; expected (.+)$", commands, re.M))

    def test_signed_ranges_empty_intervals_and_early_exit(self):
        self.file.write_text("""
            fn main() {
                assert(forall(i in 7..3, 2/0 == 0));
                assert(!exists(i in -1..-1, 2/0 == 0));
                assert(forall(i in -3..2, i >= -3 && i < 2));
                let hi = 9223372036854775807;
                assert(forall(i in -hi..hi, 1 < 2));
                assert(!exists(i in -hi..hi, false));
                assert(count_if(i in -hi..hi, true) == -2);
                assert(!fold_left(i in 0..1, b=true, false));
                assert(fold_left(i in 1..1, b=true, false));
                assert(exists(i in hi-2..hi, i == hi-1));
                assert(!forall(i in -hi..hi, i == 0));
                assert(exists(i in 0..4, i == 0 || 1/(i-1) > 0));
                assert(!forall(i in 0..4, i != 0 && 1/(i-1) > 0));
            }
        """)
        for flags in ([], ["--scalar"]):
            self.cli("build", self.file, *flags, "-o", self.binary)
            subprocess.run([self.binary], check=True, timeout=3)
        # Static safety is deliberately stronger than early runtime exit.
        error = self.cli("verify", self.file, status=1)
        self.assertIn("nonzero divisor", error)
        self.assertRegex(error, r"i@exists:\d+=1")

    def test_nested_binders_and_quantified_boolean_results(self):
        self.file.write_text("""
            fn nonnegative(a: vec) -> bool
                ensures result == !exists(i in 0..len(a), a[i] < 0);
            { return forall(j in 0..len(a), a[j] >= 0); }
            fn main() {
                let a = vec(32);
                assert(nonnegative(a));
                a[30] = -1;
                assert(!nonnegative(a));
                assert(forall(i in 0..4, exists(j in i..i+1, i == j)));
                assert(!exists(i in 1..4, forall(j in 0..4, j != i)));
            }
        """)
        self.cli("verify", self.file, "-o", self.binary)
        subprocess.run([self.binary], check=True, timeout=3)
        bad = "fn main(){assert(exists(i in 0..3, forall(j in 0..3, i==j)));}"
        self.check_failure(bad, "cannot prove assertion", trap="assertion failed")

    def test_witness_is_not_restricted_to_small_models_or_the_first_read(self):
        self.check_failure("""
            fn wrong(n: i64)
                requires n > 5000;
            { assert(forall(j in 0..n, j != 4901)); }
            fn main() { wrong(5001); }
        """, "cannot prove assertion", trap="assertion failed")
        self.check_failure("""
            fn impossible(a: vec)
                requires forall(i in 0..len(a), a[i] > 0);
                requires exists(i in 0..len(a), a[i] == 0);
            {}
        """, "vacuous")
        self.check_failure("""
            fn main() {
                let b = buf(12);
                b[11] = 2;
                assert(forall(j in 0..len(b), b[j] == 0));
            }
        """, "cannot prove assertion", trap="assertion failed")
        self.check_failure("""
            fn main() {
                let b = buf(8);
                assert(forall(j in 0..9, b[j] == 0));
            }
        """, "index bounds", trap="bounds")

    def test_large_pointwise_postcondition_replays_and_exposes_wrong_last_cell(self):
        source = """
            fn flip(a: vec)
                modifies a;
                ghost ensures forall(i in 0..len(a), a[i] != old(a)[i] && (old(a)[i] ^ 9) == a[i]);
            {
                for i in 0..len(a)
                    ghost invariant forall(k in 0..i, (old(a)[k] ^ 9) == a[k]);
                    ghost invariant forall(k in 0..i, a[k] != old(a)[k]);
                    ghost invariant forall(k in i..len(a), a[k] == old(a)[k]);
                { a[i] = a[i] ^ 9; }
            }
            fn main() {
                let a = vec(65537);
                a[0] = 5;
                a[256] = -19;
                a[1024] = 31;
                a[65536] = 11;
                flip(a);
                assert(a[0] == 12 && a[17] == 9 && a[65536] == 2);
            }
        """
        self.file.write_text(source)
        trace = self.directory / "trace"
        out = self.cli("verify", self.file, "--total", "-o", self.binary, "--emit-smt", trace)
        self.assertRegex(out, r"verified main: .* 0 unreachable obligations")
        self.cli("replay", trace, "--source", self.file, "--binary", self.binary)
        subprocess.run([self.binary], check=True, timeout=3)
        error = self.check_failure(source.replace("== 2);", "== 3);"), "cannot prove assertion", trap="assertion")
        self.assertIn("[65536]=2", error)

    def test_pointwise_model_cannot_constrain_cells_outside_the_range(self):
        source = """
            fn mark(a: vec)
                requires len(a) > 64;
                modifies a;
                ghost ensures forall(i in 0..64, a[i] == old(a)[i]);
            { a[64] = 9; }
            fn main() { let a = vec(65); mark(a); assert(a[64] == 0); }
        """
        # Extending the equality to index 64 would hide this counterexample.
        self.check_failure(source, "cannot prove assertion", trap="assertion")
        # With the last cell specified, the same extension would rule out the whole path.
        fixed = source.replace("modifies a;", "modifies a; ensures a[64] == 9;")
        self.file.write_text(fixed.replace("assert(a[64] == 0)", "assert(a[64] == 9)"))
        self.assertRegex(self.cli("verify", self.file, "--total"), r"verified main: .* 0 unreachable obligations")

    def test_quantified_parameters_enforce_preconditions_in_both_modes(self):
        self.check_failure("""
            fn positive(a: vec)
                requires forall(j in 0..len(a), a[j] > 0);
            { if len(a) > 0 { assert(a[0] > 0); } }
            fn main() { positive(vec(2)); }
        """, "precondition of positive", trap="precondition failed")

    def test_vectorized_byte_witnesses_and_counterexamples_respect_early_exit(self):
        self.file.write_text("""
            fn query(s:str, key:i64, start:i64) {
                println(exists(i in start..len(s), s[i] == key));
                println(exists(i in start..len(s), key != s[i]));
                println(forall(i in start..len(s), key == s[i]));
                println(forall(i in start..len(s), s[i] != key));
                println(exists(i in start..len(s), s[i] == 255));
                println(forall(i in start..len(s), s[i] != i));
            }
            fn main(){
                let s=read_stdin();
                for start in 0..18 {
                    query(s,0,start); query(s,128,start); query(s,255,start);
                    query(s,-1,start); query(s,256,start);
                }
                if len(s) > 0 {
                    let first=s[0];
                    assert(exists(i in 0..len(s)+1, s[i]==first));
                    assert(!forall(i in 0..len(s)+1, s[i]!=first));
                }
            }
        """)
        for flags in ([], ["--scalar"]):
            self.cli("build", self.file, *flags, "-o", self.binary)
            for data in (b"", bytes(32), b"\x80"*63, bytes(range(256)),
                         b"a"*31 + b"\xff" + b"a"*32 + b"\x80", b"\xff"*33):
                expected = []
                for start in range(18):
                    tail = data[start:]
                    for key in (0, 128, 255, -1, 256):
                        expected.extend((any(b == key for b in tail), any(b != key for b in tail),
                                         all(b == key for b in tail), all(b != key for b in tail),
                                         255 in tail, all(i != b for i, b in enumerate(tail, start))))
                actual = subprocess.check_output([self.binary], input=data, timeout=3)
                self.assertEqual(actual, "".join(f"{v}\n" for v in expected).lower().encode())

    def test_symbolic_string_equality_compares_only_visible_bytes(self):
        for impossible in ("exists(i in 0..1, a != b)",
                           "!forall(i in 0..1, a == b)",
                           "forall(i in 0..2, exists(j in i..3, a != b))"):
            with self.subTest(predicate=impossible):
                self.check_failure("""
                    fn impossible(a: str, b: str)
                        requires len(a) == 0 && len(b) == 0;
                        requires """ + impossible + """;
                        ensures false;
                    {}
                """, "vacuous: inconsistent preconditions")

    def test_imported_predicate_definedness_and_nested_symbolic_bounds(self):
        self.file.write_text("""
            fn prefix(a: vec) -> i64
                ensures forall(i in 0..result, a[i] == 0);
            { return 0; }
            fn main() {
                let a = vec(1);
                let n = prefix(a);
                if n > 0 { assert(a[n-1] == 0); }
                assert(exists(i in -2..0,
                    forall(j in 0..i, forall(k in -2..j, j*j <= i+2))));
            }
        """)
        self.cli("verify", self.file, "--total", "-o", self.binary)
        subprocess.run([self.binary], check=True, timeout=3)

    def test_nested_predicates_distinguish_operator_array_and_captured_index(self):
        for n, bad in [(2, "forall(j in 0..2, a[p] == b[j])"),
                       (1, "forall(j in 0..1, a[1-p] == a[j])"),
                       (2, "exists(j in 0..2, a[p] == a[j])")]:
            text = f"""
                fn main() {{
                    let a = vec(2);
                    let b = vec(2);
                    a[1] = 1;
                    b[0] = 1;
                    b[1] = 1;
                    assert(forall(p in 1..2, !forall(j in 0..{n}, a[p] == a[j])));
                    assert(forall(p in 1..2, !({bad})));
                }}
            """
            self.check_failure(text, "counterexample", trap="assertion")

    def test_nested_window_feasibility_and_replay(self):
        source = """
            fn pairs(s: str, start: i64)
                requires start >= 0 && start <= len(s);
                requires len(s) - start <= 1;
                ghost ensures forall(i in start..len(s), s[i] >= 0);
                ghost ensures forall(i in start..len(s) - 1, forall(j in 0..2, s[i + j] >= 0));
            {}
        """
        self.file.write_text(source)
        trace = self.directory / "trace"
        out = self.cli("verify", self.file, "--total", "--emit-smt", trace)
        self.assertIn("1 unreachable obligations", out)
        self.cli("replay", trace, "--source", self.file)

        self.file.write_text(source.replace("<= 1;", "== 2;"))
        self.assertIn("2 index bounds", self.cli("verify", self.file, "--total"))
        self.check_failure(source.replace("start..len(s) - 1", "start..len(s)"), "cannot prove index bounds")

    def test_nested_witnesses_can_have_distinct_coordinates(self):
        for conclusion in [
            "forall(i in 0..3, forall(j in i..4, i == j))",
            "!exists(i in 1..3, exists(j in i+1..4, j > i))",
            "forall(i in 0..17, forall(j in i..18, j <= 16 || i != 9))",
        ]:
            with self.subTest(conclusion=conclusion):
                self.check_failure("fn main(){assert(" + conclusion + ");}",
                                   "counterexample", trap="assertion")

    def test_least_counterexample_respects_the_signed_range(self):
        source = """
            fn upper(a:vec)
                requires len(a)>0;
                ghost requires forall(i in 1..len(a), a[(i-1)>>1] >= a[i]);
                ghost ensures forall(k in 0..len(a), a[k] <= a[0]);
            {}
        """
        self.file.write_text(source)
        self.cli("verify", self.file, "--total")
        missing_child = source.replace("1..len(a)", "2..len(a)")
        self.check_failure(missing_child, "counterexample")

        query = Solver.query

        def interrupt(solver, formula, witness, label, *args, **kwargs):
            nonlocal hits
            if not label.endswith("(least instances)"):
                return query(solver, formula, witness, label, *args, **kwargs)
            hits += 1
            evaluate = solver._eval

            def timeout(commands):
                if "(check-sat" in commands:
                    # Keep declarations and the push/pop pair in the real solver.
                    evaluate(commands.split("(check-sat", 1)[0])
                    return "unknown"
                if commands == "(get-info :reason-unknown)":
                    return "timeout"
                return evaluate(commands)

            with patch.object(solver, "_eval", timeout):
                return query(solver, formula, witness, label, *args, **kwargs)

        # A fallback may prove the valid heap, but a trace containing an
        # unknown is unusable. Neither mode may hide a counterexample.
        for program, record, failure in (
            (source, False, ""),
            (missing_child, False, "counterexample"),
            (source, True, "cannot record SMT trace"),
            (missing_child, True, "counterexample"),
        ):
            hits = 0
            self.file.write_text(program)
            args = [str(self.file), "--total"]
            trace = self.directory / ("heap" if program == source else "missing-child")
            if record:
                args.extend(("--emit-smt", str(trace)))
            with (patch.object(Solver, "query", interrupt), redirect_stdout(StringIO()),
                  redirect_stderr(StringIO()) as err):
                self.assertEqual(verify_main(args), int(bool(failure)), err.getvalue())
            self.assertEqual(hits, 2 if record else 1)
            if failure:
                self.assertIn(failure, err.getvalue())
            self.assertFalse((trace / "report.json").exists())

        self.check_failure("""
            fn signed()
                requires forall(i in -2..0, i<0);
                ensures forall(k in -9223372036854775807-1..1, k > -9223372036854775807-1);
            {}
        """, "counterexample")

    def test_inner_witness_can_depend_on_the_outer_index_and_be_absent(self):
        source = """
            fn f()
                requires forall(i in 0..3, exists(j in i..i+1, j==i));
                ensures forall(i in 0..3, exists(j in i..i+1, j==0));
            {}
        """
        self.check_failure(source, "counterexample")
        self.check_failure(source.replace("i..i+1, j==0", "i..2, j==i"), "counterexample")

    def test_short_models_cannot_hide_inconsistent_outer_or_dependent_ranges(self):
        prefix = """
            fn f(n:i64)
                requires forall(i in 0..3, i<n);
                requires exists(i in 0..n, i==2);
                requires !exists(i in 1..n, i<0);
        """
        for impossible in (
            "forall(i in 0..19, i != 18)",
            "forall(i in -2..3, i >= 0)",
            "forall(i in 0..3, forall(j in 0..16+i, j < 16))",
            "!exists(i in 0..3, exists(j in i-1..i, j == -1))",
        ):
            with self.subTest(impossible=impossible):
                self.check_failure(prefix + f"requires {impossible}; {{}}", "vacuous")
        # This path has no small model and must use the unbounded fallback.
        self.file.write_text(prefix + """
            requires exists(i in 0..3, exists(j in 0..16+i, j == 17));
            { assert(n > 2); }
        """)
        self.cli("verify", self.file, "--total")

    def test_counts_and_dependent_ranges_need_full_coverage(self):
        source = """
            fn main() {
                let data = "0123456789abcdef!";
                let n = count_if(k in 0..16, data[k] != 0);
                assert(n == 16 && forall(i in 0..2, forall(j in i..16-i, data[j] != '!')));
            }
        """
        self.file.write_text(source)
        self.cli("verify", self.file, "--total")
        # The last byte changes either the count or the dependent predicate.
        # A model restricted to the first sixteen cells misses both failures.
        for mutated in (source.replace("0..16", "0..17"), source.replace("16-i", "16+i")):
            with self.subTest(source=mutated):
                self.check_failure(mutated, "counterexample", trap="assertion")

    def test_literal_count_preserves_exclusive_end_and_last_cell(self):
        error = self.check_failure("""
            fn main() {
                let a = vec(18);
                a[0] = 1;
                a[16] = 1;
                a[17] = 1;
                assert(count_if(k in 1..17, a[k] == 1) == 1);
                assert(count_if(k in 17..1, a[k] == 1) == 0);
                assert(count_if(k in 1..17, a[k] == 1) == 0);
            }
        """, "cannot prove assertion", trap="assertion")
        self.assertIn("main.gd:9:", error)

    def test_inconclusive_prechecks_cannot_contaminate_the_exact_query(self):
        with Solver(5000, StringIO()) as solver:
            evaluate = solver._eval
            q = bind(solver, "forall", solver.fresh("i64"), "true", [])
            x = solver.fresh("i64", "x")
            goal = f"(and {q} (= {x} #x0000000000000017))"

            def inconclusive(commands):
                if "(get-info :reason-unknown)" in commands:
                    return "timeout"
                if "check-sat-using" in commands and "define-fun" in commands:
                    # Retain an inconsistent trial frame until the solver pops it.
                    evaluate(commands.split("(check-sat-using")[0] + "(assert false)")
                    return "unknown"
                return evaluate(commands)

            with patch.object(solver, "_eval", side_effect=inconclusive):
                self.assertEqual(solver.check(goal, witness=True), "x=23")
            self.assertIn("; expected unknown", solver.trace.getvalue())

    def test_scope_purity_and_types(self):
        for body in (
            "assert(forall(i in 0..1, i == 0)); println(i);",
            "let j=4; assert(forall(j in 0..5, true));",
            "assert(exists(i in 0..1, i));",
            "assert(forall(i in 0..true, true));",
            "assert(forall(i in 0..argc(), true));",
            "assert(exists(i in 0..4, len(buf(i)) == i));",
            "assert(forall(result in 0..4, true));",
            "assert(count_if(i in 0..3, true));",
            "let n=count_if(i in 1..4, i);",
            "let n=count_if(i in 1..4, argc()==i);",
        ):
            with self.subTest(body=body):
                self.file.write_text("fn main() { " + body + " }")
                self.assertIn("error:", self.cli("check", self.file, status=1))
