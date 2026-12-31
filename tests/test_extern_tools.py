"""C imports through the source tools and the stdio language server."""

import unittest

from gordan.doc import sections
from gordan.fmt import format_source
from gordan.lint import analyze

if __package__:
    from .test_lsp import COMPILER, LspSession, pos, span
else:
    from test_lsp import COMPILER, LspSession, pos, span


class ExternSourceTests(unittest.TestCase):
    def test_format_and_document_imports_between_declarations(self):
        source = '''const K:i64=42;extern"C"fn foreign(x:i64,y:f64,data:buf)->i64;// host
/// Send text.
extern // ABI
"C"fn sink(s:str);extern"C"fn score(a:vec,b:vecf,c:vec32,)->f64;
fn send(){sink("internal");}'''
        formatted = format_source(source)
        self.assertEqual(formatted, '''const K: i64 = 42;

extern "C" fn foreign(x: i64, y: f64, data: buf) -> i64;  // host

/// Send text.
extern  // ABI
"C" fn sink(s: str);

extern "C" fn score(a: vec, b: vecf, c: vec32,) -> f64;

fn send() {
    sink("internal");
}
''')
        self.assertEqual(format_source(formatted), formatted)
        api = sections(source)
        self.assertEqual(api, sections(formatted))
        _, foreign, sink, score, send = api
        self.assertIn('extern "C" fn foreign(x: i64, y: f64, data: buf) -> i64;', foreign)
        self.assertEqual(sink, '''## `sink`

Send text.

```gordan
extern "C" fn sink(s: str);
```''')
        self.assertIn('extern "C" fn score(a: vec, b: vecf, c: vec32,) -> f64;', score)
        self.assertIn("fn send()", send)
        self.assertNotIn("internal", send)

    def test_documentation_rejects_incomplete_or_non_c_imports(self):
        for decl in ('extern', 'extern fn f();', 'extern "Rust" fn f();', 'extern "C" pure fn f();',
                     'extern "C" fn ns::f();', 'extern "C" fn f[T](x: T);', 'extern "C" fn f(x: bool);',
                     'extern "C" fn f() -> str;', 'extern "C" fn f() requires true;',
                     'extern "C" fn f() {}', 'extern "C" fn f()'):
            with self.subTest(decl=decl), self.assertRaises(ValueError):
                sections(decl + "\nfn next() {}")

    def test_missing_body_on_an_ordinary_function_is_still_invalid_ir(self):
        raw = b'{"version":1,"functions":[{"file":"lib.gd","name":"ordinary","body":null}]}'
        with self.assertRaisesRegex(ValueError, "malformed compiler IR"):
            analyze(raw, {"lib.gd"}, unused=False)


class ExternLspTests(LspSession):
    def test_symbols_signatures_and_parameter_scopes_end_at_semicolons(self):
        self.start(native=COMPILER.is_file())
        signature = 'extern "C" fn foreign(x: i64, y: f64, data: buf) -> i64'
        source = signature + ''';
extern "C" fn sink(s: str);
const x: i64 = 3;
const n: i64 = x;
fn wrapper() {
    let b = buf(5);
    let answer = foreign(n, 0.5, b);
    sink(str_int(answer));
}'''
        self.open(source)
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        lines = source.splitlines()
        foreign, sink, x, _, wrapper = self.feature("documentSymbol")
        self.assertEqual((foreign["kind"], foreign["detail"]), (12, signature))
        self.assertEqual(foreign["range"], span(0, 0, len(lines[0])))
        self.assertEqual(sink["range"], span(1, 0, len(lines[1])))
        self.assertEqual(sink["detail"], 'extern "C" fn sink(s: str) -> void')
        self.assertEqual(wrapper["detail"], "fn wrapper() -> void")
        self.assertEqual(self.feature("definition", pos(3, lines[3].index("x")))["range"], x["selectionRange"])
        call = pos(6, lines[6].index("foreign"))
        self.assertEqual(self.feature("definition", call)["range"], foreign["selectionRange"])
        self.assertEqual(self.feature("hover", call)["contents"]["value"], signature)
        hint = self.feature("signatureHelp", pos(6, lines[6].index("0.5")))
        self.assertEqual(hint["activeParameter"], 1)
        self.assertEqual(hint["signatures"][0]["label"], signature)
        self.assertEqual(self.feature("hover", pos(6, 8))["contents"]["value"], "let answer: i64")
        items = {item["label"]: item for item in self.feature("completion", call)}
        self.assertEqual((items["extern"]["kind"], items["foreign"]["detail"]), (14, signature))
        self.assertNotIn("data", items)
        for column, types in ((signature.index("i64"), {"i64", "u64", "f64", "buf", "str", "vec", "vecf", "vec32"}),
                              (signature.rindex("i64"), {"i64", "u64", "f64", "void"})):
            self.assertEqual({item["label"] for item in self.feature("completion", pos(0, column))}, types)
        self.feature("rename", pos(4, 4), newName="extern", error=-32602)
        self.assertIn(self.uri, self.feature("rename", pos(4, 4), newName="send")["changes"])
        self.stop()

    def test_cross_package_navigation_but_no_external_rename(self):
        app, lib = self.package_with_library()
        main, dep = app / "src/main.gd", lib / "src/lib.gd"
        main.write_text("")
        dep.write_text("")
        self.uri = main.as_uri()
        self.start(native=COMPILER.is_file())
        declaration = r'"\x43" fn sink(s: str) -> void;'
        self.open("extern // ABI\n" + declaration, dep.as_uri())
        source = 'fn main() { sink("text"); }'
        self.open(source)
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        column = source.index("sink")
        call = pos(0, column)
        start = declaration.index("sink")
        target = {"uri": dep.as_uri(), "range": span(1, start, start + 4)}
        self.assertEqual(self.feature("definition", call), target)
        self.assertEqual(self.feature("hover", call)["contents"]["value"], 'extern "C" fn sink(s: str) -> void')
        refs = self.feature("references", pos(1, start), uri=dep.as_uri(), context={"includeDeclaration": False})
        self.assertEqual(refs, [{"uri": self.uri, "range": span(0, column, column + 4)}])
        for uri, point in ((self.uri, call), (dep.as_uri(), pos(1, start))):
            self.assertIsNone(self.feature("prepareRename", point, uri=uri))
            self.feature("rename", point, uri=uri, newName="write_text", error=-32602)
        self.stop()

    def test_unfinished_import_does_not_take_the_next_modifier_as_a_type(self):
        self.start()
        first = 'extern "C" fn read_value(x: i64) ->'
        second = 'pure fn identity(x: i64) -> i64'
        self.open(f"{first}\n{second} {{ return x; }}")
        partial, identity = self.feature("documentSymbol")
        self.assertEqual(partial["range"], span(0, 0, len(first)))
        self.assertNotIn("pure", partial["detail"])
        self.assertEqual(identity["detail"], second)
        self.assertEqual({item["label"] for item in self.feature("completion", pos(0, len(first)))},
                         {"i64", "u64", "f64", "void"})
        self.stop()

    @unittest.skipUnless(COMPILER.is_file(), "native compiler required for lint diagnostics")
    def test_lint_keeps_calls_and_checks_the_following_function(self):
        self.start(initialize=False, native=True)
        self.initialize(initializationOptions={"lint": "unused"})
        self.open('''extern "C" fn sample() -> i64;
extern "C" fn sink(s: str);
fn process() {
    sample();
    sink("a");
    let unused = sample();
}''')
        [warning] = self.diagnostics()["diagnostics"]
        self.assertEqual((warning["code"], warning["range"]), ("unused-binding", span(5, 8, 14)))
        self.stop()
