"""Exercise the joint buffer fill and histogram transform against a byte oracle."""

from collections import Counter
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
COUNT = """
fn count(data: buf, needle: i64) -> i64 {
    var hits = 0;
    for k in 0..len(data) {
        if data[k] == needle { hits = hits + 1; }
    }
    return hits;
}
"""
QUERY = """
var hash = 7;
for q in -2..258 {
    let c = count(b, q);
    hash = (hash * 31 + c) & 2147483647;
}
println(hash);
"""


class PeriodicBytes(unittest.TestCase):
    def compile_program(self, body, *, periodic, inverse=False, scalar=False, counter=COUNT):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        directory = Path(folder.name)
        code = directory / "test.gd"
        out = directory / "prog"
        if inverse:
            counter = counter.replace("data[k] == needle", "needle != data[k]")
        code.write_text(counter + "fn main() { " + body + " }")
        command = [ROOT / "bin/gordonc", "--stats", code, "-o", out]
        if scalar:
            command.append("--scalar")
        result = subprocess.run(command, check=True, capture_output=True, timeout=5)
        self.assertIn(f"periodic={int(periodic)} ".encode(), result.stderr)
        return out

    def test_repeating_patterns_and_residuals(self):
        for expression, value, period, limit, inverse in [
            ("n+i*109", lambda i, n: n + i * 109, 256, "n", False),
            ("-11*(i>>4)-17*i", lambda i, n: -11 * (i >> 4) - 17 * i, 4096, "len(b)", True),
            ("(i << 65) + (i >> 70) + n", lambda i, n: 2 * i + (i >> 6) + n, 16384, "n", True),
            ("(i>>17)*256-3", lambda i, n: -3, 256, "len(b)", False),
            ("5*i+4*(i>>4)", lambda i, n: 5*i + 4*(i>>4), 1024, "n", False),
            ("i+16*(i>>4)", lambda i, n: i + 16*(i>>4), 4096, "n", True),
            ("6*i+2*(i>>4)", lambda i, n: 6*i + 2*(i>>4), 4096, "len(b)", False),
        ]:
            body = ("let n=parse_int(arg(1)); let b=buf(n); for i in 0.." + limit +
                    " { b[i]=" + expression + "; }" + QUERY)
            native = self.compile_program(body, inverse=inverse, periodic=True)
            scalar = self.compile_program(body, inverse=inverse, periodic=False, scalar=True)
            for n in (0, 1, 15, 16, 17, period - 1, period, period + 1, 3 * period + 27):
                with self.subTest(expression=expression, size=n):
                    counts = Counter(value(i, n) & 255 for i in range(n))
                    expected = 7
                    for q in range(-2, 258):
                        add = n - counts[q] if inverse else counts[q]
                        expected = (expected * 31 + add) & 2147483647
                    for program in (native, scalar):
                        result = subprocess.check_output([program, str(n)], timeout=5)
                        self.assertEqual(result, f"{expected}\n".encode())

    def test_count_if_only_fuses_complete_scans(self):
        counter = """
            fn count(data: buf, needle: i64) -> i64 {
                return count_if(k in START..len(data), data[k] == needle);
            }
        """
        body = "let b=buf(3173); for i in 0..3173 { b[i]=i+5; }" + QUERY
        for start in (0, 1):
            for inverse in (True, False):
                with self.subTest(start=start, inverse=inverse):
                    fn = counter.replace("START", str(start))
                    fast = self.compile_program(body, periodic=start == 0, counter=fn, inverse=inverse)
                    plain = self.compile_program(body, periodic=False, scalar=True, counter=fn, inverse=inverse)
                    self.assertEqual(subprocess.check_output([fast], timeout=5),
                                     subprocess.check_output([plain], timeout=5))

    def test_partial_fills_and_observable_contents(self):
        for setup, suffix in [
            ("let b=buf(600); for i in 0..599 {b[i]=i;}", ""),
            ("let b=buf(600); for i in 1..600 {b[i]=7;}", ""),
            ("let b=buf(600); for i in 0..600 {b[i]=i;}", "println(b[599]);"),
            ("let b=buf(600); for i in 0..600 {b[i]=i;}",
             "let alias=b; print(text(alias,600));"),
            ("var n=600; let b=buf(n); for i in 0..n {b[i]=7;}", "n=1;"),
            ("let b=buf(600); for i in 0..600 {b[i]=i*i;}", ""),
            ("let b=buf(600); for i in 0..600 {b[i]=i+(i>>23);}", ""),
            ("let b=buf(600); for i in 0..600 {b[i]=i;} b[599]=99;", ""),
        ]:
            with self.subTest(setup=setup, suffix=suffix):
                body = setup + QUERY + suffix
                outputs = []
                for scalar in (True, False):
                    program = self.compile_program(body, periodic=False, scalar=scalar)
                    outputs.append(subprocess.check_output([program], timeout=2))
                self.assertEqual(*outputs)

    def test_hidden_invalid_range_still_fails_at_first_invalid_index(self):
        for body in [
            "let b=buf(300); for i in 0..601 { b[i]=i; }",
            "let b=buf(511); for i in -1..511 { b[i]=17; }",
            "let b=buf(600); for i in 0..600 { b[i]=i/(i-500); }",
        ]:
            results = []
            for scalar in (True, False):
                program = self.compile_program(body + QUERY, periodic=False, scalar=scalar)
                result = subprocess.run([program], capture_output=True, timeout=2)
                self.assertEqual(result.returncode, 101)
                self.assertEqual(result.stdout, b"")
                results.append(result.stderr)
            self.assertEqual(*results)

    def test_dead_zero_init_and_fused_mod_fill_sum(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        directory = Path(folder.name)
        src = directory / "mod_fill.gd"
        src.write_text("""
            fn run(n: i64, r: i64) -> i64 {
                var total = 0;
                arena {
                    let v = vec(n);
                    for i in 0..n {
                        v[i] = (i * 17 + r) % 997;
                    }
                    var s = 42;
                    for i in 0..len(v) {
                        s = s + v[i];
                    }
                    total = s;
                    if n > 0 {
                        total = total + v[0] + v[n - 1];
                    }
                }
                arena {
                    let u = vec32(n);
                    for i in 0..n {
                        u[i] = (r + 13 * i) % 251;
                    }
                    var s2 = 0;
                    for i in 0..n {
                        s2 = s2 + u[i];
                    }
                    total = total + s2;
                    if n > 0 {
                        total = total + u[n - 1];
                    }
                }
                return total;
            }
            fn main() {
                let n = parse_int(arg(1));
                let r = parse_int(arg(2));
                println(run(n, r));
            }
        """)
        bins = {}
        for name, extra in (("native", []), ("avx2", ["--avx2"]), ("sse2", ["--sse2"]), ("scalar", ["--scalar"])):
            out = directory / name
            subprocess.run([ROOT / "bin/gordonc", *extra, src, "-o", out], check=True, timeout=10)
            bins[name] = out
        for n, r in ((0, 0), (1, 0), (7, 5), (16, 13), (33, 996), (100, -5), (1025, 0x7ffffffffffffff0)):
            ref = subprocess.check_output([bins["scalar"], str(n), str(r)], timeout=5)
            for name in ("native", "avx2", "sse2"):
                with self.subTest(mode=name, n=n, r=r):
                    self.assertEqual(subprocess.check_output([bins[name], str(n), str(r)], timeout=5), ref)

        # Out-of-bounds fill must still trap even when followed by a sum loop.
        bad = directory / "oob.gd"
        bad.write_text("""
            fn main() {
                let v = vec(10);
                for i in 0..12 { v[i] = (i * 17 + 3) % 997; }
                var s = 0;
                for i in 0..12 { s = s + v[i]; }
                println(s);
            }
        """)
        for extra in ([], ["--scalar"]):
            out = directory / ("oob" + ("_s" if extra else ""))
            subprocess.run([ROOT / "bin/gordonc", *extra, bad, "-o", out], check=True, timeout=10)
            res = subprocess.run([out], capture_output=True, timeout=5)
            self.assertEqual(res.returncode, 101)
            self.assertIn(b"index out of bounds", res.stderr)

    def test_fused_mod_fill_sum_register_pressure_and_fallback(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        directory = Path(folder.name)
        src = directory / "fuse_reg.gd"
        src.write_text("""
            fn fused_case(n: i64, bias_in: i64, init_s: i64, extra_k: i64) -> i64 {
                let v = vec(if n < 0 { 0 } else { n });
                let b = bias_in + 1;
                for i in 0..n {
                    v[i] = (i * 17 + b) % 997;
                }
                let tag = extra_k * 3 + 5;
                var s = init_s + tag;
                for i in 0..n {
                    s = s + v[i];
                }
                var check = s;
                if n > 0 {
                    check = check + v[0] * 7 + v[n - 1] * 11;
                }
                return check;
            }
            fn main() {
                let n = parse_int(arg(1));
                let bias = parse_int(arg(2));
                let init_s = parse_int(arg(3));
                let extra_k = parse_int(arg(4));
                println(fused_case(n, bias, init_s, extra_k));
            }
        """)
        bins = {}
        for name, extra in (("native", []), ("avx2", ["--avx2"]), ("sse2", ["--sse2"]), ("scalar", ["--scalar"])):
            out = directory / name
            subprocess.run([ROOT / "bin/gordonc", *extra, src, "-o", out], check=True, timeout=10)
            bins[name] = out
        cases = [
            (-1, 5, 10, 2),
            (0, 5, 10, 2),
            (1, 0, 0, 0),
            (1, 37, 100, 9),
            (1, -5, 100, 9),
            (1, 0x7ffffffffffffffe, 100, 9),
            (2, 0x7ffffffffffffff0, 100, 9),
            (3, -10, 77, -4),
            (33, 995, -13, 6),
            (65, -2, 12345, 7),
        ]
        for n, bias, init_s, extra_k in cases:
            args = [str(n), str(bias), str(init_s), str(extra_k)]
            ref = subprocess.check_output([bins["scalar"], *args], timeout=5)
            for name in ("native", "avx2", "sse2"):
                with self.subTest(mode=name, args=args):
                    self.assertEqual(subprocess.check_output([bins[name], *args], timeout=5), ref)
