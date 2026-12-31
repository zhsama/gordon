"""Differential tests for packed dword lane updates and scalar fallback."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
COMPILER = Path(os.environ.get("GORDANC", ROOT / "bin/gordanc")).resolve()
MASK = (1 << 32) - 1
PROGRAM = """
fn update(dst:vec32, src:vec32, d:i64, s:i64, lo:i64, hi:i64, factor:i64) {
    for j in lo..hi { dst[d+j] = factor * src[j+s] + dst[d+j]; }
    var i = lo;
    while i < hi {
        dst[d+i] = dst[d+i] - src[s+i] * factor;
        i = i + 1;
    }
    if lo < hi { assert(i == hi); } else { assert(i == lo); }
    for k in lo..hi { dst[k+d] = dst[k+d] + src[s+k]; }
}

fn main() {
    let a = vec32(201);
    let b = vec32(198);
    for i in 0..len(a) { a[i] = 0xffffffff - i * 12345; }
    for i in 0..len(b) { b[i] = 42 + i * 15641; }
    let d = parse_int(arg(1));
    let s = parse_int(arg(2));
    let lo = parse_int(arg(3));
    let hi = parse_int(arg(4));
    let factor = parse_int(arg(5));
    if arg(6) == "1" {
        update(a, a, d, s, lo, hi, factor);
    } else {
        update(a, b, d, s, lo, hi, factor);
    }
    for i in 0..len(a) { println(a[i]); }
}
"""


def expected(d, s, lo, hi, factor, shared):
    a = [MASK - i*12345 for i in range(201)]
    b = a if shared else [42 + i*15641 for i in range(198)]
    for m in (factor, -factor, 1):
        for j in range(lo, hi):
            a[j+d] = (a[j+d] + m*b[j+s]) & MASK
    return a


class PackedProducts(unittest.TestCase):
    def variants(self, text, expected_loops, rows=0):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        src = Path(temp.name) / "main.gd"
        src.write_text(text)
        for mode in ("native", "sse2", "avx2", "scalar"):
            binary = src.with_name(mode)
            flags = [] if mode == "native" else ["--" + mode]
            proc = subprocess.run([COMPILER, src, *flags, "--stats", "-o", binary],
                                  capture_output=True, text=True, timeout=5)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            count = 0 if mode == "scalar" else expected_loops
            self.assertIn(f" madd_loops={count} ", proc.stderr)
            row_count = 0 if mode in ("sse2", "scalar") else rows
            self.assertIn(f" row_loops={row_count} ", proc.stderr)
            yield binary

    def test_aliasing_tails_stack_arguments_and_offset_wrap(self):
        cases = [(1, 2, -1, n - 1, -123456789123456789, 0)
                 for n in (0, 1, 15, 16, 17, 31, 32, 63, 64, 65, 193)]
        cases.extend((d, s, 2, 80, 0xfffffffd, 1)
                     for d, s in ((0, 1), (1, 0), (2, 2), (15, 0), (90, 3)))
        cases.append((1, 3, 2**63 - 1, -2**63, 42, 1))
        for binary in self.variants(PROGRAM, 3):
            for args in cases:
                output = subprocess.check_output([binary, *map(str, args)], timeout=5)
                self.assertEqual(list(map(int, output.split())), expected(*args), (binary.name, args))
            # Addition in a subscript wraps. A negative loop index need not
            # imply a negative address, even when both addends are INT64_MIN.
            low = -2**63
            args = (low, low, low, low+65, 5, 1)
            output = subprocess.check_output([binary, *map(str, args)], timeout=5)
            self.assertEqual(list(map(int, output.split())), expected(0, 0, 0, 65, 5, 1))

    def test_invalid_source_or_destination_fails_normally(self):
        for binary in self.variants(PROGRAM, 3):
            for first in ("-1", "198", "9223372036854775807"):
                for d, s in ((first, "0"), ("0", first)):
                    result = subprocess.run([binary, d, s, "0", "32", "3", "0"],
                                            capture_output=True, timeout=5)
                    self.assertEqual(result.returncode, 101)
                    self.assertIn(b"index out of bounds", result.stderr)

    def test_dependent_or_checked_loops_keep_all_evaluations(self):
        text = """
        var calls: i64 = 0;
        fn multiplier() -> i64 { calls = calls + 1; return 1; }
        fn main() {
            let a = vec32(129);
            let b = vec32(129);
            for i in 0..129 { b[i] = i; }
            for i in 0..128 { a[i] = a[i] + b[i] * multiplier(); }
            for i in 0..128 { a[i] = a[i] + b[i] * i; }
            for i in 1..128 { a[i] = a[i] + b[i+i-i]; }
            for i in 0..128 { a[i] = a[i+1] + 3 * b[i]; }
            println(calls);
            println(a[5]);
            for i in 0..128 invariant i != 64; { a[i] = a[i] + 3 * b[i]; }
        }
        """
        for binary in self.variants(text, 0):
            result = subprocess.run([binary], capture_output=True, timeout=5)
            self.assertEqual(result.returncode, 101)
            self.assertEqual(result.stdout, b"128\n63\n")
            self.assertIn(b"invariant", result.stderr)

    def test_weighted_rows_do_not_reorder_reads_from_the_destination(self):
        program = """
        fn sum(dst:vec32, rows:vec32, factors:vec32, off:i64, lo:i64, hi:i64, n:i64, step:i64) {
            for k in lo..hi {
                let scale = factors[off+k];
                let r = step * k;
                for j in 0..n { dst[j+2] = rows[j+r]*scale + dst[j+2]; }
            }
        }
        fn main() {
            let a = vec32(201);
            let b = vec32(201);
            for i in 0..201 {
                a[i] = 17 - i * 1234567;
                b[i] = 0xfffffffd + i * 700001;
            }
            let lo = parse_int(arg(1));
            let hi = parse_int(arg(2));
            let n = parse_int(arg(3));
            let step = parse_int(arg(4));
            let off = parse_int(arg(5));
            let alias = parse_int(arg(6));
            if alias == 0 { sum(a, b, b, off, lo, hi, n, step); }
            if alias == 1 { sum(a, a, b, off, lo, hi, n, step); }
            if alias == 2 { sum(a, b, a, off, lo, hi, n, step); }
            for i in 0..len(a) { println(a[i]); }
        }
        """
        valid = [(1, 10, n, 7, -1, alias)
                 for n in (0, 1, 16, 63, 64, 65, 127, 128, 129)
                 for alias in (0, 1, 2)]
        valid += [(0, 1, 128, 97, 0, 0), (-3, 0, 64, -10, 3, 0),
                  (0, 3, 64, 0, 0, 0), (1, 4, 192, 3, 197, 0),
                  (2, 1, 64, -1, 201, 1), (0, 0, 64, 0, 999, 0)]
        for binary in self.variants(program, 1, rows=1):
            for args in valid:
                lo, hi, n, step, off, alias = args
                a = [(17 - i * 1234567) & MASK for i in range(201)]
                b = [(0xfffffffd + i * 700001) & MASK for i in range(201)]
                src, factors = (a if alias == 1 else b), (a if alias == 2 else b)
                for k in range(lo, hi):
                    scale = factors[off+k]
                    for j in range(n):
                        a[j+2] = (a[j+2] + scale * src[j+step*k]) & MASK
                out = subprocess.check_output([binary, *map(str, args)], timeout=5)
                self.assertEqual(list(map(int, out.split())), a, (binary.name, args))
            for args in ((0, 4, 64, 46, 0), (0, 3, 64, 2**62, 0), (0, 3, 256, 1, 0),
                         (2, 4, 64, 7, -3), (1, 4, 64, 7, 198), (1, 4, 0, 1, 199)):
                r = subprocess.run([binary, *map(str, args), "0"], capture_output=True, timeout=5)
                self.assertEqual(r.returncode, 101, (binary.name, args))
                self.assertIn(b"index out of bounds", r.stderr)

    def test_batched_rows_wrap_and_keep_source_order_on_alias(self):
        program = """
        fn sum(c:vec32, a:vec32, b:vec32, first:i64, stop:i64, lo:i64, hi:i64,
               n:i64, dc:i64, da:i64, db:i64) {
            for i in first..stop {
                let x = da*i;
                let y = i*dc;
                for k in lo..hi {
                    let t = a[k+x];
                    let r = db*k;
                    for j in 0..n { c[y+j] = b[j+r]*t + c[y+j]; }
                }
            }
        }
        fn main() {
            let c = vec32(1440);
            let a = vec32(900);
            let b = vec32(9000);
            for i in 0..len(c) { c[i] = i*17-11000; }
            for i in 0..len(a) { a[i] = (i*17389 & 65535)-32768; }
            for i in 0..len(b) { b[i] = 32767-(i*47777 & 65535); }
            let first = parse_int(arg(1));
            let stop = parse_int(arg(2));
            let lo = parse_int(arg(3));
            let hi = parse_int(arg(4));
            let n = parse_int(arg(5));
            let dc = parse_int(arg(6));
            let da = parse_int(arg(7));
            let db = parse_int(arg(8));
            let mode = parse_int(arg(9));
            if mode == 1 { sum(c, c, b, first, stop, lo, hi, n, dc, da, db); }
            if mode == 2 { sum(c, a, c, first, stop, lo, hi, n, dc, da, db); }
            if mode == 3 { sum(c, b, b, first, stop, lo, hi, n, dc, da, db); }
            if mode == 4 { a[(stop-1)*da+hi-1] = 32768; }
            if mode == 5 { b[(hi-1)*db+n-1] = -32769; }
            if mode == 6 {
                a[0] = -32768; a[1] = -32768;
                b[0] = -32768; b[db] = -32768;
                c[0] = 0xffffffff;
            }
            if mode == 0 || mode >= 4 { sum(c, a, b, first, stop, lo, hi, n, dc, da, db); }
            for i in 0..len(c) { println(c[i]); }
        }
        """
        cases = [(0, 8, 0, 10, 64, 96, 12, 96, mode) for mode in range(7)]
        cases += [(1, 11, 2, 69, n, 131, 74, 129, 0) for n in (31, 32, 63, 79, 128, 129)]
        # An overlapping final tile must not update its leading lanes twice.
        # The second panel has three pairs and the last row runs separately.
        cases += [(1, 10, 3, 41, n, 97, 43, 89, 0) for n in range(65, 80)]
        # Exercise each 16-lane boundary of the overlapping 64-column
        # tile with a short second panel and no padding on the last row.
        cases += [(0, 8, 0, 34, n, n, 34, n, 6)
                  for n in (80, 81, 95, 96, 97, 111, 112, 113, 127)]
        cases += [(2, 9, 0, 8, 48, 32, 11, 5, 0), (0, 3, 1, 20, 57, 61, 20, 59, 0),
                  (0, 8, 1, 10, 72, 80, 11, 0, 0), (0, 8, 5, 3, 64, 99, 13, 93, 0),
                  (-2**63, -2**63+5, 0, 8, 64, 80, 12, 89, 0)]
        for binary in self.variants(program, 1, rows=2):
            for args in cases:
                first, stop, lo, hi, n, dc, da, db, mode = args
                c = [(i*17-11000) & MASK for i in range(1440)]
                a = [(i*17389 & 65535)-32768 for i in range(900)]
                b = [32767-(i*47777 & 65535) for i in range(9000)]
                if mode == 1:
                    a = c
                elif mode == 2:
                    b = c
                elif mode == 3:
                    a = b
                elif mode == 4:
                    a[(stop-1)*da+hi-1] = 32768
                elif mode == 5:
                    b[(hi-1)*db+n-1] = -32769
                elif mode == 6:
                    a[0] = a[1] = b[0] = b[db] = -32768
                    c[0] = MASK
                for i in range(first, stop):
                    x, y = i*da % (1 << 64), i*dc % (1 << 64)
                    for k in range(lo, hi):
                        t = a[x+k]
                        for j in range(n):
                            c[y+j] = (c[y+j]+t*b[k*db+j]) & MASK
                out = subprocess.check_output([binary, *map(str, args)], timeout=5)
                self.assertEqual(list(map(int, out.split())), c, (binary.name, args))
            for n, dc, da, db in ((64, 197, 12, 96), (64, 80, 128, 96), (64, 80, 12, 994),
                                  (64, 2**62, 12, 91), (64, 80, 2**62, 91), (64, 80, 12, 2**62),
                                  (0, 80, 128, 91)):
                args = (0, 8, 0, 10, n, dc, da, db, 0)
                r = subprocess.run([binary, *map(str, args)], capture_output=True, timeout=5)
                self.assertEqual(r.returncode, 101, (binary.name, args))
                self.assertIn(b"index out of bounds", r.stderr)

    def test_batch_strips_preserve_offsets_and_dirty_destinations(self):
        program = """
        fn main() {
            let n = parse_int(arg(1));
            let c = vec32(264*137);
            let a = vec32(264*39);
            let b = vec32(36*131);
            for j in 0..len(c) { c[j] = 0xffffffff - j; }
            for j in 0..len(a) { a[j] = (j*21317 & 65535)-32768; }
            for j in 0..len(b) { b[j] = 32767-(j*49057 & 65535); }
            for i in 1..264 {
                let x = i*39;
                let y = i*137;
                for k in 1..36 {
                    let t = a[x+k];
                    let r = 131*k;
                    for j in 0..n { c[y+j] = c[y+j] + t*b[r+j]; }
                }
            }
            for j in 0..len(c) { println(c[j]); }
        }
        """
        # Two strips, a short panel, an odd term and three leftover rows.
        binaries = {p.name: p for p in self.variants(program, 1, rows=2)}
        scalar = binaries.pop("scalar")
        for n in ("65", "81", "127", "128"):
            truth = subprocess.check_output([scalar, n], timeout=5)
            for binary in binaries.values():
                actual = subprocess.check_output([binary, n], timeout=5)
                self.assertEqual(actual, truth, (binary.name, n))

    def test_outer_dependent_reductions_and_checked_headers_are_not_hoisted(self):
        source = """
        var calls: i64 = 0;
        fn limit() -> i64 { calls = calls + 1; return 9; }
        fn main() {
            let c = vec32(512);
            let b = vec32(640);
            for p in 0..len(b) { b[p] = 1; }
            for i in 0..8 {
                let x = i*64;
                for k in i..limit() {
                    let r = k*64;
                    let t = b[x+k];
                    for j in 0..64 { c[x+j] = c[x+j]+t*b[r+j]; }
                }
            }
            println(calls);
            for p in 0..8 { println(c[p*64]); }
            for i in 0..8 {
                let x = i*64;
                for k in 0..9 invariant k != 4; {
                    let r = k*64;
                    let t = b[x+k];
                    for j in 0..64 { c[x+j] = c[x+j]+t*b[r+j]; }
                }
            }
        }
        """
        # Check the induction dependency and the side effect separately.
        for bounds, expected in (("i..9", [0, *range(9, 1, -1)]), ("0..limit()", [8] + [9]*8)):
            for binary in self.variants(source.replace("i..limit()", bounds), 2, rows=1):
                p = subprocess.run([binary], capture_output=True, timeout=5)
                self.assertEqual(p.returncode, 101)
                self.assertEqual(list(map(int, p.stdout.split())), expected)
                self.assertIn(b"invariant", p.stderr)

    def test_row_dependent_inputs_and_checked_headers(self):
        source = """
        fn main() {
            let a = vec32(320);
            let b = vec32(320);
            for j in 0..len(b) { b[j] = j + 1; }
            for k in 0..4 {
                let r = k * 64;
                let t = b[r+k];
                for j in 0..64 { a[j] = a[j] + t * b[r+j]; }
            }
            for k in 0..4 {
                let r = k * 64;
                let t = b[k];
                for j in 0..t { a[k+j] = a[k+j] + t * b[r+j]; }
            }
            println(a[0]);
            for k in 0..4 invariant k != 3; {
                let r = k * 64;
                let t = b[k];
                for j in 0..64 { a[j] = a[j] + t * b[r+j]; }
            }
        }
        """
        for binary in self.variants(source, 3):
            result = subprocess.run([binary], capture_output=True, timeout=5)
            self.assertEqual(result.returncode, 101)
            self.assertEqual(int(result.stdout), 1 + sum((65*k+1)*(64*k+1) for k in range(4)))
            self.assertIn(b"invariant", result.stderr)

    def test_column_dots_replace_dirty_destinations_after_all_guards(self):
        source = """
        fn dots(c: vec32, x: vec32, b: vec32, n:i64, lo:i64, hi:i64, step:i64) {
            for j in 0..n {
                var dot = 0;
                for k in lo..hi { dot = b[j+step*k] * x[1+k] + dot; }
                c[1+j] = dot;
            }
        }
        fn main() {
            let a = vec32(300);
            let b = vec32(300);
            for i in 0..len(a) {
                a[i] = -7 + i * 888889;
                b[i] = 0x80000000 - i * 555557;
            }
            let n = parse_int(arg(1));
            let lo = parse_int(arg(2));
            let hi = parse_int(arg(3));
            let step = parse_int(arg(4));
            let alias = parse_int(arg(5));
            if alias == 0 { dots(a, b, b, n, lo, hi, step); }
            if alias == 1 { dots(a, b, a, n, lo, hi, step); }
            if alias == 2 { dots(a, a, b, n, lo, hi, step); }
            for i in 0..len(a) { println(a[i]); }
        }
        """
        for binary in self.variants(source, 0, rows=1):
            for n, lo, hi, step in ((0, 0, 9, 999), (63, 1, 5, 4), (64, 0, 4, 64),
                                    (65, 0, 4, 64), (128, 2, 11, 17), (192, 3, 3, 1),
                                    (256, 2, 6, 0), (64, 1, 2, 3), (128, 6, 1, 999)):
                for alias in range(3):
                    a = [(-7 + i*888889) & MASK for i in range(300)]
                    b = [(0x80000000 - i*555557) & MASK for i in range(300)]
                    rows, factors = (a if alias == 1 else b), (a if alias == 2 else b)
                    for j in range(n):
                        a[j+1] = sum(rows[j+k*step]*factors[1+k] for k in range(lo, hi)) & MASK
                    args = (n, lo, hi, step, alias)
                    result = subprocess.check_output([binary, *map(str, args)], timeout=5)
                    self.assertEqual(list(map(int, result.split())), a, (binary.name, args))
            for args in ((64, 0, 3, 119), (64, 0, 300, 0), (320, 8, 8, 1), (64, -1, 3, 50)):
                r = subprocess.run([binary, *map(str, args), "0"], capture_output=True, timeout=5)
                self.assertEqual(r.returncode, 101, (binary.name, args))
                self.assertIn(b"index out of bounds", r.stderr)

    def test_column_dependent_dot_products_stay_scalar(self):
        source = """
        fn main() {
            let a = vec32(64);
            let b = vec32(256);
            for k in 0..len(b) { b[k] = k; }
            for j in 0..64 {
                var dot = 0;
                for k in 0..j { dot = dot + b[k] * b[k*2+j]; }
                a[j] = dot;
            }
            for j in 0..64 {
                var dot = 0;
                for k in 0..4 { dot = dot + b[k+j] * b[k*64+j]; }
                a[dot & 63] = a[dot & 63] + dot;
            }
            for j in 0..64 { println(a[j]); }
        }
        """
        expected = [sum(k*(k*2+j) for k in range(j)) for j in range(64)]
        for j in range(64):
            dot = sum((k+j)*(k*64+j) for k in range(4))
            expected[dot & 63] += dot
        for binary in self.variants(source, 0):
            out = subprocess.check_output([binary], timeout=5)
            self.assertEqual(list(map(int, out.split())), expected)
