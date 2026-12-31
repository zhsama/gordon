"""Compare the standalone Gordon binary64 formatter with Python's repr."""

from pathlib import Path
import random
import resource
import struct
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def bits(value):
    return int.from_bytes(struct.pack(">d", value), "big")


def limit_memory():
    resource.setrlimit(resource.RLIMIT_AS, (8 << 20, 8 << 20))


class FloatText(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        driver = Path(directory.name) / "driver.gd"
        cls.exe = driver.with_suffix("")
        driver.write_text("""
            fn main() {
                let data = read_stdin();
                for i in 0..len(data) / 8 {
                    var word = 0;
                    for j in 0..8 {
                        word = (word << 8) | data[i * 8 + j];
                    }
                    println(float_text(word));
                }
            }
        """)
        subprocess.run([ROOT / "bin/gordonc", ROOT / "runtime/float_text.gd", driver,
                        "-o", cls.exe], check=True, timeout=10)

    def check_patterns(self, patterns):
        data = b"".join(struct.pack(">Q", word) for word in patterns)
        output = subprocess.check_output([self.exe], input=data, preexec_fn=limit_memory,
                                         timeout=10).decode("ascii").splitlines()
        self.assertEqual(len(output), len(data) // 8)
        for i, ((value,), actual) in enumerate(zip(struct.iter_unpack(">d", data), output)):
            self.assertEqual(actual, repr(value), data[i * 8:i * 8 + 8].hex())

    def test_signed_zeros_subnormals_extremes_and_nan_payloads(self):
        words = [0, 1, 2, 3, 7, 10, 0x7FEFFFFFFFFFFFFF, 0x7FF0000000000000,
                 0x7FF0000000000001, 0x7FF8000000001234, 0x7FFFFFFFFFFFFFFF]
        words.extend(1 << i for i in range(52))
        self.check_patterns(word | sign for word in words for sign in (0, 1 << 63))

    def test_binary_and_decimal_power_neighbors(self):
        powers = [raw << 52 for raw in range(1, 2047)]
        powers.extend(bits(float(f"1e{e}")) for e in range(-323, 309))
        self.check_patterns((word + offset) | sign for word in powers
                            for offset in (-1, 0, 1) for sign in (0, 1 << 63))

    def test_halfway_rounding_in_both_directions(self):
        # Both adjacent tenths round back. Their last digit breaks the tie.
        words = [bits(10**15 + fraction) for fraction in (0.25, 0.75)]
        # At spacing four, a multiple of ten can fall on either midpoint.
        # Only even significands may print that shorter decimal.
        words.extend(bits(2**54) + i for i in range(10))
        self.check_patterns(word | sign for word in words for sign in (0, 1 << 63))

    def test_random_patterns_under_memory_limit(self):
        # The driver keeps results alive. Retaining the scratch space on
        # every call as well would exceed the address space limit.
        rng = random.Random(6143)
        self.check_patterns(rng.getrandbits(64) for _ in range(16384))


if __name__ == "__main__":
    unittest.main()
