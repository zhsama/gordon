"""Exercise bounds diagnostics against the native compiler and Z3."""

from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from gordon.verify import main
from gordon.verify.solver import Solver, Unknown


CLI = Path(__file__).resolve().parents[1] / "bin/gordon"


class BoundsWitnesses(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name) / "bounds.gd"

    def failure(self, source, kind="index bounds", *flags):
        self.source.write_text(source)
        run = subprocess.run([CLI, "verify", self.source, *flags], capture_output=True,
                             text=True, timeout=15)
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        self.assertIn(f"cannot prove {kind}; counterexample:", run.stderr)
        self.assertIn("solver model", run.stderr)
        return run.stderr

    def test_bounds_with_no_inputs_and_no_value_at_the_invalid_index(self):
        for body, detail in (
            ('assert("中"[-1] == 0);', "str read at index=-1, length=3"),
            ("let a = buf(0); a[len(a)] = 1;", "buf write at index=0, length=0"),
            ("let a = vec32(2); a[1+1] = 13;", "vec32 write at index=2, length=2"),
        ):
            with self.subTest(body=body):
                msg = self.failure("fn main() { " + body + " }")
                self.assertIn(detail, msg)
                self.assertNotIn("no inputs", msg)
                self.assertNotIn("]=", msg)

    def test_nested_index_uses_the_stored_width(self):
        for kind, index in (("buf", 255), ("vec32", 4294967295), ("vec", -1)):
            with self.subTest(kind=kind):
                msg = self.failure(f"""
                    fn main() {{
                        let a = {kind}(1);
                        a[0] = -1;
                        assert(a[a[0]] == 0);
                    }}
                """)
                self.assertIn(f"index={index}, length=1", msg)
                self.assertIn(f"[0]={index}", msg)
                self.assertNotIn(f"[{index}]=", msg)

    def test_quantified_index_and_computed_offset_are_distinct(self):
        msg = self.failure("""
            fn f(a: vec)
                requires len(a) == 3;
                requires forall(k in 0..len(a), a[k] == k);
            { assert(forall(j in 0..len(a), a[j + 1] >= 0)); }
        """)
        self.assertIn("index=3, length=3", msg)
        self.assertRegex(msg, r"j@forall:\d+=2")
        self.assertNotIn("k@forall", msg)

    def test_half_open_slices_prefix_lengths_arguments_and_allocation_limits(self):
        msg = self.failure('fn f() { let s = slice("abc", 2, 1); }', "slice bounds")
        self.assertIn("start=2, stop=1, length=3", msg)
        msg = self.failure("fn f() { let s = text(buf(3), -1); }", "slice bounds")
        self.assertIn("prefix=-1, length=3", msg)
        msg = self.failure("fn f() { if argc() == 2 { println(arg(argc())); } }",
                           "argument bounds", "--allow-io")
        self.assertIn("arg index=2", msg)
        self.assertIn("argc()=2", msg)
        msg = self.failure("fn f() { let a = vec32(1 << 61); }", "allocation size")
        self.assertIn(f"vec32 length={1 << 61}", msg)
        self.assertIn(f"length <= {((1 << 63) - 4136) // 4}", msg)

    def test_only_visible_reads_count_towards_the_display_limit(self):
        checks = "\n".join(f"assert(a[{i}] == 0);" for i in range(10))
        msg = self.failure(f"""
            fn f(skip: bool) {{
                let a = vec(10);
                {checks}
                if skip {{ let hidden = buf(1); assert(hidden[0] == 0); return; }}
                assert(a[len(a)] == 0);
            }}
        """)
        self.assertIn("index=10, length=10", msg)
        self.assertIn("2 earlier reads omitted", msg)
        self.assertNotIn("hidden@", msg)
        self.assertNotIn("[1]=", msg)
        self.assertIn("[2]=0", msg)
        self.assertIn("[9]=0", msg)

    def test_long_prefix_witness_after_unknown(self):
        source = """
            fn marker(data: str, pos: i64)
                requires 0 <= pos && pos < len(data);
                ghost requires forall(i in 0..pos, data[i] == 1 || data[i] == 2);
            {
                let flag = data[pos];
                let bits = fold_left(i in 0..pos, v = 0, v * 4 + data[i]);
                assert(pos < 24 || (bits & 0xffffffffffff) != 0x666666666666 || flag != 99);
            }
        """
        # The final pair of bits cannot be 11. Alternating 01 and 10 is possible.
        self.source.write_text(source.replace("0x666666666666", "0x666666666667"))
        subprocess.run([CLI, "verify", self.source, "--total"], check=True, capture_output=True, timeout=15)

        query = Solver.query

        def timeout(solver, formula, witness, label, tactic=None, *, detail=()):
            # Exercise recovery deterministically, regardless of Z3's speed.
            if witness and label.endswith(": assertion"):
                raise Unknown("timeout")
            return query(solver, formula, witness, label, tactic, detail=detail)

        with patch.object(Solver, "query", timeout):
            self.source.write_text(source)
            with redirect_stderr(StringIO()) as error:
                self.assertEqual(main([str(self.source), "--total"]), 1)
            self.assertIn("cannot prove assertion; counterexample:", error.getvalue())
            self.assertRegex(error.getvalue(), r"pos=(\d+), data@\d+:\d+\[\1\]=99")

            # Clipping this existential would manufacture a false witness.
            # An empty bounded search must also leave the proof inconclusive.
            self.source.write_text(source.replace("flag != 99", "flag != 99 || exists(j in 0..128, j == 100)"))
            with redirect_stderr(StringIO()) as error:
                self.assertEqual(main([str(self.source), "--total"]), 1)
            self.assertIn("inconclusive assertion", error.getvalue())

    def test_unknown_never_suggests_concrete_operands(self):
        self.source.write_text('fn f() { assert("x"[1] == 0); }')
        with patch.object(Solver, "_eval", side_effect=["unknown", "timeout", ""]), \
             redirect_stderr(StringIO()) as error:
            self.assertEqual(main([str(self.source)]), 1)
        self.assertIn("inconclusive index bounds", error.getvalue())
        self.assertNotIn("counterexample", error.getvalue())
        self.assertNotIn("index=", error.getvalue())
