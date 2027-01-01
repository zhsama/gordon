"""Unsigned source literals, casts, native lowering and decimal boundaries."""

from pathlib import Path
import random
import subprocess
import tempfile
import unittest


CC = Path(__file__).resolve().parents[1] / "bin/gordonc"
MAX = (1 << 64) - 1
TOP = 1 << 63


class Unsigned(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.root / "words.gd"
        self.exe = self.root / "words"

    def compile(self, source, *flags, error=False):
        self.source.write_text(source)
        run = subprocess.run([CC, self.source, *flags, "-o", self.exe],
                             capture_output=True, timeout=10)
        self.assertEqual(run.returncode, int(error), run.stderr)
        return run.stderr

    def test_full_width_literals_and_generic_instantiation(self):
        source = """
            const TOP:u64 = 0x8000_0000_0000_0000u64;
            const MAX:u64 = 18_446_744_073_709_551_615u64;
            var global:u64 = MAX - TOP;
            enum Choice[T] { Some(T), None }
            struct Pair[T] { x:T, y:u64 }
            pure fn low[T](v:Pair[T])->u64 { return v.y & 0xFFFFu64; }
            fn value[T](a:T)->Pair[T] { return Pair(a, 0xffff_ffff_ffff_ffffu64); }
            fn main() {
                let p = value(MAX);
                let q:Choice[Pair[u64]] = Some(p);
                let Some(v) = q else { return; };
                assert(q == Some(Pair(MAX, MAX)));
                assert(v.x == -1u64 && ~MAX == 0u64);
                assert(i64(TOP) == -9223372036854775808 && u64(-1) == MAX);
                println(global);
                global = global + 1u64;
                println(global);
                println(low(v));
                println(18446744073709551615u64);
                println(0xffff_ffff_ffff_ffff);
                println(18446744073709551616e-10);
            }
        """
        self.compile(source)
        output = subprocess.check_output([self.exe], timeout=5).splitlines()
        self.assertEqual([int(n) for n in output[:5]], [TOP - 1, TOP, 65535, MAX, -1])
        self.assertEqual(float(output[5]), float("18446744073709551616e-10"))

    def test_no_implicit_word_conversions(self):
        for statement in (
            "let a:u64=1;", "let b:i64=0u64;", "let a=1u64+1;", "let a=1u64>>2;",
            "let a=1u64==1;", "let a=1u64<1;", "let a=u64(1u64);", "let a=i64(1);",
            "let a=u64(true);", "let a=i64(1.5);", "let a=u64();", "let a=u64(1,2);",
            "let a=if true { 1u64 } else { 1 };", "let a=vec(3u64);",
            "let a=vec(1)[0u64];", "for i in 0u64..1u64 {}", "let a=checked_add(3u64,1);",
            "let a=sub_fits(1, 1u64);", "let a=checked_mul(1u64, true);", "let a=add_fits(0u64);",
            "let a=str_int(1u64);", "let a=str_uint(0);", "let a=!1u64;",
        ):
            with self.subTest(statement=statement):
                diagnostic = self.compile("fn main() { " + statement + " }", "--check", error=True)
                self.assertIn(b"error:", diagnostic)

    def test_unsigned_overflow_in_constant_initializers(self):
        for expr in ("checked_add(-1u64,1u64)", "checked_sub(0u64,1u64)",
                     "checked_mul(0x8000000000000000u64,2u64)"):
            source = f"const x:u64={expr}; fn main(){{ println(x); }}"
            self.assertIn(b"unsigned integer overflow", self.compile(source, "--check", error=True))

    def test_conversion_identifiers_in_fields_and_local_bindings(self):
        self.compile("""
            struct Row { str_uint:str, parse_uint:u64 }
            fn show(str_uint:str) {
                let parse_uint = parse_uint(str_uint);
                let row = Row(str_uint(parse_uint), parse_uint);
                println(row.str_uint);
                println(row.parse_uint);
            }
            fn main() { show("0042"); }
        """)
        self.assertEqual(subprocess.check_output([self.exe], timeout=5), b"42\n42\n")
        error = self.compile("fn parse_uint() {} fn main() {}", "--check", error=True)
        self.assertIn(b"reserved name", error)

    def test_local_conversion_names_do_not_load_numeric_io(self):
        def nodes(name):
            source = f"fn main() {{ let {name} = 42; println({name}); }}"
            stats = dict(field.split(b"=") for field in self.compile(source, "--stats").split())
            self.assertEqual(subprocess.check_output([self.exe], timeout=5), b"42\n")
            return int(stats[b"nodes"])

        baseline = nodes("number")
        for name in ("parse_uint", "str_uint", "parse_float", "str_float", "sqrt"):
            with self.subTest(name=name):
                self.assertEqual(nodes(name), baseline)

    def test_text_io_and_failure_before_output(self):
        source = """
            fn main() {
                let x = parse_uint(arg(1));
                print(x); println(str_uint(x));
                eprint(x); eprintln(x);
            }
        """
        self.compile(source)
        for value in ("+0", "0001", str(TOP), "+" + str(MAX)):
            run = subprocess.run([self.exe, value], capture_output=True, timeout=5, check=True)
            expected = (str(int(value)) * 2 + "\n").encode()
            self.assertEqual((run.stdout, run.stderr), (expected, expected))
        for value in ("", "+", "-0", "-1", " 9", "7 ", "1_0", "0xff", str(MAX + 1), "9" * 99):
            with self.subTest(value=value):
                run = subprocess.run([self.exe, value], capture_output=True, timeout=5)
                self.assertEqual((run.returncode, run.stdout), (101, b""))
                self.assertIn(b"unsigned integer", run.stderr)

    def test_constant_divisors_and_live_operands(self):
        # Include reciprocal rounding on both sides of the extra-bit threshold.
        rng = random.Random(108)
        factors = [1, 2, 3, 5, 7, 10, 31, 33, (1 << 32) - 1, 1 << 47,
                   TOP - 1, TOP, TOP + 1, MAX] + [rng.getrandbits(64) or 1 for _ in range(32)]
        cases = []
        for d in factors:
            for x in (0, d - 1, d, (d + 1) & MAX, TOP, MAX // d * d, MAX, rng.getrandbits(64)):
                q, r = divmod(x, d)
                cases.append(f"""
                    x = {x}u64; d = {d}u64;
                    assert(x / d == {q}u64 && x % d == {r}u64);
                    assert(x / {d}u64 == {q}u64 && x % {d}u64 == {r}u64);
                    assert({x}u64 / {d}u64 == {q}u64 && {x}u64 % {d}u64 == {r}u64);
                """)
        source = "fn main(){ var x=0u64; var d=1u64;" + "".join(cases) + "}"
        for flags in ((), ("--scalar",)):
            self.compile(source, *flags)
            subprocess.run([self.exe], check=True, timeout=5)

    def test_comparison_ranges_and_evaluation_order(self):
        source = """
            var x:u64 = 0xffffffffffffffffu64;
            fn change()->u64 { x=0u64; return 9u64; }
            fn empty(a:u64)->bool {
                return (a>=0xffffffffffffffffu64 && a<=2u64) || a==5u64;
            }
            fn main(){
                assert(x > change());
                assert(x == 0u64);
                assert(!empty(1u64) && !empty(~0u64) && empty(5u64));
                x = ~0u64;
                assert(x/change() == 2049638230412172401u64);
                let y = parse_uint(arg(1));
                assert((y >> 63u64) == 1u64);
                assert((y >> 0xffffffffffffffffu64) == 1u64);
                assert((y << y) == 0x8000000000000000u64);
                assert(i64(y)>>1 == -1);
                assert((y <= 0u64 || y > 0x7fffffffffffffffu64) && y >= 0u64);
            }
        """
        for flags in ((), ("--scalar",)):
            self.compile(source, *flags)
            subprocess.run([self.exe, str(MAX)], check=True, timeout=5)
