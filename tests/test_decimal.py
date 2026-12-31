"""Check the standalone Gordon decimal converter against Python's binary64 parser."""

from pathlib import Path
import random
import struct
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class DecimalBits(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        root = Path(directory.name)
        driver = root / "main.gd"
        cls.program = root / "decimal"
        driver.write_text(r"""
            fn main() {
                let s = read_stdin();
                var start = 0;
                var i = 0;
                while i < len(s) {
                    if s[i] == '\n' {
                        println(decimal_bits(s, start + 1, i - 1));
                        start = i + 1;
                    }
                    i = i + 1;
                }
            }
        """)
        subprocess.run([ROOT / "bin/gordonc", ROOT / "runtime/decimal.gd", driver,
                        "-o", cls.program], check=True, timeout=10)

    def check_cases(self, cases, valid=True):
        # Adjacent digits must not take part in conversion or validate a separator.
        data = "".join(f"9{s}9\n" for s in cases).encode()
        output = subprocess.check_output([self.program], input=data, timeout=10)
        results = output.splitlines()
        self.assertEqual(len(results), len(cases))
        for s, result in zip(cases, results):
            expected = struct.unpack(">Q", struct.pack(">d", float(s)))[0] if valid else -1
            self.assertEqual(int(result), expected, repr(s[:100]))

    def test_unsigned_decimal_syntax(self):
        self.check_cases(["0", "000.01", "0_0.0_0e-0_0", "1_2.3_4E+0_2", "7e3", "42_0",
                          "9_007_199_254_740_993", "1_2.345_678_901_234_567_890_1e-2_0",
                          "5e-324", "1.7976931348623157e308", "99_999_999_999_999_999.9"])
        self.check_cases(["", "-0", "+1", " 1", "1 ", "1\0", "５", "NaN", "inf", "0x10",
                          ".", ".5", "1.", "1..0", "1.0.0", "1.e0", "e1", "1e", "1e-",
                          "0e+", "1e+-2", "1e2E3", "1e0.1", "_1", "1_", "1__2", "1_.2",
                          "1._2", "1.2_e3", "1e_2", "1e+_2", "1e2_", "1e2__3",
                          "0e" + "9" * 1000 + "_", "1e" + "9" * 1000 + "x"], valid=False)

    def test_exact_midpoints_and_distant_nonzero_tails(self):
        cases = []
        # Include the transitions from zero, into the normal range, across
        # powers of two and from the largest finite value to infinity.
        for odd, power in [(1, -1075), (3, -1075), (2**53 - 1, -1075), (2**53 + 1, -1075),
                           (2**54 - 3, -1075), (2**54 - 1, -54), (2**53 + 1, -53),
                           (2**53 + 3, -53), (2**53 + 1, 0), (2**53 + 3, 0), (2**54 - 1, 970)]:
            coefficient = odd << power if power >= 0 else odd * 5**-power
            exponent = min(power, 0)
            cases.extend(f"{coefficient + delta}e{exponent}" for delta in (-1, 0, 1))
            suffix = f"e{exponent - 4096}"
            cases.extend([str(coefficient - 1) + "9" * 4096 + suffix,
                          str(coefficient) + "0" * 4096 + suffix,
                          str(coefficient) + "0" * 4095 + "1" + suffix])
        self.check_cases(cases)

    def test_long_exponents_and_cancellation(self):
        zeros = "0" * 100_000
        nines = "9" * 100_000
        self.check_cases(["1" + zeros + "e-100_000", "0." + zeros + "125e+100_001",
                          "1e" + zeros + "2", "0e" + nines, "1e" + nines, "1e-" + nines])

    def test_random_significands_across_decimal_orders(self):
        rng = random.Random(461)
        cases = []
        for order in range(-325, 310):
            size = rng.choice([1, 8, 9, 16, 17, 18, 19, 50, 767, 768, 769, 1000])
            digits = "".join(rng.choices("0123456789", k=size))
            cases.append(f"{rng.randrange(1, 10)}.{digits}e{order}")
        for _ in range(500):
            cases.append(f"{rng.randrange(1, 10**18)}e-{rng.randrange(19)}")
        self.check_cases(cases)


if __name__ == "__main__":
    unittest.main()
