"""Unsigned words in source tools, typed lint and the stdio language server."""

import unittest

from gordan.doc import sections
from gordan.fmt import format_source
from gordan.lex import tokens

if __package__:
    from .test_lsp import COMPILER, LspSession, pos, span
    from .test_lsp_imports import at
else:
    from test_lsp import COMPILER, LspSession, pos, span
    from test_lsp_imports import at


class UintSourceTests(unittest.TestCase):
    def test_suffix_stays_with_digits_without_absorbing_operators_or_names(self):
        source = "0x1eu64-2u64 42..0xffu64 1e-2 42 u64(1) 0x0_FFFF_ffff_FFFF_ffffu64"
        stream = tokens(source)
        self.assertEqual([t.text for t in stream], [
            "0x1eu64", "-", "2u64", "42", "..", "0xffu64", "1e-2",
            "42", "u64", "(", "1", ")", "0x0_FFFF_ffff_FFFF_ffffu64",
        ])
        for token in stream:
            self.assertEqual(source[token.start:token.end], token.text)
        self.assertEqual([t.text for t in stream if t.kind == "name"], ["u64"])

    def test_invalid_suffixes_separators_and_overflow_cannot_be_split_by_formatting(self):
        for literal in ("1u", "1u6", "1U64", "1_u64", "1__2u64", "0xu64", "0x_1u64", "0xF_u64",
                        "0x1u640", "2u64_more", "2u64u64", "1.0u64", "2e3u64",
                        "18_446_744_073_709_551_616u64", "0x1_0000_0000_0000_0000u64"):
            with self.subTest(literal=literal), self.assertRaisesRegex(ValueError, r"^2:8: error:"):
                format_source('// header\r\n"🪐" ' + literal)

    def test_format_and_documentation_keep_bit_patterns_and_external_types(self):
        source = '''const MAX:u64=00018_446_744_073_709_551_615u64;
extern"C"fn foreign(x:u64)->u64;
fn bits(x:i64)->u64 ensures result<=0xFFFF_ffff_FFFF_ffffu64;{return ~u64(x)--42u64;}'''
        formatted = format_source(source)
        self.assertEqual(formatted, '''const MAX: u64 = 00018_446_744_073_709_551_615u64;

extern "C" fn foreign(x: u64) -> u64;

fn bits(x: i64) -> u64
    ensures result <= 0xFFFF_ffff_FFFF_ffffu64;
{
    return ~u64(x) - -42u64;
}
''')
        self.assertEqual(format_source(formatted), formatted)
        constant, foreign, function = sections(source)
        self.assertIn("const MAX: u64 = 00018_446_744_073_709_551_615u64;", constant)
        self.assertIn('extern "C" fn foreign(x: u64) -> u64;', foreign)
        self.assertIn("ensures result <= 0xFFFF_ffff_FFFF_ffffu64;", function)


