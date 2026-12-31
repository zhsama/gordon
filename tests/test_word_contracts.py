"""Check what callers can prove about ASCII word boundaries and trimming."""

from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/gordan"


@unittest.skipUnless(CLI.is_file() and (ROOT / "bin/gordanc").is_file(), "build native Gordan first")
class WordContracts(unittest.TestCase):
    def verify_caller(self, code):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "caller.gd"
            source.write_text(code)
            sources = sorted((ROOT / "std/src").glob("*.gd"))
            result = subprocess.run(
                [CLI, "verify", *sources, source, "--total", "--function", "caller"],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_first_word_from_an_arbitrary_offset(self):
        self.verify_caller("""
            fn caller(s: str, start: i64, probe: i64)
                requires start >= 0 && start <= len(s);
            {
                let first = str_skip_space(s, start);
                if start <= probe && probe < first {
                    assert(ascii_space(s[probe]));
                }
                if first == len(s) {
                    return;
                }
                assert(!ascii_space(s[first]));
                let end = str_word_end(s, first);
                assert(first < end);
                if first <= probe && probe < end {
                    assert(!ascii_space(s[probe]));
                }
                if end < len(s) {
                    assert(ascii_space(s[end]));
                }
            }
        """)

    def test_trim_preserves_already_trimmed_bytes(self):
        self.verify_caller("""
            fn caller(s: str, probe: i64)
                requires len(s) <= I64_MAX - 4135;
            {
                let t = str_trim(s);
                if 0 <= probe && probe < len(s) && !ascii_space(s[probe]) {
                    assert(len(t) > 0);
                }
                if len(t) > 0 {
                    assert(!ascii_space(t[0]));
                    assert(!ascii_space(t[len(t) - 1]));
                }
                if len(s) > 0 && !ascii_space(s[0]) && !ascii_space(s[len(s) - 1]) {
                    assert(len(t) == len(s));
                    if 0 <= probe && probe < len(s) {
                        assert(t[probe] == s[probe]);
                    }
                }
            }
        """)

    def test_count_matches_word_starts_and_trim_preserves_inner_bytes(self):
        self.verify_caller("""
            fn caller(s: str) {
                let n = str_word_count(s);
                assert(n == count_if(i in 0..len(s),
                    (i == 0 || ascii_space(s[i-1])) && !ascii_space(s[i])));
            }
        """)
        self.verify_caller("""
            fn caller() {
                let data = str_trim("  A B ");
                assert(data == "A B");
            }
        """)

    def test_all_ascii_whitespace_and_end_of_input(self):
        self.verify_caller(r"""
            fn caller() {
                let spaces = "\t\n\x0b\x0c\r ";
                assert(str_trim(spaces) == "");
                assert(str_skip_space(spaces, 1) == len(spaces));
                assert(str_word_end(spaces, 1) == 1);
                assert(str_word_end(spaces, len(spaces)) == len(spaces));
            }
        """)
