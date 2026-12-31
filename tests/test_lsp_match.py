"""Match values, pattern bindings and incomplete edits through the stdio server."""

if __package__:
    from .test_lsp import COMPILER, LspSession, pos, span
    from .test_lsp_imports import apply_edits, at
else:
    from test_lsp import COMPILER, LspSession, pos, span
    from test_lsp_imports import apply_edits, at


class MatchExpressionTests(LspSession):
    def begin(self, source):
        self.start(initialize=False, native=COMPILER.is_file())
        self.legend = self.initialize()["capabilities"]["semanticTokensProvider"]["legend"]
        self.open(source)
        self.assertEqual(self.diagnostics()["diagnostics"], [])

    def hover(self, point):
        return self.feature("hover", point)["contents"]["value"]

    def hints(self):
        hints = self.feature("inlayHint", range={"start": pos(0, 0), "end": pos(100, 0)})
        return [(h["position"]["line"], h["label"]) for h in hints]

    def role(self, point):
        line, col = point["line"], point["character"]
        data = self.feature("semanticTokens/range", range=span(line, col, col + 1))["data"]
        self.assertEqual(len(data), 5)
        flags = [name for bit, name in enumerate(self.legend["tokenModifiers"]) if data[4] & (1 << bit)]
        return self.legend["tokenTypes"][data[3]], flags

    def test_imported_generic_arms_and_fields_follow_unsaved_library(self):
        app, lib = self.package_with_library()
        main, dep = app / "src/main.gd", lib / "src/lib.gd"
        dep.write_text("""struct data::Box[T] { item: T }
enum data::Choice[T] { data::One(T), data::Two(T, T), data::Empty }
fn data::keep[T](left: T, right: T) -> T { return left; }""")
        main.write_text("")
        self.uri = main.as_uri()
        source = """use data::Box;
use data::Choice;
use data::One as Single;
use data::Two;
use data::Empty;
use data::keep;
fn f(m: Choice[Box[i64]], fallback: Box[i64]) -> i64 {
    let b = keep(match m {
        Single(p) => { p },
        Two(first, second) => { keep(first, second) },
        Empty => { fallback }
    }, fallback);
    let v = match m { Single(p) => { p } Two(x, y) => { y } Empty => { b } }.item;
    return b.item + v;
}"""
        self.begin(source)
        box = "data::Box[i64]"
        self.assertEqual(self.hover(at(source, 8, "Single")), f"data::One({box}) -> data::Choice[{box}]")
        self.assertEqual(self.hover(at(source, 7, "keep")), f"fn data::keep[{box}](left: {box}, right: {box}) -> {box}")
        self.assertEqual(self.hover(at(source, 9, "second")), f"second: {box}")
        self.assertEqual(self.hover(at(source, 12, "v =")), "let v: i64")
        self.assertEqual(self.hints(), [(7, f": {box}"), (8, f": {box}"), (9, f": {box}"), (9, f": {box}"),
                                        (12, ": i64"), *[(12, f": {box}")] * 3])
        self.assertEqual(self.role(at(source, 8, "Single")), ("enumMember", []))
        self.assertEqual(self.role(at(source, 9, "second")), ("variable", ["declaration", "readonly"]))
        self.assertEqual(self.role(at(source, 9, "second) }")), ("variable", ["readonly"]))
        field = at(source, 12, "item")
        self.assertEqual(self.role(field), ("property", ["readonly"]))
        self.assertEqual(self.feature("definition", field)["uri"], dep.as_uri())
        self.assertEqual([i["detail"] for i in self.feature("completion", field)], ["item: i64"])
        variants = self.feature("completion", at(source, 10, "Empty"))
        self.assertEqual({v["label"] for v in variants}, {"Empty", "data::Empty"})
        for line, word, active in [(8, "p }", 0), (9, "Two(", 0), (10, "fallback", 0), (11, "fallback", 1)]:
            info = self.feature("signatureHelp", at(source, line, word))
            self.assertEqual(info["activeParameter"], active)
            self.assertEqual(info["signatures"][0]["label"], self.hover(at(source, 7, "keep")))
        payload = self.feature("signatureHelp", at(source, 9, "second"))
        self.assertEqual(payload["activeParameter"], 1)
        self.assertEqual(payload["signatures"][0]["label"], f"data::Two({box}, {box}) -> data::Choice[{box}]")
        edits = self.feature("rename", field, newName="payload")["changes"]
        self.assertEqual(apply_edits(source, edits[self.uri]), source.replace(".item", ".payload"))
        self.assertEqual(len(edits[dep.as_uri()]), 1)
        self.open(dep.read_text().replace("One(T)", "One(bool)"), dep.as_uri())
        self.assertEqual(self.hover(at(source, 8, "p }")), "p: bool")
        self.assertIsNone(self.feature("definition", field))
        self.assertEqual(self.feature("completion", field), [])
        self.feature("rename", at(dep.read_text(), 0, "item"), uri=dep.as_uri(), newName="payload", error=-32602)
        self.stop()

    def test_pure_contracts_and_calls_span_the_entire_function(self):
        source = """enum Maybe[T] { Some(T), None }
pure fn identity(x: i64) -> i64 { return x; }
fn read(m: Maybe[i64]) -> i64
    requires match m { Some(n) => { identity(n) >= 0 }, None => { true } };
    ensures match m { Some(n) => { result == identity(n) } None => { result == 0 } };
{
    return match m { Some(n) => { identity(n) }, None => { 0 } };
}
pure fn positive(m: Maybe[i64]) -> bool { return match m { Some(v) => { v > 0 } None => { false } }; }
fn main() { assert(positive(Some(42))); println(read(Some(42))); }"""
        self.begin(source)
        result = at(source, 4, "result")
        self.assertEqual(self.hover(result), "result: i64")
        self.assertEqual(self.feature("definition", result)["range"], span(2, 3, 7))
        self.assertEqual(self.role(result), ("variable", ["readonly"]))
        self.assertEqual(self.hints(), [(3, ": i64"), (4, ": i64"), (6, ": i64"), (8, ": i64")])
        read, = self.feature("prepareCallHierarchy", at(source, 2, "read"))
        identity, = self.feature("prepareCallHierarchy", at(source, 3, "identity"))
        self.assertEqual(read["range"]["end"], pos(7, 1))
        ranges = []
        for line in (3, 4, 6):
            col = at(source, line, "identity")["character"]
            ranges.append(span(line, col, col + len("identity")))
        self.assertEqual(self.call("callHierarchy/outgoingCalls", {"item": read}),
                         [{"to": identity, "fromRanges": ranges}])
        self.assertEqual(self.call("callHierarchy/incomingCalls", {"item": identity}),
                         [{"from": read, "fromRanges": ranges}])
        self.assertIsNone(self.feature("prepareCallHierarchy", at(source, 4, "Some")))
        ref = at(source, 4, "n) }")
        self.assertEqual(self.feature("definition", ref)["range"]["start"], at(source, 4, "n) =>"))
        refs = self.feature("references", ref, context={"includeDeclaration": False})
        self.assertEqual([r["range"]["start"] for r in refs], [ref])
        changes = self.feature("rename", ref, newName="payload")["changes"][self.uri]
        expected = source.replace("Some(n) => { result == identity(n)", "Some(payload) => { result == identity(payload)")
        self.assertEqual(apply_edits(source, changes), expected)
        self.feature("rename", ref, newName="result", error=-32602)
        self.feature("rename", ref, newName="m", error=-32602)
        self.change(2, {"text": expected})
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        self.stop()

    def test_nested_matches_if_values_and_statement_patterns_keep_their_own_subjects(self):
        source = """struct Box[T] { item: T }
enum Maybe[T] { Some(T), None }
fn choose[T](outer: Maybe[Maybe[T]], fallback: T, flag: bool) -> T {
    let nested = match match outer { Some(inner) => { inner }, None => { None[T]() } } {
        Some(value) => { Box(value) }
        None => { Box(fallback) }
    }.item;
    let selected = if match outer { Some(v) => { flag }, None => { false } } {
        match if flag { outer } else { None[Maybe[T]]() } {
            Some(inner) => { match inner { Some(v) => { v } None => { nested } } }
            None => { fallback }
        }
    } else { nested };
    match match outer { Some(inner) => { inner } None => { Some(selected) } } {
        Some(v) => { return v; }
        None => { return selected; }
    }
}
fn main() { println(choose(Some(Some(42)), 0, true)); }"""
        self.begin(source)
        self.assertEqual(self.hover(at(source, 3, "nested")), "let nested: T")
        self.assertEqual(self.hover(at(source, 4, "value")), "value: T")
        self.assertEqual(self.hover(at(source, 6, "item")), "item: T")
        self.assertEqual(self.hover(at(source, 7, "selected")), "let selected: T")
        self.assertEqual(self.hover(at(source, 9, "inner")), "inner: Maybe[T]")
        self.assertEqual(self.hover(at(source, 14, "v;")), "v: T")
        self.assertEqual(self.hover(at(source, 18, "choose")),
                         "fn choose[i64](outer: Maybe[Maybe[i64]], fallback: i64, flag: bool) -> i64")
        for line in (5, 10, 15):
            completion, = self.feature("completion", at(source, line, "None"))
            self.assertEqual(completion["label"], "None")
        edits = self.feature("rename", at(source, 9, "v }"), newName="payload")["changes"][self.uri]
        self.assertEqual(apply_edits(source, edits), source.replace("Some(v) => { v }", "Some(payload) => { payload }"))
        self.feature("rename", at(source, 9, "v }"), newName="inner", error=-32602)
        edits = self.feature("rename", at(source, 14, "v;"), newName="item")["changes"][self.uri]
        self.assertEqual(apply_edits(source, edits),
                         source.replace("Some(v) => { return v;", "Some(item) => { return item;"))
        self.stop()

    def test_else_covers_remaining_variants_without_binding_or_renaming_them(self):
        source = """use data::Some as Hit;
struct Box[T] { item: T }
enum Maybe[T] { data::Some(T), Other(T), None }
fn read(m: Maybe[Box[i64]], fallback: Box[i64]) -> i64 {
    let selected = match m {
        Hit(box) => { match m { else => { box } } },
        else => { fallback },
    };
    let n = match m { else => { selected } }.item;
    let value: Maybe[i64] = match m { Hit(box) => { Hit(box.item) } else => { None() } };
    match value { Hit(v) => { return v; } else => { return n; } }
}"""
        self.begin(source)
        self.assertEqual(self.hover(at(source, 4, "selected")), "let selected: Box[i64]")
        self.assertEqual(self.hover(at(source, 8, "n =")), "let n: i64")
        self.assertEqual(self.hover(at(source, 9, "None")), "None[i64]() -> Maybe[i64]")
        self.assertEqual(self.hover(at(source, 10, "v;")), "v: i64")
        self.assertEqual(self.feature("definition", at(source, 8, "item"))["range"]["start"], at(source, 1, "item"))
        self.assertEqual(self.feature("definition", at(source, 6, "fallback"))["range"]["start"],
                         at(source, 3, "fallback"))
        # An inner fallback closes only its own match.
        before = self.feature("completion", at(source, 6, "else"))
        self.assertEqual({v["label"] for v in before}, {"Other", "None"})
        for line, tail in ((7, "};"), (10, "} }")):
            point = at(source, line, tail)
            if line == 10:
                point["character"] += 2
            self.assertEqual(self.feature("completion", point), [])
        for line in (5, 6, 8, 9, 10):
            point = at(source, line, "else")
            self.assertEqual(self.role(point), ("keyword", []))
            self.assertIsNone(self.feature("definition", point))
            self.assertIsNone(self.feature("prepareRename", point))
        self.feature("rename", at(source, 6, "else"), newName="Catch", error=-32602)
        other = at(source, 2, "Other")
        self.assertEqual(self.feature("references", other, context={"includeDeclaration": False}), [])
        edits = self.feature("rename", other, newName="Extra")["changes"][self.uri]
        self.assertEqual(apply_edits(source, edits), source.replace("Other(T)", "Extra(T)"))
        edits = self.feature("rename", at(source, 8, "item"), newName="value")["changes"][self.uri]
        updated = apply_edits(source, edits)
        self.assertEqual(updated, source.replace("item", "value"))
        self.change(2, {"text": updated})
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        self.stop()

    def test_unsaved_enum_can_make_a_fallback_unreachable(self):
        app, lib = self.package_with_library()
        main, dep = app / "src/main.gd", lib / "src/lib.gd"
        main.write_text("")
        self.uri = main.as_uri()
        declarations = "struct Box { item: i64 }\nenum E { A(Box), B }"
        dep.write_text(declarations)
        source = """fn read(m: E, alt: Box) -> i64 {
    let box = match m { A(x) => { x } else => { alt } };
    return box.item;
}"""
        self.begin(source)
        field = at(source, 2, "item")
        self.assertEqual(self.feature("definition", field)["uri"], dep.as_uri())
        self.open(declarations.replace(", B", ""), dep.as_uri())
        self.assertEqual(self.hover(at(source, 1, "box")), "let box")
        self.assertIsNone(self.feature("definition", field))
        self.feature("rename", at(declarations, 0, "item"), uri=dep.as_uri(), newName="value", error=-32602)
        self.change(2, {"text": declarations}, uri=dep.as_uri())
        self.assertEqual(self.hover(field), "item: i64")
        self.stop()

    def test_invalid_fallback_diagnostics_and_incomplete_edits(self):
        header = "enum E { A(i64), B }\nfn f(m: E, n: i64) {\n    let value = match m { "
        self.begin(header + "else => { n } };\n}")
        cases = [
            ("else(n) => { n }", "cannot bind a payload"),
            ("else() => { n }", "cannot bind a payload"),
            ("else => { n }, B => { n }", "last match arm"),
            ("else => { n }, else => { n }", "last match arm"),
            ("A(x) => { x } B => { 2 } else => { n }", "unreachable else"),
            ("A(x) => { x } else => { true }", "expected i64"),
            ("A(x) => { x } A(y) => { y } else => { n }", "duplicate match arm"),
        ]
        for version, (arms, message) in enumerate(cases, 2):
            source = header + arms + " };\n}"
            self.change(version, {"text": source})
            self.assertEqual(self.hover(at(source, 2, "value")), "let value")
            if arms.startswith("else("):
                self.feature("rename", at(source, 1, "n:"), newName="outer", error=-32602)
            if COMPILER.is_file():
                error, = self.diagnostics()["diagnostics"]
                self.assertIn(message, error["message"])
                self.assertEqual(error["range"]["start"]["line"], 2)
        for version, body in enumerate(("else => { n }, ", "A(x) => { x } else => { n } "), len(cases) + 2):
            partial = header + body
            self.change(version, {"text": partial})
            self.assertEqual(self.feature("completion", pos(2, len(partial.splitlines()[2]))), [])
        self.stop()

    def test_quantified_bounds_and_fold_seed_do_not_capture_bindings(self):
        source = """enum Maybe { Some(i64), None }
const n: i64 = 3;
const i: i64 = 0;
const acc: i64 = 1;
fn run(m: Maybe) {
    let n = match m { Some(n) => { n } None => { n } };
    let total = fold_left(i in i..match m { Some(k) => { k }, None => { n } },
        acc = match m { Some(k) => { k + acc }, None => { acc } },
        match m { Some(k) => { acc + i + k } None => { acc + i } });
    let ok = forall(j in 0..n, match m { Some(v) => { j < v }, None => { true } });
    for k in 0..match m { Some(end) => { end }, None => { n } }
        invariant match m { Some(end) => { k <= end }, None => { k <= n } };
    { println(k); }
    let first = match m { Some(v) => { "yes" } None => { "no" } }[0] + total;
}"""
        self.begin(source)
        for line, name, definition, declaration in [
            (5, "n } None", 5, "n) =>"),
            (5, "n } };", 1, "n:"),
            (6, "n } }", 5, "n ="),
            (6, "i..", 2, "i:"),
            (7, "acc }", 3, "acc:"),
            (8, "acc +", 7, "acc ="),
            (8, "i + k", 6, "i in"),
            (9, "j <", 9, "j in"),
            (11, "k <=", 10, "k in"),
            (12, "k);", 10, "k in"),
        ]:
            with self.subTest(line=line, name=name):
                location = self.feature("definition", at(source, line, name))
                self.assertEqual(location["range"]["start"], at(source, definition, declaration))
        self.assertEqual(self.hover(at(source, 6, "total")), "let total: i64")
        self.assertEqual(self.hover(at(source, 9, "ok")), "let ok: bool")
        self.assertEqual(self.hover(at(source, 13, "first")), "let first: i64")
        edits = self.feature("rename", at(source, 8, "acc +"), newName="sum")["changes"][self.uri]
        expected = source.replace("acc = match", "sum = match").replace("acc + i", "sum + i")
        self.assertEqual(apply_edits(source, edits), expected)
        self.change(2, {"text": expected})
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        self.stop()

    def test_incomplete_edits_and_invalid_matches_never_guess_a_result(self):
        self.start()
        self.open("")
        self.assertEqual(self.hints(), [])
        self.assertEqual(self.feature("semanticTokens/full"), {"data": []})
        self.assertIsNone(self.feature("signatureHelp", pos(0, 0)))
        self.assertIsNone(self.feature("prepareCallHierarchy", pos(0, 0)))
        header = """struct Box { value: i64 }
enum Maybe { Some(Box), None }
enum Other { Missing }
fn f(m: Maybe, fallback: Box) {
"""
        invalid = """    let empty = match m {};
    let short = match m { Some(box) => { box } };
    let duplicate = match m { Some(a) => { a } None => { fallback } None => { fallback } };
    let wrong = match m { Some(b) => { b }, Missing => { fallback } };
    let payload = match m { Some => { fallback }, None => { fallback } };
    let mixed = match m { Some(c) => { c }, None => { 0 } };
    let unknown = match missing { Some(d) => { d }, None => { fallback } };
    let noValue = match m { Some(e) => { println(e.value) }, None => { println(0) } };
    let valid = match m { Some(p) => { p }, None => { fallback } };
    println(mixed.value);
}"""
        self.change(2, {"text": header + invalid})
        for line, name in enumerate(("empty", "short", "duplicate", "wrong", "payload", "mixed", "unknown", "noValue"), 4):
            with self.subTest(name=name):
                self.assertEqual(self.hover(at(header + invalid, line, name)), f"let {name}")
        self.assertEqual(self.hover(at(header + invalid, 12, "valid")), "let valid: Box")
        self.assertIsNone(self.feature("definition", at(header + invalid, 13, "value")))
        start = "    let offset = match m { Some(p) => { offset + p."
        partial = "const offset: i64 = 1; " + header + start
        self.change(3, {"text": partial})
        self.assertEqual(self.hover(at(partial, 4, "offset +")), "const offset: i64")
        cursor = pos(4, len(start))
        self.assertEqual([c["detail"] for c in self.feature("completion", cursor)], ["value: i64"])
        self.assertEqual(self.hover(pos(4, start.index("p."))), "p: Box")
        self.feature("rename", pos(4, start.index("p.")), newName="point", error=-32602)
        arm = "    let resultBox = match m { Some(p) => { p }, "
        self.change(4, {"text": header + arm})
        self.assertEqual([c["label"] for c in self.feature("completion", pos(4, len(arm)))], ["None"])
        self.change(5, {"text": ""})
        self.assertEqual(self.feature("documentSymbol"), [])
        self.assertEqual(self.hints(), [])
        self.stop()
