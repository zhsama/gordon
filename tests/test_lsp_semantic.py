"""Exercise semantic tokens and cross-package name resolution over stdio."""

import os
import subprocess
import sys
from collections import defaultdict

if __package__:
    from .test_lsp import COMPILER, ROOT, LspSession, pos, span
else:
    from test_lsp import COMPILER, ROOT, LspSession, pos, span


class SemanticTokensTests(LspSession):
    def begin(self, *, native=False):
        self.start(initialize=False, native=native)
        provider = self.initialize()["capabilities"]["semanticTokensProvider"]
        self.assertIs(provider["full"], True)
        self.assertIs(provider["range"], True)
        self.legend = provider["legend"]

    def tokens(self, text, selection=None):
        if selection is None:
            response = self.feature("semanticTokens/full")
        else:
            response = self.feature("semanticTokens/range", range=selection)
        data = response["data"]
        self.assertEqual(len(data) % 5, 0)
        lines = [line.encode("utf-16-le") for line in text.splitlines()]
        modifiers = self.legend["tokenModifiers"]
        line = column = end = 0
        result = []
        for i in range(0, len(data), 5):
            delta, start, size, kind, mask = data[i:i + 5]
            self.assertTrue(all(type(n) is int and n >= 0 for n in data[i:i + 5]))
            line += delta
            column = start if delta else column + start
            self.assertGreaterEqual(column, 0 if delta else end)
            self.assertGreater(size, 0)
            end = column + size
            self.assertLessEqual(2 * end, len(lines[line]))
            name = lines[line][2 * column:2 * end].decode("utf-16-le")
            self.assertLess(mask, 1 << len(modifiers))
            flags = sorted(m for bit, m in enumerate(modifiers) if mask & (1 << bit))
            role = ".".join([self.legend["tokenTypes"][kind], *flags])
            result.append((line, column, name, role))
        return result

    def roles(self, text):
        by_name = defaultdict(list)
        for _, _, name, role in self.tokens(text):
            by_name[name].append(role)
        return by_name

    def test_checked_arithmetic_in_contracts_and_nested_calls(self):
        self.begin(native=COMPILER.is_file())
        source = """fn scale(x: i64, bias: i64) -> i64
    requires forall(i in 0..3, mul_fits(x, i));
    requires add_fits(checked_mul(x, 2), bias);
    ensures checked_sub(result, bias) == x * 2;
{
    let value = checked_add(checked_mul(x, 2), bias);
    let ok = sub_fits(value, bias);
    assert(ok);
    return value;
}"""
        self.open(source)
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        lines = source.splitlines()

        def at(line, text):
            return pos(line, lines[line].index(text))

        roles = self.roles(source)
        calls = {item["label"]: item for item in self.feature("completion", at(2, "add_fits"))}
        for line, name, result in ((1, "mul_fits", "bool"), (2, "add_fits", "bool"), (2, "checked_mul", "i64"),
                                   (3, "checked_sub", "i64"), (5, "checked_add", "i64"), (6, "sub_fits", "bool")):
            with self.subTest(name=name):
                signature = f"{name}(a: i64, b: i64) -> {result}"
                self.assertEqual(set(roles[name]), {"function.defaultLibrary"})
                self.assertEqual((calls[name]["kind"], calls[name]["detail"]), (3, signature))
                self.assertEqual(self.feature("hover", at(line, name))["contents"]["value"], signature)
        outer = self.feature("signatureHelp", at(2, "bias"))
        self.assertEqual(outer["activeParameter"], 1)
        self.assertEqual(outer["signatures"][0]["label"], calls["add_fits"]["detail"])
        hints = self.feature("inlayHint", range={"start": pos(5, 0), "end": pos(7, 0)})
        self.assertEqual([h["label"] for h in hints], [": i64", ": bool"])
        self.assertIsNone(self.feature("prepareRename", at(3, "checked_sub")))
        self.feature("rename", at(5, "value"), newName="add_fits", error=-32602)
        self.stop()

    def test_generic_declarations_constructors_fields_and_patterns(self):
        self.begin(native=COMPILER.is_file())
        source = """struct lib::model::Box[T] { value: T }
enum Choice[X] { Present(X), Absent }
fn wrap[T](x: T, xs: vec, T: i64) -> lib::model::Box[T]
    ensures result.value == x;
{
    let n = xs[T];
    return lib::model::Box[T](x);
}
fn consume(c: Choice[lib::model::Box[i64]]) {
    match c {
        Present(p) => { println(p.value); }
        Absent => {}
    }
}
fn main() { consume(Present[lib::model::Box[i64]](wrap[i64](1, vec(1), 0))); }"""
        self.open(source)
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        roles = self.roles(source)
        self.assertEqual(roles["lib"], ["namespace"] * 5)
        self.assertEqual(roles["model"], ["namespace"] * 5)
        self.assertEqual(roles["Box"], ["struct.declaration"] + ["struct"] * 4)
        self.assertEqual(roles["Choice"], ["enum.declaration", "enum"])
        self.assertEqual(roles["Present"], ["enumMember.declaration", "enumMember", "enumMember"])
        self.assertEqual(roles["Absent"], ["enumMember.declaration", "enumMember"])
        self.assertEqual(roles["wrap"], ["function.declaration", "function"])
        self.assertEqual(roles["value"], ["property.declaration.readonly", "property.readonly", "property.readonly"])
        self.assertEqual(roles["p"], ["variable.declaration.readonly", "variable.readonly"])
        self.assertEqual(roles["result"], ["variable.readonly"])
        self.assertEqual(roles["T"], [
            "typeParameter.declaration", "typeParameter", "typeParameter.declaration", "typeParameter",
            "parameter.declaration.readonly", "typeParameter", "parameter.readonly", "typeParameter",
        ])
        self.assertEqual(roles["vec"], ["type.defaultLibrary", "function.defaultLibrary"])
        self.stop()

    def test_readonly_scope_excludes_bounds_seeds_and_following_statements(self):
        self.begin(native=COMPILER.is_file())
        source = """var i: i64 = 0;
var acc: i64 = 0;
const cap: i64 = 3;
fn f(n: i64) {
    let total = fold_left(i in i..n, acc = acc, acc + i);
    var local = total;
    for i in i..cap invariant i >= 0; { local = local + i; }
    assert(forall(k in 0..n, k >= 0));
    println(i + acc + local);
}"""
        self.open(source)
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        roles = self.roles(source)
        self.assertEqual(roles["i"], [
            "variable.declaration", "variable.declaration.readonly", "variable", "variable.readonly",
            "variable.declaration.readonly", "variable", "variable.readonly", "variable.readonly", "variable",
        ])
        self.assertEqual(roles["acc"], ["variable.declaration", "variable.declaration.readonly",
                                        "variable", "variable.readonly", "variable"])
        self.assertEqual(roles["local"], ["variable.declaration"] + ["variable"] * 3)
        for name in ("total", "cap", "k"):
            self.assertEqual(roles[name], ["variable.declaration.readonly", "variable.readonly"])
        self.stop()

    def test_unsaved_dependency_changes_resolution_in_an_unchanged_caller(self):
        app, lib = self.package_with_library()
        main, dep = app / "src/main.gd", lib / "src/lib.gd"
        main.write_text("")
        dep.write_text("fn lib::Box(x: i64) -> i64 { return x; }")
        self.uri = main.as_uri()
        self.begin()
        source = "fn f() { let b = lib::Box(1); println(b.value); }"
        self.open(source)
        roles = self.roles(source)
        self.assertEqual(roles["Box"], ["function"])
        self.assertNotIn("value", roles)
        self.open("struct lib::Box { value: i64 }", dep.as_uri())
        roles = self.roles(source)
        self.assertEqual(roles["Box"], ["struct"])
        self.assertEqual(roles["value"], ["property.readonly"])
        self.change(2, {"text": "struct lib::Box { other: i64 }"}, uri=dep.as_uri())
        self.assertNotIn("value", self.roles(source))
        self.assertEqual(main.read_text(), "")
        self.stop()

    def test_range_intersects_whole_segments_in_utf16_document_coordinates(self):
        self.begin()
        prefix = '    print("雪🌱"); '
        source = ("fn io::ops::emit(x: i64) { println(x); }\r\nfn f() {\r\n"
                  + prefix + "io::ops::emit(1);\r\n}")
        self.open(source)
        start = len(prefix.encode("utf-16-le")) // 2
        call = [(2, start, "io", "namespace"), (2, start + 4, "ops", "namespace"),
                (2, start + 9, "emit", "function")]
        self.assertEqual(self.tokens(source)[-3:], call)
        self.assertEqual(self.tokens(source, span(2, start + 5, start + 10)), call[1:])
        for lo, hi in ((2, 4), (7, 9), (10, 10), (13, 30)):
            self.assertEqual(self.tokens(source, span(2, start + lo, start + hi)), [])
        self.feature("semanticTokens/range", range=span(2, start, start - 1), error=-32602)
        inside_surrogate_pair = prefix.index("🌱") + 1
        self.feature("semanticTokens/range", range=span(2, inside_surrogate_pair, start), error=-32602)
        self.feature("semanticTokens/range", error=-32602)
        self.feature("semanticTokens/full/delta", previousResultId="old", error=-32601)
        self.stop()

    def test_partial_edits_and_literals_leave_lexical_highlighting_intact(self):
        self.begin()
        self.open("")
        self.assertEqual(self.tokens(""), [])
        prefix = 'fn f(x: i64) { print("🌱 f(x)"); '
        source = prefix + """let item = x; // f(item)
    print("unterminated item
    println(item + 'x' + unknown + x"""
        self.change(2, {"text": source})
        roles = self.roles(source)
        self.assertEqual(roles["f"], ["function.declaration"])
        self.assertEqual(roles["x"], ["parameter.declaration.readonly", "parameter.readonly", "parameter.readonly"])
        self.assertEqual(roles["item"], ["variable.declaration.readonly", "variable.readonly"])
        self.assertNotIn("unknown", roles)
        self.assertNotIn("let", roles)
        column = len(prefix.encode("utf-16-le")) // 2
        self.change(3, {"range": span(0, column, column + 3), "text": "var"})
        self.assertEqual(self.roles(source.replace("let", "var"))["item"], ["variable.declaration", "variable"])
        self.stop()


