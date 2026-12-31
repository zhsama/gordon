"""Bounded folds in source formatting, editor buffers and typed lint diagnostics."""

import unittest

from gordon.fmt import format_source

if __package__:
    from .test_lsp import COMPILER, LspSession, pos, span
    from .test_lsp_imports import apply_edits, at
else:
    from test_lsp import COMPILER, LspSession, pos, span
    from test_lsp_imports import apply_edits, at


class FoldSourceTests(unittest.TestCase):
    def test_format_range_seed_and_step_in_contracts_and_bodies(self):
        source = """pure fn sum(n:i64)->i64{return fold_left (i in -2 .. n,acc=-1,acc+i);}
fn calc(n:i64)->i64 ghost ensures result==fold_left(k in -2..n,s=-1,s+k);{return fold_left(k in -2..n,// keep
s=-1,s+k);}"""
        formatted = format_source(source)
        self.assertEqual(formatted, """pure fn sum(n: i64) -> i64 {
    return fold_left(i in -2..n, acc = -1, acc + i);
}

fn calc(n: i64) -> i64
    ghost ensures result == fold_left(k in -2..n, s = -1, s + k);
{
    return fold_left(
        k in -2..n,  // keep
        s = -1,
        s + k
    );
}
""")
        self.assertEqual(format_source(formatted), formatted)


