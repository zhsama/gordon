"""Conditional expressions in source tools and the stdio language server."""

import unittest

from gordan.doc import sections
from gordan.fmt import format_source

if __package__:
    from .test_lsp import COMPILER, LspSession, pos, span
else:
    from test_lsp import COMPILER, LspSession, pos, span


class ConditionalSourceTests(unittest.TestCase):
    def test_contracts_initializers_and_statement_blocks(self):
        source = """const N:i64=if true{1}else{0};
pure fn pick[T](ok:bool,a:T,b:T)->T{return if ok{a}else{b};}
fn f(x:i64)->i64 ensures if x<0{result==0}else{result==x};{
if if x<0{true}else{false}{return 0;}else if x==0{}else{return x;}
return if x==0{0}else if x==1{1}else{2}-1;}"""
        formatted = format_source(source)
        self.assertEqual(formatted, """const N: i64 = if true { 1 } else { 0 };

pure fn pick[T](ok: bool, a: T, b: T) -> T {
    return if ok { a } else { b };
}

fn f(x: i64) -> i64
    ensures if x < 0 { result == 0 } else { result == x };
{
    if if x < 0 { true } else { false } {
        return 0;
    } else if x == 0 {} else {
        return x;
    }
    return if x == 0 { 0 } else if x == 1 { 1 } else { 2 } - 1;
}
""")
        self.assertEqual(format_source(formatted), formatted)
        api = sections(source)
        self.assertEqual(api, sections(formatted))
        self.assertIn("const N: i64 = if true { 1 } else { 0 };", api[0])
        self.assertIn("ensures if x < 0 { result == 0 } else { result == x };", api[2])
        self.assertNotIn("return", api[2])

    def test_long_chain_comments_and_postfix_stay_attached(self):
        text = "x" * 54
        source = f'''fn f(flag:bool){{
let first=if flag{{"{text}"}}else if !flag{{"other"}}else{{"last"}}[0];
let v=if flag{{ // keep
if flag{{Box[i64](1)}}else{{Box[i64](2)}} // nested
}}else{{Box[i64](0)}}.value;
println((if flag{{"a"}}else{{"b"}})[0]);}}'''
        formatted = format_source(source)
        self.assertEqual(formatted, f'''fn f(flag: bool) {{
    let first = if flag {{
        "{text}"
    }} else if !flag {{
        "other"
    }} else {{
        "last"
    }}[0];
    let v = if flag {{  // keep
        if flag {{ Box[i64](1) }} else {{ Box[i64](2) }}  // nested
    }} else {{
        Box[i64](0)
    }}.value;
    println((if flag {{ "a" }} else {{ "b" }})[0]);
}}
''')
        self.assertEqual(format_source(formatted), formatted)


