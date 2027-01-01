"""Cross-check ordered modular folds between native execution, proof and replay."""

from pathlib import Path
import random
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/gordon"
CC = ROOT / "bin/gordonc"


def signed(x):
    return (x + (1 << 63)) % (1 << 64) - (1 << 63)


class FoldLeft(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="gordon fold ")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.source = self.root / "main.gd"
        self.binary = self.root / "program"

    def invoke(self, *command, status=0):
        process = subprocess.run(command, capture_output=True, text=True, timeout=25)
        self.assertEqual(process.returncode, status, process.stdout + process.stderr)
        return process.stderr if status else process.stdout

    def build(self, *options, **expected):
        result = subprocess.run([CC, self.source, *options, "--stats", "-o", self.binary],
                                capture_output=True, text=True, check=True, timeout=5)
        stats = dict(pair.split("=") for pair in result.stderr.split())
        for key, count in expected.items():
            self.assertEqual(int(stats[key]), 0 if "--scalar" in options else count, key)

    def test_signed_endpoints_wraparound_and_captures(self):
        program = """
            pure fn step(x:i64, y:i64) -> i64 { return x*37+y; }
            fn roll[T](lo:i64,hi:i64,seed:i64,offset:i64,scale:i64,extra:i64,a:T) -> i64 {
                return fold_left(i in lo..hi, state=seed+extra, step(state,i*scale+offset));
            }
            fn main(){
        """
        rng = random.Random(7711)
        expected = []
        for i in range(96):
            start = rng.choice([-(1 << 63), (1 << 63)-65, rng.randrange(-100, 100)])
            stop = min((1 << 63)-1, max(-(1 << 63), start + rng.randrange(-4, 73)))
            seed, offset, scale, extra = (signed(rng.getrandbits(64)) for _ in range(4))
            text = ",".join(map(str, (start, stop, seed, offset, scale, extra)))
            program += f"println(roll[bool]({text},true));\n"
            result = signed(seed + extra)
            for index in range(start, stop):
                result = signed(37 * result + scale * index + offset)
            expected.append(result)
        self.source.write_text(program + "}\n")
        for flags in ([], ["--scalar"]):
            self.invoke(CC, self.source, *flags, "-o", self.binary)
            values = [int(line) for line in self.invoke(self.binary).splitlines()]
            self.assertEqual(values, expected)

    def test_contiguous_sums_preserve_width_seed_and_checked_tails(self):
        source = """
            fn sums(b:buf, s:str, v:vec, w:vec32, lo:i64, hi:i64, seed:i64) {
                println(fold_left(i in lo..hi, x=seed, x+b[i]));
                println(fold_left(i in lo..hi, x=seed, s[i]+x));
                println(fold_left(i in lo..hi, x=seed, x+v[i]));
                println(fold_left(i in lo..hi, x=seed, w[i]+x));
                println(fold_left(i in lo..hi, x=u64(seed), x+u64(v[i])));
                println(fold_left(i in lo..hi, x=u64(seed), u64(b[i])+x));
            }
            fn main() {
                let b=buf(257);
                let v=vec(257);
                let w=vec32(257);
                for i in 0..257 {
                    b[i]=i*173;
                    w[i]=-1-i;
                    v[i]=VALUE;
                }
                sums(b,text(b,257),v,w,parse_int(arg(1)),parse_int(arg(2)),0x7ffffffffffffff9);
            }
        """
        for compact, value in enumerate(("-i*123456789012345678", "w[i]")):
            self.source.write_text(source.replace("VALUE", value))
            for flags in ([], ["--sse2"], ["--avx2"], ["--scalar"]):
                self.build(*flags, vector_loops=6, compact_vec=compact)
                for lo, hi in ((-1, -2), (0, 0), (1, 16), (3, 19), (7, 136), (0, 257)):
                    span = range(lo, hi)
                    b = sum(i * 173 & 255 for i in span)
                    w = sum(0xffffffff - i for i in span)
                    v = w if compact else sum(-i * 123456789012345678 for i in span)
                    expected = [signed(0x7ffffffffffffff9 + n) for n in (b, b, v, w)]
                    expected.extend((0x7ffffffffffffff9 + n) % (1 << 64) for n in (v, b))
                    output = self.invoke(self.binary, str(lo), str(hi))
                    self.assertEqual(list(map(int, output.split())), expected)
                for lo, hi in (("-1", "16"), ("0", "258")):
                    self.assertIn("index out of bounds", self.invoke(self.binary, lo, hi, status=101))

    def test_float_output_preserves_compact_unsigned_vec_sums(self):
        self.source.write_text("""
            fn main() {
                let v=vec(129);
                for i in 0..len(v) { v[i]=0xffffffff; }
                println(f64_from_bits(1));
                println(fold_left(i in 0..len(v), x=0, x+v[i]));
                println(str_float(f64_from_bits(0x7fefffffffffffff)));
            }
        """)
        for flags in ([], ["--scalar"]):
            self.build(*flags, compact_vec=1)
            self.assertEqual(self.invoke(self.binary).splitlines(),
                             ["5e-324", str(129 * (2**32 - 1)), "1.7976931348623157e+308"])

    def test_fold_reads_deferred_flags_before_arena_reuse(self):
        self.source.write_text("""
            fn main() {
                let n=400019;
                for k in 0..3 {
                    arena {
                        let b=buf(n);
                        var i=k;
                        while i<n { b[i]=1; i=i+5; }
                        println(fold_left(j in 63..n, x=k, x+b[j]));
                    }
                }
            }
        """)
        for flags in ([], ["--sse2"], ["--scalar"]):
            self.build(*flags, flags=1, vector_loops=1)
            expected = [k + len(range(k, 400019, 5)) - len(range(k, 63, 5)) for k in range(3)]
            self.assertEqual(list(map(int, self.invoke(self.binary).split())), expected)

    def test_affine_folds_keep_the_full_unsigned_iteration_count(self):
        self.source.write_text("""
            fn main() {
                let lo=parse_int(arg(1));
                let hi=parse_int(arg(2));
                let scale=parse_int(arg(3));
                println(fold_left(i in lo..hi, x=hi, (i*scale+lo)+x));
                println(fold_left(i in lo..hi, x=lo, x-(~i+scale)));
                println(fold_left(i in lo..hi, x=3, x+scale));
            }
        """)
        low, high = -(1 << 63), (1 << 63) - 1
        for flags in ([], ["--scalar"]):
            self.build(*flags, series=3)
            ranges = [(high, low), (high-1, high), (-27, 39), (low, low+3)]
            if not flags:
                ranges += [(low, high), (low, 0), (-8, high)]
            for lo, hi in ranges:
                n = max(0, hi - lo)
                indices = (lo + hi - 1) * n // 2
                expected = [hi + indices * high + n * lo, lo + indices + n * (1-high), 3 + n * high]
                output = self.invoke(self.binary, str(lo), str(hi), str(high))
                self.assertEqual(list(map(int, output.split())), list(map(signed, expected)))

    def test_first_trap_wins_before_optimized_or_ordered_steps(self):
        for clause, error in (
            ("i in 1/0..b[-1], x=0, x+i", "division by zero"),
            ("i in 1..b[-1], x=1/0, x+b[i]", "index out of bounds"),
            ("i in -1..100, x=1/0, x+b[i]", "division by zero"),
            ("i in 0..100, x=0, x+(1/(i-3)+b[i])", "division by zero"),
        ):
            self.source.write_text("fn main(){let b=buf(64);println(fold_left(" + clause + "));}")
            for flags in ([], ["--scalar"]):
                self.invoke(CC, self.source, *flags, "-o", self.binary)
                self.assertIn(error, self.invoke(self.binary, status=101))

    def test_verified_prefix_invariant_and_mutant(self):
        source = (ROOT / "examples/proofs/sum.gd").read_text()
        trace = self.root / "trace"
        self.source.write_text(source)
        self.invoke(CLI, "verify", self.source, "--total", "--erase-contracts",
                    "--emit-smt", trace, "-o", self.binary)
        self.invoke(CLI, "replay", trace, "--binary", self.binary)
        self.invoke(self.binary)
        self.source.write_text(source.replace("sum = sum + values[i]", "sum = sum - values[i]"))
        error = self.invoke(CLI, "verify", self.source, "--total", status=1)
        self.assertIn("cannot prove invariant preservation", error)
        self.assertIn("counterexample", error)

    def test_captured_values_and_array_versions_do_not_share_prefixes(self):
        source = """
            fn main() {
                let a=vec(2);
                a[0]=5;
                a[1]=7;
                var bias=1;
                let x=fold_left(k in 0..2, t=3, t*10+a[k]+bias);
                let y=fold_left(k in 0..2, t=4, t*10+a[k]+bias);
                let z=fold_left(k in 1..2, t=3, t*10+a[k]+bias);
                bias=2;
                let u=fold_left(k in 0..2, t=3, t*10+a[k]+bias);
                a[1]=9;
                let v=fold_left(k in 0..2, t=3, t*10+a[k]+bias);
                assert(x==368 && y==468 && z==38 && u==379 && v==381);
                assert(x!=y && x!=z && x!=u && u!=v);
            }
        """
        self.source.write_text(source)
        self.invoke(CLI, "verify", self.source, "--total")
        self.invoke(CLI, "run", self.source)
        self.source.write_text(source.replace("u!=v", "u==v"))
        self.assertIn("cannot prove assertion", self.invoke(CLI, "verify", self.source, status=1))

    def test_fold_after_prepend_preserves_only_the_unmodified_suffix(self):
        source = """
            fn prepend(dst:buf,i:i64,end:i64,seed:i64,b:i64)
                requires 1<=i && i<=end && end<=len(dst);
                requires 0<=b && b<=255;
                modifies dst;
                ghost ensures fold_left(k in i-1..end,v=seed,v*37+dst[k]) ==
                    fold_left(k in i..end,v=seed*37+b,v*37+old(dst)[k]);
            {
                dst[i-1]=b;
            }
        """
        self.source.write_text(source)
        self.invoke(CLI, "verify", self.source, "--total")
        self.source.write_text(source.replace("dst[i-1]=b;", "dst[i-1]=b; if i<end { dst[i]=dst[i]^1; }"))
        self.assertIn("counterexample", self.invoke(CLI, "verify", self.source, status=1))

    def test_each_fold_pair_can_diverge_at_a_different_step(self):
        self.source.write_text("""
            fn wrong() {
                let a=fold_left(i in 0..5,v=0,if i==1 && v==1 {v+2} else {v+1});
                let b=fold_left(i in 0..5,v=0,if i==3 && v==3 {v+2} else {v+1});
                let c=fold_left(i in 0..5,v=0,v+1);
                assert(a==c || b==c);
            }
        """)
        self.assertIn("counterexample", self.invoke(CLI, "verify", self.source, status=1))

    def test_empty_fold_cannot_advance_past_its_end(self):
        for low, later, stop in ((0, 1, 0), ((1 << 63) - 1, -(1 << 63), -(1 << 63))):
            with self.subTest(low=low):
                self.source.write_text(f"""
                    fn wrong() {{
                        let a=fold_left(i in {low}..{stop}, x=1, x+1);
                        let b=fold_left(i in {later}..{stop}, x=2, x+1);
                        assert(a==b);
                    }}
                """)
                self.assertIn("counterexample", self.invoke(CLI, "verify", self.source, status=1))

    def test_short_prefix_does_not_clip_other_quantified_ranges(self):
        # The only counterexample lies outside the finite trial. A short
        # adjacent fold cannot justify dropping that index.
        for lower, upper, witness in [(0, 65, 64), (-9, 1, -1)]:
            with self.subTest(witness=witness):
                self.source.write_text(f"""
                    fn main() {{
                        let sum = fold_left(k in 0..3, x=0, x+k);
                        assert(sum != 3 || forall(j in {lower}..{upper}, j != {witness}));
                    }}
                """)
                error = self.invoke(CLI, "verify", self.source, "--total", status=1)
                self.assertIn("cannot prove assertion", error)
                self.assertIn("counterexample", error)

    def test_empty_ranges_evaluate_seed_but_do_not_execute_step(self):
        self.source.write_text("""
            fn main() {
                assert(fold_left(i in 2..2,x=7,x/0)==7);
                assert(fold_left(i in 1..-10,x=-8,x+"abc"[i])==-8);
                assert(fold_left(i in -3..2,x=1,x*10+i)==67901);
                assert(fold_left(i in 9223372036854775805..9223372036854775807,x=0,x+i)==-5);
            }
        """)
        self.invoke(CLI, "verify", self.source, "--total")
        self.invoke(CLI, "run", self.source)
        for clause, reason, actual in (
            ("i in 7..4, x=1/0, x+i", "nonzero divisor", "division by zero"),
            ('i in 0..4, x=0, x+"abc"[i]', "index bounds", "out of bounds"),
            ("i in 0..2, x=0, 1/x", "nonzero divisor", "division by zero"),
        ):
            self.source.write_text("fn main(){ println(fold_left(" + clause + ")); }")
            self.assertIn(reason, self.invoke(CLI, "verify", self.source, "--allow-io", status=1))
            self.assertIn(actual, self.invoke(CLI, "run", self.source, status=101))

    def test_nested_runtime_scope_and_proof_boundary(self):
        self.source.write_text("""
            fn main(){
                assert(fold_left(i in 1..3,x=0,fold_left(j in 0..5,y=x,y+i+j))==35);
                assert(fold_left(i in 0..2,x=5,x+count_if(j in 0..10,j==i))==7);
            }
        """)
        self.invoke(CLI, "run", self.source)
        error = self.invoke(CLI, "verify", self.source, status=1)
        self.assertIn("fold_left inside", error)

    def test_generic_seed_and_step_follow_the_accumulator_type(self):
        self.source.write_text("""
            pure fn start[T]() -> T { return 0u64; }
            pure fn next[T](v:T) -> T { return v; }
            pure fn tick[T]() -> T { return true; }
            fn odd(n:i64) -> bool {
                return fold_left(i in 0..n, state=tick(), state == false) == false;
            }
            fn main() {
                let a:u64 = fold_left(i in 1..4, s=start(), s+u64(i));
                assert(a == 6u64);
                assert(fold_left(i in 0..3, s=start(), next(s)+u64(i)) == 3u64);
                assert(odd(5) && !odd(2));
                let nested = fold_left(i in 0..3, s=2.0,
                    fold_left(j in 0..i, p=s, p * 0.5));
                assert(nested == 0.25);
                let bits = 0x7ff8000000000001;
                assert(f64_bits(fold_left(i in 3..1, s=f64_from_bits(bits), s*1.0)) == bits);
                assert(f64_bits(fold_left(i in 0..2, s=-0.0, s*2.0)) == -9223372036854775808);
                let x = fold_left(i in 0..3, s=~0u64, (s >> 1u64) ^ u64(i));
                println(x);
            }
        """)
        for flags in ([], ["--scalar"]):
            self.build(*flags)
            self.assertEqual(int(self.invoke(self.binary)), ((1 << 61) - 1) ^ 2)

    def test_boolean_fold_visits_every_step_even_as_a_condition(self):
        self.source.write_text("""
            fn main() {
                if fold_left(i in 0..3, s=false, s || 1/(2-i) > 0) { println(1); }
                if fold_left(i in 0..3, s=true, s && 1/(2-i) == 0) { println(2); }
                if fold_left(i in 0..3, s=true, s != (1/(2-i) > 0)) { println(3); }
            }
        """)
        for flags in ([], ["--scalar"]):
            self.build(*flags)
            run = subprocess.run([self.binary], capture_output=True, text=True, timeout=5)
            self.assertEqual((run.returncode, run.stdout), (101, "1\n"))
            self.assertIn("division by zero", run.stderr)

    def test_binders_types_and_effects(self):
        for expr in (
            "i in 0..3,i=0,i",
            "i in 0..3,result=0,i",
            "i in 0..3,a=i,a+i",
            "i in 0..3,a=a,a+i",
            "i in 0..a,a=0,a+i",
            "i in false..3,a=0,a+i",
            "i in 0..3,a=false,i",
            "i in 0..3,a=0,a>i",
            "i in 0..3,a=0u64,a+i",
            "i in 0..3,a=0.0,i",
            'i in 0..3,a="text",a',
            "i in 0..3,a=vec(1),a",
            "i in 0..3,a=0,a+argc()",
        ):
            with self.subTest(expr=expr):
                self.source.write_text("fn main(){let x=fold_left(" + expr + ");}")
                self.assertIn("error:", self.invoke(CC, "--check", self.source, status=1))


if __name__ == "__main__":
    unittest.main()
