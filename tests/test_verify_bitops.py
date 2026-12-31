"""Exact word operations in contracts, counterexamples and native replay."""

import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from gordon.verify import VerificationError, verify


CLI = Path(__file__).resolve().parents[1] / "bin/gordon"


class BitProofs(unittest.TestCase):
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
        self.cli("verify", self.source, "--total", "-o", self.binary, *flags)
        subprocess.run([self.binary], check=True, timeout=3)

    def test_symbolic_inverses_pure_calls_contracts_and_replay(self):
        self.check("""
            pure fn turn[T](x:T,k:T)->T { return rotl(x,k); }
            fn back(x:i64,k:i64)->i64
                requires count_ones(x)>0;
                ensures result==rotr(x,k);
            { return turn(x,-k); }
            fn signed(x:i64,k:i64) {
                assert(reverse_bits(reverse_bits(x))==x);
                assert(swap_bytes(swap_bytes(x))==x);
                assert(trailing_zeros(reverse_bits(x))==leading_zeros(x));
                assert(count_ones(swap_bytes(turn(x,k)))==count_ones(x));
                assert(0<=count_ones(x) && count_ones(x)<=64);
                assert(rotr(turn(x,k),k)==x);
                assert(turn(x,k)==turn(x,k & 63));
                if x!=0 { assert(back(x,k)==rotr(x,k)); }
            }
            fn unsigned(x:u64,k:u64) {
                assert(turn(rotr(x,k),k)==x);
                assert(turn(x,k)==((x << k) | (x >> -k)));
                assert(count_ones(x)==count_ones(i64(x)));
                assert(leading_zeros(x)==trailing_zeros(reverse_bits(x)));
                assert(forall(i in -65..66, trailing_zeros(turn(1u64,u64(i)))==(i & 63)));
            }
            fn main() {
                signed(-9223372036854775808,-65);
                signed(0,64);
                signed(9223372036854775807,65);
                unsigned(0x0123456789abcdefu64,18446744073709551615u64);
            }
        """, "--erase-contracts", "--emit-smt", self.trace)
        report = self.cli("replay", self.trace, "--source", self.source, "--binary", self.binary)
        self.assertIn("rebuilt executable SHA-256 matched", report)

    def test_constant_folding_and_word_boundaries(self):
        self.check("""
            const TOP:u64=rotl(1u64,18446744073709551615u64);
            const LOW:i64=reverse_bits(1);
            const WIDTH:i64=leading_zeros(0u64);
            fn main() {
                let hi=9223372036854775807;
                let lo=-9223372036854775808;
                let max=18446744073709551615u64;
                assert(TOP==0x8000000000000000u64 && LOW==lo && WIDTH==64);
                assert(count_ones(0)==0 && count_ones(max)==64 && count_ones(-1)==64);
                assert(leading_zeros(0)==64 && trailing_zeros(0u64)==64);
                assert(count_ones(lo)==1 && leading_zeros(lo)==0 && trailing_zeros(lo)==63);
                assert(count_ones(hi)==63 && leading_zeros(hi)==1 && trailing_zeros(hi)==0);
                assert(swap_bytes(lo)==128 && reverse_bits(lo)==1);
                assert(swap_bytes(0x0123456789abcdefu64)==0xefcdab8967452301u64);
                assert(reverse_bits(0x0123456789abcdefu64)==0xf7b3d591e6a2c480u64);
                assert(rotl(-2,-1)==hi && rotr(lo,65)==4611686018427387904);
                assert(rotl(1,-65)==lo && rotr(1,-65)==2);
                assert(rotl(hi,lo)==hi && rotr(TOP,64u64)==TOP);
                assert(rotl(1u64,max)==TOP && rotr(1u64,max)==2u64);
            }
        """)

    def test_counterexamples_reproduce_native_failures(self):
        for source, reason, witness in (
            ("""
                fn bad(x:i64,k:i64) requires k==-65; {
                    assert(rotl(x,k)!=4611686018427387904);
                }
                fn main() { bad(-9223372036854775808,-65); }
            """, "assertion", "x=-9223372036854775808, k=-65"),
            ("""
                fn bad(x:u64)->i64 ensures result<64; { return count_ones(x); }
                fn main() { let n=bad(18446744073709551615u64); }
            """, "postcondition", "x=18446744073709551615"),
        ):
            with self.subTest(reason=reason):
                self.source.write_text(source)
                error = self.cli("verify", self.source, "--total", status=1)
                self.assertIn(f"cannot prove {reason}; counterexample: {witness}", error)
                self.assertIn(f"{reason} failed", self.cli("run", self.source, status=101))

    def test_arguments_preserve_order_effects_and_definedness(self):
        self.check("""
            fn next(a:vec)->i64
                requires len(a)==1;
                modifies a;
                ensures result==a[0] && a[0]==old(a)[0]+1;
            { a[0]=a[0]+1; return a[0]; }
            fn main() {
                let a=vec(1);
                assert(count_ones(next(a))==1);
                assert(rotl(next(a),next(a))==16);
                assert(count_ones(rotr(0,next(a)))==0);
                assert(a[0]==4);
            }
        """)
        self.source.write_text("fn bad(d:i64) { let n=count_ones(rotl(0,1/d)); } fn main() { bad(0); }")
        self.assertIn("nonzero divisor; counterexample: d=0", self.cli("verify", self.source, status=1))
        self.assertIn("division by zero", self.cli("run", self.source, status=101))

    def test_malformed_calls_fail_even_in_unused_and_dead_expressions(self):
        self.source.write_text("""
            fn f(x:u64,k:i64) {
                let a=if true { 0 } else { count_ones(x) };
                let b=rotr(x,x);
                let c=reverse_bits(k);
            }
        """)
        self.cli("verify", self.source, "--emit-smt", self.trace)
        ir = json.loads((self.trace / "program.json").read_bytes())
        choice, rotation, reverse = (stmt["value"] for stmt in ir["functions"][0]["body"])
        flag, zero, count = choice["args"]
        x, k = count["args"][0], reverse["args"][0]
        missing = {key: value for key, value in x.items() if key != "type"}
        for call, args in (
            (count, []), (count, [x, x]), (count, [flag]), (count, [missing]),
            (count, [dict(x, type="i64")]), (rotation, [x]), (rotation, [x, k]),
            (rotation, [x, missing]), (reverse, [x]), (reverse, [zero, zero]),
        ):
            previous = call["args"]
            call["args"] = args
            with self.subTest(args=args), self.assertRaisesRegex(VerificationError, f"invalid {call['name']} call"):
                verify(ir)
            call["args"] = previous
        for call in (count, rotation, reverse):
            original = call.pop("type")
            with self.subTest(call=call), self.assertRaisesRegex(VerificationError, f"invalid {call['name']} call"):
                verify(ir)
            call["type"] = "u64" if original == "i64" else "i64"
            with self.subTest(call=call), self.assertRaisesRegex(VerificationError, f"invalid {call['name']} call"):
                verify(ir)
            call["type"] = original