class WorkspaceReferencesTests(LspSession):
    def cli(self, *args, cwd=None):
        result = subprocess.run([sys.executable, ROOT / "tools/cli.py", *args], cwd=cwd or self.root,
                                env={**os.environ, "GORDANC": str(COMPILER)}, capture_output=True,
                                text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def package(self, name, source, *, library=False, **dependencies):
        root = self.root / name
        (root / "src").mkdir(parents=True)
        manifest = f'[package]\nname = "{name}"\nversion = "0.1.0"\n[dependencies]\n'
        for key, path in dependencies.items():
            manifest += f'{key} = {{ path = "{path}" }}\n'
        (root / "gordan.toml").write_text(manifest)
        path = root / ("src/lib.gd" if library else "src/main.gd")
        path.write_text(source)
        return path

    def test_rename_from_library_and_test_reaches_unopened_callers_and_intermediate_suites(self):
        lib = self.package("lib", "fn answer() -> i64 { return 42; }", library=True)
        mid = self.package("mid", "fn value() -> i64 { return answer(); }", library=True, lib="../lib")
        main = 'fn main() { print("🪐"); assert(answer() == 42); }'
        one = self.package("one", main, lib="../lib")
        two = self.package("two", main, mid="../mid")
        self.package("other", "fn answer() {} fn total() {} fn main() { answer(); }")
        self.package("unlisted", main, lib="../lib")
        (self.root / "gordan.toml").write_text('[workspace]\nmembers = ["one", "two", "other", "lib"]\n')
        files = [lib, mid, one, two]
        for source in files.copy():
            for suite, directory in (("test", "tests"), ("bench", "benches")):
                path = source.parents[1] / directory / "use.gd"
                path.parent.mkdir()
                path.write_text(f"fn {suite}_use() {{ assert(answer() == 42); }}")
                files.append(path)

        self.cli("lock", "--workspace")
        locks = {p: p.read_bytes() for p in self.root.rglob("gordan.lock")}
        self.start(initialize=False, native=COMPILER.is_file())
        self.initialize(rootUri=self.root.as_uri())
        self.uri = lib.as_uri()
        self.open(lib.read_text())
        refs = self.feature("references", pos(0, 3), context={"includeDeclaration": False})
        self.assertCountEqual([ref["uri"] for ref in refs], [p.as_uri() for p in files if p != lib])
        edits = self.feature("rename", pos(0, 3), newName="total")["changes"]
        self.assertEqual(set(edits), {p.as_uri() for p in files})
        test = self.root / "two/tests/use.gd"
        self.open(test.read_text(), test.as_uri())
        from_test = self.feature("rename", pos(0, test.read_text().index("answer")), uri=test.as_uri(),
                                 newName="total")
        self.assertEqual(from_test["changes"], edits)
        self.stop()
        self.assertEqual({p: p.read_bytes() for p in self.root.rglob("gordan.lock")}, locks)
        for path in files:
            edit, = edits[path.as_uri()]
            start, end = (edit["range"][key]["character"] for key in ("start", "end"))
            data = path.read_text().encode("utf-16-le")
            self.assertEqual(data[2 * start:2 * end].decode("utf-16-le"), "answer")
            updated = data[:2 * start] + edit["newText"].encode("utf-16-le") + data[2 * end:]
            path.write_text(updated.decode("utf-16-le"))

        if COMPILER.is_file():
            for args in (["check"], ["test", "--locked"], ["bench", "--locked", "--iterations", "1"]):
                self.cli(*args, "--workspace")
                self.cli(*args, cwd=self.root / "mid")

    def test_suites_resolve_their_own_helpers_with_unsaved_dependencies(self):
        lib = self.package("lib", "struct Other { size: i64 }", library=True)
        item = lib.parent / "new.gd"
        self.package("app", "fn main() {}", lib="../lib")
        test = self.root / "app/tests/use.gd"
        bench = self.root / "app/benches/use.gd"
        for path, kind in ((test, "Item"), (bench, "Other")):
            path.parent.mkdir()
            path.write_text(f"fn make() -> {kind} {{ return {kind}(1); }}\nfn use() {{ print(make().size); }}")
        self.start()
        self.uri = test.as_uri()
        self.open(test.read_text())
        self.open("struct Item { size: i64 }", item.as_uri())
        edits = self.feature("rename", pos(1, 24), newName="count")["changes"]
        self.assertEqual(set(edits), {self.uri, item.as_uri()})
        edits = self.feature("rename", pos(0, 4), newName="create")["changes"]
        self.assertEqual({uri: len(e) for uri, e in edits.items()}, {self.uri: 2})
        self.assertFalse(item.exists())
        self.stop()

    def test_shared_source_cannot_be_rewritten_using_a_callers_binding(self):
        lib = self.package("lib", "fn answer() {}", library=True)
        self.package("helper", "fn call() { answer(); }", library=True)
        self.package("one", "fn main() { call(); }", lib="../lib", helper="../helper")
        self.package("two", "fn answer() {} fn main() { call(); }", helper="../helper")
        (self.root / "gordan.toml").write_text('[workspace]\nmembers = ["one", "two"]\n')
        if COMPILER.is_file():
            self.cli("check", "--workspace")
        self.start(initialize=False)
        self.initialize(rootUri=self.root.as_uri())
        self.uri = lib.as_uri()
        self.open(lib.read_text())
        self.feature("rename", pos(0, 3), newName="total", error=-32602)
        self.stop()

    def test_fields_use_each_callers_types_and_live_workspace_folders(self):
        lib = self.package("lib", "struct Item { size: i64 }", library=True)
        first = self.package("one", "fn main() { let x = Item(1); print(x.size); }", lib="../lib")
        second = self.package("two", "fn main() { print(Other(1).size); }", lib="../lib")
        for source, field in ((first, "n"), (second, "size")):
            (source.parent / "types.gd").write_text(f"struct Other {{ {field}: i64 }}")
        self.start(initialize=False)
        folders = [{"name": name, "uri": (self.root / name).as_uri()} for name in ("one", "two")]
        self.initialize(workspaceFolders=folders)
        self.uri = lib.as_uri()
        self.open(lib.read_text())
        point = pos(0, 14)
        self.assertEqual(set(self.feature("rename", point, newName="count")["changes"]), {self.uri, first.as_uri()})
        self.send("workspace/didChangeWorkspaceFolders", {"event": {"removed": folders[:1], "added": []}})
        self.open("fn main() { print(Item(1).size); }", second.as_uri())
        refs = self.feature("references", point, context={"includeDeclaration": True})
        self.assertCountEqual([ref["uri"] for ref in refs], [self.uri, second.as_uri()])
        self.stop()

    def test_caller_conflicts_and_load_errors_reject_the_whole_rename(self):
        lib = self.package("lib", "fn answer() {}", library=True)
        app = self.package("app", "fn main() { answer(); }", lib="../lib")
        self.start(initialize=False)
        self.initialize(rootUri=(self.root / "app").as_uri())
        self.uri = lib.as_uri()
        self.open(lib.read_text())
        suite = self.root / "app/benches/check.gd"
        suite.parent.mkdir()
        for data in (b"fn total() {}", b"fn answer() {}", b"fn broken() {", b"\xff"):
            with self.subTest(data=data):
                suite.write_bytes(data)
                self.feature("rename", pos(0, 3), newName="total", error=-32602)
        self.open("fn bench_it() { answer(); }", suite.as_uri())
        edits = self.feature("rename", pos(0, 3), newName="total")["changes"]
        self.assertEqual(set(edits), {self.uri, app.as_uri(), suite.as_uri()})
        (self.root / "app/gordan.toml").write_text("[invalid")
        self.feature("rename", pos(0, 3), newName="total", error=-32602)
        self.stop()

    def test_vendor_copies_support_references_but_reject_edits(self):
        self.start()
        for name, folder in (("exported", "lib"), ("installed", "lib-0.1.0")):
            with self.subTest(folder=folder):
                app = self.package(name, "fn main() { answer(); }", lib=f"vendor/{folder}")
                lib = self.root / name / "vendor" / folder
                (lib / "src").mkdir(parents=True)
                (lib / "gordan.toml").write_text('[package]\nname = "lib"\nversion = "0.1.0"\n')
                source = lib / "src/lib.gd"
                source.write_text("fn answer() {}")
                self.cli("lock", cwd=app.parents[1])
                self.uri = app.as_uri()
                self.open(app.read_text())
                refs = self.feature("references", pos(0, 13), context={"includeDeclaration": True})
                self.assertCountEqual([r["uri"] for r in refs], [self.uri, source.as_uri()])
                self.assertIsNone(self.feature("prepareRename", pos(0, 13)))
                self.feature("rename", pos(0, 13), newName="total", error=-32602)
                self.open(source.read_text(), source.as_uri())
                self.feature("rename", pos(0, 4), uri=source.as_uri(), newName="total", error=-32602)
        self.stop()
