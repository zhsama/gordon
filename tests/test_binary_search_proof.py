"""Verify the search contracts and compare native results with bisect_left."""

from bisect import bisect_left
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/gordon"
COMPILER = ROOT / "bin/gordonc"
EXAMPLE = ROOT / "examples/proofs/binary_search.gd"


@unittest.skipUnless(CLI.is_file() and COMPILER.is_file(), "build native Gordon first")
class BinarySearchProofs(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="gordon binary search ")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.source = self.root / "test.gd"
        self.binary = self.root / "test"

    def verify(self, path, *args, status=0):
        result = subprocess.run(
            [CLI, "verify", path, "--total", "--timeout-ms", "30000", *args],
            cwd=self.root, capture_output=True, text=True, timeout=90,
        )
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        return result.stdout if status == 0 else result.stderr

    def test_total_proof_and_erased_binary(self):
        report = self.verify(EXAMPLE, "--erase-contracts", "-o", self.binary)
        self.assertIn("verified lower_bound", report)
        self.assertIn("strict decrease", report)
        self.assertIn("verified binary_search", report)
        subprocess.run([self.binary], check=True, timeout=3)

    def test_reject_broken_searches(self):
        source = EXAMPLE.read_text()
        later_match = """
            if pos + 1 < len(values) && values[pos + 1] == key {
                return pos + 1;
            }
            return pos;
        """
        for old, new, reason in (
            ("values[mid] < key", "values[hi] < key", "lower_bound: cannot prove index bounds"),
            ("values[mid] < key", "values[mid] <= key", "lower_bound: cannot prove invariant preservation"),
            ("hi = mid;", "hi = hi;", "lower_bound: cannot prove strict decrease"),
            ("return pos;", later_match, "binary_search: cannot prove postcondition"),
            ("return pos;", "return -1;", "binary_search: cannot prove postcondition"),
        ):
            with self.subTest(replacement=new):
                self.assertEqual(source.count(old), 1)
                self.source.write_text(source.replace(old, new))
                self.assertIn(reason + "; counterexample:", self.verify(self.source, status=1))

    def test_checked_binary_matches_bisect(self):
        low, high = -(1 << 63), (1 << 63) - 1
        cases = [[], [0], [7] * 8, [low, low, -3, 0, 0, 0, high, high], list(range(-32, 33, 2))]
        program = ["fn exercise() {"]
        expected = []
        for i, values in enumerate(cases):
            program.append(f"let a{i} = vec({len(values)});")
            for j, value in enumerate(values):
                program.append(f"a{i}[{j}] = {value};")
            for key in (low, low + 1, -33, -3, -1, 0, 1, 7, 32, 33, high - 1, high):
                program.append(f"println(lower_bound(a{i}, {key}));")
                program.append(f"println(binary_search(a{i}, {key}));")
                pos = bisect_left(values, key)
                expected.extend((pos, pos if pos < len(values) and values[pos] == key else -1))
        program.append("}")
        self.source.write_text("\n".join(program))
        subprocess.run([COMPILER, "--entry", "exercise", EXAMPLE, self.source, "-o", self.binary],
                       cwd=self.root, check=True, timeout=5)
        output = subprocess.check_output([self.binary], timeout=3)
        self.assertEqual(list(map(int, output.splitlines())), expected)
