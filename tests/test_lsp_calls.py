"""Call hierarchy requests through the stdio server, including expansion of closed files."""

if __package__:
    from .test_lsp import COMPILER, LspSession, pos, span
else:
    from test_lsp import COMPILER, LspSession, pos, span


class CallHierarchyTests(LspSession):
    def prepare(self, line, column, *, uri=None):
        item, = self.feature("prepareCallHierarchy", pos(line, column), uri=uri)
        return item

    def incoming(self, item):
        return self.call("callHierarchy/incomingCalls", {"item": item})

    def outgoing(self, item):
        return self.call("callHierarchy/outgoingCalls", {"item": item})

    def test_qualified_generic_recursion_and_nested_calls_in_utf16(self):
        self.start(initialize=False, native=COMPILER.is_file())
        self.assertTrue(self.initialize()["capabilities"]["callHierarchyProvider"])
        source = '''const label: str = "🪐"; fn geo::value[T](x: T, n: i64) -> T {
    if n == 0 { return x; }
    return geo::value[T](x, n - 1);
}
fn other::value(x: i64) -> i64 { return x; }
fn main() {
    print("🪐"); println(geo::value[str]("a", 1)); println(geo::value(geo::value(1, 0), 2));
    println(other::value(1));
}'''
        self.open(source.replace("\n", "\r\n"))
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        value = self.prepare(0, 29)
        self.assertEqual(value["kind"], 12)
        self.assertEqual(value["uri"], self.uri)
        self.assertEqual(value["name"], "geo::value")
        self.assertEqual(value["detail"], "fn geo::value[T](x: T, n: i64) -> T")
        self.assertEqual(value["range"], {"start": pos(0, 25), "end": pos(3, 1)})
        self.assertEqual(value["selectionRange"], span(0, 28, 38))
        self.assertEqual(self.prepare(6, 34), value)
        self.assertEqual(self.prepare(6, 59), value)
        main = self.prepare(5, 3)
        other = self.prepare(7, 21)
        recursive = [span(2, 11, 21)]
        sites = [span(6, 25, 35), span(6, 59, 69), span(6, 70, 80)]
        self.assertEqual(self.incoming(value), [
            {"from": value, "fromRanges": recursive}, {"from": main, "fromRanges": sites},
        ])
        self.assertEqual(self.outgoing(value), [{"to": value, "fromRanges": recursive}])
        self.assertEqual(self.outgoing(main), [
            {"to": value, "fromRanges": sites}, {"to": other, "fromRanges": [span(7, 12, 24)]},
        ])
        self.assertEqual(self.incoming(main), [])
        self.stop()

    def test_contracts_local_values_and_external_functions(self):
        self.start(native=COMPILER.is_file())
        self.open('''pure fn positive(n: i64) -> bool { return n > 0; }
extern "C" fn sink(n: i64);
fn send(n: i64) -> i64
    requires positive(n);
    ensures positive(result);
{
    let positive = n;
    sink(positive);
    assert(positive(n));
    return positive;
}''')
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        sender = self.prepare(2, 3)
        predicate = self.prepare(3, 13)
        sink = self.prepare(7, 4)
        self.assertEqual(sink["range"], span(1, 0, 27))
        self.assertEqual(predicate["range"]["start"], pos(0, 0))
        self.assertIsNone(self.feature("prepareCallHierarchy", pos(7, 10)))
        self.assertIsNone(self.feature("prepareCallHierarchy", pos(4, 22)))
        ranges = [span(3, 13, 21), span(4, 12, 20), span(8, 11, 19)]
        self.assertEqual(self.outgoing(sender), [
            {"to": predicate, "fromRanges": ranges}, {"to": sink, "fromRanges": [span(7, 4, 8)]},
        ])
        self.assertEqual(self.incoming(predicate), [{"from": sender, "fromRanges": ranges}])
        self.assertEqual(self.outgoing(sink), [])
        self.stop()

    def test_documented_generic_function_and_invalid_type_applications(self):
        self.start()
        self.open('''struct Box[T] { value: T } /// unrelated
  /// Returns its argument.
  /// The wrapper can be nested.
fn keep[T](x: T) -> T { return x; }
fn use(x: Box[Box[i64]]) {
    keep[Box[Box[i64]]](x);
    keep[Unknown](x); keep[Box](x); keep[i64, i64](x); keep[](x);
}''')
        keep = self.prepare(5, 6)
        self.assertEqual(keep["range"]["start"], pos(1, 2))
        self.assertEqual(keep["selectionRange"], span(3, 3, 7))
        self.assertIsNone(self.feature("prepareCallHierarchy", pos(6, 6)))
        self.assertEqual(self.outgoing(self.prepare(4, 4)), [{"to": keep, "fromRanges": [span(5, 4, 8)]}])
        self.stop()

    def test_ambiguous_and_non_function_uses_are_not_calls(self):
        self.start()
        source = '''struct Box { target: i64 }
enum Choice { Some(i64) }
fn target() {}
fn clash() { target(); }
fn clash() { target(); }
fn run() {
    let b = Box(1); let c = Some(2);
    match c { Some(x) => { println(b.target); } }
    print("target()"); // target()
    clash(); unknown(); b.target(); ns:: target(); target[0](); let bad = target;
}
fn unfinished() { target('''
        self.open(source)
        for line, word in [(0, "target"), (3, "clash"), (6, "Box"), (6, "Some"), (7, "Some"),
                           (7, "println"), (7, "target"), (8, "target"), (9, "clash"), (9, "unknown"),
                           (9, "target"), (11, "target")]:
            with self.subTest(line=line, word=word):
                point = pos(line, source.splitlines()[line].index(word))
                self.assertIsNone(self.feature("prepareCallHierarchy", point))
        self.assertEqual(self.outgoing(self.prepare(5, 3)), [])
        self.assertEqual(self.incoming(self.prepare(2, 3)), [])
        self.stop()

    def test_expand_closed_files_and_follow_unsaved_changes(self):
        app, lib = self.package_with_library()
        main, dep = app / "src/main.gd", lib / "src/lib.gd"
        main.write_text("fn main() {}")
        dep.write_text("fn lib::run() { saved(); }\nfn saved() {}")
        new = lib / "src/new.gd"
        self.uri = main.as_uri()
        self.start()
        self.open("fn main() { lib::run(); }")
        root = self.prepare(0, 3)
        run = self.prepare(0, 13)
        self.assertEqual(run["uri"], dep.as_uri())
        sites = [span(0, 12, 20)]
        self.assertEqual(self.outgoing(root), [{"to": run, "fromRanges": sites}])
        self.assertEqual(self.incoming(run), [{"from": root, "fromRanges": sites}])
        self.assertEqual(self.outgoing(run)[0]["to"]["name"], "saved")

        self.open("fn new() {}", new.as_uri())
        self.open("fn lib::run() { new(); new(); }", dep.as_uri())
        callee = self.prepare(0, 4, uri=new.as_uri())
        self.assertEqual(self.outgoing(run), [
            {"to": callee, "fromRanges": [span(0, 16, 19), span(0, 23, 26)]},
        ])
        self.change(2, {"range": span(0, 16, 23), "text": ""}, uri=dep.as_uri())
        updated = self.prepare(0, 9, uri=dep.as_uri())
        self.assertEqual(self.incoming(callee), [{"from": updated, "fromRanges": [span(0, 16, 19)]}])
        self.change(3, {"text": "fn lib::alt() { new(); }"}, uri=dep.as_uri())
        self.assertEqual(self.outgoing(run), [])
        self.assertEqual(self.incoming(run), [])
        self.assertEqual(self.outgoing(root), [])
        self.send("textDocument/didClose", {"textDocument": {"uri": dep.as_uri()}})
        self.assertEqual(self.outgoing(run)[0]["to"]["name"], "saved")
        self.send("textDocument/didClose", {"textDocument": {"uri": new.as_uri()}})
        self.assertEqual(self.incoming(callee), [])
        self.stop()
        self.assertFalse(new.exists())
        self.assertEqual(main.read_text(), "fn main() {}")
        self.assertFalse((app / "gordan.lock").exists())

    def test_workspace_path_dependencies_use_each_callers_own_graph(self):
        app, lib = self.package_with_library()
        dep, main = lib / "src/lib.gd", app / "src/main.gd"
        dep.write_text("fn answer() {}")
        mid = self.root / "mid"
        (mid / "src").mkdir(parents=True)
        (mid / "gordan.toml").write_text(
            '[package]\nname="mid"\nversion="0.1.0"\n[dependencies]\nlib={path="../lib"}\n')
        (app / "gordan.toml").write_text(
            '[package]\nname="app"\nversion="0.1.0"\n[dependencies]\nmid={path="../mid"}\n')
        bridge = mid / "src/lib.gd"
        bridge.write_text("fn forward() { answer(); supplied(); }")
        main.write_text("fn main() { forward(); answer(); }\nfn supplied() {}")
        other = self.root / "other"
        (other / "src").mkdir(parents=True)
        (other / "gordan.toml").write_text('[package]\nname="other"\nversion="0.1.0"\n')
        (other / "src/main.gd").write_text("fn answer() {} fn main() { answer(); }")
        (self.root / "gordan.toml").write_text('[workspace]\nmembers=["app", "other"]\n')
        suites = [mid / "tests/use.gd", mid / "benches/use.gd", app / "tests/use.gd"]
        for path in suites:
            path.parent.mkdir()
            path.write_text("fn helper() { answer(); }")

        self.start(initialize=False)
        folder = {"uri": self.root.as_uri(), "name": "root"}
        self.initialize(workspaceFolders=[folder])
        self.open(dep.read_text(), dep.as_uri())
        answer = self.prepare(0, 5, uri=dep.as_uri())
        callers = self.incoming(answer)
        self.assertCountEqual([entry["from"]["uri"] for entry in callers],
                              [path.as_uri() for path in [bridge, main, *suites]])
        for entry in callers:
            with self.subTest(caller=entry["from"]["uri"]):
                self.assertIn({"to": answer, "fromRanges": entry["fromRanges"]}, self.outgoing(entry["from"]))
        self.open(main.read_text(), main.as_uri())
        supplied = self.prepare(1, 6, uri=main.as_uri())
        self.assertEqual(self.incoming(supplied), [])
        self.assertEqual(self.prepare(0, 25, uri=main.as_uri()), answer)
        self.change(2, {"text": main.read_text() + "\nfn answer() {}"}, uri=main.as_uri())
        self.assertIsNone(self.feature("prepareCallHierarchy", pos(0, 25), uri=main.as_uri()))
        self.assertCountEqual([entry["from"]["uri"] for entry in self.incoming(answer)],
                              [path.as_uri() for path in [bridge, *suites[:2]]])
        self.send("textDocument/didClose", {"textDocument": {"uri": main.as_uri()}})
        self.send("workspace/didChangeWorkspaceFolders", {"event": {"removed": [folder], "added": []}})
        self.assertEqual(self.incoming(answer), [])
        self.stop()

    def test_request_errors_and_stale_selection_do_not_retarget(self):
        self.start()
        self.open("fn first() { next(); } fn next() {}")
        first = self.prepare(0, 3)
        self.call("callHierarchy/incomingCalls", {}, error=-32602)
        self.call("callHierarchy/outgoingCalls", {"item": {"uri": "https://example.org/file.gd"}}, error=-32602)
        self.feature("prepareCallHierarchy", pos(0, -1), error=-32602)
        self.feature("incomingCalls", item=first, error=-32601)
        self.change(2, {"text": "fn other() { next(); } fn first() { next(); } fn next() {}"})
        self.assertEqual(self.outgoing(first), [])
        self.assertEqual(self.outgoing(self.prepare(0, 27))[0]["to"]["name"], "next")
        self.stop()
