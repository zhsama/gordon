"""Check symbolic insertion and compare native range updates with Python lists."""

from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/gordon"
COMPILER = ROOT / "bin/gordonc"
EXAMPLE = ROOT / "examples/proofs/in_place.gd"


class InPlaceProofs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="gordon in place ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "test.gd"
        self.binary = self.root / "test"

    def verify(self, path, *args, status=0):
        result = subprocess.run([CLI, "verify", path, "--total", *args], cwd=self.root,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        return result.stdout if status == 0 else result.stderr

    def test_verified_insert_and_rotation(self):
        report = self.verify(EXAMPLE, "-o", self.binary)
        self.assertIn("verified rotate_right", report)
        self.assertIn("invariant preservation", report)
        self.assertIn("verified insert_at", report)
        subprocess.run([self.binary], check=True, timeout=3)

    def test_rotations_and_insertions_match_list_operations(self):
        self.source.write_text("""
            fn exercise() {
                for n in 0..7 {
                    for lo in 0..n + 1 {
                        for hi in lo..n + 1 {
                            let a = vec(n);
                            for k in 0..n { a[k] = k - 3; }
                            rotate_right(a, lo, hi);
                            for k in 0..n { println(a[k]); }
                            if hi < n {
                                insert_at(a, hi, lo, -9223372036854775808);
                                for k in 0..n { println(a[k]); }
                            }
                        }
                    }
                }
            }
        """)
        subprocess.run([COMPILER, "--entry", "exercise", EXAMPLE, self.source, "-o", self.binary],
                       cwd=self.root, check=True, timeout=5)
        output = subprocess.check_output([self.binary], timeout=3)
        expected = []
        for n in range(7):
            for lo in range(n + 1):
                for hi in range(lo, n + 1):
                    values = list(range(-3, n - 3))
                    block = values[lo:hi]
                    values[lo:hi] = block[-1:] + block[:-1]
                    expected.extend(values)
                    if hi < n:
                        values.pop(hi)
                        values.insert(lo, -(1 << 63))
                        expected.extend(values)
        self.assertEqual(list(map(int, output.splitlines())), expected)

    def test_inclusive_loop_guard_reads_before_the_vector(self):
        self.source.write_text(EXAMPLE.read_text().replace("while lo < i", "while lo <= i"))
        self.assertIn("cannot prove index bounds", self.verify(self.source, status=1))

    def test_caller_needs_preservation_outside_the_rotation(self):
        source = EXAMPLE.read_text().splitlines()
        self.source.write_text("\n".join(line for line in source
                                         if "ensures forall(k in 0..len(values)" not in line))
        error = self.verify(self.source, "--function", "insert_at", status=1)
        self.assertIn("insert_at: cannot prove postcondition", error)
