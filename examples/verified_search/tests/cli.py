"""Exercise the executable produced by gordon verify -o target/verified_search."""

from pathlib import Path
import subprocess
import unittest


PROGRAM = Path(__file__).resolve().parents[1] / "target/verified_search"


class CommandLine(unittest.TestCase):
    def test_byte_offsets(self):
        for data, separator in (
            (b"", 61),
            (b"key=value=2", 61),
            ("雪=白".encode(), 61),
            (b"a\0b\xff", 0),
            (b"a\0b\xff", 255),
            (b"line\n", 10),
            (b"x" * 1_000_000, 0),
        ):
            with self.subTest(size=len(data), separator=separator):
                left, delimiter, _ = data.partition(bytes([separator]))
                expected = f"{len(left)} {len(left) + len(delimiter)}\n".encode()
                run = subprocess.run([PROGRAM, str(separator)], input=data,
                                     capture_output=True, timeout=5)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertEqual(run.stdout, expected)
                self.assertEqual(run.stderr, b"")

    def test_usage_errors(self):
        for args in ([], ["61", "0"], [""], ["="], ["-1"], ["256"], ["61x"]):
            with self.subTest(args=args):
                run = subprocess.run([PROGRAM, *args], input=b"x=y", capture_output=True, timeout=5)
                self.assertEqual(run.returncode, 2)
                self.assertEqual(run.stdout, b"")
                self.assertTrue(run.stderr)


if __name__ == "__main__":
    unittest.main()
