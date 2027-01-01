"""Check what integer parsing clients can prove on arbitrary byte strings."""

from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/gordon"
SOURCES = [ROOT / "std/src" / name for name in ("bytes.gd", "lib.gd")]


@unittest.skipUnless(CLI.is_file() and (ROOT / "bin/gordonc").is_file(), "build native Gordon first")
class IntContracts(unittest.TestCase):
    def test_syntax_sign_and_zero_padding(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "main.gd"
            binary = source.with_suffix("")
            trace = source.parent / "proof"
            source.write_text(r"""
                fn inspect(s: str, i: i64) {
                    let r = int_parse(s);
                    assert(r.ok == int::fits(s));
                    if !r.ok {
                        assert(r.value == 0);
                        return;
                    }
                    assert(len(s) > 0);
                    if s[0] == '-' || s[0] == '+' {
                        assert(len(s) > 1);
                    } else {
                        assert(ascii_digit(s[0]));
                    }
                    if 1 <= i && i < len(s) {
                        assert(ascii_digit(s[i]));
                        if s[i] != '0' {
                            assert(r.value != 0);
                        }
                    }
                    if s[0] == '-' {
                        assert(r.value <= 0);
                    } else {
                        assert(r.value >= 0);
                    }
                    assert((r.value & 1) == (s[len(s) - 1] & 1));
                }

                fn signed_digits(s: str)
                    requires len(s) >= 2 && len(s) <= 19;
                    requires s[0] == '-' || s[0] == '+';
                    ghost requires forall(k in 1..len(s), ascii_digit(s[k]));
                {
                    let r = int_parse(s);
                    assert(r.ok);
                }

                fn padded(s: str)
                    requires len(s) >= 2 && s[0] == '-';
                    ghost requires forall(k in 1..len(s) - 1, s[k] == '0');
                    requires ascii_digit(s[len(s) - 1]);
                {
                    let r = int_parse(s);
                    assert(r.ok && r.value == '0' - s[len(s) - 1]);
                }

                fn unsigned(s: str)
                    requires len(s) > 0 && len(s) <= 18;
                    ghost requires forall(k in 0..len(s), ascii_digit(s[k]));
                {
                    let r = int_parse(s);
                    assert(r.ok);
                    assert(r.value == fold_left(j in 0..len(s), n = 0, n * 10 + (s[j] - '0')));
                }

                fn negative(s: str)
                    requires len(s) > 1 && len(s) <= 19 && s[0] == '-';
                    ghost requires forall(k in 1..len(s), ascii_digit(s[k]));
                {
                    let r = int_parse(s);
                    assert(r.ok);
                    assert(r.value == -fold_left(j in 1..len(s), n = 0, n * 10 + (s[j] - '0')));
                }

                fn concrete() {
                    assert(int_parse("802").value == 802);
                }

                fn borders() {
                    let small = int_parse("-0000009223372036854775808");
                    assert(small.ok && small.value == I64_MIN);
                    let high = int_parse("9223372036854775807");
                    assert(high.ok && high.value == I64_MAX);
                    assert(!int_parse("9223372036854775808").ok);
                    assert(!int_parse("-9223372036854775809").ok);
                    assert(!int_parse("0010000000000000000000").ok);
                }

                fn main() {
                    borders();
                    unsigned("012");
                    negative("-57");
                    concrete();
                    inspect("42", 1);
                    signed_digits("+999999999999999999");
                    padded("-0000000000000000000000000000000000000007");
                    padded("-0");
                    assert(!int_parse("+").ok);
                    assert(!int_parse("--3").ok);
                    assert(!int_parse("42\0").ok);
                }
            """)
            result = subprocess.run(
                [CLI, "verify", *SOURCES, source, "--total", "--emit-smt", trace,
                 "--erase-contracts", "-o", binary],
                capture_output=True, text=True, timeout=90,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            result = subprocess.run([CLI, "replay", trace, "--binary", binary],
                                    capture_output=True, text=True, timeout=90)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            subprocess.run([binary], check=True, timeout=3)

    def test_format_parse_round_trip_for_arbitrary_i64(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "roundtrip.gd"
            source.write_text("""
                fn roundtrip(value:i64) {
                    let parsed = int_parse(int_format(value));
                    assert(parsed.ok && parsed.value == value);
                }
            """)
            sources = [*SOURCES, ROOT / "std/src/writer.gd", source]
            trace = source.parent / "proof"
            for args in (
                ["verify", *sources, "--total", "--function", "roundtrip",
                 "--timeout-ms", "30000", "--emit-smt", trace],
                ["replay", trace, "--source", *sources],
            ):
                result = subprocess.run([CLI, *args], capture_output=True, text=True, timeout=150)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_negative_sign_does_not_imply_strict_negativity(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "wrong.gd"
            source.write_text("""
                fn wrong() {
                    let parsed = int_parse("-0");
                    assert(parsed.ok && parsed.value < 0);
                }
            """)
            result = subprocess.run(
                [CLI, "verify", *SOURCES, source, "--total", "--function", "wrong"],
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertIn("cannot prove assertion", result.stderr)
            self.assertIn(".ok=true", result.stderr)
            self.assertIn(".value=0", result.stderr)