class FoldLspTests(LspSession):
    def test_scalar_seeds_set_the_accumulator_and_result_but_not_the_index(self):
        self.start(native=COMPILER.is_file())
        source = """fn f(n: i64) {
    let x = fold_left(i in 0..n, s = 0u64, s + u64(i));
    let y = fold_left(i in 0..n, s = 1.5, s * to_f64(i + 1));
    let z = fold_left(i in 0..n, s = true, s != (i == 3));
    let w = fold_left(i in 0..n, s = 0, s + i);
}"""
        self.open(source)
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        for line, kind in enumerate(("u64", "f64", "bool", "i64"), 1):
            hints = self.feature("inlayHint", range=span(line, 0, len(source.splitlines()[line])))
            self.assertEqual([h["label"] for h in hints], [f": {kind}", ": i64", f": {kind}"])
            keyword = at(source, line, "fold_left")
            label = f"fold_left(i in low..high, acc = seed, expression) -> {kind}"
            self.assertEqual(self.feature("hover", keyword)["contents"]["value"], label)
            calls = self.feature("completion", keyword)
            self.assertEqual([c["detail"] for c in calls if c["label"] == "fold_left"], [label])
            step = pos(line, source.splitlines()[line].rindex(", ") + 2)
            self.assertEqual(self.feature("hover", step)["contents"]["value"], f"s: {kind}")
            self.assertEqual(self.feature("signatureHelp", step)["signatures"][0]["label"], label)
        self.stop()

    def test_generic_seed_uses_result_context_and_step_uses_seed(self):
        self.start(native=COMPILER.is_file())
        source = """pure fn zero[T]() -> T { return 0u64; }
pure fn fraction[T]() -> T { return 1.5; }
pure fn flag[T]() -> T { return true; }
pure fn total(n: i64) -> u64 { return fold_left(i in 0..n, s = zero(), s + u64(i)); }
fn demo(n: i64) {
    let f: f64 = fold_left(i in 0..n, v = fraction(), fraction());
    let b = fold_left(i in 0..n, s = zero(), zero()) == 1u64;
    let x = checked_add(fold_left(i in 0..n, z = zero(), z + u64(i)), 0u64);
    let odd = !fold_left(i in 0..n, s = flag(), !s);
    let nested = i64(fold_left(i in 0..n,
        s = fold_left(j in 0..n, a = zero(), a),
        fold_left(k in 0..n, v = zero(), v)));
    let step = fold_left(i in 0..n, u = 0u64, zero());
}"""
        self.open(source)
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        for line, name, kind in ((3, "zero", "u64"), (5, "fraction", "f64"), (6, "zero", "u64"),
                                 (7, "zero", "u64"), (8, "flag", "bool"), (10, "zero", "u64"),
                                 (11, "zero", "u64"), (12, "zero", "u64")):
            hover = self.feature("hover", at(source, line, name))
            self.assertEqual(hover["contents"]["value"], f"pure fn {name}[{kind}]() -> {kind}")
        hints = self.feature("inlayHint", range={"start": pos(6, 0), "end": pos(13, 0)})
        results = [at(source, line, " =") for line in (6, 7, 8, 9, 12)]
        self.assertEqual([h["label"] for h in hints if h["position"] in results],
                         [": bool", ": u64", ": bool", ": i64", ": u64"])
        self.stop()

    def test_unsupported_missing_and_circular_contexts_do_not_supply_a_seed_type(self):
        self.start()
        source = """pure fn make[T]() -> T { return 1u64; }
fn demo() {
    let step = fold_left(i in 0..1, s = make(), 1u64);
    let text: str = fold_left(i in 0..1, s = make(), s);
    let pair = fold_left(i in 0..1, s = make(), s) == fold_left(j in 0..1, t = make(), t);
    let partial = fold_left(i in 0..1, s = make(), """
        self.open(source)
        hints = self.feature("inlayHint", range={"start": pos(2, 0), "end": pos(6, 0)})
        self.assertEqual([h["label"] for h in hints], [": i64"] * 5)
        for line in (2, 3, 4, 5):
            hover = self.feature("hover", at(source, line, "make"))
            self.assertEqual(hover["contents"]["value"], "pure fn make[T]() -> T")
        self.stop()

    def test_nested_seed_and_step_have_independent_binding_scopes(self):
        self.start(native=COMPILER.is_file())
        source = """const a: u64 = 5u64;
fn nested(n: i64) {
    let v = fold_left(i in 0..n,
        a = fold_left(i in 0..n, a = a, a + u64(i)),
        if fold_left(j in i..n, ok = a != 0u64, ok && j >= i) { a + 1u64 } else { a });
}"""
        self.open(source)
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        for line, name, target, declaration in ((3, "a, a", 0, "a:"), (3, "a +", 3, "a = a"),
                                                (4, "a !=", 3, "a = fold"), (4, "i..", 2, "i in")):
            definition = self.feature("definition", at(source, line, name))
            self.assertEqual(definition["range"]["start"], at(source, target, declaration))
        self.assertEqual(self.feature("hover", at(source, 4, "ok &&"))["contents"]["value"], "ok: bool")
        edits = self.feature("rename", at(source, 4, "a !="), newName="sum")["changes"][self.uri]
        expected = source.replace("a = fold", "sum = fold").replace("a !=", "sum !=")
        expected = expected.replace("a + 1u64", "sum + 1u64").replace("{ a }", "{ sum }")
        self.assertEqual(apply_edits(source, edits), expected)
        self.stop()

    def test_bounds_seed_and_following_code_resolve_to_globals(self):
        self.start(native=COMPILER.is_file())
        source = """const i: i64 = 1;
const acc: i64 = 4;
pure fn add(a: i64, b: i64) -> i64 { return a + b; }
fn f() {
    let x = fold_left(i in i..acc, acc = add(i, acc), acc + i);
    println(x + acc + i);
}"""
        self.open(source)
        line, after = source.splitlines()[4:6]
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        for name, start, use, outer, references in (
            ("i", line.index("i in"), line.rindex("i"), span(0, 6, 7), [line.index("i.."), line.index("i,")]),
            ("acc", line.index("acc ="), line.rindex("acc"), span(1, 6, 9), [line.index("acc"), line.index("acc)")]),
        ):
            for offset in references:
                self.assertEqual(self.feature("definition", pos(4, offset))["range"], outer)
            self.assertEqual(self.feature("definition", pos(5, after.rindex(name)))["range"], outer)
            declaration = span(4, start, start + len(name))
            point = pos(4, use)
            self.assertEqual(self.feature("definition", point)["range"], declaration)
            self.assertEqual(self.feature("hover", point)["contents"]["value"], f"{name}: i64")
            edits = self.feature("rename", point, newName="fresh")["changes"][self.uri]
            self.assertEqual([e["range"] for e in edits], [declaration, span(4, use, use + len(name))])
        self.assertEqual(self.feature("hover", pos(4, 8))["contents"]["value"], "let x: i64")
        self.stop()

    def test_nested_folds_capture_only_visible_names(self):
        self.start(native=COMPILER.is_file())
        source = """pure fn sum(n: i64) -> i64 { return fold_left(i in 0..n, a = 0, a + i); }
fn f(n: i64) -> i64
    ensures result == fold_left(i in 0..n, a = 0, a + i);
    ghost ensures result == fold_left(i in 0..n, a = 0, a + i);
{
    let x = fold_left(i in 0..n, a = 0, fold_left(j in i..i + 1, b = a, b + j));
    return x;
}"""
        self.open(source)
        line = source.splitlines()[5]
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        hints = self.feature("inlayHint", range={"start": pos(0, 0), "end": pos(7, 0)})
        self.assertEqual([h["position"]["line"] for h in hints], [0, 0, 2, 2, 3, 3, 5, 5, 5, 5, 5])
        self.assertTrue(all(h["label"] == ": i64" for h in hints))
        seed = pos(5, line.index("a, b"))
        refs = self.feature("references", seed, context={"includeDeclaration": False})
        self.assertEqual([r["range"]["start"] for r in refs], [seed])
        self.assertEqual(self.feature("definition", seed)["range"]["start"], pos(5, line.index("a =")))
        for bad in ("i", "n", "j", "b", "fold_left"):
            self.feature("rename", seed, newName=bad, error=-32602)
        self.stop()

    def test_fold_in_a_bound_can_reuse_both_names(self):
        self.start(native=COMPILER.is_file())
        line = "    let total = fold_left(i in fold_left(i in 0..1, a = 0, a + i)..n, a = 0, a + i);"
        self.open("fn f(n: i64) {\n" + line + "\n    println(total);\n}")
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        hints = self.feature("inlayHint", range=span(1, 0, len(line)))
        columns = [h["position"]["character"] for h in hints]
        self.assertEqual(columns, [line.index("total") + 5, line.index("i in") + 1, line.rindex("i in") + 1,
                                   line.index("a =") + 1, line.rindex("a =") + 1])
        for name, declaration in (("a", line.rindex("a =")), ("i", line.index("i in"))):
            use = line.rindex(name)
            edits = self.feature("rename", pos(1, use), newName="fresh")["changes"][self.uri]
            self.assertEqual([e["range"]["start"] for e in edits], [pos(1, declaration), pos(1, use)])
        self.stop()

    def test_completion_and_signature_while_typing_a_nested_seed(self):
        self.start()
        start = "fn f(n: i64) { let x = fold_left(i in 0..n, acc = add(n, "
        self.open(start)
        names = {"i", "acc"}
        items = {c["label"]: c for c in self.feature("completion", pos(0, len(start)))}
        self.assertFalse(names.intersection(items))
        keyword = pos(0, start.index("fold_left"))
        self.assertEqual(items["fold_left"]["kind"], 14)
        self.assertIsNone(self.feature("prepareRename", keyword))
        signature = self.feature("hover", keyword)["contents"]["value"]
        self.assertEqual(signature, "fold_left(i in low..high, acc = seed, expression) -> i64|u64|f64|bool")
        step = start + "1), "
        self.change(2, {"text": step})
        cursor = pos(0, len(step))
        items = {c["label"]: c for c in self.feature("completion", cursor)}
        self.assertEqual([items[name]["detail"] for name in ("i", "acc")], ["i: i64", "acc"])
        hint = self.feature("signatureHelp", cursor)
        self.assertEqual(hint["signatures"][0]["label"], signature)
        self.assertEqual(hint["activeParameter"], 2)
        step = step.replace("add(n, 1)", "u64(n)")
        self.change(3, {"text": step})
        items = {c["label"]: c for c in self.feature("completion", pos(0, len(step)))}
        self.assertEqual(items["acc"]["detail"], "acc: u64")
        self.change(4, {"text": step + "acc + u64(i);\n    println("})
        self.assertFalse(names.intersection(c["label"] for c in self.feature("completion", pos(1, 12))))
        self.stop()

    def test_result_hints_require_signed_bounds_and_matching_scalar_types(self):
        self.start()
        self.open("""fn f() {
    let x = fold_left(i in false..4, a = 0, i);
    let y = fold_left(i in 0..1.0, a = 0, i);
    let z = fold_left(i in 0..4, a = true, i);
    let p = fold_left(i in 0..4, a = 0, a == i);
    let q = fold_left(i in 0..4, a = i, a);
    let r = fold_left(i in 0..4, a = 0, a + count_if(j in 0..i, j < i)) > 0;
    let s = fold_left(i in 0u64..4, a = 0u64, a);
    let t = fold_left(i in 0..4, a = 0u64, i);
    let u = fold_left(i in 0..4, a = "text", a);
    let v = fold_left(i in 0..4, a = vec(1), a);
}""")
        hints = self.feature("inlayHint", range={"start": pos(0, 0), "end": pos(11, 0)})
        self.assertEqual([(h["position"], h["label"]) for h in hints if h["position"]["character"] == 9],
                         [(pos(6, 9), ": bool")])
        self.stop()

    @unittest.skipUnless(COMPILER.is_file(), "native compiler required for duplicate binding diagnostics")
    def test_local_conflicts_point_to_the_offending_binder(self):
        self.start(native=True)
        prefix = 'fn f(n: i64) { print("雪🌱"); let x = fold_left('
        self.open(prefix + "n in 0..3, a = 0, a + n); }")
        for before in ("", "i in 0..3, "):
            if before:
                self.change(2, {"text": prefix + before + "n = 0, n + i); }"})
            [error] = self.diagnostics()["diagnostics"]
            column = len((prefix + before).encode("utf-16-le")) // 2
            self.assertIn("duplicate local binding", error["message"])
            self.assertEqual(error["range"], span(0, column, column + 1))
        self.stop()

    @unittest.skipUnless(COMPILER.is_file(), "native compiler required for lint diagnostics")
    def test_unused_lint_reads_the_bounds_seed_and_step(self):
        self.start(initialize=False, native=True)
        self.initialize(initializationOptions={"lint": "unused"})
        self.open("""fn f() {
    let lo = 2;
    let hi = 4;
    let seed = -1;
    let factor = 3;
    let unused = fold_left(i in lo..hi, acc = seed, acc * factor + i);
}""")
        [warning] = self.diagnostics()["diagnostics"]
        self.assertEqual((warning["code"], warning["range"]), ("unused-binding", span(5, 8, 14)))
        self.stop()
