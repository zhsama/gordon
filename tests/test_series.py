"""Check arithmetic progression lowering with independent integer and scalar oracles."""

from pathlib import Path
import random
import subprocess
import tempfile
import unittest


COMPILER = Path(__file__).resolve().parents[1] / "bin/gordanc"
MIN = -(1 << 63)
MAX = (1 << 63) - 1


def signed(n):
    return (n - MIN) % (1 << 64) + MIN


class SeriesTests(unittest.TestCase):
    def program(self, code, count, *, scalar=False):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        src = root / "sum.gd"
        src.write_text(code)
        exe = src.with_suffix("")
        options = ["--scalar"] if scalar else []
        result = subprocess.run([COMPILER, src, *options, "--stats", "-o", exe],
                                capture_output=True, text=True, check=True, timeout=5)
        self.assertIn(f" series={count} ", result.stderr)
        return exe

    def test_extreme_signed_ranges_and_wide_triangular_products(self):
        binary = self.program("""
            fn main() {
                let low = parse_int(arg(1));
                let high = parse_int(arg(2));
                let step = parse_int(arg(3));
                let bias = parse_int(arg(4));
                var total = 7;
                for i in low..high { total = total + (i * step + bias); }
                println(total);
                var reduced = -9;
                for i in low..high { reduced = reduced - (~i + bias); }
                println(reduced);
                var constant = 8;
                for i in low..high { constant = step + constant; }
                println(constant);
            }
        """, 3)
        for low, high in ((MIN, MAX), (MIN, 1), (-1, MAX), (MIN, 0), (MIN, MIN + 1),
                          (MAX - 1, MAX), (-4, (1 << 32) + 1), (MAX, MIN), (55, 55)):
            for step, bias in ((MAX, MIN), (1, -7), (0, 79), (-37, MAX)):
                with self.subTest(low=low, high=high, step=step, bias=bias):
                    n = max(0, high - low)
                    indices = (low + high - 1) * n // 2
                    expected = (7 + step * indices + bias * n, -9 + indices + (1 - bias) * n,
                                8 + step * n)
                    output = subprocess.check_output(
                        [binary, str(low), str(high), str(step), str(bias)], timeout=3)
                    self.assertEqual(list(map(int, output.split())), list(map(signed, expected)))

    def test_dynamic_steps_nested_scopes_and_frozen_bounds(self):
        code = """
            var visits: i64 = 0;
            fn bound(x: i64) -> i64 { visits = visits + 1; return x; }
            fn main() {
                var x = parse_int(arg(1));
                let n = parse_int(arg(2));
                let shift = parse_int(arg(3));
                for i in bound(x)..bound(n) { x = x + ((3 * i - n) << shift); }
                for j in -2..5 {
                    for i in -8..j { x = x - ((i + 3) * j); }
                }
                println(x); println(visits);
            }
        """
        programs = self.program(code, 2), self.program(code, 0, scalar=True)
        randomizer = random.Random(4071)
        for _ in range(36):
            low, high, shift = (randomizer.randrange(-128, 128) for _ in range(3))
            x = low
            for i in range(low, high):
                x += (3 * i - high) << (shift & 63)
            for j in range(-2, 5):
                for i in range(-8, j):
                    x -= (i + 3) * j
            for exe in programs:
                output = subprocess.check_output([exe, str(low), str(high), str(shift)], timeout=3)
                self.assertEqual(output, f"{signed(x)}\n2\n".encode())

    def test_polynomial_sums_freeze_effectful_bounds_and_seed(self):
        code = """
            var order:i64 = 0;
            fn record(x:i64,k:i64)->i64 { order=order*10+k; return x; }
            fn main() {
                let lo=parse_int(arg(1));
                let hi=parse_int(arg(2));
                let scale=parse_int(arg(3));
                var sum=lo;
                for i in record(sum,1)..record(hi,2) {
                    sum=sum-(((i-3)*(~i)) << scale);
                }
                println(sum);
                println(fold_left(j in lo..hi, x=sum,
                    ((j+scale)*(j-1)*(j+1)+j*j)+x));
                println(order);
            }
        """
        fast, slow = self.program(code, 2), self.program(code, 0, scalar=True)
        rng = random.Random(12909)
        cases = [(MIN, MAX), (MIN, 0), (-2, MAX), (MAX, MIN), (MAX, MAX)]
        cases.extend((MAX - n, MAX) for n in range(1, 6))
        cases.extend((MIN, MIN + n) for n in range(1, 6))
        cases.extend((a, a + rng.randrange(1, 64)) for a in range(-17, 18))
        for lo, hi in cases:
            scale = rng.randrange(MIN, MAX + 1)
            stop = max(lo, hi)
            count = stop - lo
            linear = count * (lo + stop - 1) // 2
            squares = (stop * (stop - 1) * (2 * stop - 1) - lo * (lo - 1) * (2 * lo - 1)) // 6
            cubes = (stop * (stop - 1) // 2) ** 2 - (lo * (lo - 1) // 2) ** 2
            first = lo + ((squares - 2 * linear - 3 * count) << (scale & 63))
            second = first + cubes - linear + scale * (squares - count) + squares
            for exe in ((fast, slow) if count < 128 else (fast,)):
                output = subprocess.check_output([exe, str(lo), str(hi), str(scale)], timeout=3)
                self.assertEqual(output, f"{signed(first)}\n{signed(second)}\n12\n".encode())

    def test_effects_recurrences_and_traps_remain_in_order(self):
        code = """
            var calls: i64 = 0;
            fn next() -> i64 { calls = calls + 1; return calls; }
            fn main() {
                var x = 1;
                for i in 1..5 { x = x + x; }
                for i in 1..5 { x = x + i*i*i*i; }
                for i in 1..5 { x = x + (1 << i); }
                for i in 1..5 { x = x + next(); }
                println(x); println(calls);
                let limit = parse_int(arg(1));
                for i in 0..limit { x = x + 10 / (i - 2); }
                println(x);
            }
        """
        for exe in self.program(code, 0), self.program(code, 0, scalar=True):
            self.assertEqual(subprocess.check_output([exe, "0"], timeout=3), b"410\n4\n410\n")
            failure = subprocess.run([exe, "3"], capture_output=True, timeout=3)
            self.assertEqual(failure.returncode, 101)
            self.assertEqual(failure.stdout, b"410\n4\n")
            self.assertIn(b"division by zero", failure.stderr)
