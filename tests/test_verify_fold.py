"""Check ordered scalar folds against native execution and replayable proofs."""

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from gordan.verify import VerificationError, verify


CLI = Path(__file__).resolve().parents[1] / "bin/gordan"


class ScalarFoldProofs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name) / "fold.gd"
        self.trace = self.source.parent / "trace"
        self.binary = self.source.with_suffix("")

    def cli(self, *args, status=0):
        run = subprocess.run([CLI, *args], capture_output=True, text=True, timeout=25)
        self.assertEqual(run.returncode, status, run.stdout + run.stderr)
        return run.stderr if status else run.stdout

    def prove(self, source):
        shutil.rmtree(self.trace, ignore_errors=True)
        self.source.write_text(source)
        self.cli("verify", self.source, "--total", "--emit-smt", self.trace,
                 "--erase-contracts", "-o", self.binary)
        subprocess.run([self.binary], check=True, timeout=3)
        self.cli("replay", self.trace, "--source", self.source, "--binary", self.binary)

    def prove_replay(self, source):
        shutil.rmtree(self.trace, ignore_errors=True)
        self.source.write_text(source)
        self.cli("verify", self.source, "--total", "--emit-smt", self.trace)
        self.cli("replay", self.trace, "--source", self.source)

    def failure(self, source, reason, *extra):
        self.source.write_text(source)
        error = self.cli("verify", self.source, "--total", *extra, status=1)
        self.assertIn(reason, error)
        return error

    def test_same_step_shape_at_distinct_types_and_raw_float_bits(self):
        self.prove("""
            fn main() {
                let bits = 0x7ff000000000002a;
                let nan = f64_from_bits(bits);
                let a = fold_left(i in -1..2, x=-1, x);
                let u = fold_left(i in -1..2, x=~0u64, x);
                let b = fold_left(i in -1..2, x=true, x);
                let f = fold_left(i in -1..2, x=nan, x);
                assert(a == -1 && u == 18446744073709551615u64 && b && f64_bits(f) == bits);
                assert(f64_bits(fold_left(i in 0..1, x=f, x+1.0)) == 0x7ff8000000000000);
                assert(f64_bits(fold_left(i in 0..2, x=-0.0, x*2.0)) == -9223372036854775808);
                assert(f64_bits(fold_left(i in 2..-1, x=nan, x*2.0)) == bits);
                assert(fold_left(i in 1..-1, x=u, x/0u64) == u);
                assert(fold_left(i in -1..2, x=u, x+u64(i)+1u64) == 2u64);
            }
        """)
        self.failure("""
            fn wrong() {
                let a = fold_left(i in 0..2, x=0.0, x);
                let b = fold_left(i in 0..2, x=-0.0, x);
                assert(f64_bits(a) == f64_bits(b));
            }
        """, "counterexample")
        self.failure("fn main(){let x=fold_left(i in 1..-1, x=1u64/0u64, x);}", "nonzero divisor")

    def test_symbolic_float_prefix_preserves_rounding_order(self):
        source = """
            fn sum(a:vecf, seed:f64) -> f64
                ghost ensures f64_bits(result) == f64_bits(fold_left(k in 0..len(a), t=seed, t+a[k]));
            {
                var s=seed;
                for i in 0..len(a)
                    ghost invariant f64_bits(s) == f64_bits(fold_left(j in 0..i, x=seed, x+a[j]));
                { s=s+a[i]; }
                return s;
            }
            fn main() {
                let f=vecf(2);
                f[0]=1.0;
                f[1]=-9007199254740992.0;
                assert(f64_bits(sum(f,9007199254740992.0))==0);
            }
        """
        self.prove(source)
        error = self.failure(source.replace("s=s+a[i]", "s=s-a[i]"), "cannot prove invariant preservation")
        self.assertIn("counterexample", error)
        self.assertIn("seed=f64_from_bits(", error)

    def test_symbolic_boolean_suffix_and_unsigned_prefix(self):
        source = """
            fn skip(n:i64, b:bool) requires n>0; {
                assert(fold_left(i in 0..n, x=b, !x) == fold_left(j in 1..n, y=!b, !y));
            }
            fn sum(a:vec, seed:u64) -> u64
                ghost ensures result == fold_left(k in 0..len(a), t=seed, t+u64(a[k]));
            {
                var s=seed;
                for i in 0..len(a)
                    ghost invariant s == fold_left(j in 0..i, x=seed, x+u64(a[j]));
                { s=s+u64(a[i]); }
                return s;
            }
            fn main() {
                skip(3,true);
                let a=vec(2);
                a[0]=-1;
                a[1]=2;
                assert(sum(a,0u64)==1u64);
            }
        """
        self.prove(source)
        self.failure(source.replace("y=!b", "y=b"), "counterexample")
        error = self.failure("""
            fn wrong(seed:u64) requires seed == ~0u64; {
                assert(fold_left(i in 0..1, x=seed, x+1u64) > seed);
            }
        """, "cannot prove assertion")
        self.assertIn("seed=18446744073709551615", error)

    def test_sparse_fold_after_pointwise_update(self):
        source = """
            fn negate(a: vec)
                modifies a;
                ghost ensures forall(i in 0..len(a), a[i] == -old(a)[i]);
            {
                for i in 0..len(a)
                    ghost invariant forall(k in 0..i, a[k] == -old(a)[k]);
                    ghost invariant forall(k in i..len(a), a[k] == old(a)[k]);
                { a[i] = -a[i]; }
            }
            fn collect(a: vec) -> i64
                ghost ensures result == fold_left(i in 1..len(a), x=5, if a[i]==0 {x} else {a[i]-x});
            {
                return fold_left(i in 1..len(a), x=5, if a[i]==0 {x} else {a[i]-x});
            }
            fn main() {
                let a = vec(100003);
                a[100002] = 6;
                a[0] = 8;
                a[301] = 9;
                a[301] = 3;
                negate(a);
                let n = collect(a);
                assert(n == fold_left(j in 1..len(a), y=5, if a[j]==0 {y} else {a[j]-y}));
            }
        """
        self.prove(source)
        error = self.failure(source.replace("n ==", "n !="), "counterexample")
        self.assertRegex(error, r"collect@\d+:\d+=2\b")

    def test_sparse_fold_cannot_skip_nonidentity_steps(self):
        # The last stored value is 4, but a later unwritten cell resets the fold.
        self.failure("""
            fn main() {
                let a = vec(77777);
                a[202] = 4;
                assert(fold_left(i in 0..len(a), v=5, a[i]) == 4);
            }
        """, "counterexample")

    def test_sparse_fold_exact_value_after_pointwise_contract_and_mutants(self):
        source = (CLI.parents[1] / "examples/proofs/parallel.gd").read_text()
        exact = source.replace(
            "assert(sum == fold_left(k in 0..len(samples), total = 17, total + samples[k]));",
            "assert(sum == 701);",
        )
        self.prove(exact)
        self.prove(exact.replace("sum_samples(samples, 17)", "sum_samples(samples, -17)")
                        .replace("sum == 701", "sum == 667"))
        self.prove(exact.replace("samples[131076] = 9223372036854775807;",
                                 "samples[len(samples) - 1] = 9223372036854775807;"))

        error = self.failure(exact.replace("sum == 701", "sum == 702"), "counterexample")
        self.assertRegex(error, r"sum_samples@\d+:\d+=701\b")
        error = self.failure(
            exact.replace("samples[65536] = 812;", "samples[65536] = 813;")
                 .replace("samples[65536] == 812", "samples[65536] == 813"),
            "counterexample",
        )
        self.assertRegex(error, r"sum_samples@\d+:\d+=702\b")

        # Weakening the pointwise contract to bounds only or leaving a gap at
        # the last cell must never verify the exact sum.
        self.failure("""
            fn bounded(samples: vec, peak: i64)
                requires peak >= 0;
                modifies samples;
                ghost ensures forall(k in 0..len(samples), -peak <= samples[k] && samples[k] <= peak);
            {
                for i in 0..len(samples)
                    ghost invariant forall(k in 0..i, -peak <= samples[k] && samples[k] <= peak);
                    ghost invariant forall(k in i..len(samples), samples[k] == old(samples)[k]);
                {
                    if samples[i] > peak { samples[i] = peak; }
                    else if samples[i] < -peak { samples[i] = -peak; }
                }
            }
            fn main() {
                let samples = vec(131077);
                samples[0] = -1000;
                bounded(samples, 1000);
                assert(fold_left(k in 0..len(samples), s = 17, s + samples[k]) == -983);
            }
        """, "counterexample")
        self.failure("""
            pure fn limited(x: i64, peak: i64) -> i64 {
                return if x > peak { peak } else if x < -peak { -peak } else { x };
            }
            fn partial_limit(samples: vec, peak: i64)
                requires len(samples) > 0 && peak >= 0;
                modifies samples;
                ghost ensures forall(k in 0..len(samples) - 1, samples[k] == limited(old(samples)[k], peak));
            {
                for i in 0..len(samples) - 1
                    ghost invariant forall(k in 0..i, samples[k] == limited(old(samples)[k], peak));
                    ghost invariant forall(k in i..len(samples), samples[k] == old(samples)[k]);
                { samples[i] = limited(samples[i], peak); }
                samples[len(samples) - 1] = 1;
            }
            fn main() {
                let samples = vec(131077);
                samples[0] = -1000;
                partial_limit(samples, 1000);
                assert(fold_left(k in 0..len(samples), s = 17, s + samples[k]) == -983);
            }
        """, "main:")

    def test_sparse_fold_noncommutative_partial_and_symbolic_bounds(self):
        noncomm = """
            fn negate(a: vec)
                modifies a;
                ghost ensures forall(i in 0..len(a), a[i] == -old(a)[i]);
            {
                for i in 0..len(a)
                    ghost invariant forall(k in 0..i, a[k] == -old(a)[k]);
                    ghost invariant forall(k in i..len(a), a[k] == old(a)[k]);
                { a[i] = -a[i]; }
            }
            fn collect(a: vec) -> i64
                ghost ensures result == fold_left(i in 1..len(a), x=5, if a[i]==0 {x} else {a[i]-x});
            {
                return fold_left(i in 1..len(a), x=5, if a[i]==0 {x} else {a[i]-x});
            }
            fn main() {
                let a = vec(100003);
                a[100002] = 6;
                a[0] = 8;
                a[301] = 9;
                a[301] = 3;
                negate(a);
                let n = collect(a);
                assert(n == 2);
            }
        """
        self.prove(noncomm)
        error = self.failure(noncomm.replace("n == 2", "n == 3"), "counterexample")
        self.assertRegex(error, r"collect@\d+:\d+=2\b")

        partial = """
            fn main() {
                let a = vec(100000);
                a[5] = 100;
                a[10] = 3;
                a[40000] = 4;
                a[50000] = 200;
                a[99999] = 300;
                assert(fold_left(i in 10..50000, s = 1, s + a[i]) == 8);
            }
        """
        self.prove(partial)
        self.failure(partial.replace("== 8", "== 208"), "counterexample")

        sym_seed = """
            fn check(seed: i64) {
                let a = vec(100000);
                a[0] = 5;
                a[50000] = -12;
                assert(fold_left(i in 0..len(a), s = seed, s + a[i]) == seed - 7);
            }
        """
        self.prove_replay(sym_seed)
        self.failure(sym_seed.replace("seed - 7", "seed - 6"), "counterexample")

        sym_high = """
            fn check(n: i64) requires 50001 <= n && n <= 100000; {
                let a = vec(100000);
                a[0] = 5;
                a[50000] = -12;
                assert(fold_left(i in 0..n, s = 17, s + a[i]) == 10);
            }
        """
        self.prove_replay(sym_high)
        self.failure(sym_high.replace("== 10", "== 11"), "counterexample")

        cond = """
            fn check(flag: bool) {
                let a = vec(100000);
                a[10] = 5;
                if flag { a[50000] = 7; }
                assert(fold_left(i in 0..len(a), s = 0, s + a[i]) == if flag { 12 } else { 5 });
            }
        """
        self.prove_replay(cond)
        self.failure(cond.replace("if flag { 12 } else { 5 }", "12"), "counterexample")

    def test_sparse_fold_scalar_types_and_soundness_negatives(self):
        self.prove("""
            fn main() {
                let a = vec(100000);
                a[10] = 5;
                a[90000] = 12;
                assert(fold_left(i in 0..len(a), s = ~0u64, s + u64(a[i])) == 16u64);
                let b = buf(100000);
                b[1] = 1;
                b[50000] = 2;
                b[99999] = 3;
                assert(fold_left(i in 0..len(b), p = false, p != (b[i] != 0)));
                let f = vecf(100000);
                f[5] = 1.0;
                f[65536] = 2.5;
                assert(fold_left(i in 0..len(f), s = 0.0, s + f[i]) == 3.5);
                assert(f64_bits(fold_left(i in 0..len(f), s = -0.0, s + f[i])) == f64_bits(3.5));
                let z = vecf(100000);
                assert(f64_bits(fold_left(i in 0..len(z), s = -0.0, s + z[i])) == 0);
                assert(fold_left(i in 0..100000, s = 0, if i == 50000 { s + 7 } else { s }) == 7);
            }
        """)
        # -0.0 + 0.0 produces +0.0, not -0.0.
        self.failure("""
            fn main() {
                let z = vecf(100000);
                assert(f64_bits(fold_left(i in 0..len(z), s = -0.0, s + z[i])) == f64_bits(-0.0));
            }
        """, "counterexample")
        # Non-identity default step, symbolic array contents, and hidden
        # inequality-guarded deviations must all fail verification.
        for bad in (
            """
                fn main() {
                    let a = vec(77777);
                    a[202] = 4;
                    assert(fold_left(i in 0..len(a), v = 5, if a[i] == 0 { v + 1 } else { v }) == 5);
                }
            """,
            """
                fn bad(a: vec) requires len(a) == 100000 && a[0] == 5; {
                    assert(fold_left(i in 0..len(a), s = 0, s + a[i]) == 5);
                }
            """,
            """
                fn main() {
                    let a = vec(100000);
                    a[10] = 5;
                    assert(fold_left(i in 0..len(a), s = 0,
                        if i > 50000 && i < 50002 { s + 1 } else { s + a[i] }) == 5);
                }
            """,
        ):
            with self.subTest(bad=bad.splitlines()[1].strip()):
                self.failure(bad, "error:")

    def test_sparse_fold_constrained_seeds_transition_reuse_and_guard_points(self):
        # Fixed regressions (class 2 & 3): constrained non-zero symbolic seeds
        # must not be pinned to zero, and one fold transition must work across
        # distinct seeds, origins, chained folds, mixed empty ranges, symbolic
        # lower/upper bounds, and guard points introduced by forall contracts.
        for name, ok_prog, bad_prog in (
            (
                "i64_eq_and_range_seeds",
                """
                    fn sum_all(a: vec, seed: i64) -> i64
                        ghost ensures result == fold_left(k in 0..len(a), s = seed, s + a[k]);
                    { return fold_left(k in 0..len(a), s = seed, s + a[k]); }
                    fn check_eq(seed: i64) requires seed == 5; {
                        let a = vec(100000);
                        a[50000] = 7;
                        assert(sum_all(a, seed) == 12);
                    }
                    fn check_range(seed: i64) requires seed > 10 && seed < 20; {
                        let a = vec(100000);
                        a[50000] = 7;
                        assert(sum_all(a, seed) == seed + 7);
                    }
                """,
                """
                    fn bad(seed: i64) requires seed == 5; {
                        let a = vec(100000);
                        a[50000] = 7;
                        assert(fold_left(i in 0..len(a), s = seed, s + a[i]) == 13);
                    }
                """,
            ),
            (
                "u64_bool_f64_constrained_seeds",
                """
                    fn sum_u(a: vec, seed: u64) -> u64
                        ghost ensures result == fold_left(k in 0..len(a), s = seed, s + u64(a[k]));
                    { return fold_left(k in 0..len(a), s = seed, s + u64(a[k])); }
                    fn parity(b: buf, init: bool) -> bool
                        ghost ensures result == fold_left(i in 0..len(b), p = init, p != (b[i] != 0));
                    { return fold_left(i in 0..len(b), p = init, p != (b[i] != 0)); }
                    fn sum_f(a: vecf, seed: f64) -> f64
                        ghost ensures f64_bits(result) == f64_bits(fold_left(k in 0..len(a), s = seed, s + a[k]));
                    { return fold_left(k in 0..len(a), s = seed, s + a[k]); }
                    fn check(su: u64, init: bool, sf: f64)
                        requires su > 100u64 && su < 200u64 && init && f64_bits(sf) == f64_bits(1.5);
                    {
                        let a = vec(100000);
                        a[50000] = 7;
                        assert(sum_u(a, su) == su + 7u64);
                        let b = buf(100000);
                        b[50000] = 1;
                        assert(!parity(b, init));
                        let f = vecf(100000);
                        f[50000] = 2.25;
                        assert(sum_f(f, sf) == 3.75);
                    }
                """,
                """
                    fn bad(sf: f64) requires f64_bits(sf) == f64_bits(1.5); {
                        let f = vecf(100000);
                        f[50000] = 2.25;
                        assert(fold_left(k in 0..len(f), s = sf, s + f[k]) == 4.0);
                    }
                """,
            ),
            (
                "symbolic_bounds_and_maybe_empty",
                """
                    fn check(lo: i64, hi: i64) requires 0 <= lo && hi <= 100000; {
                        let a = vec(100000);
                        a[50000] = 9;
                        assert(fold_left(i in lo..hi, s = 3, s + a[i]) ==
                            if lo <= 50000 && 50000 < hi { 12 } else { 3 });
                    }
                """,
                """
                    fn bad(lo: i64, hi: i64) requires 0 <= lo && hi <= 100000; {
                        let a = vec(100000);
                        a[50000] = 9;
                        assert(fold_left(i in lo..hi, s = 3, s + a[i]) ==
                            if lo <= 50000 && 50000 <= hi { 12 } else { 3 });
                    }
                """,
            ),
        ):
            with self.subTest(case=name):
                self.prove_replay(ok_prog)
                self.failure(bad_prog, "counterexample")

        parallel = (CLI.parents[1] / "examples/proofs/parallel.gd").read_text()
        two_seeds = parallel.replace(
            "let sum = sum_samples(samples, 17);\n"
            "    assert(sum == fold_left(k in 0..len(samples), total = 17, total + samples[k]));",
            "let s1 = sum_samples(samples, 17);\n"
            "    let s2 = sum_samples(samples, -17);\n"
            "    assert(s1 == 701 && s2 == 667);",
        )
        self.prove(two_seeds)
        error = self.failure(two_seeds.replace("s2 == 667", "s2 == 668"), "counterexample")
        self.assertRegex(error, r"sum_samples@\d+:\d+=667\b")

        reuse = """
            fn range_sum(a: vec, lo: i64, hi: i64) -> i64
                requires 0 <= lo && lo <= hi && hi <= len(a);
                ghost ensures result == fold_left(k in lo..hi, s = 0, s + a[k]);
            { return fold_left(k in lo..hi, s = 0, s + a[k]); }
            fn main() {
                let a = vec(131077);
                let b = vec(100000);
                a[10] = 5;
                a[65536] = 10;
                b[20000] = 8;
                let s1 = range_sum(a, 0, 50000);
                let s2 = range_sum(a, 50000, 131077);
                let empty = fold_left(i in 5..2, s = 9, s + a[i]);
                let chained = fold_left(i in 0..len(b), s = s1, s + b[i]);
                assert(s1 == 5 && s2 == 10 && empty == 9 && chained == 13);
            }
        """
        self.prove(reuse)
        self.failure(reuse.replace("chained == 13", "chained == 14"), "counterexample")

        guard_contract = """
            fn patch(a: vec)
                requires len(a) == 100000;
                modifies a;
                ghost ensures forall(k in 0..len(a), a[k] == if k == 42000 { 99 } else { old(a)[k] });
            { a[42000] = 99; }
            fn main() {
                let a = vec(100000);
                a[10] = 1;
                patch(a);
                assert(fold_left(i in 0..len(a), s = 0, s + a[i]) == 100);
            }
        """
        self.prove(guard_contract)
        self.failure(guard_contract.replace("== 100", "== 1"), "counterexample")

    def test_sparse_fold_nested_counts_and_soundness_guards(self):
        # Fixed regression (class 3): nested count_if alongside a sparse fold
        # must not feed quantified count bodies into a quantifier-free tactic.
        self.prove_replay("""
            fn check_large(b: vec, m: i64)
                requires len(b) == 2 && m == 2;
                requires count_if(i in 0..m, forall(j in 0..m, b[i] <= b[j])) >= 0;
            {
                let x = vec(100000);
                x[5] = 7;
                assert(fold_left(i in 0..len(x), s = 0, s + x[i]) == 7);
            }
            fn check_small(b: vec, m: i64) requires len(b) == 2 && m == 2; {
                let c = count_if(i in 0..m, forall(j in 0..m, b[i] <= b[j]));
                let x = vec(10);
                x[5] = 7;
                assert(c >= 0 && fold_left(i in 0..len(x), s = 0, s + x[i]) == 7);
            }
        """)
        self.prove("""
            fn main() {
                let z = vecf(100000);
                let nan = f64_from_bits(0x7ff000000000002a);
                assert(f64_bits(fold_left(i in 10..len(z), s = -0.0, s + z[i])) == 0);
                assert(f64_bits(fold_left(i in 0..len(z), s = nan, s + z[i])) == 0x7ff8000000000000);
            }
        """)
        for label, bad, reason in (
            (
                "nested_count_false_conjunction",
                """
                    fn bad(b: vec, m: i64) requires len(b) == 2 && m == 2; {
                        let c = count_if(i in 0..m, forall(j in 0..m, b[i] <= b[j]));
                        let x = vec(100000);
                        x[5] = 7;
                        assert(c == 0 && fold_left(i in 0..len(x), s = 0, s + x[i]) == 7);
                    }
                """,
                "counterexample",
            ),
            (
                "negzero_const_start",
                """
                    fn main() {
                        let z = vecf(100000);
                        assert(f64_bits(fold_left(i in 10..len(z), s = -0.0, s + z[i])) == f64_bits(-0.0));
                    }
                """,
                "counterexample",
            ),
            (
                "nan_payload_not_preserved",
                """
                    fn main() {
                        let bits = 0x7ff000000000002a;
                        let z = vecf(100000);
                        assert(f64_bits(fold_left(i in 0..len(z), s = f64_from_bits(bits), s + z[i])) == bits);
                    }
                """,
                "counterexample",
            ),
            (
                "symbolic_write_aliasing",
                """
                    fn bad(k: i64) requires 0 <= k && k < 100000; {
                        let a = vec(100000);
                        a[10] = 5;
                        a[k] = 7;
                        assert(fold_left(i in 0..len(a), s = 0, s + a[i]) == 12);
                    }
                """,
                "counterexample",
            ),
            (
                "unaccessed_step_safety_trap",
                """
                    fn main() {
                        let a = vec(100000);
                        a[10] = 5;
                        assert(fold_left(i in 0..len(a), s = 0,
                            if i > 77770 && i < 77775 { s + 1 / (i - 77772) } else { s + a[i] }) == 5);
                    }
                """,
                "nonzero divisor",
            ),
            (
                "feasible_sparse_fold_cannot_be_unreachable",
                """
                    fn bad(seed: i64) requires seed > 10; {
                        let a = vec(100000);
                        a[10] = 5;
                        if fold_left(i in 0..len(a), s = seed, s + a[i]) == seed + 5 {
                            assert(false);
                        }
                    }
                """,
                "counterexample",
            ),
        ):
            with self.subTest(guard=label):
                self.failure(bad, reason)

    def test_sparse_fold_preexisting_boundaries_remain_sound(self):
        # Unfixed pre-existing completeness boundaries (distinct from the fixed
        # regressions above): sparse reasoning does not close >32 distinct
        # updates, multi-step non-identity stabilization, arithmetic index
        # guards, symbolic lower bounds with -0.0, or IEEE == 0.0 contracts
        # admitting -0.0. False claims at these boundaries must never verify
        # (whether rejected as inconclusive today or a counterexample later).
        writes_33 = "\n".join(f"                a[{k * 1000}] = 1;" for k in range(33))
        for name, program in (
            (
                "gt_32_points_false_sum",
                f"""
                    fn main() {{
                        let a = vec(100000);
        {writes_33}
                        assert(fold_left(i in 0..len(a), s = 0, s + a[i]) == 32);
                    }}
                """,
            ),
            (
                "two_step_stabilization_false",
                """
                    fn main() {
                        assert(fold_left(i in 0..100000, s = 0, if s < 2 { s + 1 } else { s }) == 1);
                    }
                """,
            ),
            (
                "arith_guard_false",
                """
                    fn main() {
                        let a = vec(100000);
                        a[10] = 5;
                        assert(fold_left(i in 0..len(a), s = 0,
                            if i - 50000 == 0 { s + 1 } else { s + a[i] }) == 5);
                    }
                """,
            ),
            (
                "ieee_zero_contract_admits_negzero",
                """
                    fn check(f: vecf)
                        requires len(f) == 100000 && forall(k in 0..len(f), f[k] == 0.0);
                    {
                        assert(f64_bits(fold_left(i in 0..len(f), s = -0.0, s + f[i])) == 0);
                    }
                """,
            ),
            (
                "symbolic_low_negzero_false",
                """
                    fn check(lo: i64) requires 0 <= lo && lo < 100000; {
                        let z = vecf(100000);
                        assert(f64_bits(fold_left(i in lo..len(z), s = -0.0, s + z[i])) == f64_bits(-0.0));
                    }
                """,
            ),
        ):
            with self.subTest(boundary=name):
                self.failure(program, "error:", "--timeout-ms", "1000")

    def test_step_safety_for_arbitrary_typed_accumulators(self):
        # Even if the first seed is safe, steps must be total on the whole type.
        for step, reason, witness in (
            ("u=0u64, checked_add(u,1u64)", "checked_add overflow", "u@fold_left:1=18446744073709551615"),
            ("b=false, b && 1/0==0", "nonzero divisor", "b@fold_left:1=true"),
            ("s=0.0, if f64_bits(s)==0x7ff000000000002a {to_f64(to_i64(s))} else {s}",
             "to_i64 range", "s@fold_left:1=f64_from_bits(0x7ff000000000002a)"),
        ):
            with self.subTest(step=step):
                error = self.failure("fn main(){let x=fold_left(i in 0..1," + step + ");}", reason)
                self.assertIn(witness, error)

    def test_nested_predicate_boundary_including_pure_expansion(self):
        hidden = "pure fn hidden(n:i64)->f64 { return fold_left(k in 0..n, f=0.0, f+1.0); }"
        for expr, inner in (
            ("forall(i in 0..2, fold_left(j in 0..i, b=false, !b))", "fold_left"),
            ("count_if(i in 0..2, fold_left(j in 0..i, u=0u64, u+1u64)>0u64)", "fold_left"),
            ("fold_left(i in 0..2, b=false, b || hidden(i)>0.0)", "fold_left"),
            ("fold_left(i in 0..2, b=true, b && count_if(j in 0..i, j==0)>0)", "count_if"),
        ):
            with self.subTest(expr=expr):
                self.failure(hidden + " fn main(){ let x=" + expr + "; }", inner + " inside")

    def test_reject_mismatched_compiler_ir_even_for_same_width_words(self):
        self.source.write_text("fn main(){let x=fold_left(i in 0..1, u=0u64, u);}")
        self.cli("verify", self.source, "--emit-smt", self.trace)
        raw = (self.trace / "program.json").read_bytes()
        # Keep the declared u64 type but substitute the signed index for the accumulator.
        ir = json.loads(raw)
        ir["functions"][0]["body"][0]["value"]["body"]["name"] = "i"
        with self.assertRaisesRegex(ValueError, "invalid fold_left"):
            verify(ir)
        for field in ("seed", "body", "low", "high"):
            ir = json.loads(raw)
            fold = ir["functions"][0]["body"][0]["value"]
            with self.subTest(field=field):
                if field in ("seed", "body"):
                    fold[field]["type"] = "i64"
                    with self.assertRaisesRegex(ValueError, "invalid fold_left"):
                        verify(ir)
                else:
                    fold[field]["type"] = "u64"
                    with self.assertRaisesRegex(VerificationError, "bounds must be i64"):
                        verify(ir)


if __name__ == "__main__":
    unittest.main()
