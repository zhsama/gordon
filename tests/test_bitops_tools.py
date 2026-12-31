"""Bit operations in documented APIs, editor snapshots and typed lint diagnostics."""

import unittest

from gordan.doc import sections
from gordan.fmt import format_source

if __package__:
    from .test_lsp import COMPILER, LspSession, pos, span
    from .test_lsp_imports import apply_edits, at
else:
    from test_lsp import COMPILER, LspSession, pos, span
    from test_lsp_imports import apply_edits, at


class BitSourceTests(unittest.TestCase):
    def test_format_and_document_nested_calls_without_losing_qualification(self):
        source = """use bits::rotl as turn;
const WIDTH:i64=count_ones(~0u64);
pure fn bits::rotl(rotl:u64,k:u64)->u64{return rotl(rotl,k);}
fn undo(x:u64)->u64 ensures turn(result,1u64)==x;{return rotr(x,1u64);}"""
        formatted = format_source(source)
        self.assertEqual(format_source(formatted), formatted)
        self.assertIn("return rotl(rotl, k);", formatted)
        width, rotate, undo = sections(formatted)
        self.assertIn("const WIDTH: i64 = count_ones(~0u64);", width)
        self.assertIn("fn bits::rotl(rotl: u64, k: u64) -> u64", rotate)
        self.assertIn("ensures bits::rotl(result, 1u64) == x;", undo)
        self.assertNotIn("rotr", undo)


