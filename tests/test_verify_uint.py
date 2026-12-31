"""Check unsigned word proofs, diagnostics and replay against native Gordan."""

import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from gordan.verify import VerificationError, verify


CLI = Path(__file__).resolve().parents[1] / "bin/gordan"
MAX = (1 << 64) - 1


class UnsignedProofs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name) / "words.gd"
        self.binary = self.source.with_suffix("")
        self.trace = self.source.parent / "trace"

    def cli(self, *args, status=0):
        run = subprocess.run([CLI, *args], capture_output=True, text=True, timeout=20)
        self.assertEqual(run.returncode, status, run.stdout + run.stderr)
        return run.stderr if status else run.stdout

    def failure(self, source, reason, *flags):
        self.source.write_text(source)
        error = self.cli("verify", self.source, *flags, status=1)
        self.assertIn(reason, error)
        return error

    def test_wrap_order_shifts_and_full_width_replay(self):
        self.source.write_text("""
            const MAX: u64 = 18446744073709551615u64;
            const TOP: u64 = 0x8000000000000000u64;
            pure fn bits(x:i64)->u64 { return u64(x); }
            fn quotient(x:u64, d:u64)->u64
                requires d != 0u64;
                ensures result == x / d;
            { return x / d; }
            fn words(x:u64, y:i64) {
                assert(bits(i64(x)) == x && i64(bits(y)) == y);
                assert((x >= TOP) == (i64(x) < 0));
                assert((bits(y) < TOP) == (y >= 0));
                assert((x >> MAX) == (x >> 63u64));
                assert((1u64 << x) == (1u64 << (x & 63u64)));
                assert(~x == -x - 1u64);
            }
            fn main() {
                words(MAX, -9223372036854775808);
                assert(MAX > TOP && 0u64 <= MAX && MAX != 0u64);
                assert(MAX + 1u64 == 0u64 && 0u64 - 1u64 == MAX);
                assert(MAX * MAX == 1u64 && TOP * 2u64 == 0u64);
                assert(-TOP == TOP && ~TOP == 0x7fffffffffffffffu64);
                assert((1u64 << MAX) == TOP && (TOP >> 65u64) == (1u64 << 62u64));
                assert((MAX >> 64u64) == MAX && (i64(MAX) >> 1) == -1);
                assert(((TOP | 0xffu64) ^ TOP) == 255u64);
                assert(quotient(MAX, TOP) == 1u64 && MAX % TOP == TOP - 1u64);
            }
        """)
        self.cli("verify", self.source, "-o", self.binary, "--erase-contracts", "--emit-smt", self.trace)
        subprocess.run([self.binary], check=True, timeout=3)
        self.cli("replay", self.trace, "--source", self.source, "--binary", self.binary)
        ir = json.loads((self.trace / "program.json").read_bytes())
        literal = ir["globals"][0]["value"]
        self.assertEqual(literal["value"], MAX)
        for invalid in (-1, 1 << 64, True, 1.0, str(MAX)):
            literal["value"] = invalid
            with self.subTest(value=invalid), self.assertRaisesRegex(VerificationError, "invalid u64 literal"):
                verify(ir)

    def test_unsigned_quotient_and_remainder_do_not_share_signed_facts(self):
        self.source.write_text("""
            fn rem(x:u64, d:u64)->u64
                requires d != 0u64;
                ensures result < d && x / d <= x && d * (x / d) <= x;
                ensures x / d * d + result == x;
            { return x % d; }
            fn lookup(a:vec, key:u64)->i64 requires len(a) > 0; {
                return a[i64(key % u64(len(a)))];
            }
            fn guarded(x:u64, d:u64) {
                assert(d == 0u64 || x % d < d);
                let r = x % 37u64;
                assert(x / 37u64 * 37u64 + r == x);
            }
            pure fn word(i:i64)->u64 { return u64(i); }
            fn mixed(i:i64, d:i64) requires i == -1 && d == 2; {
                assert(word(i) % u64(d) == 1u64 && i % d == -1);
                assert(word(i) / u64(d) == 0x7fffffffffffffffu64 && i / d == 0);
                assert(forall(j in -3..3, word(j) % u64(d) == (word(j) & 1u64)));
                assert(count_if(j in -3..3, word(j) > 2u64) == 3);
            }
        """)
        self.cli("verify", self.source, "--total", "--emit-smt", self.trace)
        self.cli("replay", self.trace, "--source", self.source)
        error = self.failure("""
            fn wrong(i:i64, d:i64) requires i == -1 && d == 2; {
                let r = i % d;
                assert(forall(j in i..0, u64(r) == u64(j) % u64(d)));
            }
        """, "cannot prove assertion")
        self.assertIn("i=-1, d=2", error)
        error = self.failure("""
            fn wrong(x:u64, d:u64) requires x == 0x8000000000000000u64 && d == 2u64; {
                assert(x / d * (d + 1u64) <= x);
            }
        """, "cannot prove assertion")
        self.assertIn(f"x={1 << 63}, d=2", error)

    def test_signed_and_unsigned_witnesses_preserve_their_own_types(self):
        source = "fn next(x:u64)->u64 ensures result > x; { return x + 1u64; }"
        self.assertIn(f"x={MAX}", self.failure(source, "cannot prove postcondition"))
        self.source.write_text(source.replace("ensures", f"requires x < {MAX}u64; ensures"))
        self.cli("verify", self.source)
        error = self.failure("""
            fn underflow(x:u64) { let n = checked_sub(i64(x), 1); }
        """, "cannot prove checked_sub overflow check")
        self.assertIn(f"checked_sub({-(1 << 63)}, 1)", error)
        self.assertIn(f"x={1 << 63}", error)
        error = self.failure("""
            fn index(x:u64) requires x == 0xffffffffffffffffu64; {
                let a = vec(1);
                let n = a[i64(x)];
            }
        """, "vec read at index=-1")
        self.assertIn(f"x={MAX}", error)

    def test_aggregate_payload_array_snapshot_and_loop_havoc(self):
        source = """
            struct Word { bits:u64 }
            enum Item { Empty, Data(Word) }
            fn store(a:vec, item:Item)
                requires len(a) == 1;
                modifies a;
                ensures u64(a[0]) == u64(old(a)[0]) + 1u64;
            {
                match item {
                    Empty => { a[0] = a[0] + 1; }
                    Data(w) => {
                        var x = w.bits;
                        for i in 0..2 invariant x == w.bits + u64(i); { x = x + 1u64; }
                        assert(x - 2u64 == w.bits);
                        a[0] = i64(u64(a[0]) + x - w.bits - 1u64);
                    }
                }
            }
            fn main() {
                let a = vec(1);
                a[0] = -1;
                store(a, Data(Word(u64(-1))));
                assert(a[0] == 0);
            }
        """
        self.source.write_text(source)
        self.cli("verify", self.source, "-o", self.binary)
        subprocess.run([self.binary], check=True, timeout=3)
        error = self.failure(source.replace("x - 2u64 == w.bits", "w.bits + 1u64 > w.bits"),
                             "cannot prove assertion")
        self.assertIn(f"item.Data[0].bits={MAX}", error)

    def test_zero_divisors_fail_in_proofs_and_at_runtime(self):
        for op in ("/", "%"):
            with self.subTest(op=op):
                error = self.failure(f"""
                    fn divide(d:u64)->u64 {{ return 42u64 {op} d; }}
                    fn main() {{ let n = divide(0u64); }}
                """, "cannot prove nonzero divisor")
                self.assertIn("d=0", error)
                self.cli("build", self.source, "-o", self.binary)
                run = subprocess.run([self.binary], capture_output=True, timeout=3)
                self.assertEqual(run.returncode, 101, run.stderr)

    def test_io_assumption_does_not_model_text_conversions(self):
        source = """
            fn main() {
                let x = u64(-1);
                print(x); println(x);
                eprint(x); eprintln(x);
            }
        """
        self.failure(source, "--allow-io")
        self.cli("verify", self.source, "-o", self.binary, "--allow-io")
        run = subprocess.run([self.binary], capture_output=True, check=True, text=True, timeout=3)
        for output in (run.stdout, run.stderr):
            self.assertEqual(output, f"{MAX}{MAX}\n")
        for expr in ('parse_uint("42")', "str_uint(42u64)"):
            self.failure("fn main() { let x = " + expr + "; }", "unsupported", "--allow-io")
        self.failure("fn main() { println(1u64 / 0u64); }", "nonzero divisor", "--allow-io")

    def test_malformed_ir_cannot_mix_word_types_or_change_signed_bounds(self):
        self.source.write_text("""
            fn main() decreases 0; {
                let a = vec(1);
                let x = u64(a[0]) + 1u64;
                assert(forall(i in 0..1, x > u64(i)));
                while false decreases 0; {}
            }
        """)
        self.cli("verify", self.source, "--emit-smt", self.trace)
        ir = json.loads((self.trace / "program.json").read_bytes())
        fn = ir["functions"][0]
        allocation, add, check = (stmt["value"] for stmt in fn["body"][:3])
        cast = add["left"]
        index = cast["args"][0]["index"]
        for operand, typ, message in (
            (cast, "i64", "invalid u64 operator"),
            (add["right"], "i64", "invalid u64 operator"),
            (cast["args"][0], "u64", "invalid u64 call"),
            (allocation["args"][0], "u64", "allocation length"),
            (index, "u64", "array index"),
            (check["args"][0]["high"], "u64", "quantifier bounds"),
            (fn["decreases"], "u64", "function decreases"),
            (fn["body"][3]["decreases"], "u64", "loop decreases"),
        ):
            previous = operand["type"]
            operand["type"] = typ
            with self.subTest(message=message), self.assertRaisesRegex(VerificationError, message):
                verify(ir)
            operand["type"] = previous
