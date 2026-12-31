"""Native token boundaries, literal diagnostics and name identity."""

from pathlib import Path
import subprocess
import tempfile
import unittest


COMPILER = Path(__file__).resolve().parents[1] / "bin/gordanc"


class Scanner(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def compile(self, source, status=0):
        (self.root / "main.gd").write_text(source, encoding="utf-8")
        run = subprocess.run([COMPILER, "main.gd", "-o", "program"], cwd=self.root,
                             capture_output=True, timeout=10)
        self.assertEqual(run.returncode, status, run.stderr)
        if status:
            return run.stderr.decode()
        return subprocess.check_output([self.root / "program"], timeout=10)

    def test_full_hash_collision_preserves_distinct_bindings(self):
        # These names have the same length and their base-269 values differ by 19 * 2^64.
        # Grow the table after both names have joined the same chain.
        padding = "".join(f"let padding_{i} = {i};" for i in range(1024))
        output = self.compile(f"""
            fn main() {{
                let _99_3_9z9 = 41;
                let Rsn79Qa32 = 12;
                {padding}
                println(_99_3_9z9 - Rsn79Qa32);
                println(padding_0 + padding_1023);
            }}
        """)
        self.assertEqual(output, b"29\n1023\n")

    def test_generic_labels_preserve_full_hash_collisions(self):
        # Appending the same type arguments preserves the collision above.
        output = self.compile("""
            fn _99_3_9z9[T](x:T) -> i64 { return 41; }
            fn Rsn79Qa32[T](x:T) -> i64 { return 12; }
            fn main() {
                println(_99_3_9z9[i64](1) - Rsn79Qa32[i64](2));
                println(Rsn79Qa32(3) - _99_3_9z9(4));
            }
        """)
        self.assertEqual(output, b"29\n-29\n")

    def test_short_and_long_identifiers_with_the_same_hash(self):
        # Their base-269 values differ by 118 * 2^64. Either spelling may
        # precede the other, including after a short name has been reused.
        output = self.compile("""
            const txlTx18: i64 = 27;
            const Oj99999z9: i64 = 4;
            fn main() {
                println(txlTx18 - Oj99999z9);
                println(Oj99999z9 - txlTx18);
            }
        """)
        self.assertEqual(output, b"23\n-23\n")

    def test_entry_hash_collision_at_last_prefix_byte(self):
        # Raw argv bytes can collide with an ASCII name in the final eight bytes.
        # The base-269 values of these two spellings differ by exactly 2^64.
        (self.root / "main.gd").write_text("fn ns::EntryOne() {}")
        entry = b"ns::\xfak\xaf+]\xbe\x9c\x9e"
        run = subprocess.run([COMPILER, "--check", "--entry", entry, "main.gd"],
                             cwd=self.root, capture_output=True, timeout=10)
        self.assertEqual(run.returncode, 1)
        self.assertEqual(run.stderr, b"error: missing entry function: " + entry + b"\n")

    def test_name_and_literal_storage_grow_without_overwriting_each_other(self):
        name = "prefix::" + "a" * 10000
        payload = "z" * 20000
        output = self.compile(f'''
            const {name}: i64 = 42;
            fn main() {{
                let data = "{payload}\\x00\\xFf";
                println('\\x41' + {name});
                print(data);
            }}
        ''')
        self.assertEqual(output, b"107\n" + payload.encode() + b"\0\xff")

    def test_binary_literals_survive_growth_and_generic_lookahead(self):
        data = bytes(range(256)) * 64
        literal = "".join(f"\\x{byte:02X}" for byte in data)
        source = f"""
            const payload: str = "{literal}";
            const equal: bool = payload == "{literal.lower()}";
            const different: bool = payload != "{literal[:-4]}\\xFe";
            fn identity[T](x: T) -> T {{ return x; }}
            fn main() {{
                assert(equal && different && payload != "");
                print(identity[// ignored ]\r\nstr] // ignored (\r(payload));
            }}
        """
        self.assertEqual(self.compile(source), data)

    def test_decimal_magnitude_and_hex_bit_patterns(self):
        output = self.compile("""
            fn main() {
                println(-0009_223_372_036_854_775_808);
                println(9_223_372_036_854_775_807);
                println(0x0_ffff_FFFF_fFfF_FfFf);
                println(0x8000_0000_0000_0000);
            }
        """)
        self.assertEqual(output, b"-9223372036854775808\n9223372036854775807\n-1\n-9223372036854775808\n")

    def test_literal_errors_point_to_start_after_mixed_line_endings(self):
        prefix = 'fn main() {\r\n// comment\r\tprintln('
        cases = {
            "invalid integer literal": ("0x", "0x_1", "0xB__C", "0xF_", "0xAg", "9_", "2_e", "5a",
                                        "1_u64", "0x_u64", "5u64x", "5u640", "0xfu64_", "1U64"),
            "positive integer literal exceeds i64 range": ("9223372036854775808",),
            "decimal literal exceeds i64 range": ("9223372036854775809", "9223372036854775808_0"),
            "decimal literal exceeds u64 range": ("18446744073709551616u64", "9" * 160 + "u64"),
            "hexadecimal literal exceeds 64 bits": ("0x1_0000_0000_0000_0000", "0x10000000000000000u64"),
            "invalid escape sequence": ('"\\', '"\\x0', "'\\xg0'"),
            "unterminated literal": ('"abc', "'x\n"),
        }
        for error, tokens in cases.items():
            for token in tokens:
                with self.subTest(token=token):
                    diagnostic = self.compile(prefix + token, status=1)
                    self.assertEqual(diagnostic, f"main.gd:3:10: error: {error}\n")

    def test_large_literal_growth_and_slash_and_column_boundaries(self):
        # Cross reserve_spelling large-buffer thresholds, verify '/' vs '//'
        # scanning, and check column 255/256 diagnostics after mixed newlines.
        big = "a" * 280000
        output = self.compile(f'''
            fn main() {{
                let s = "{big}";
                // trailing comment
                println(len(s) / 1000);
            }}
        ''')
        self.assertEqual(output, b"280\n")
        for col in (255, 256):
            with self.subTest(col=col):
                pad = " " * (col - 1)
                err = self.compile(f"fn main() {{\r\n{pad}@\n}}\n", status=1)
                self.assertIn(f"main.gd:2:{col}:", err)