class BitLspTests(LspSession):
    def labels(self):
        hints = self.feature("inlayHint", range={"start": pos(0, 0), "end": pos(100, 0)})
        return [hint["label"] for hint in hints]

    def hover(self, point):
        return self.feature("hover", point)["contents"]["value"]

    def test_signatures_match_calls_in_pure_functions_contracts_and_ghost_code(self):
        self.start(initialize=False, native=COMPILER.is_file())
        legend = self.initialize()["capabilities"]["semanticTokensProvider"]["legend"]
        source = """pure fn mirror(x: u64) -> u64 { return reverse_bits(x); }
fn demo(x: u64) -> u64
    requires count_ones(x) <= 64;
    ensures leading_zeros(result) == trailing_zeros(x);
{
    ghost let saved = rotl(x, 64u64);
    let shifted = rotr(x, 0u64);
    let signed = swap_bytes(-1);
    let count = count_ones(shifted);
    return mirror(shifted);
}"""
        self.open(source)
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        self.assertEqual(self.labels(), [": u64", ": u64", ": i64", ": i64"])
        ghost = {c["label"] for c in self.feature("completion", at(source, 5, "rotl"))}
        for line, name, params, result in (
            (0, "reverse_bits", "x: u64", "u64"), (2, "count_ones", "x: u64", "i64"),
            (3, "leading_zeros", "x: u64", "i64"), (3, "trailing_zeros", "x: u64", "i64"),
            (5, "rotl", "x: u64, k: u64", "u64"), (6, "rotr", "x: u64, k: u64", "u64"),
            (7, "swap_bytes", "x: i64", "i64"),
        ):
            with self.subTest(name=name):
                point = at(source, line, name)
                start = point["character"]
                label = f"{name}({params}) -> {result}"
                self.assertIn(name, ghost)
                self.assertEqual(self.hover(point), label)
                items = self.feature("completion", point)
                self.assertEqual([c["detail"] for c in items if c["label"] == name], [label])
                close = source.splitlines()[line].index(")", start)
                signature = self.feature("signatureHelp", pos(line, close))
                self.assertEqual(signature["signatures"][0]["label"], label)
                self.assertEqual(signature["activeParameter"], params.count(","))
                data = self.feature("semanticTokens/range", range=span(line, start, start + len(name)))["data"]
                self.assertEqual(data, [line, start, len(name), legend["tokenTypes"].index("function"),
                                        1 << legend["tokenModifiers"].index("defaultLibrary")])
        self.stop()

    def test_peers_and_result_context_solve_nested_generic_calls(self):
        self.start(native=COMPILER.is_file())
        source = """fn word[T]() -> T { panic("unused"); }
fn id[T](x: T) -> T { return x; }
fn pick[T](x: T, y: T) -> T { return x; }
fn value() -> u64 { return swap_bytes(reverse_bits(word())); }
fn demo(ok: bool) {
    let a = rotl(id(word()), swap_bytes(id(1u64)));
    let b = rotr(reverse_bits(id(1u64)), word(),);
    let c = pick(swap_bytes(rotr(word(), word())), reverse_bits(id(1u64)));
    let d: u64 = rotl(if ok { swap_bytes(word()) } else { word() }, word());
    let e = count_ones(rotl(word(), 1u64));
    let f = rotr(word(), leading_zeros(1u64));
    let g = reverse_bits(word()) == 1u64;
}"""
        self.open(source)
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        self.assertEqual(self.labels(), [": u64", ": u64", ": u64", ": i64", ": i64", ": bool"])
        for line in (3, 5, 6, 7, 8, 9, 10, 11):
            word = "i64" if line == 10 else "u64"
            row = source.splitlines()[line]
            for column in {row.index("word"), row.rindex("word")}:
                self.assertEqual(self.hover(pos(line, column)), f"fn word[{word}]() -> {word}")
        self.assertEqual(self.hover(at(source, 7, "rotr")), "rotr(x: u64, k: u64) -> u64")
        self.stop()

    def test_counts_do_not_constrain_inputs_and_invalid_calls_have_no_hints(self):
        self.start()
        source = """fn word[T]() -> T { panic("unused"); }
fn demo() {
    let a: i64 = count_ones(word());
    let b = leading_zeros(word()) == 0;
    let c = rotl(trailing_zeros(reverse_bits(word())), 1);
    let d = rotr(word(), word());
    let e = swap_bytes(true);
    let f = count_ones(1u64, 2u64);
    let g = rotl(1u64);
    let h = rotr(1u64, 1);
    let i = reverse_bits[u64](1u64);
    let j = leading_zeros(1.0);
    let k: i64 = count_ones(swap_bytes());
}"""
        self.open(source)
        self.assertEqual(self.labels(), [])
        for line in (2, 3, 4, 5):
            self.assertEqual(self.hover(at(source, line, "word")), "fn word[T]() -> T")
        self.assertEqual(self.hover(at(source, 2, "count_ones")), "count_ones(x: i64|u64) -> i64")
        self.assertEqual(self.hover(at(source, 9, "rotr")), "rotr(x: i64|u64, k: same type) -> same type")
        self.assertEqual(self.hover(at(source, 12, "swap_bytes")), "swap_bytes(x: i64|u64) -> same type")
        self.stop()

    def test_rotation_signatures_track_edits_without_stale_types(self):
        self.start(native=COMPILER.is_file())
        prefix = "fn demo() { let x = rotl(1u64, "
        self.open(prefix)
        signature = self.feature("signatureHelp", pos(0, len(prefix)))
        self.assertEqual(signature["activeParameter"], 1)
        self.assertEqual(signature["signatures"][0]["label"], "rotl(x: u64, k: u64) -> u64")
        self.assertEqual(self.diagnostics()["version"], 1)
        self.change(2, {"text": prefix + "2u6); }"})
        self.assertEqual(self.labels(), [])
        self.assertEqual(self.diagnostics()["version"], 2)
        self.change(3, {"range": span(0, len(prefix) + 3, len(prefix) + 3), "text": "4"})
        self.assertEqual(self.labels(), [": u64"])
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        self.change(4, {"range": span(0, len(prefix) + 1, len(prefix) + 4), "text": ""})
        self.assertEqual(self.labels(), [])
        self.assertIn("i64|u64", self.hover(at(prefix, 0, "rotl")))
        if COMPILER.is_file():
            error, = self.diagnostics()["diagnostics"]
            self.assertEqual(error["range"]["start"], pos(0, len(prefix)))
        self.stop()

    def test_local_and_qualified_names_are_distinct_from_builtin_calls(self):
        self.start(native=COMPILER.is_file())
        source = """fn bits::rotl(x: bool) -> bool { return !x; }
fn demo(rotl: u64) {
    let count_ones = rotl(rotl, 1u64);
    let n = count_ones(count_ones);
    let z = bits::rotl(n == 0);
}"""
        self.open(source)
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        self.assertEqual(self.labels(), [": u64", ": i64", ": bool"])
        call = at(source, 2, "rotl(")
        local = at(source, 2, "rotl,")
        self.assertEqual(self.hover(call), "rotl(x: u64, k: u64) -> u64")
        self.assertEqual(self.hover(local), "rotl: u64")
        for point in (call, local):
            items = self.feature("completion", point)
            self.assertEqual([c["detail"] for c in items if c["label"] == "rotl"], [self.hover(point)])
        self.assertEqual(self.hover(at(source, 4, "bits::rotl")), "fn bits::rotl(x: bool) -> bool")
        self.assertIsNone(self.feature("prepareRename", call))
        self.feature("rename", at(source, 1, "demo"), newName="rotl", error=-32602)
        edits = self.feature("rename", local, newName="x")["changes"][self.uri]
        self.assertEqual(apply_edits(source, edits), source.replace("rotl:", "x:").replace("rotl,", "x,"))
        self.stop()

    @unittest.skipUnless(COMPILER.is_file(), "native compiler required for lint diagnostics")
    def test_lint_only_discards_total_calls_with_safe_arguments(self):
        self.start(initialize=False, native=True)
        self.initialize(initializationOptions={"lint": "on"})
        self.open("""fn check(x: u64, y: u64) {
    count_ones(x);
    leading_zeros(x);
    trailing_zeros(x);
    swap_bytes(x);
    reverse_bits(x);
    rotl(x, y);
    rotr(swap_bytes(x), y);
    rotl(checked_add(x, y), y);
    rotr(x, x / y);
    count_ones(parse_uint("bad"));
    if count_ones(x) == 0 {} else if count_ones(x) == 0 {}
    rotl(x, tick());
    reverse_bits(tick());
}
fn tick() -> u64 { println("tick"); return 1u64; }""")
        warnings = self.diagnostics()["diagnostics"]
        self.assertEqual([(w["range"]["start"]["line"], w["code"]) for w in warnings],
                         [(n, "discarded-result") for n in range(1, 8)] + [(11, "duplicate-condition")])
        self.stop()
