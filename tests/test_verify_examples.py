"""Exercise the compiler/verification boundary when a native build is available."""

import contextlib
import io
import os
from pathlib import Path
import unittest

from gordon.verify import main


ROOT = Path(__file__).resolve().parents[1]
COMPILER = Path(os.environ.get("GORDONC", ROOT / "bin/gordonc"))
PROOFS = ROOT / "examples/proofs"


@unittest.skipUnless(COMPILER.is_file(), "build bin/gordonc for source-level proofs")
class SourceProofs(unittest.TestCase):
    def check(self, file, *args, status=0):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main([str(PROOFS / file), *args])
        self.assertEqual(code, status, out.getvalue() + err.getvalue())
        return out.getvalue() if status == 0 else err.getvalue()

    def test_positive(self):
        self.assertIn("verified main", self.check("verified.gd"))
        self.assertIn("verified main", self.check("pure.gd", "--total"))
        self.assertIn("verified main", self.check("interval.gd", "--total"))
        self.assertIn("verified main", self.check("swap_prefix.gd", "--total"))
        self.assertIn("verified main", self.check("grayscale.gd", "--total"))
        self.assertIn("verified offset_index", self.check("range_guard.gd", "--total", "--timeout-ms", "20000"))

    def test_full_width_series_induction(self):
        result = self.check("series.gd", "--total", "--timeout-ms", "15000")
        self.assertIn("verified series", result)
        self.assertIn("verified coefficients", result)

    def test_cubic_interpolation_and_accumulation(self):
        result = self.check("polynomial.gd", "--total", "--timeout-ms", "15000")
        self.assertIn("verified cubic_term", result)
        self.assertIn("verified accumulate", result)
        self.assertIn("verified polynomial", result)

    def test_failures(self):
        for name, reason in [
            ("overflow", "x=9223372036854775807"),
            ("unsafe_division", "d=0"),
            ("overshoot", "invariant preservation"),
            ("stalled", "strict decrease"),
            ("impossible", "vacuous"),
        ]:
            with self.subTest(name=name):
                err = self.check("counterexamples.gd", "--function", name, status=1)
                self.assertIn(reason, err)
                self.assertRegex(err, r"counterexamples\.gd:\d+:\d+: error:")
