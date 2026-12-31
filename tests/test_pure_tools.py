"""Pure function declarations and calls through the source tools and stdio LSP."""

import unittest

from gordon.doc import sections
from gordon.fmt import format_source

if __package__:
    from .test_lsp import COMPILER, LspSession, pos, span
else:
    from test_lsp import COMPILER, LspSession, pos, span


class PureSourceTests(unittest.TestCase):
    def test_format_and_document_pure_signatures_without_bodies(self):
        source = """const MIN:i64=0;pure fn valid(x:i64)->bool{return x>=MIN;}
/// Compare two values.
pure // Keep the modifier.
fn order::le [T] (a:T,b:T)->bool{return a<=b;}
fn check(x:i64)requires valid(x);{}"""
        formatted = format_source(source)
        self.assertEqual(formatted, """const MIN: i64 = 0;

pure fn valid(x: i64) -> bool {
    return x >= MIN;
}

/// Compare two values.
pure  // Keep the modifier.
fn order::le[T](a: T, b: T) -> bool {
    return a <= b;
}

fn check(x: i64)
    requires valid(x);
{}
""")
        self.assertEqual(format_source(formatted), formatted)
        api = sections(source)
        self.assertEqual(api, sections(formatted))
        _, valid, compare, check = api
        self.assertIn("pure fn valid(x: i64) -> bool", valid)
        self.assertEqual(compare, """## `order::le`

Compare two values.

```gordon
pure fn order::le[T](a: T, b: T) -> bool
```""")
        self.assertIn("fn check(x: i64)\n    requires valid(x);", check)

    def test_documentation_rejects_a_detached_modifier(self):
        for source in ("pure", "pure // no function", "pure struct Bad {}", "pure pure fn f() {}"):
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, "expected fn after pure"):
                sections(source)


class PureLspTests(LspSession):
    def test_contract_reference_resolves_to_the_function_name(self):
        self.start(native=COMPILER.is_file())
        signature = "pure fn sorted(xs: vec) -> bool"
        self.open(signature + """ {
    return forall(i in 1..len(xs), xs[i - 1] <= xs[i]);
}
fn check(xs: vec)
    requires sorted(xs);
{
    let ok = sorted(xs);
}""")
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        symbol, check = self.feature("documentSymbol")
        self.assertEqual((symbol["kind"], symbol["detail"]), (12, signature))
        self.assertEqual(symbol["range"]["start"], pos(0, 0))
        self.assertEqual(symbol["selectionRange"], span(0, 8, 14))
        self.assertEqual(check["detail"], "fn check(xs: vec) -> void")
        call = pos(4, 14)
        self.assertEqual(self.feature("hover", call)["contents"]["value"], signature)
        self.assertEqual(self.feature("definition", call)["range"], symbol["selectionRange"])
        completions = {c["label"]: c for c in self.feature("completion", pos(0, 0))}
        self.assertEqual(completions["pure"]["kind"], 14)
        self.assertEqual(completions["sorted"]["detail"], signature)
        self.assertIsNone(self.feature("prepareRename", pos(0, 1)))
        self.feature("rename", call, newName="pure", error=-32602)
        self.assertEqual(self.feature("hover", pos(6, 8))["contents"]["value"], "let ok: bool")
        self.stop()

    def test_unsaved_generic_helper_in_a_quantifier_and_contract(self):
        app, lib = self.package_with_library()
        main, dep = app / "src/main.gd", lib / "src/lib.gd"
        main.write_text("")
        dep.write_text("fn order::le[T](a: T, b: T) -> bool { return a <= b; }")
        self.uri = main.as_uri()
        self.start(native=COMPILER.is_file())
        self.open("pure " + dep.read_text(), dep.as_uri())
        predicate = "    return forall(i in 1..len(xs), order::le[i64](xs[i - 1], xs[i]));"
        self.open("pure fn sorted(xs: vec) -> bool {\n" + predicate + """
}
fn check(x: i64)
    requires order::le[i64](0, x);
{} // order::le
""")
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        call = pos(1, predicate.index("le["))
        signature = "pure fn order::le[i64](a: i64, b: i64) -> bool"
        self.assertEqual(self.feature("hover", call)["contents"]["value"], signature)
        hint = self.feature("signatureHelp", pos(1, predicate.rindex("xs")))
        self.assertEqual(hint["signatures"][0]["label"], signature)
        self.assertEqual(hint["activeParameter"], 1)
        self.assertEqual(self.feature("definition", call), {"uri": dep.as_uri(), "range": span(0, 8, 17)})
        edits = self.feature("rename", call, newName="order::before")["changes"]
        self.assertEqual([e["range"] for e in edits[dep.as_uri()]], [span(0, 8, 17)])
        self.assertEqual([e["range"]["start"]["line"] for e in edits[self.uri]], [1, 4])
        self.stop()
