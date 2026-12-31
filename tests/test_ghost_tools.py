"""Proof-only statements in formatting, editor scopes and typed diagnostics."""

import unittest

from gordan.fmt import format_source

if __package__:
    from .test_lsp import COMPILER, LspSession, pos, span
    from .test_lsp_imports import apply_edits, at
else:
    from test_lsp import COMPILER, LspSession, pos, span
    from test_lsp_imports import apply_edits, at


class GhostSourceTests(unittest.TestCase):
    def test_statements_do_not_indent_the_rest_of_the_block_as_a_contract(self):
        source = """fn f(n:i64)ghost requires n>=0;{ghost let prev:i64=n;// capture
if n>0{ghost // retained
let delta=prev-n;ghost assert(delta==0);}while false ghost invariant prev==n;decreases n;
{ghost assert(prev>=0);}return;}fn end(){}"""
        formatted = format_source(source)
        self.assertEqual(formatted, """fn f(n: i64)
    ghost requires n >= 0;
{
    ghost let prev: i64 = n;  // capture
    if n > 0 {
        ghost  // retained
        let delta = prev - n;
        ghost assert(delta == 0);
    }
    while false
        ghost invariant prev == n;
        decreases n;
    {
        ghost assert(prev >= 0);
    }
    return;
}

fn end() {}
""")
        self.assertEqual(format_source(formatted), formatted)


class GhostLspTests(LspSession):
    def completions(self, point):
        return {c["label"]: c for c in self.feature("completion", point)}

    def test_rename_follows_proof_reads_without_crossing_blocks(self):
        source = """const bound: i64 = 9;
fn f(xs: vec, n: i64) modifies xs; {
    if n > 0 {
        ghost let bound = len(old(xs));
        ghost let ok: bool = if n > 0 { n <= bound } else { true };
        for i in 0..n
            ghost invariant i <= bound;
            invariant i <= n;
            decreases n - i;
        {
            ghost assert(ok && forall(k in 0..i, k < bound));
        }
        assert(n > 0);
    } else {
        let bound = n;
        assert(bound <= 0);
    }
    assert(bound == 9);
}"""
        self.start(native=COMPILER.is_file())
        self.open(source)
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        use = at(source, 10, "bound")
        self.assertEqual(self.feature("definition", use)["range"]["start"], at(source, 3, "bound"))
        self.assertEqual(self.feature("hover", use)["contents"]["value"], "ghost let bound: i64")
        self.assertEqual(self.feature("hover", at(source, 10, "ok"))["contents"]["value"], "ghost let ok: bool")
        for name in ("n", "i", "ok", "k"):
            self.feature("rename", use, newName=name, error=-32602)
        edits = self.feature("rename", use, newName="size")["changes"][self.uri]
        expected = source.splitlines(keepends=True)
        for line in (3, 4, 6, 10):
            expected[line] = expected[line].replace("bound", "size")
        self.assertEqual(apply_edits(source, edits), "".join(expected))
        for line in (4, 6, 10):
            self.assertIn("bound", self.completions(at(source, line, "bound")))
        for line, text in ((7, "n;"), (8, "n -"), (12, "n >")):
            self.assertNotIn("bound", self.completions(at(source, line, text)))
        global_use = self.feature("definition", at(source, 17, "bound"))
        self.assertEqual(global_use["range"]["start"], at(source, 0, "bound"))
        invalid = source.replace("assert(n > 0)", "assert(bound > 0)")
        self.change(2, {"text": invalid})
        self.assertIsNone(self.feature("definition", at(invalid, 12, "bound")))
        self.stop()

    def test_completion_while_typing_nested_expressions_and_statements(self):
        self.start()
        prefix = "pure fn id(x: i64) -> i64 { return x; } fn f(n: i64) { ghost let saved = n; "
        self.open(prefix)
        version = 1

        def after(tail):
            nonlocal version
            version += 1
            self.change(version, {"text": prefix + tail})
            return self.completions(pos(0, len(prefix + tail)))

        self.assertEqual(set(after("ghost ")), {"let", "assert"})
        self.assertEqual(set(after("while true ghost ")), {"invariant"})
        types = after("ghost let copy: ")
        self.assertIn("i64", types)
        self.assertNotIn("vec", types)
        for tail in ("ghost let copy = ", "ghost let copy: i64 = if n > 0 { n } else { ",
                     "while true ghost invariant ", "ghost assert(forall(i in 0..n, "):
            with self.subTest(tail=tail):
                items = after(tail)
                self.assertEqual(items["saved"]["detail"], "ghost let saved: i64")
                self.assertIn("id", items)
                self.assertTrue({"copy", "f", "print"}.isdisjoint(items))
        for tail, signature in (("ghost assert(", "ghost assert(condition: bool)"),
                                ("assert(", "assert(condition: bool) -> void")):
            after(tail)
            cursor = pos(0, len(prefix + tail))
            keyword = pos(0, len(prefix) + tail.index("assert"))
            self.assertEqual(self.feature("signatureHelp", cursor)["signatures"][0]["label"], signature)
            self.assertEqual(self.feature("hover", keyword)["contents"]["value"], signature)
        for tail in ("return ", "n = "):
            self.assertNotIn("saved", after(tail))
        self.stop()

    @unittest.skipUnless(COMPILER.is_file(), "native compiler required for lint diagnostics")
    def test_unused_lint_counts_reads_from_each_proof_context(self):
        self.start(initialize=False, native=True)
        self.initialize(initializationOptions={"lint": "unused"})
        self.open("""fn f(n: i64) {
    let original = n;
    ghost let initial = original;
    ghost let limit = initial + 1;
    ghost let ok = n >= 0;
    ghost assert(ok);
    while false ghost invariant n < limit; {
        ghost let unused = n;
    }
}""")
        [warning] = self.diagnostics()["diagnostics"]
        self.assertEqual((warning["code"], warning["range"]), ("unused-binding", span(7, 18, 24)))
        self.stop()
