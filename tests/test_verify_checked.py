"""Integer overflow proofs, counterexamples and replay against native execution."""

import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from gordan.verify import VerificationError, verify


CLI = Path(__file__).resolve().parents[1] / "bin/gordan"
MIN = -(1 << 63)
MAX = (1 << 63) - 1


class CheckedProofs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name) / "main.gd"
        self.binary = self.source.with_suffix("")
        self.trace = self.source.parent / "trace"

    def cli(self, *args, status=0):
        run = subprocess.run([CLI, *args], text=True, capture_output=True, timeout=20)
        self.assertEqual(run.returncode, status, run.stdout + run.stderr)
        return run.stderr if status else run.stdout

    def check(self, source, *flags):
        self.source.write_text(source)
        report = self.cli("verify", self.source, "-o", self.binary, *flags)
        subprocess.run([self.binary], check=True, timeout=3)
        return report

    def overflow(self, source, name):
        self.source.write_text(source)
        error = self.cli("verify", self.source, "--total", status=1)
        self.assertIn(f"cannot prove {name} overflow check; counterexample:", error)
        return error

    def test_guards_pure_expansion_and_contract_replay(self):
        report = self.check("""
            pure fn plus(x:i64,y:i64)->i64 {
                return if add_fits(x,y) { checked_add(x,y) } else { 0 };
            }
            fn product(x:i64,y:i64)->i64
                requires mul_fits(y,x);
                ensures result==checked_mul(x,y);
            { return checked_mul(x,y); }
            fn check(x:i64,y:i64) {
                assert(plus(x,y)==(if add_fits(x,y) { x+y } else { 0 }));
                assert(!sub_fits(x,y) || checked_sub(x,y)==x-y);
                assert(!(add_fits(x,y) && checked_add(x,y)!=x+y));
                if mul_fits(x,y) { assert(product(x,y)==x*y); }
            }
            fn main() {
                check(9223372036854775807,1);
                check(-9223372036854775808,-1);
                check(-3,7);
            }
        """, "--erase-contracts", "--emit-smt", self.trace)
        for name in ("checked_add", "checked_sub", "checked_mul"):
            self.assertIn(f"{name} overflow check", report)
        output = self.cli("replay", self.trace, "--binary", self.binary, "--source", self.source)
        self.assertIn("rebuilt executable SHA-256 matched", output)

    def test_signed_boundaries_and_wrapping_operators(self):
        self.check("""
            fn main() {
                let lo=-9223372036854775808;
                let hi=9223372036854775807;
                assert(!add_fits(lo,-1) && !add_fits(hi,1) && hi+1==lo);
                assert(!sub_fits(lo,1) && !sub_fits(0,lo) && lo-1==hi);
                assert(checked_add(lo,hi)==-1 && checked_sub(-1,lo)==hi);
                assert(!mul_fits(lo,-1) && !mul_fits(-1,lo) && lo/-1==lo);
                assert(!mul_fits(4294967296,4294967296) && lo*2==0);
                assert(!mul_fits(-4611686018427387904,-2));
                assert(checked_mul(-4611686018427387904,2)==lo);
                assert(checked_mul(lo,1)==lo && checked_mul(0,lo)==0);
            }
        """)

    def test_unsigned_guards_high_bit_products_and_contract_replay(self):
        self.check("""
            fn product(x:u64,y:u64)->u64
                requires mul_fits(y,x);
                ensures result==checked_mul(x,y);
            { return checked_mul(x,y); }
            fn check(x:u64,y:u64) {
                assert(add_fits(x,y)==(x+y>=x));
                assert(sub_fits(x,y)==(x>=y));
                assert(!add_fits(x,y) || checked_add(x,y)==x+y);
                if x>=y { assert(checked_sub(x,y)==x-y); }
                if mul_fits(x,y) { assert(product(x,y)==x*y); }
            }
            fn main() {
                let max=18446744073709551615u64;
                let top=1u64<<63u64;
                check(max,1u64);
                check(0u64,max);
                check(top,2u64);
                assert(checked_add(top,top-1u64)==max);
                assert(checked_sub(max,top)==top-1u64);
                assert(checked_mul(top>>1u64,2u64)==top);
                assert(!mul_fits(top,2u64) && mul_fits(i64(max),2));
            }
        """, "--erase-contracts", "--emit-smt", self.trace)
        self.cli("replay", self.trace, "--source", self.source, "--binary", self.binary)

    def test_unsigned_overflow_witnesses_reproduce_native_traps(self):
        for name, x, y in (("checked_add", (1 << 64) - 1, 1), ("checked_sub", 0, 1),
                           ("checked_mul", 1 << 63, 2)):
            with self.subTest(name=name):
                error = self.overflow(f"""
                    fn f(x:u64)->u64 requires x<={x}u64; {{ return {name}(x,{y}u64); }}
                    fn main() {{ let n=f({x}u64); }}
                """, name)
                self.assertIn(f"{name}({x}, {y}) exceeds the unsigned u64 range", error)
                self.assertIn(f"x={x}", error)
                self.cli("build", self.source, "-o", self.binary)
                run = subprocess.run([self.binary], capture_output=True, timeout=3)
                self.assertEqual(run.returncode, 101, run.stderr)
                self.assertEqual(run.stderr, b"runtime error: unsigned integer overflow\n")

    def test_unguarded_witnesses_identify_operands_and_reproduce_traps(self):
        for name, x, y in (("checked_add", MAX, 1), ("checked_sub", MIN, 1), ("checked_mul", MIN, -1)):
            with self.subTest(name=name):
                error = self.overflow(f"""
                    fn f(x:i64)->i64 {{ return {name}(x,{y}); }}
                    fn main() {{ let n=f({x}); }}
                """, name)
                self.assertIn(f"{name}({x}, {y})", error)
                self.assertIn(f"x={x}", error)
                self.assertIn("signed integer overflow", self.cli("run", self.source, status=101))

    def test_bounds_and_product_sign(self):
        self.check("""
            fn bounded(x:i64,y:i64)->i64
                requires -10000<=x && x<=10000 && -10000<=y && y<=10000;
                ensures result==x*y;
            { return checked_mul(x,y); }
            fn square(x:i64)->i64
                requires mul_fits(x,x);
                ensures result>=0;
            { return checked_mul(x,x); }
            fn main() {
                assert(bounded(-10000,-2)==20000);
                assert(square(-7)>=0);
            }
        """)

    def test_definedness_is_proved_before_import(self):
        source = """
            fn cap(x:i64)->i64
                ensures checked_add(result,1)==result+1;
            { return if x<9223372036854775807 { x } else { 0 }; }
            fn use(x:i64) { assert(add_fits(cap(x),1)); }
            fn main() { use(0); }
        """
        self.check(source)
        self.overflow(source.replace("x<", "x<="), "checked_add")
        error = self.overflow("""
            pure fn neg(x:i64)->i64 { return checked_mul(x,-1); }
            fn main() { assert(neg(1)==-1); }
        """, "checked_mul")
        self.assertIn(f"x={MIN}", error)

    def test_quantified_guard_and_failing_bound_index(self):
        self.check("""
            fn check(a:vec) {
                assert(forall(i in 0..len(a), !mul_fits(a[i],i) || checked_mul(a[i],i)==a[i]*i));
            }
            fn main() { check(vec(3)); }
        """)
        error = self.overflow("""
            fn main() {
                assert(forall(i in -1..2, checked_sub(-9223372036854775808,i)<=0));
            }
        """, "checked_sub")
        self.assertRegex(error, r"i@forall:\d+=1")
        self.assertIn(f"checked_sub({MIN}, 1)", error)

    def test_arguments_observe_mutations_once_in_order(self):
        self.check("""
            fn next(a:vec)->i64
                requires len(a)==1;
                modifies a;
                ensures result==a[0] && a[0]==old(a)[0]+1;
            { a[0]=a[0]+1; return a[0]; }
            fn main() {
                let a=vec(1);
                assert(checked_sub(next(a),next(a))==-1);
                assert(a[0]==2);
                a[0]=9223372036854775807;
                assert(!sub_fits(a[0],next(a)));
                assert(a[0]==-9223372036854775808);
            }
        """)

    def test_malformed_calls_are_rejected_even_in_dead_arms(self):
        self.check("fn main() { let x=if true { 1 } else { checked_add(0,2) }; }",
                   "--emit-smt", self.trace)
        ir = json.loads((self.trace / "program.json").read_bytes())
        arms = ir["functions"][0]["body"][0]["value"]["args"]
        test, one, call = arms
        unsigned = dict(one, type="u64")
        for invalid in (dict(call, name="add_fits"), dict(call, args=[one]), dict(call, args=[one, test]),
                        dict(call, args=[one, unsigned]), dict(call, args=[unsigned, unsigned])):
            arms[2] = invalid
            with self.subTest(invalid=invalid), self.assertRaisesRegex(VerificationError, "invalid .* call"):
                verify(ir)
