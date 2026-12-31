"""Apply Quick Fix edits to unsaved stdio snapshots and check them with gordonc."""

if __package__:
    from .test_lsp import LspSession
    from .test_lsp_imports import apply_edits, at
else:
    from test_lsp import LspSession
    from test_lsp_imports import apply_edits, at


class CodeActionTests(LspSession):
    def start_actions(self, *, versioned=False):
        self.start(initialize=False, native=True)
        literals = {"codeActionKind": {"valueSet": ["quickfix"]}}
        client = {"textDocument": {"codeAction": {"codeActionLiteralSupport": literals}}}
        if versioned:
            client["workspace"] = {"workspaceEdit": {"documentChanges": True}}
        providers = self.initialize(capabilities=client)["capabilities"]
        self.assertEqual(providers["codeActionProvider"]["codeActionKinds"], ["quickfix"])

    def fixes(self, source, line, name, **context):
        point = at(source, line, name)
        return self.feature("codeAction", range={"start": point, "end": point},
                            context={"diagnostics": [], **context})

    def apply_fix(self, source, version, action, *, versioned=False):
        workspace = action["edit"]
        if versioned:
            change, = workspace["documentChanges"]
            self.assertEqual(change["textDocument"], {"uri": self.uri, "version": version})
            edits = change["edits"]
        else:
            self.assertEqual(set(workspace["changes"]), {self.uri})
            edits = workspace["changes"][self.uri]
        edit, = edits
        self.change(version + 1, {"range": edit["range"], "text": edit["newText"]})
        return apply_edits(source, edits)

    def test_unsaved_candidates_in_the_package_and_dependency(self):
        app, lib = self.package_with_library()
        main, extra, dep = app / "src/main.gd", app / "src/new.gd", lib / "src/lib.gd"
        main.write_text("fn main() {}")
        dep.write_text("fn disk::wrap[T](x: T) -> T { return x; }")
        (app / "tests").mkdir()
        (app / "tests/other.gd").write_text("fn suite::wrap[T](x: T) -> T { return x; }")
        self.uri = main.as_uri()
        self.start_actions(versioned=True)
        self.open("fn local::wrap[T](x: T) -> T { return x; } fn other::wrap[T](s: str) {}", extra.as_uri())
        self.open("fn api::v2::wrap[T](x: T) -> T { return x; } const api::N: i64 = 1;", dep.as_uri())
        source = ('// Header\r\nuse api::N // keep\r\n    as n; // 🌏\r\n\r\n'
                  '/// Entry point\r\nfn main() { print("🪐"); println(wrap[i64](n)); }')
        self.open(source)
        problem, = self.diagnostics()["diagnostics"]
        self.assertEqual(self.fixes(source, 5, "wrap", only=["source.organizeImports"]), [])
        actions = self.feature("codeAction", range=problem["range"],
                               context={"only": ["quickfix"], "diagnostics": [problem]})
        self.assertEqual([a["title"] for a in actions], [
            "Import api::v2::wrap", "Import local::wrap", "Replace with api::v2::wrap", "Replace with local::wrap",
        ])
        self.assertTrue(all(a["kind"] == "quickfix" and not a.get("isPreferred") for a in actions))

        updated = self.apply_fix(source, 1, actions[0], versioned=True)
        self.assertEqual(updated, source.replace("🌏\r\n", "🌏\r\nuse api::v2::wrap;\r\n"))
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        self.assertEqual(self.fixes(updated, 6, "wrap", diagnostics=[problem]), [])
        self.change(3, {"text": source})
        self.assertEqual(self.diagnostics()["diagnostics"], [problem])
        updated = self.apply_fix(source, 3, self.fixes(source, 5, "wrap")[-1], versioned=True)
        self.assertEqual(updated, source.replace("wrap[i64]", "local::wrap[i64]"))
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        self.stop()
        self.assertEqual(main.read_text(), "fn main() {}")
        self.assertIn("disk::wrap", dep.read_text())
        self.assertFalse(extra.exists())
        self.assertFalse((app / "gordon.lock").exists())

    def test_generic_type_and_pattern_respect_arity_owner_and_doc_comments(self):
        source = """// Copyright
/// Read a value.
fn read(v: Box[i64]) -> i64 { return match v { Take(n) => { n } }; }
enum model::Box[T] { model::Take(T) }
enum other::Box { other::Take(i64) }
fn util::Box[T](v: T) -> T { return v; }"""
        self.start_actions()
        self.open(source)
        self.assertTrue(self.diagnostics()["diagnostics"])
        add, qualify = self.fixes(source, 2, "Box")
        self.assertEqual(qualify["title"], "Replace with model::Box")
        updated = self.apply_fix(source, 1, add)
        self.assertEqual(updated, source.replace("///", "use model::Box;\n\n///"))
        self.assertTrue(self.diagnostics()["diagnostics"])
        add, qualify = self.fixes(updated, 4, "Take")
        self.assertEqual(qualify["title"], "Replace with model::Take")
        self.apply_fix(updated, 2, add)
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        self.stop()

    def test_conflicts_in_other_scopes_allow_only_local_replacement(self):
        source = """use ops::read as get; fn ops::read() -> i64 { return 1; }
const data::N: i64 = 3;
fn copy[N](v: N) -> N { return v; }
fn used(k: i64) -> i64 { return k; }
var data::k: i64 = 0;
fn run() { k = read() + N; }"""
        self.start_actions()
        self.open(source)
        self.assertTrue(self.diagnostics()["diagnostics"])
        self.assertEqual(self.fixes(source, 2, "N)"), [])
        self.assertEqual(self.fixes(source, 3, "k;"), [])
        for version, name in enumerate(("k", "read", "N"), 1):
            fix, = self.fixes(source, 5, name)
            source = self.apply_fix(source, version, fix)
            self.assertEqual(bool(self.diagnostics()["diagnostics"]), version != 3)
        self.assertIn("data::k = ops::read() + data::N;", source)
        self.stop()

    def test_skip_resolved_names_declarations_literals_fields_and_ambiguous_targets(self):
        source = """use ops::go as run;
fn ops::go() {}
fn other::run() {}
fn other::print() {}
const other::x: i64 = 0;
const other::N: i64 = 1;
const dup::M: i64 = 1;
const dup::M: i64 = 2;
struct S { x: i64 }
fn f(x: i64, s: S) { run(); ops::go(); print("N"); println(x + s.N + M); } // N;"""
        self.start_actions()
        self.open(source)
        for line, word in [(0, "run"), (5, "N"), (8, "x"), (9, "run"), (9, "print"), (9, 'N"'),
                           (9, "N;"), (9, "x +"), (9, "N +"), (9, "M)"), (9, "go()")]:
            with self.subTest(line=line, word=word):
                self.assertEqual(self.fixes(source, line, word), [])
        self.stop()

    def test_command_only_clients_keep_their_existing_capabilities(self):
        self.start(initialize=False)
        self.assertNotIn("codeActionProvider", self.initialize()["capabilities"])
        self.feature("codeAction", error=-32601)
        self.stop()
