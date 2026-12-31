"""Validate symbolic byte snapshots and the explicit standard-I/O boundary."""

from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/gordan"


class InputProofs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name) / "input.gd"
        self.program = self.source.with_suffix("")

    def verify(self, *args, fail=None):
        check = subprocess.run([CLI, "verify", self.source, "-o", self.program, *args],
                               capture_output=True, text=True, timeout=10)
        self.assertEqual(check.returncode, int(fail is not None), check.stdout + check.stderr)
        if fail:
            self.assertIn(fail, check.stderr)
            self.assertFalse(self.program.exists())
        return check.stdout

    def test_bytes_are_arbitrary_and_argument_bounds_remain_checked(self):
        self.source.write_text((ROOT / "examples/proofs/checked_input.gd").read_text())
        self.verify(fail="--allow-io")
        report = self.verify("--allow-io")
        self.assertIn("assumption: standard I/O", report)
        self.assertIn("argument bounds", report)
        for data in (b"", b"\0other", b"\xff\x7f", "汉字".encode()):
            expected = b"empty\n" if not data else f"{data[0]}\n".encode()
            self.assertEqual(subprocess.check_output([self.program], input=data, timeout=2), expected)
        self.assertEqual(subprocess.check_output([self.program, "ABC"], timeout=2), b"65\n")

    def test_effect_assumption_does_not_hide_unsafe_code_or_filesystem_access(self):
        for body, reason in [
            ("println(arg(1));", "argument bounds"),
            ("println(read_stdin()[0]);", "index bounds"),
            ("println(1/0);", "nonzero divisor"),
            ('let s = read_stdin(); assert(s == "");', "assertion"),
            ('write_file("out", "42");', "unsupported"),
        ]:
            with self.subTest(body=body):
                self.source.write_text("fn main() {" + body + "}")
                self.verify("--allow-io", fail=reason)

    def test_snapshot_equality_zero_padding_concat_and_immutable_prefix(self):
        self.source.write_text(r"""
            fn first(s:str) requires len(s) > 0; {
                let a = slice(s, 0, 1);
                let b = concat(a, "!");
                assert(len(b) == 2 && b[0] == s[0] && b[1] == '!');
            }
            fn main() {
                let data = buf(3);
                data[0] = -1;
                data[1] = 7;
                let copy = text(data, 1);
                data[0] = 30;
                assert(copy == "\xff" && copy[0] == 255);
                assert(slice("ab\0cd", 1, 4) == "b\0c");
                assert(concat(copy, "!") == "\xff!");
                assert(slice("abcdef", 1, 1) == "");
                first("xyz");
            }
        """)
        self.verify()
        subprocess.run([self.program], timeout=2, check=True)

    def test_slice_traps_are_detected_before_execution(self):
        for call in ('slice("abc", -1, 0)', 'slice("abc", 2, 1)',
                     'slice("abc", 3, 4)', "text(buf(0), 1)"):
            with self.subTest(call=call):
                self.source.write_text(f"fn main() {{ let s = {call}; }}")
                self.verify(fail="slice bounds")
