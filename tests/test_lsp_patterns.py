"""Conditional enum patterns in unsaved buffers, including their scope boundaries."""

from gordan.fmt import format_source

if __package__:
    from .test_lsp import COMPILER, LspSession, pos, span
    from .test_lsp_imports import apply_edits, at
else:
    from test_lsp import COMPILER, LspSession, pos, span
    from test_lsp_imports import apply_edits, at


class PatternTests(LspSession):
    def begin(self, source):
        self.start(initialize=False, native=COMPILER.is_file())
        self.legend = self.initialize()["capabilities"]["semanticTokensProvider"]["legend"]
        self.open(source)
        self.assertEqual(self.diagnostics()["diagnostics"], [])

    def hover(self, point):
        return self.feature("hover", point)["contents"]["value"]

    def roles(self, point):
        line, column = point["line"], point["character"]
        data = self.feature("semanticTokens/range", range=span(line, column, column + 1))["data"]
        if not data:
            return []
        return [self.legend["tokenTypes"][data[3]],
                *(name for i, name in enumerate(self.legend["tokenModifiers"]) if data[4] & (1 << i))]

    def test_variant_alias_and_repeated_discards_preserve_payload_positions(self):
        source = """use data::Present as Hit;
struct Box[T] { item: T }
enum Maybe[T] { data::Present(bool, T, i64), data::Empty }
enum Other { Another }
fn identity[T](a: T) -> T { return a; }
fn read(m: Maybe[Box[i64]]) {
    let _ = 7;
    if let Hit(_, row, _) = m {
        println(row.item);
    } else if let data::Present(_, row, _) = identity(m) {
        println(row.item);
    } else { println(_); }
    match m { Hit(_, _, _) => { println(_); } else => {} }
    let data::Empty() = m else { return; };
}"""
        self.begin(source)
        alias = at(source, 7, "Hit")
        signature = "data::Present(bool, Box[i64], i64) -> Maybe[Box[i64]]"
        self.assertEqual(self.hover(alias), signature)
        self.assertEqual(self.roles(alias), ["enumMember"])
        self.assertEqual(self.feature("definition", alias)["range"]["start"], at(source, 2, "data::Present"))
        for line, word in [(7, "Hit"), (9, "data::Present"), (13, "data::Empty")]:
            items = {item["label"]: item["detail"] for item in self.feature("completion", at(source, line, word))}
            self.assertEqual(set(items), {"Hit", "data::Present", "data::Empty"})
            self.assertEqual(items["Hit"], signature)
        for line in (7, 9):
            binder, use = at(source, line, "row"), at(source, line + 1, "row")
            self.assertEqual(self.roles(binder), ["variable", "declaration", "readonly"])
            self.assertEqual(self.roles(use), ["variable", "readonly"])
            self.assertEqual(self.hover(use), "row: Box[i64]")
            self.assertEqual(self.feature("definition", use)["range"]["start"], binder)
            info = self.feature("signatureHelp", binder)
            self.assertEqual(info["activeParameter"], 1)
            self.assertEqual(info["signatures"][0]["label"], signature)
            field, = self.feature("completion", at(source, line + 1, "item"))
            self.assertEqual(field["detail"], "item: i64")
        hints = self.feature("inlayHint", range={"start": pos(7, 0), "end": pos(14, 0)})
        self.assertEqual([(h["position"]["line"], h["label"]) for h in hints],
                         [(7, ": Box[i64]"), (9, ": Box[i64]")])
        for line in (7, 9, 12):
            discard = at(source, line, "_")
            self.assertEqual(self.roles(discard), [])
            self.assertIsNone(self.feature("definition", discard))
            self.assertIsNone(self.feature("prepareRename", discard))
        edits = self.feature("rename", at(source, 12, "_);"), newName="fallback")["changes"][self.uri]
        self.assertEqual(apply_edits(source, edits),
                         source.replace("let _", "let fallback").replace("println(_)", "println(fallback)"))
        self.feature("rename", at(source, 8, "row"), newName="_", error=-32602)
        edits = self.feature("rename", at(source, 8, "row"), newName="first")["changes"][self.uri]
        self.assertEqual(apply_edits(source, edits), source.replace("row", "first", 2))
        edits = self.feature("rename", alias, newName="Found")["changes"][self.uri]
        self.assertEqual(apply_edits(source, edits), source.replace("Hit", "Found"))
        self.stop()

    def test_alias_rename_distinguishes_variant_from_discards(self):
        source = """use api::Both as _;
enum E { api::Both(i64, bool), Empty }
fn read(m: E) {
    if let _(_, _) = m {}
    while let _(_, _) = m { break; }
    let _(n, _) = m else { return; };
    match m { _(_, _) => { println(n); } else => {} }
}"""
        self.begin(source)
        alias = at(source, 3, "_(")
        self.assertEqual(self.hover(alias), "api::Both(i64, bool) -> E")
        self.assertIsNone(self.feature("hover", at(source, 3, "_,")))
        edits = self.feature("rename", alias, newName="Pair")["changes"][self.uri]
        expected = source.replace("as _;", "as Pair;").replace("_(", "Pair(")
        self.assertEqual(apply_edits(source, edits), expected)
        self.stop()

    def test_loop_contracts_and_guard_failure_see_the_outer_name(self):
        source = """enum Opt[T] { Some(T), Empty }
const n: i64 = 3;
fn read(m: Opt[str]) {
    while let Some(n) = if n > 0 { m } else { m }
        ghost invariant n > 0;
        invariant match m { Some(_) => { n > 0 } else => { true } };
        decreases n;
    { println(n); break; }
    if let Empty = m {
        let Some(n) = match m { Empty => { m } else => { m } } else { println(n); return; };
        if n != "" { println(n); }
    }
    println(n);
}"""
        self.begin(source)
        for line, word in [(3, "n >"), (4, "n >"), (5, "n >"), (6, "n;"), (9, "n);"), (12, "n);")]:
            point = at(source, line, word)
            self.assertEqual(self.feature("definition", point)["range"]["start"], at(source, 1, "n:"))
            labels = {c["label"]: c for c in self.feature("completion", point)}
            self.assertEqual(labels["n"]["detail"], "const n: i64")
        for line, use in [(3, 7), (9, 10)]:
            point = at(source, use, "n);")
            self.assertEqual(self.hover(point), "n: str")
            self.assertEqual(self.feature("definition", point)["range"]["start"], at(source, line, "n) ="))
        self.assertEqual(self.hover(at(source, 8, "Empty")), "Empty() -> Opt[str]")
        edits = self.feature("rename", at(source, 10, "n !="), newName="payload")["changes"][self.uri]
        expected = source.replace("Some(n) = match", "Some(payload) = match").replace(
            'if n != "" { println(n)', 'if payload != "" { println(payload)')
        self.assertEqual(apply_edits(source, edits), expected)
        self.change(2, {"text": expected})
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        self.stop()

    def test_completion_in_partial_statements(self):
        self.start()
        header = "struct Box { value: i64 } enum E { d::A(Box), d::B } enum Other { d::C } fn f(m: E) { "
        self.open(header)
        guard = "let d::A(box) = m else { return; }"
        cases = [
            ("if let |", {"d::A", "d::B", "d::C"}),
            ("if let d::|(box) = m {}", {"A", "B"}),
            ("let |(box) = m else { return; };", {"d::A", "d::B"}),
            ("while let d::A(box) = m { box.|", {"value"}),
            (guard + "; box.|", {"value"}),
            (guard + "|", None),
            ("if let d::A(box) = m {} else { |", None),
            ("while let d::A(box) = m invariant |", None),
        ]
        for version, (tail, expected) in enumerate(cases, 2):
            with self.subTest(tail=tail):
                self.change(version, {"text": header + tail.replace("|", "")})
                items = self.feature("completion", pos(0, len(header) + tail.index("|")))
                labels = {c["label"] for c in items}
                if expected is None:
                    self.assertNotIn("box", labels)
                else:
                    self.assertEqual(labels, expected)
        self.stop()

    def test_format_statement_blocks_and_nested_subjects(self):
        source = """fn f(m:E){if let data::One ( x , _ )=m{print(x);}else if let Empty=m{return;}
while let data::One(y,_)=m invariant true;decreases 1;{print(y);break;}
let Empty ()=if true{m}else{m}else{return;};print(0);}"""
        formatted = """fn f(m: E) {
    if let data::One(x, _) = m {
        print(x);
    } else if let Empty = m {
        return;
    }
    while let data::One(y, _) = m
        invariant true;
        decreases 1;
    {
        print(y);
        break;
    }
    let Empty() = if true { m } else { m } else {
        return;
    };
    print(0);
}
"""
        self.start()
        self.open(source)
        edit, = self.feature("formatting")
        self.assertEqual(edit["newText"], formatted)
        self.assertEqual(format_source(formatted), formatted)
        self.stop()
