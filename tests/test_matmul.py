"""Check the single-threaded matmul benchmark against the public integer specification."""

from pathlib import Path
from statistics import median
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "bench/matmul/main.gd"
CC = ROOT / "bin/gordanc"
VARIANTS = ("naive", "reordered", "optimized")
DURATIONS = (2_000_000, 17, 4_295_000_000, 1_999_999, 560_000)


def product(n):
    state = 42

    def next_value():
        nonlocal state
        state = (state * 1103515245 + 12345) % (2**31)
        return (state >> 16) % 1000

    a, b = ([[next_value() for _ in range(n)] for _ in range(n)] for _ in range(2))
    columns = list(zip(*b))
    return [sum(x * y for x, y in zip(row, column)) for row in a for column in columns]


def clock_source():
    # Two warm-up runs straddle the threshold. Gaps between trials must not enter the samples.
    ticks = [0, 999_999_999, 1_000_000_000]
    for duration in DURATIONS:
        start = ticks[-1] + 123
        ticks.extend((start, start + duration))
    cases = "".join(f"if tick == {i} {{ return {ns}; }}\n" for i, ns in enumerate(ticks, 1))
    return """
        var tick: i64 = 0;
        fn test_time() -> i64 {
            tick = tick + 1;
    """ + cases + """
            panic("unexpected clock read");
        }
    """


class MatrixMultiplication(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(prefix="gordan matmul ")
        cls.addClassCleanup(folder.cleanup)
        cls.root = Path(folder.name)
        cls.source = SOURCE.read_text().replace("monotonic_ns()", "test_time()") + clock_source()
        cls.exe = cls.compile("matmul", cls.source)

    @classmethod
    def compile(cls, name, source):
        path = cls.root / f"{name}.gd"
        path.write_text(source)
        exe = cls.root / name
        subprocess.run([CC, path, "-o", exe], check=True, timeout=5)
        return exe

    def test_result_and_timing_across_row_and_block_tails(self):
        for n, reps in ((1, 1), (3, 2), (7, 3), (8, 4), (9, 5), (15, 2), (16, 1),
                        (17, 4), (31, 3), (32, 4), (33, 5), (65, 5)):
            checksum = sum(product(n))
            times = DURATIONS[:reps]
            minimum = min(times) / 1_000_000
            middle = round(median(times)) / 1_000_000
            for variant in VARIANTS:
                with self.subTest(variant=variant, n=n, reps=reps):
                    result = subprocess.run([self.exe, variant, str(n), str(reps)], check=True,
                                            capture_output=True, timeout=3)
                    self.assertEqual(result.stderr, b"")
                    self.assertEqual(result.stdout, (
                        f"RESULT lang=gordan variant={variant} n={n} reps={reps} threads=1 "
                        f"min_ms={minimum:.6f} median_ms={middle:.6f} checksum={checksum}\n"
                    ).encode())

    def test_each_cell_after_repeated_multiplication(self):
        # A transpose or permutation of the result would preserve the checksum.
        cells = self.compile("cells", self.source.replace("fn report(", "fn unused_report(") + """
            fn report(variant: str, n: i64, samples: vec, c: vec32) {
                for i in 0..len(c) { println(c[i]); }
            }
        """)
        for n in (9, 33, 64):
            expected = product(n)
            for variant in VARIANTS:
                with self.subTest(variant=variant, n=n):
                    output = subprocess.check_output([cells, variant, str(n), "3"], timeout=3)
                    self.assertEqual(list(map(int, output.splitlines())), expected)

    def test_argument_validation_before_benchmarking(self):
        # Exercise the inclusive upper bound without allocating or multiplying a 2048² matrix.
        args = self.compile("args", self.source.replace("fn benchmark(", "fn unused_benchmark(") + """
            fn benchmark(variant: str, n: i64, reps: i64) { println(n); }
        """)
        self.assertEqual(subprocess.check_output([args, "optimized", "2048", "1"], timeout=3),
                         b"2048\n")
        for case in ((), ("naive", "1"), ("optimized", "1", "1", "extra"), ("other", "1", "1"),
                     ("reordered", "0", "1"), ("naive", "-1", "1"), ("optimized", "2049", "1"),
                     ("naive", "2", "0"), ("naive", "2", "-1"), ("naive", "1x", "2"),
                     ("optimized", "", "1"), ("reordered", "3", "2.0"),
                     ("naive", str(2**63), "1"), ("naive", "1", str(2**63))):
            with self.subTest(args=case):
                result = subprocess.run([args, *case], capture_output=True, timeout=3)
                self.assertNotEqual(result.returncode, 0)
                self.assertTrue(result.stderr)
                self.assertEqual(result.stdout, b"")