class ConditionalLspTests(LspSession):
    def test_generic_contract_fields_and_call_arguments(self):
        self.start(initialize=False, native=COMPILER.is_file())
        legend = self.initialize()["capabilities"]["semanticTokensProvider"]["legend"]
        source = """struct Box[T] { value: T }
pure fn first[T](a: T, b: T) -> T { return a; }
fn choose[T](flag: bool, x: T, y: T) -> T
    ensures if flag { result == x } else { result == y };
{
    let b = if flag { Box[T](x) } else if !flag { Box[T](y) } else { Box[T](x) };
    let v = if flag { b } else { Box[T](y) }.value;
    return first[T](if flag { v } else { y }, x);
}
fn main() { println(choose[i64](true, 1, 0)); }"""
        self.open(source)
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        lines = source.splitlines()
        field = lines[6].index("value")
        point = pos(6, field)
        self.assertEqual(self.feature("definition", point)["range"], span(0, 16, 21))
        self.assertEqual(self.feature("hover", point)["contents"]["value"], "value: T")
        items = self.feature("completion", point)
        self.assertEqual([item["detail"] for item in items], ["value: T"])
        edits = self.feature("rename", point, newName="item")["changes"][self.uri]
        self.assertEqual([e["range"] for e in edits], [span(0, 16, 21), span(6, field, field + 5)])
        result = pos(3, lines[3].rindex("result"))
        self.assertEqual(self.feature("definition", result)["range"], span(2, 3, 9))
        self.assertEqual(self.feature("hover", result)["contents"]["value"], "result: T")
        hints = self.feature("inlayHint", range={"start": pos(5, 0), "end": pos(7, 0)})
        self.assertEqual([h["label"] for h in hints], [": Box[T]", ": T"])
        for name, parameter in (("y", 0), ("x", 1)):
            info = self.feature("signatureHelp", pos(7, lines[7].index(name)))
            self.assertEqual(info["activeParameter"], parameter)
        data = self.feature("semanticTokens/range", range=span(6, field, field + 5))["data"]
        self.assertEqual(legend["tokenTypes"][data[3]], "property")
        self.assertEqual(data[4], 1 << legend["tokenModifiers"].index("readonly"))
        self.stop()

    def test_initializer_scope_quantifiers_loop_and_match(self):
        self.start(native=COMPILER.is_file())
        source = """const x: i64 = 4;
enum Maybe[T] { Some(T), None }
fn f(flag: bool) {
    let x = if flag { x + 1 } else { x };
    let n = if flag { "abc" } else { "def" }[0] - 1;
    let ok = forall(i in 0..if flag { x } else { n }, if i == 0 { true } else { i > 0 });
    let sum = fold_left(i in 0..x, s = if ok { 1 } else { 0 }, if i == 0 { s + 1 } else { s });
    for j in 0..if flag { x } else { n } invariant if flag { j <= x } else { j <= n }; {
        println(j);
    }
    match if ok { Some[i64](sum) } else { None[i64]() } {
        Some(v) => { println(v); }
        None => {}
    }
}"""
        self.open(source)
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        lines = source.splitlines()
        refs = self.feature("references", pos(0, 6), context={"includeDeclaration": False})
        self.assertEqual([r["range"]["start"] for r in refs],
                         [pos(3, lines[3].index("x +")), pos(3, lines[3].rindex("x"))])
        self.assertEqual(self.feature("definition", pos(8, 16))["range"], span(7, 8, 9))
        self.assertEqual(self.feature("hover", pos(11, 13))["contents"]["value"], "v: i64")
        items = self.feature("completion", pos(12, 8))
        self.assertEqual([item["label"] for item in items], ["None"])
        for line, expected in ((4, "let n: i64"), (5, "let ok: bool"), (6, "let sum: i64")):
            self.assertEqual(self.feature("hover", pos(line, 8))["contents"]["value"], expected)
        self.stop()

    def test_only_infer_matching_branches_and_boolean_conditions(self):
        self.start()
        self.open("""fn f() {
    let a = if 1 { 0 } else { 1 };
    let b = if true { 0 } else if false { true } else { 1 };
    let c = 1 + if if true { false } else { true } { 2 } else { 3 } > 0;
    let d = if false { 1 };
}""")
        hints = self.feature("inlayHint", range={"start": pos(0, 0), "end": pos(5, 0)})
        self.assertEqual([(h["position"], h["label"]) for h in hints], [(pos(3, 9), ": bool")])
        self.stop()

    @unittest.skipUnless(COMPILER.is_file(), "native compiler required for lint diagnostics")
    def test_lint_reads_all_operands_and_keeps_effectful_calls(self):
        self.start(initialize=False, native=True)
        self.initialize(initializationOptions={"lint": "unused"})
        self.open("""fn f(flag: bool) {
    let check = flag;
    let yes = "yes";
    let no = "no";
    let unused = if check { yes } else { no };
    len(if flag { "a" } else { "b" });
    len(if flag { "a" } else { read_stdin() });
}""")
        warnings = self.diagnostics()["diagnostics"]
        self.assertEqual([(w["code"], w["range"]["start"]) for w in warnings],
                         [("unused-binding", pos(4, 8)), ("discarded-result", pos(5, 4))])
        self.stop()
