"""Floating-point literals across the source tools and stdio language server."""

import unittest

from gordon.doc import sections
from gordon.fmt import format_source
from gordon.lex import tokens

if __package__:
    from .test_lsp import COMPILER, LspSession, pos
else:
    from test_lsp import COMPILER, LspSession, pos


class FloatSourceTests(unittest.TestCase):
    def test_exponent_signs_do_not_swallow_operators_or_change_integer_tokens(self):
        source = "0..10 0x1e-2 -1_2.3_4E+0_2+7e-2 0xff"
        stream = tokens(source)
        self.assertEqual([(t.kind, t.text) for t in stream], [
            ("number", "0"), ("symbol", ".."), ("number", "10"),
            ("number", "0x1e"), ("symbol", "-"), ("number", "2"),
            ("symbol", "-"), ("float", "1_2.3_4E+0_2"), ("symbol", "+"),
            ("float", "7e-2"), ("number", "0xff"),
        ])
        for token in stream:
            self.assertEqual(source[token.start:token.end], token.text)

    def test_malformed_numbers_are_not_formatted_as_separate_tokens(self):
        for literal in (".5", "1.", "1.e3", "1._2", "1_.2", "1.2__3", "1.2_", "1e",
                        "1e+", "1e-_2", "1.0e2_", "1e3x", "1.0e-1.2"):
            with self.subTest(literal=literal), self.assertRaisesRegex(ValueError, r"^2:8: error:"):
                format_source('// header\r\n"🪐" ' + literal)

    def test_formatter_and_documentation_preserve_decimal_spelling(self):
        source = """const EPS:f64=-1.0_0E-0_3;
fn scale(x:f64)->f64 requires x>=-1e+2;{return x*-2.5--3e0;}"""
        formatted = format_source(source)
        self.assertEqual(formatted, """const EPS: f64 = -1.0_0E-0_3;

fn scale(x: f64) -> f64
    requires x >= -1e+2;
{
    return x * -2.5 - -3e0;
}
""")
        self.assertEqual(format_source(formatted), formatted)
        constant, function = sections(source)
        self.assertIn("const EPS: f64 = -1.0_0E-0_3;", constant)
        self.assertIn("fn scale(x: f64) -> f64\n    requires x >= -1e+2;", function)


class FloatLspTests(LspSession):
    def labels(self):
        hints = self.feature("inlayHint", range={"start": pos(0, 0), "end": pos(100, 0)})
        return [hint["label"] for hint in hints]

    def test_conversions_arithmetic_comparisons_and_builtin_signatures(self):
        self.start(native=COMPILER.is_file())
        lines = [
            "fn scale(n: i64) -> f64 {",
            "    let root = sqrt(to_f64(n) * 2.5e-1);",
            "    let y = -root + (1.0 - 2e0) / 3.0;",
            "    let ok = y != root && y <= 0.0;",
            "    let shown = str_float(y);",
            "    let bits = f64_bits(parse_float(shown));",
            "    let copy = f64_from_bits(bits);",
            "    let rounded = to_i64(copy);",
            "    print(y); println(y); eprint(y); eprintln(y);",
            "    return copy;",
            "}",
        ]
        self.open("\n".join(lines))
        self.assertEqual(self.diagnostics()["diagnostics"], [])

        def at(line, text):
            return pos(line, lines[line].index(text))

        self.assertEqual(self.labels(),
                         [": f64", ": f64", ": bool", ": str", ": i64", ": f64", ": i64"])
        types = {item["label"] for item in self.feature("completion", at(0, "f64"))}
        self.assertIn("f64", types)
        self.assertNotIn("sqrt", types)
        calls = {item["label"]: item for item in self.feature("completion", at(1, "sqrt"))}
        signature = self.feature("signatureHelp", at(1, "to_f64"))
        self.assertEqual(signature["signatures"][0]["label"], calls["sqrt"]["detail"])
        self.assertIn(": f64) -> f64", calls["sqrt"]["detail"])
        self.assertEqual(self.feature("hover", at(9, "copy"))["contents"]["value"], "let copy: f64")
        for name in ("print", "println", "eprint", "eprintln"):
            self.assertIn("f64", calls[name]["detail"])
        self.stop()

    def test_vecf_indexing_and_integer_vectors_keep_distinct_element_types(self):
        self.start(native=COMPILER.is_file())
        source = """fn bump(xs: vecf) modifies xs; requires len(xs) > 0;
    ensures xs[0] == old(xs)[0] + 1.0;
{
    xs[0] = xs[0] + 1.0;
}
fn use() {
    let values = vecf(2);
    bump(values);
    let count = len(values);
    let x = values[count - 1] * 0.5;
    let bits = vec(1)[0] + vec32(1)[0];
}"""
        self.open(source)
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        lines = source.splitlines()
        types = self.feature("completion", pos(0, lines[0].index("vecf")))
        self.assertIn("vecf", {item["label"] for item in types})
        sig = self.feature("signatureHelp", pos(6, lines[6].index("2")))
        self.assertEqual(sig["signatures"][0]["label"], "vecf(n: i64) -> vecf")
        self.assertEqual(self.labels(), [": vecf", ": i64", ": f64", ": i64"])
        self.stop()

    def test_decimal_point_and_partial_exponent_keep_call_context(self):
        self.start()
        prefix = "fn f() { let x = sqrt("
        self.open("")
        edits = [("1.", []), ("1.2e-", []), ("1.2e-3", [": f64"])]
        for version, (literal, labels) in enumerate(edits, 2):
            self.change(version, {"text": prefix + literal + "); }"})
            point = pos(0, len(prefix + literal))
            self.assertEqual(self.feature("completion", point), [])
            sig = self.feature("signatureHelp", point)
            self.assertIn("sqrt(", sig["signatures"][0]["label"])
            self.assertEqual(self.labels(), labels)
        self.stop()

    def test_invalid_operators_and_mixed_types_do_not_infer_float(self):
        self.start()
        self.open("""fn f(x: f64) {
    let mixed = x + 1; let comparison = 1 == x; let remainder = x % x;
    let inverted = ~x; let shift = x << x; let logical = !x; let invalid = sqrt(1);
    let badLength = vecf(x); let badIndex = vecf(2)[x];
    let valid = x >= -1.5;
}""")
        self.assertEqual(self.labels(), [": bool"])
        self.stop()

    @unittest.skipUnless(COMPILER.is_file(), "native compiler required for lint diagnostics")
    def test_lint_compares_literal_bits_across_spellings(self):
        self.start(initialize=False, native=True)
        self.initialize(initializationOptions={"lint": "on"})
        self.open("""fn pick(x: f64) -> f64 {
    if x < 1.0 { return 2.0; }
    else if x < 1e0 { return 3.0; }
    if x == 4.0 { return 0.001; } else { return 1e-3; }
}
fn distinct(ok: bool) -> f64 {
    if ok { return 1.0; } else { return 1.0000000000000002; }
}""")
        warnings = self.diagnostics()["diagnostics"]
        self.assertEqual([(w["range"]["start"]["line"], w["code"]) for w in warnings],
                         [(2, "duplicate-condition"), (3, "identical-branches")])
        self.stop()
