"""File-scoped imports through stdio, including unsaved packages and rename edits."""

import subprocess

if __package__:
    from .test_lsp import COMPILER, LspSession, pos, span
else:
    from test_lsp import COMPILER, LspSession, pos, span


def at(source, line, text):
    prefix = source.splitlines()[line].split(text, 1)
    assert len(prefix) == 2, (line, text)
    return pos(line, len(prefix[0].encode("utf-16-le")) // 2)


def apply_edits(text, edits):
    lines = [line.encode("utf-16-le") for line in text.splitlines(keepends=True)]
    for edit in reversed(edits):
        start, end = edit["range"]["start"], edit["range"]["end"]
        assert start["line"] == end["line"]
        row = start["line"]
        before = lines[row][:2 * start["character"]]
        after = lines[row][2 * end["character"]:]
        lines[row] = before + edit["newText"].encode("utf-16-le") + after
    return b"".join(lines).decode("utf-16-le")


class ImportTests(LspSession):
    def check_edits(self, files, changes):
        self.assertLessEqual(set(changes), {p.as_uri() for p in files})
        sources = []
        rewritten = {}
        for i, (path, text) in enumerate(files.items()):
            rewritten[path] = apply_edits(text, changes.get(path.as_uri(), []))
            target = self.root / f"rewritten-{i}.gd"
            target.write_text(rewritten[path])
            sources.append(target)
        if COMPILER.is_file():
            check = subprocess.run([COMPILER, "--check", "--lib", *sources], capture_output=True, timeout=10)
            self.assertEqual(check.returncode, 0, check.stderr.decode())
        return rewritten

    def test_types_from_different_files_survive_substitution_and_unsaved_edits(self):
        app, lib = self.package_with_library()
        main, dep = app / "src/main.gd", lib / "src/lib.gd"
        bridge = app / "src/bridge.gd"
        main.write_text("")
        dep.write_text("""struct model::pkg::Box[T] { slot: T }
enum model::Maybe[T] { model::Some(T), model::None }
const values::LIMIT: i64 = 4;
var values::counter: i64 = 0;""")
        bridge.write_text("""use model::pkg::Box as Row;
fn api::keep[T](value: Row[T]) -> Row[T] { return value; }""")
        self.uri = main.as_uri()
        self.start(native=COMPILER.is_file())
        source = """// A file-local vocabulary
use model::pkg::Box;
use model::Maybe;
use model::Some as Yes;
use model::None as No;
use api::keep as keepBox;
use values::LIMIT as limit;
use values::counter;
fn show(v: Maybe[Box[i64]]) -> i64 {
    match v {
        Yes(p) => { let item = keepBox(p); return item.slot; }
        No => { return limit; }
    }
}
fn main() {
    let b = Box(limit);
    let v = Yes[Box[i64]](keepBox[i64](b));
    counter = show(v);
    println(counter);
}"""
        self.open(source)
        self.assertEqual(self.diagnostics()["diagnostics"], [])

        def hover(line, word):
            return self.feature("hover", at(source, line, word))["contents"]["value"]

        def items(line, word):
            return {item["label"]: item for item in self.feature("completion", at(source, line, word))}

        box = "model::pkg::Box[i64]"
        self.assertEqual(hover(8, "Box"), f"struct {box}(slot: i64)")
        self.assertEqual(hover(10, "Yes"), f"model::Some({box}) -> model::Maybe[{box}]")
        self.assertEqual(hover(10, "keepBox"), f"fn api::keep[i64](value: {box}) -> {box}")
        self.assertEqual(hover(11, "limit"), "const values::LIMIT: i64")
        self.assertEqual(hover(17, "counter"), "var values::counter: i64")
        self.assertEqual(set(items(11, "No")), {"No", "model::None"})
        types = items(16, "Box[i64]")
        self.assertEqual((types["Box"]["kind"], types["Maybe"]["kind"]), (22, 13))
        self.assertTrue({"keepBox", "Yes", "limit", "Row"}.isdisjoint(types))
        calls = items(15, "Box")
        self.assertEqual((calls["keepBox"]["kind"], calls["Yes"]["kind"], calls["limit"]["kind"]), (3, 20, 21))
        self.assertNotIn("Row", calls)
        field = at(source, 10, "slot")
        self.assertEqual(items(10, "slot")["slot"]["detail"], "slot: i64")
        self.assertEqual(self.feature("definition", field)["uri"], dep.as_uri())
        self.assertEqual(self.feature("definition", at(source, 10, "keepBox"))["uri"], bridge.as_uri())
        self.assertEqual(self.feature("definition", at(source, 10, "Yes"))["range"], span(1, 23, 34))
        signature = self.feature("signatureHelp", at(source, 16, "(b)"))
        self.assertEqual(signature["signatures"][0]["label"], f"model::Some[{box}]({box}) -> model::Maybe[{box}]")
        hints = self.feature("inlayHint", range={"start": pos(0, 0), "end": pos(100, 0)})
        self.assertEqual([h["label"] for h in hints], [f": {box}"] * 3 + [f": model::Maybe[{box}]"])
        changes = self.feature("rename", field, newName="limit")["changes"]
        updated = self.check_edits({main: source, dep: dep.read_text(), bridge: bridge.read_text()}, changes)
        self.assertEqual(updated[main], source.replace(".slot", ".limit"))
        self.open(dep.read_text().replace("slot", "entry"), dep.as_uri())
        self.assertIsNone(self.feature("definition", field))
        self.assertEqual(set(items(10, "slot")), {"entry"})
        self.change(2, {"text": source.replace(".slot", ".entry")})
        self.assertEqual(self.feature("hover", field)["contents"]["value"], "entry: i64")
        self.stop()
        self.assertEqual(main.read_text(), "")
        self.assertIn("slot", dep.read_text())

    def test_contextual_keywords_keep_declarations_and_uses_separate(self):
        self.start(initialize=False, native=COMPILER.is_file())
        legend = self.initialize()["capabilities"]["semanticTokensProvider"]["legend"]
        source = """use // keep the target on the next line
    ops::go // as
    as cap;
fn ops::go() {}
fn use() { as(); cap(); }
fn as() { cap(); }"""
        self.open(source)
        self.assertEqual(self.diagnostics()["diagnostics"], [])

        def role(line, word):
            col = at(source, line, word)["character"]
            data = self.feature("semanticTokens/range", range=span(line, col, col + 1))["data"]
            self.assertEqual(len(data), 5)
            return legend["tokenTypes"][data[3]], [m for bit, m in enumerate(legend["tokenModifiers"])
                                                   if data[4] & (1 << bit)]

        for line, word in [(0, "use"), (2, "as")]:
            self.assertEqual(role(line, word), ("keyword", []))
            self.assertIsNone(self.feature("definition", at(source, line, word)))
            self.assertIsNone(self.feature("prepareRename", at(source, line, word)))
        self.assertEqual(role(1, "ops"), ("namespace", []))
        self.assertEqual(role(1, "go"), ("function", []))
        self.assertEqual(role(2, "cap"), ("function", ["declaration"]))
        self.assertEqual(role(4, "use"), ("function", ["declaration"]))
        self.assertEqual(role(4, "as"), ("function", []))
        self.assertEqual(role(4, "cap"), ("function", []))
        edits = self.feature("rename", at(source, 4, "as"), newName="call")["changes"][self.uri]
        self.assertEqual(apply_edits(source, edits), source.replace("as()", "call()"))
        self.assertEqual(self.feature("references", pos(4, 3)), [{"uri": self.uri, "range": span(4, 3, 6)}])
        source = """use ops::use;
use ops::go as as;
fn ops::use() {}
fn ops::go() {}
fn run() { use(); as(); }"""
        self.change(2, {"text": source})
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        for word, line in [("use", 2), ("as", 3)]:
            target = self.feature("definition", at(source, 4, word))
            self.assertEqual(target["range"]["start"], pos(line, 3))
            edits = self.feature("rename", at(source, 4, word), newName="call")["changes"][self.uri]
            expected = source.replace(f" {word}();", " call();")
            if word == "use":
                expected = expected.replace("use ops::use;", "use ops::use as call;")
            else:
                expected = expected.replace("as as;", "as call;")
            self.assertEqual(apply_edits(source, edits), expected)
        self.stop()

    def test_cross_package_references_calls_and_rename_follow_each_files_imports(self):
        app, lib = self.package_with_library()
        main, dep = app / "src/main.gd", lib / "src/lib.gd"
        side, extra, test = app / "src/side.gd", app / "src/new.gd", app / "tests/check.gd"
        test.parent.mkdir()
        main.write_text("fn main() {}")
        dep.write_text("""fn lib::run[T](x: T) -> T { return x; }
fn lib::other[T](x: T) -> T { return x; }""")
        side.write_text("use lib::other as work; fn side() { work(4); }")
        test.write_text("use lib::run; fn test_run() { assert(run(5) == 5); }")
        source = """use lib::run // 🪐
    as work;
fn main() { print("🪐"); work(1); lib::run(2); }"""
        new = "use lib::run // original name\n; fn extra() { run[i64](3); }"
        self.uri = main.as_uri()
        self.start(initialize=False, native=COMPILER.is_file())
        self.initialize(rootUri=app.as_uri())
        self.open(new, extra.as_uri())
        self.open(source)
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        self.open(dep.read_text(), dep.as_uri())
        alias = at(source, 2, "work")
        target = {"uri": dep.as_uri(), "range": span(0, 3, 11)}
        for point in [pos(0, 6), pos(1, 8), alias]:
            self.assertEqual(self.feature("definition", point), target)
        refs = self.feature("references", alias)
        self.assertEqual(self.feature("references", pos(0, 3), uri=dep.as_uri()), refs)
        self.assertCountEqual([r["uri"] for r in refs],
                              [dep.as_uri()] + [self.uri] * 4 + [extra.as_uri(), test.as_uri()] * 2)
        uses = self.feature("references", alias, context={"includeDeclaration": False})
        self.assertEqual([r for r in refs if r not in uses], [
            {"uri": self.uri, "range": span(1, 7, 11)}, target,
        ])
        callee, = self.feature("prepareCallHierarchy", alias)
        caller, = self.feature("prepareCallHierarchy", at(source, 2, "main"))
        self.assertEqual(callee["name"], "lib::run")
        self.assertEqual(self.feature("prepareCallHierarchy", pos(1, 8)), [callee])
        ranges = [span(2, 25, 29), span(2, 34, 42)]
        self.assertEqual(self.call("callHierarchy/outgoingCalls", {"item": caller}),
                         [{"to": callee, "fromRanges": ranges}])
        incoming = self.call("callHierarchy/incomingCalls", {"item": callee})
        self.assertCountEqual([c["from"]["name"] for c in incoming], ["main", "test_run", "extra"])
        self.assertIn({"from": caller, "fromRanges": ranges}, incoming)
        self.assertEqual(self.feature("prepareRename", alias)["placeholder"], "work")
        local = self.feature("rename", pos(1, 7), newName="go")["changes"]
        self.assertEqual(set(local), {self.uri})
        self.assertEqual(apply_edits(source, local[self.uri]), source.replace("work", "go"))
        origin = self.feature("rename", pos(0, 6), newName="api::do")["changes"]
        self.assertEqual(origin, self.feature("rename", pos(0, 3), uri=dep.as_uri(), newName="api::do")["changes"])
        self.assertEqual(set(origin), {p.as_uri() for p in (main, extra, test, dep)})
        updated = self.check_edits({main: source, extra: new, side: side.read_text(),
                                    dep: dep.read_text(), test: test.read_text()}, origin)
        self.assertEqual(updated[main], source.replace("lib::run", "api::do"))
        self.assertEqual(updated[extra], new.replace("lib::run", "api::do as run"))
        self.assertEqual(updated[test], test.read_text().replace("lib::run", "api::do as run"))
        self.feature("rename", pos(0, 3), uri=dep.as_uri(), newName="execute", error=-32602)
        self.change(2, {"range": span(0, 4, 12), "text": "lib::other"})
        self.assertEqual(self.feature("definition", alias)["range"]["start"], pos(1, 3))
        outgoing = self.call("callHierarchy/outgoingCalls", {"item": caller})
        self.assertEqual([c["to"]["name"] for c in outgoing], ["lib::run", "lib::other"])
        incoming = self.call("callHierarchy/incomingCalls", {"item": callee})
        self.assertIn({"from": caller, "fromRanges": ranges[1:]}, incoming)
        self.stop()
        self.assertFalse(extra.exists())
        self.assertEqual(main.read_text(), "fn main() {}")

    def test_vendored_target_is_read_only_but_local_type_alias_can_change(self):
        main = self.root / "src/main.gd"
        dep = self.root / "vendor/lib/src/lib.gd"
        for path in [main, dep]:
            path.parent.mkdir(parents=True)
        (self.root / "gordan.toml").write_text(
            '[package]\nname = "app"\nversion = "0.1.0"\n[dependencies]\nlib = { path = "vendor/lib" }\n')
        (dep.parents[1] / "gordan.toml").write_text('[package]\nname = "lib"\nversion = "0.1.0"\n')
        dep.write_text("struct lib::Box[T] { value: T }")
        source = """use lib::Box as Item;
fn get(v: Item[i64]) -> i64 { return v.value; }
fn main() { println(get(Item(42))); }"""
        main.write_text(source)
        self.uri = main.as_uri()
        self.start(native=COMPILER.is_file())
        self.open(source)
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        target, local = at(source, 0, "Box"), at(source, 1, "Item")
        self.assertIsNone(self.feature("prepareRename", target))
        self.feature("rename", target, newName="lib::Data", error=-32602)
        self.assertEqual(self.feature("prepareRename", local)["placeholder"], "Item")
        changes = self.feature("rename", local, newName="Data")["changes"]
        self.assertEqual(set(changes), {self.uri})
        updated = self.check_edits({main: source, dep: dep.read_text()}, changes)
        self.assertEqual(updated[main], source.replace("Item", "Data"))
        self.stop()

    def test_alias_edits_preserve_fields_other_aliases_and_comments_and_reject_capture(self):
        source = """use calc::run // run
    ;
use calc::run as also;
use data::Some;
struct S { run: i64 }
enum Choice { data::Some(i64) }
fn calc::run(n: i64) -> i64 { return n; }
fn f[T](obj: S, param: T) {
    let local = run(obj.run);
    match Some(local) { Some(v) => { println(also(v)); } }
    print("run"); calc::run(local);
}"""
        self.start(native=COMPILER.is_file())
        self.open(source)
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        point = at(source, 8, "run")
        rename = self.feature("rename", point, newName="take")["changes"]
        expected = source.replace("calc::run //", "calc::run as take //").replace("= run(", "= take(")
        self.assertEqual(self.check_edits({self.file: source}, rename)[self.file], expected)
        rename = self.feature("rename", at(source, 9, "Some(v)"), newName="Present")["changes"]
        expected = source.replace("data::Some;", "data::Some as Present;").replace(" Some(", " Present(")
        self.assertEqual(self.check_edits({self.file: source}, rename)[self.file], expected)
        rename = self.feature("rename", point, newName="use")["changes"]
        self.check_edits({self.file: source}, rename)
        for bad in ("local", "param", "obj", "T", "v", "S", "Some", "also", "fn", "print", "a::b"):
            with self.subTest(name=bad):
                self.feature("rename", point, newName=bad, error=-32602)
        for line, word in [(7, "T"), (7, "param"), (8, "local"), (9, "v)"), (7, "f[")]:
            with self.subTest(word=word):
                self.feature("rename", at(source, line, word), newName="run", error=-32602)
        self.stop()

    def test_import_conflicts_in_unopened_caller_or_suite_block_edits(self):
        app, lib = self.package_with_library()
        main, dep = app / "src/main.gd", lib / "src/lib.gd"
        dep.write_text("use lib::go as call; fn lib::go() {} fn bridge() { call(); }")
        main.write_text("use lib::go as execute; fn main() { bridge(); execute(); }")
        suite = app / "tests/check.gd"
        suite.parent.mkdir()
        suite.write_text("fn test_go() { execute2(); } fn execute2() {}")
        self.uri = dep.as_uri()
        self.start(initialize=False, native=COMPILER.is_file())
        self.initialize(rootUri=app.as_uri())
        self.open(dep.read_text())
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        point = at(dep.read_text(), 0, "call")
        bridge = at(dep.read_text(), 0, "bridge")
        self.feature("rename", bridge, newName="execute", error=-32602)
        self.feature("rename", point, newName="execute2", error=-32602)
        local = self.feature("rename", point, newName="execute")["changes"]
        self.assertEqual(set(local), {dep.as_uri()})
        self.check_edits({dep: dep.read_text(), main: main.read_text(), suite: suite.read_text()}, local)
        self.stop()

    def test_incomplete_import_retains_previous_aliases_and_rejects_unsafe_edits(self):
        self.start()
        source = """use math::double as twice;
use math::ops::
fn math::double(x: i64) -> i64 { return x + x; }
fn math::ops::next() {}
fn main() { twice(1); }"""
        self.open(source)
        point = at(source, 4, "twice")
        self.assertEqual(self.feature("definition", point)["range"]["start"], pos(2, 3))
        completion, = self.feature("completion", pos(1, 15))
        self.assertEqual(completion["textEdit"], {"range": span(1, 15, 15), "newText": "next"})
        targets = self.feature("completion", pos(1, 4))
        self.assertEqual({item["label"] for item in targets}, {"math::double", "math::ops::next"})
        for version, line in enumerate(("use math::ops::", "use math::ops::next as twice;",
                                        "use math::ops::unknown;", "fn twice() {}"), 2):
            with self.subTest(line=line):
                self.change(version, {"text": source.replace("use math::ops::", line)})
                self.feature("rename", pos(2, 5), newName="other::twice", error=-32602)
                if "twice" in line:
                    self.assertIsNone(self.feature("prepareRename", point))
        self.change(6, {"text": "fn first() {}\n" + source.replace("use math::ops::", "")})
        self.assertIsNone(self.feature("definition", pos(5, point["character"])))
        self.feature("rename", pos(3, 4), newName="math::plus", error=-32602)
        self.stop()