class UintLspTests(LspSession):
    def labels(self):
        hints = self.feature("inlayHint", range={"start": pos(0, 0), "end": pos(100, 0)})
        return [hint["label"] for hint in hints]

    def test_type_positions_casts_and_literals_have_distinct_editor_roles(self):
        self.start(initialize=False, native=COMPILER.is_file())
        legend = self.initialize()["capabilities"]["semanticTokensProvider"]["legend"]
        source = """pure fn bits(x: i64) -> u64 { return u64(x); }
fn demo(n: i64) -> u64
    requires i64(u64(n)) == n;
    ensures result == bits(n);
{
    ghost let saved = u64(n);
    ghost assert(i64(saved) == n);
    return 42u64;
}"""
        self.open(source)
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        self.assertEqual(self.labels(), [": u64"])
        for line, name, role in ((1, "i64", "type"), (1, "u64", "type"),
                                 (2, "i64", "function"), (2, "u64", "function")):
            point = at(source, line, name)
            start = point["character"]
            data = self.feature("semanticTokens/range", range=span(line, start, start + 3))["data"]
            self.assertEqual(data, [line, start, 3, legend["tokenTypes"].index(role),
                                    1 << legend["tokenModifiers"].index("defaultLibrary")])
            items = {c["label"]: c for c in self.feature("completion", point)}
            hover = self.feature("hover", point)
            if role == "type":
                self.assertIsNone(hover)
                self.assertEqual(items[name]["kind"], 14)
                self.assertNotIn("parse_uint", items)
            else:
                self.assertEqual(items[name]["kind"], 3)
                self.assertEqual(hover["contents"]["value"], items[name]["detail"])
                signature = self.feature("signatureHelp", pos(line, start + 4))
                self.assertEqual(signature["signatures"][0]["label"], items[name]["detail"])
        ghost = {c["label"] for c in self.feature("completion", at(source, 5, "u64"))}
        self.assertTrue({"i64", "u64", "bits"} <= ghost)
        self.assertTrue({"parse_uint", "str_uint", "print"}.isdisjoint(ghost))
        self.assertEqual(self.feature("semanticTokens/range", range=span(7, 11, 16))["data"], [])
        self.feature("rename", at(source, 0, "bits"), newName="u64", error=-32602)
        self.stop()

    def test_inference_through_arithmetic_text_and_generic_values(self):
        self.start(native=COMPILER.is_file())
        source = """extern "C" fn foreign(x: u64) -> u64;
struct Box[T] { value: T }
enum Result[T] { Present(T), Absent }
fn word[T]() -> T { return 1u64; }
fn demo() {
    let x = foreign(0xffu64);
    let shown = str_uint(x);
    let copy = parse_uint(shown);
    let signed = i64(word());
    let high = 18_446_744_073_709_551_615u64;
    let masked = (~x & high) ^ (word() << 64u64 | copy >> 1u64);
    let y = -x + masked * 3u64 / 4u64 % 5u64 - 0u64;
    let ok = y < high && y >= x && y != copy;
    let box = Box(x);
    let same = Box(42u64) == box;
    let choice = if same { Present(box) } else { Present(Box(0u64)) };
    let z = match choice { Present(b) => { b.value }, Absent => { 0u64 } };
    print(x); println(x); eprint(x); eprintln(x);
}"""
        self.open(source)
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        self.assertEqual(self.labels(), [
            ": u64", ": str", ": u64", ": i64", ": u64", ": u64", ": u64", ": bool",
            ": Box[u64]", ": bool", ": Result[Box[u64]]", ": u64", ": Box[u64]",
        ])
        items = {c["label"]: c for c in self.feature("completion", at(source, 6, "str_uint"))}
        for name in ("print", "println", "eprint", "eprintln"):
            self.assertIn("u64", items[name]["detail"])
        for line in (8, 10):
            hover = self.feature("hover", at(source, line, "word"))
            self.assertEqual(hover["contents"]["value"], "fn word[u64]() -> u64")
        fields = self.feature("completion", at(source, 16, "value"))
        self.assertEqual([c["detail"] for c in fields], ["value: u64"])
        self.stop()

    def test_no_implicit_conversions_or_unsigned_lengths_and_indices(self):
        self.start()
        source = """fn f(x: u64, xs: vec) {
    let mixed = x + 1; let shift = x >> 1; let cmp = 0 < x; let eq = x == 0;
    let wrong = !x; let cast = u64(x); let signed = i64(1); let float = to_f64(x);
    let a = vec(x); let b = xs[x]; let c = checked_add(x, 1); let d = str_int(x);
    let e = str_uint(1); let f0 = parse_uint(x); let g = if true { x } else { 0 };
    let count = count_if(i in 0..x, true);
    let sum = fold_left(j in 0..3, acc = 0, x);
    let ok = xs[i64(x)] + 0xffff_ffff_ffff_ffff;
}
struct Box[T] { value: T }
fn fields(b: Box[u64]) { let bad = i64(b).value; let good = (b).value; }"""
        self.open(source)
        # The three binders and the final signed sum still have type i64.
        self.assertEqual(self.labels(), [": i64"] * 4 + [": u64"])
        self.assertEqual(self.feature("completion", at(source, 10, "value")), [])
        self.stop()

    def test_unfinished_suffix_keeps_signature_help_without_a_false_type_hint(self):
        self.start()
        prefix = "fn demo() { let n = i64("
        self.open("")
        for version, literal in enumerate(("0xffu", "42u6", "18446744073709551616u64", "42u64"), 2):
            self.change(version, {"text": prefix + literal + "); }"})
            point = pos(0, len(prefix + literal))
            self.assertEqual(self.feature("completion", point), [])
            signature = self.feature("signatureHelp", point)
            self.assertIn(": u64) -> i64", signature["signatures"][0]["label"])
            self.assertEqual(self.labels(), [": i64"] if literal == "42u64" else [])
        self.stop()

    def test_checked_signatures_follow_the_operands_in_contracts_and_code(self):
        self.start(native=COMPILER.is_file())
        source = """pure fn bump(n: u64) -> u64 { return checked_add(n, 1u64); }
fn scale(x: u64, y: u64) -> u64
    requires mul_fits(x, y);
    ensures sub_fits(result, 1u64);
{
    ghost let ok = add_fits(x, y);
    let product = checked_mul(x, y);
    let value = checked_sub(bump(product), 1u64);
    let signed = checked_add(1, 2);
    return value;
}"""
        self.open(source)
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        self.assertEqual(self.labels(), [": bool", ": u64", ": u64", ": i64"])
        for line, name in ((0, "checked_add"), (2, "mul_fits"), (3, "sub_fits"), (5, "add_fits"),
                           (6, "checked_mul"), (7, "checked_sub"), (8, "checked_add")):
            point = at(source, line, name)
            operand = "i64" if line == 8 else "u64"
            result = "bool" if name.endswith("_fits") else operand
            label = f"{name}(a: {operand}, b: {operand}) -> {result}"
            self.assertEqual(self.feature("hover", point)["contents"]["value"], label)
            items = self.feature("completion", point)
            self.assertEqual([c["detail"] for c in items if c["label"] == name], [label])
            sig = self.feature("signatureHelp", pos(line, source.splitlines()[line].rindex(", ") + 2))
            self.assertEqual(sig["activeParameter"], 1)
            self.assertEqual(sig["signatures"][0]["label"], label)
        self.stop()

    def test_checked_results_and_siblings_supply_context_to_generic_operands(self):
        self.start(native=COMPILER.is_file())
        source = """fn word[T]() -> T { return 1u64; }
fn id[T](x: T) -> T { return x; }
fn get() -> u64 { return checked_add(word(), word()); }
fn demo() {
    let a = checked_mul((word()), 0xffu64);
    let b = add_fits(0u64, word());
    let c = sub_fits(word(), id(1u64));
    let d = checked_add(checked_sub(word(), word()), 2u64);
    let e = checked_add(word(), word()) == 1u64;
    let f = i64(checked_mul(word(), word()));
    let g = checked_sub(if true { word() } else { word() }, 0u64);
    let h: u64 = checked_add(word(), word());
    let i = mul_fits(checked_mul(word(), word()), 1u64,);
}"""
        self.open(source)
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        self.assertEqual(self.labels(), [": u64", ": bool", ": bool", ": u64", ": bool", ": i64", ": u64", ": bool"])
        for line in (2, 4, 5, 6, 7, 8, 9, 10, 11, 12):
            hover = self.feature("hover", at(source, line, "word"))
            self.assertEqual(hover["contents"]["value"], "fn word[u64]() -> u64")
        self.stop()

    def test_checked_calls_do_not_guess_or_mix_signedness(self):
        self.start()
        source = """fn word[T]() -> T { return 1u64; }
fn demo() {
    let a = checked_add(1, 2u64);
    let b = sub_fits(2u64, 1);
    let c = mul_fits(word(), word());
    let d = checked_sub(word(), word());
    let e = checked_mul(1.0, 2.0);
    let f = checked_add[u64](1u64, 2u64);
    let g = checked_mul(1u64, """
        self.open(source)
        self.assertEqual(self.labels(), [])
        for line in (4, 5):
            hover = self.feature("hover", at(source, line, "word"))
            self.assertEqual(hover["contents"]["value"], "fn word[T]() -> T")
        general = self.feature("hover", at(source, 4, "mul_fits"))["contents"]["value"]
        self.assertEqual(general, "mul_fits(a: i64|u64, b: same type) -> bool")
        sig = self.feature("signatureHelp", pos(8, len(source.splitlines()[8])))
        self.assertEqual(sig["activeParameter"], 1)
        self.assertEqual(sig["signatures"][0]["label"], "checked_mul(a: u64, b: u64) -> u64")
        self.stop()

    @unittest.skipUnless(COMPILER.is_file(), "native compiler required for lint diagnostics")
    def test_lint_preserves_signedness_and_checks_arguments_before_discarding_casts(self):
        self.start(initialize=False, native=True)
        self.initialize(initializationOptions={"lint": "on"})
        self.open("""fn check(x: u64, n: i64) {
    u64(n);
    i64(x);
    i64(x / x);
    i64(parse_uint("bad"));
    if x == 0xffff_ffff_ffff_ffffu64 {} else if x == 18_446_744_073_709_551_615u64 {}
    if u64(n) == x {} else if u64(n) == x {}
    if 1 << 63 < 0 {} else if 1u64 << 63u64 < 0u64 {}
    mul_fits(x, x);
    checked_add(x, x);
    add_fits(checked_mul(x, x), x);
    if sub_fits(1, 2) {} else if sub_fits(1u64, 2u64) {}
}""")
        warnings = self.diagnostics()["diagnostics"]
        self.assertEqual([(w["range"]["start"]["line"], w["code"]) for w in warnings], [
            (1, "discarded-result"), (2, "discarded-result"),
            (5, "duplicate-condition"), (6, "duplicate-condition"),
            (8, "discarded-result"),
        ])
        self.stop()
