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
        command = [ROOT / "bin/gordanc", "--stats", code, "-o", out]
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
