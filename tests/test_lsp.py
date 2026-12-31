"""Black-box stdio sessions through the same CLI dispatcher used by gordon lsp."""

import json
import os
import select
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPILER = Path(os.environ.get("GORDONC", ROOT / "bin/gordonc")).resolve()
CHECKER = r'''
import sys
from pathlib import Path

assert sys.argv[1:3] == ["--check", "--lib"]
here = Path(__file__).parent
inputs = [Path(s) for s in sys.argv[3:]]
(here / "inputs").write_text("\n".join(map(str, inputs)))
failed = False
for path in inputs:
    data = path.read_bytes()
    if b"BLOCK" in data:
        with open(here / "started", "wb") as pipe:
            pipe.write(b"1")
        with open(here / "release", "rb") as pipe:
            pipe.read(1)
    for line, row in enumerate(data.splitlines(), 1):
        if b"missing" in row:
            column = row.index(b"missing") + 1
            print(f"{path}:{line}:{column}: error: unknown name", file=sys.stderr)
            failed = True
sys.exit(int(failed))
'''


def pos(line, column):
    return {"line": line, "character": column}


def span(line, start, end):
    return {"start": pos(line, start), "end": pos(line, end)}


class LspSession(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="gordon lsp 测试 ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.file = self.root / "with #colon:.gd"
        self.uri = self.file.as_uri()
        compiler = self.root / "compiler"
        compiler.write_text("#!" + sys.executable + "\n" + CHECKER)
        compiler.chmod(0o700)
        self.compiler = compiler
        self.pending = []
        self.next_id = 0
        self.data = b""

    def start(self, *, initialize=True, native=False):
        command = [sys.executable, str(ROOT / "tools/cli.py"), "lsp"]
        env = os.environ.copy()
        if native and "GORDONC" not in env and (ROOT / "bin/gordon").is_file():
            command = [str(ROOT / "bin/gordon"), "lsp"]
        else:
            env["GORDONC"] = str(COMPILER if native else self.compiler)
        self.first_response = True
        self.proc = subprocess.Popen(
            command, cwd=self.root, env=env, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        self.addCleanup(self.close_process)
        if initialize:
            self.assertEqual(self.initialize()["serverInfo"], {"name": "Gordon"})

    def initialize(self, **params):
        capabilities = {"textDocument": {"documentSymbol": {"hierarchicalDocumentSymbolSupport": True}}}
        result = self.call("initialize", {"capabilities": capabilities, **params})
        self.send("initialized", {})
        return result

    def close_process(self):
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.communicate(timeout=8)

    def write_body(self, data):
        header = f"content-length: {len(data)}\r\nContent-Type: application/vscode-jsonrpc; charset=utf-8\r\n\r\n"
        self.proc.stdin.write(header.encode() + data)
        self.proc.stdin.flush()

    def send(self, method, params, **kwargs):
        message = {"jsonrpc": "2.0", "method": method, "params": params, **kwargs}
        self.write_body(json.dumps(message, ensure_ascii=False).encode())

    def read_more(self):
        # Only the first response includes spawning a fresh Python interpreter.
        timeout = 30 if self.first_response else 6
        if not select.select([self.proc.stdout], [], [], timeout)[0]:
            self.fail(f"No LSP response in {timeout}s (request {self.next_id}, "
                      f"server exit status {self.proc.poll()})")
        chunk = os.read(self.proc.stdout.fileno(), 65536)
        if not chunk:
            _, err = self.proc.communicate(timeout=8)
            self.fail(f"Unexpected server exit {self.proc.returncode}: {err[-2000:]!r}")
        self.first_response = False
        self.data += chunk

    def receive(self):
        while b"\r\n\r\n" not in self.data:
            self.read_more()
        header, self.data = self.data.split(b"\r\n\r\n", 1)
        self.assertTrue(header.startswith(b"Content-Length: "))
        size = int(header.split(b":")[1])
        while len(self.data) < size:
            self.read_more()
        message = json.loads(self.data[:size].decode())
        self.data = self.data[size:]
        self.assertEqual(message["jsonrpc"], "2.0")
        return message

    def call(self, method, params=None, *, error=None):
        self.next_id += 1
        self.send(method, params, id=self.next_id)
        while True:
            msg = self.receive()
            if "id" in msg:
                self.assertEqual(msg["id"], self.next_id)
                if error is not None:
                    self.assertEqual(msg["error"]["code"], error, msg)
                    return
                self.assertNotIn("error", msg)
                return msg["result"]
            self.pending.append(msg)

    def diagnostics(self, uri=None):
        while True:
            for i, item in enumerate(self.pending):
                self.assertEqual(item["method"], "textDocument/publishDiagnostics")
                if item["params"]["uri"] == (uri or self.uri):
                    return self.pending.pop(i)["params"]
            self.pending.append(self.receive())

    def open(self, text, uri=None):
        doc = {"uri": uri or self.uri, "languageId": "gordon", "text": text, "version": 1}
        self.send("textDocument/didOpen", {"textDocument": doc})

    def change(self, version, *changes, uri=None):
        doc = {"uri": uri or self.uri, "version": version}
        self.send("textDocument/didChange", {"textDocument": doc, "contentChanges": changes})

    def feature(self, action, position=None, *, uri=None, error=None, **params):
        params["textDocument"] = {"uri": uri or self.uri}
        if position is not None:
            params["position"] = position
        return self.call("textDocument/" + action, params, error=error)

    def stop(self):
        self.assertIsNone(self.call("shutdown"))
        self.send("exit", None)
        out, err = self.proc.communicate(timeout=6)
        self.assertEqual((self.proc.returncode, out, err), (0, b"", b""))

    def package_with_library(self):
        app, lib = self.root / "app", self.root / "lib"
        for directory in (app, lib):
            (directory / "src").mkdir(parents=True)
            manifest = '[package]\nname = "' + directory.name + '"\nversion = "0.1.0"\n'
            if directory == app:
                manifest += '[dependencies]\nlib = { path = "../lib" }\n'
            (directory / "gordon.toml").write_text(manifest)
        return app, lib


class LspTests(LspSession):
    def test_local_file_uris_preserve_drive_and_escaped_filename(self):
        from gordon.lsp_document import file_path

        source = (self.root / "with #100%3A.gd").resolve()
        uri = source.as_uri()
        self.assertEqual(file_path(uri), source)
        if source.drive.endswith(":"):
            escaped = uri.replace(source.drive, source.drive[0].lower() + "%3A", 1)
            self.assertEqual(file_path(escaped), source)

    def test_protocol_errors_and_lifecycle(self):
        self.start(initialize=False)
        self.call("textDocument/hover", {}, error=-32002)
        self.proc.stdin.write(b"Content-Length: nope\r\n\r\n")
        self.proc.stdin.flush()
        self.assertEqual(self.receive()["error"]["code"], -32700)
        self.write_body(b"{")
        self.assertEqual(self.receive()["error"]["code"], -32700)
        self.write_body(b'{"id":1}')
        self.assertEqual(self.receive()["error"]["code"], -32600)
        self.assertEqual(self.initialize()["serverInfo"], {"name": "Gordon"})
        self.call("initialize", {}, error=-32600)
        self.send("unknownNotification", {})
        self.call("unknownRequest", {}, error=-32601)
        self.feature("hover", pos(0, 1), error=-32602)
        self.open("fn hello() {}")
        self.feature("definition", pos(-1, 0), error=-32602)
        self.assertEqual(self.feature("documentSymbol")[0]["name"], "hello")
        self.assertIsNone(self.call("shutdown"))
        self.call("textDocument/hover", {}, error=-32600)
        self.send("exit", None)
        self.assertEqual(self.proc.wait(timeout=6), 0)

    def test_qualified_names_complete_and_rename_without_crossing_namespaces(self):
        self.start(native=True)
        code = ("fn geo::x(p:i64) -> i64 { return p; }\n"
                "fn px::x(p:i64) -> i64 { return p; }\n"
                "fn main() { println(geo::x(px::x(7))); }")
        self.open(code)
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        call = code.splitlines()[2].index("geo::x")
        point = pos(2, call + 5)
        self.assertEqual(self.feature("definition", point)["range"], span(0, 3, 9))
        items = self.feature("completion", point)
        self.assertEqual([i["label"] for i in items], ["x"])
        self.assertEqual(items[0]["textEdit"]["range"], span(2, call + 5, call + 6))
        edits = self.feature("rename", point, newName="geo::axis::x")["changes"][self.uri]
        self.assertEqual([item["range"] for item in edits], [span(0, 3, 9), span(2, call, call + 6)])
        self.change(2, {"text": code.replace("geo::x(px", "geo::(px")})
        items = self.feature("completion", point)
        self.assertEqual([i["label"] for i in items], ["x"])
        self.assertEqual(items[0]["textEdit"]["range"], span(2, call + 5, call + 5))
        self.stop()

    def test_range_index_scope_starts_in_the_first_clause(self):
        self.start(native=True)
        line = ("fn main() { for k in k..5 invariant k>=0; decreases 5-k; "
                "{ println(k); } println(k); }")
        self.open("const k: i64 = 1;\n" + line)
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        binder = line.index("k in")
        ref = pos(1, line.index("k>="))
        for offset in (line.index("k>="), line.index("k;"), line.index("k)")):
            self.assertEqual(self.feature("definition", pos(1, offset))["range"],
                             span(1, binder, binder + 1))
        for offset in (line.index("k.."), line.rindex("k")):
            self.assertEqual(self.feature("definition", pos(1, offset))["range"], span(0, 6, 7))
        self.assertEqual(len(self.feature("rename", ref, newName="i")["changes"][self.uri]), 4)
        self.stop()

    def test_quantified_variable_is_scoped_to_its_predicate(self):
        self.start(native=True)
        line = "fn main() { assert(forall(k in k..10, k >= 0)); println(k); }"
        self.open("const k: i64 = 0;\n" + line)
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        binder = line.index("k in")
        ref = pos(1, line.index("k >="))
        self.assertEqual(self.feature("definition", ref)["range"], span(1, binder, binder + 1))
        for offset in (line.index("k.."), line.rindex("k")):
            self.assertEqual(self.feature("definition", pos(1, offset))["range"], span(0, 6, 7))
        self.assertEqual(len(self.feature("rename", ref, newName="i")["changes"][self.uri]), 2)
        self.stop()

    def test_unsaved_utf16_edits_byte_diagnostics_and_close(self):
        self.start()
        self.file.write_text("fn saved() {}")
        self.open('fn main() {\r\n  print("中🪐"); missing();\r\n}')
        initial = self.diagnostics()
        self.assertEqual(initial["version"], 1)
        self.assertEqual(initial["diagnostics"][0]["range"], span(1, 16, 23))
        self.assertFalse(Path((self.root / "inputs").read_text()).exists())
        self.change(2, {"range": span(1, 10, 12), "text": "a"},
                    {"range": span(1, 15, 22), "text": "main"})
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        self.change(1, {"text": ""})
        self.assertEqual(self.feature("definition", pos(1, 18))["range"], span(0, 3, 7))
        self.assertEqual(self.file.read_text(), "fn saved() {}")
        self.send("textDocument/didClose", {"textDocument": {"uri": self.uri}})
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        self.stop()

    def test_change_supersedes_in_flight_check_without_blocking_requests(self):
        self.start()
        pipes = []
        for name in ("started", "release"):
            os.mkfifo(self.root / name)
            fd = os.open(self.root / name, os.O_RDWR)
            self.addCleanup(os.close, fd)
            pipes.append(fd)
        self.open("fn first() { missing(); } // BLOCK")
        self.assertTrue(select.select([pipes[0]], [], [], 4)[0])
        self.change(2, {"text": "fn second() {}"})
        self.assertEqual(self.feature("documentSymbol")[0]["name"], "second")
        os.write(pipes[1], b"1")
        result = self.diagnostics()
        self.assertEqual((result["version"], result["diagnostics"]), (2, []))
        self.stop()

    def test_package_dependency_diagnostics_navigation_and_rename(self):
        self.start()
        app, lib = self.package_with_library()
        main = app / "src/main.gd"
        dep = lib / "src/lib.gd"
        test = app / "tests/call.gd"
        test.parent.mkdir()
        test.write_text("fn test_call() { call(); }")
        main.write_text("fn main() {}")
        dep.write_text("fn call() { missing(); }")
        self.uri = main.as_uri()
        self.open("fn main() { call(); }")
        self.assertEqual(self.diagnostics(dep.as_uri())["diagnostics"][0]["range"], span(0, 12, 19))
        self.assertEqual(self.feature("definition", pos(0, 13))["uri"], dep.as_uri())
        self.open("fn run() {}", dep.as_uri())
        self.assertEqual(self.diagnostics(dep.as_uri())["diagnostics"], [])
        self.change(2, {"text": "fn main() { run(); }"})
        test.write_text("fn test_call() { run(); }")
        self.assertEqual(self.diagnostics()["version"], 1)
        self.assertEqual(self.diagnostics()["version"], 2)
        self.assertEqual(self.feature("definition", pos(0, 13))["uri"], dep.as_uri())
        refs = self.feature("references", pos(0, 4), uri=dep.as_uri(), context={"includeDeclaration": False})
        self.assertCountEqual([item["uri"] for item in refs], [self.uri, test.as_uri()])
        edits = self.feature("rename", pos(0, 13), newName="execute")["changes"]
        self.assertEqual(set(edits), {self.uri, test.as_uri(), dep.as_uri()})
        self.assertEqual(edits[self.uri], [{"range": span(0, 12, 15), "newText": "execute"}])
        self.assertFalse((app / "gordon.lock").exists())
        self.assertEqual(dep.read_text(), "fn call() { missing(); }")
        self.stop()

    def test_rename_from_caller_includes_declaring_library_suites(self):
        app, lib = self.package_with_library()
        main, dep = app / "src/main.gd", lib / "src/lib.gd"
        main.write_text("fn main() { answer(); }")
        dep.write_text("fn answer() {}")
        test, smoke, bench = app / "tests/use.gd", lib / "tests/smoke.gd", lib / "benches/new.gd"
        for path in (test, smoke):
            path.parent.mkdir()
            path.write_text("fn test_use() { answer(); }")
        self.start()
        self.uri = main.as_uri()
        self.open(main.read_text())
        point = pos(0, 13)
        edits = self.feature("rename", point, newName="value")["changes"]
        self.assertEqual(set(edits), {p.as_uri() for p in (main, dep, test, smoke)})

        self.open("fn bench_new() { answer(); }", bench.as_uri())
        self.open(dep.read_text(), dep.as_uri())
        refs = self.feature("references", point, context={"includeDeclaration": False})
        self.assertCountEqual([r["uri"] for r in refs], [p.as_uri() for p in (main, test, smoke, bench)])
        from_caller = self.feature("rename", point, newName="value")
        from_library = self.feature("rename", pos(0, 4), uri=dep.as_uri(), newName="value")
        self.assertEqual(from_caller, from_library)
        self.stop()

    def test_inlay_hints_contracts_quantifiers_and_utf16_ranges(self):
        self.start(initialize=False, native=True)
        self.assertTrue(self.initialize()["capabilities"]["inlayHintProvider"])
        lines = [
            "fn update(xs: vec) modifies xs;",
            "    ensures forall(k in 0..len(xs), xs[k] == old(xs)[k]);",
            "{",
            '    println("🪐"); let size = len(xs); var count = -1;',
            "    let limit: i64 = 3;",
            "    let any = exists(i in 0..size, xs[i] < limit);",
            "    let less = count_if(q in 0..size, xs[q] < limit);",
            "    for j in 0..size { let value = xs[j]; count = count + value; }",
            "}",
        ]
        self.open("\r\n".join(lines))
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        hints = self.feature("inlayHint", range={"start": pos(0, 0), "end": pos(9, 0)})
        self.assertEqual([h["label"] for h in hints],
                         [": i64", ": i64", ": i64", ": bool", ": i64", ": i64", ": i64", ": i64", ": i64"])
        self.assertEqual(hints[0]["position"], pos(1, lines[1].index("k in") + 1))
        start = lines[3].index("size") + 5  # Extra UTF-16 unit before the binding.
        end = lines[3].index("count") + 6
        selection = self.feature("inlayHint", range=span(3, start, end))
        self.assertEqual(selection, [{"kind": 1, "label": ": i64", "position": pos(3, start)}])
        self.assertEqual(self.feature("inlayHint", range=span(3, start, start)), [])
        self.feature("inlayHint", range=span(3, end, start), error=-32602)
        self.feature("inlayHint", range=span(3, lines[3].index("🪐") + 1, end), error=-32602)
        self.stop()

    def test_inlay_hints_ignore_ambiguous_invalid_and_incomplete_expressions(self):
        self.start()
        self.open("""fn twice() -> str { return ""; }
fn twice() -> i64 { return 1; }
fn f(input: str) {
    let a = unknown(input); let b = unknown + 1; let c = 1 + input;
    let d = len(true); let e = print(input); let f = old(input); let g = twice();
    let h = "not a declaration: let n = 5;"; // let ignored = 1;
    let ok = (len(h) + 2 >= 3) && true;
    let short = checked_add(1); let long = mul_fits(1, 2, 3);
    let mixed = sub_fits(1, 2.0); let nested = checked_mul(add_fits(1, 2), 3);
    let partial = len(h
}""")
        hints = self.feature("inlayHint", range={"start": pos(0, 0), "end": pos(11, 0)})
        self.assertEqual([(h["label"], h["position"]) for h in hints],
                         [(": str", pos(5, 9)), (": bool", pos(6, 10))])
        self.stop()

    def test_inlay_hints_follow_unsaved_qualified_types_and_match_bindings(self):
        self.start(native=True)
        app, lib = self.package_with_library()
        main, dep = app / "src/main.gd", lib / "src/lib.gd"
        main.write_text("")
        dep.write_text("struct geo::Point { x: i64 }\nenum geo::Reply { geo::Found(geo::Point) }")
        self.uri = main.as_uri()
        self.open("fn read(reply: geo::Reply) { match reply { geo::Found(p) => { let x = p.x; } } }\n"
                  "fn main() { let p = geo::make(); let r = geo::Found(p); read(r); }")
        self.open("fn geo::make() -> geo::Point { return geo::Point(1); }", (app / "src/new.gd").as_uri())

        def labels():
            hints = self.feature("inlayHint", range={"start": pos(0, 0), "end": pos(2, 0)})
            return [h["label"] for h in hints]

        self.assertEqual(labels(), [": geo::Point", ": i64", ": geo::Point", ": geo::Reply"])
        self.open(dep.read_text().replace("x: i64", "x: str"), dep.as_uri())
        self.assertEqual(labels()[1], ": str")
        self.change(2, {"text": "enum geo::Reply { geo::Found(bool) }"}, uri=dep.as_uri())
        self.assertEqual(labels(), [": bool"])
        self.send("textDocument/didClose", {"textDocument": {"uri": dep.as_uri()}})
        self.assertEqual(labels()[1], ": i64")
        self.stop()

    def test_workspace_symbol_root_dependencies_suites_and_overlays(self):
        app, lib = self.package_with_library()
        main, dep = app / "src/main.gd", lib / "src/lib.gd"
        main.write_text("fn main() { let local = 2; }")
        dep.write_text("struct geo::Point { x: i64 } enum geo::Reply { geo::Found(geo::Point) }")
        for path in ("tests/test_one.gd", "benches/bench_one.gd", "target/ignored.gd"):
            (app / path).parent.mkdir()
            (app / path).write_text(f"fn {Path(path).stem}() {{}}")
        (lib / "tests").mkdir()
        (lib / "tests/ignored.gd").write_text("fn dependency_test() {}")
        self.start(initialize=False)
        self.assertTrue(self.initialize(rootUri=app.as_uri())["capabilities"]["workspaceSymbolProvider"])
        symbols = self.call("workspace/symbol", {"query": ""})
        self.assertCountEqual([s["name"] for s in symbols],
                              ["main", "geo::Point", "x", "geo::Reply", "geo::Found", "bench_one", "test_one"])
        self.assertEqual({s["name"]: s["containerName"] for s in symbols if "containerName" in s},
                         {"x": "geo::Point", "geo::Found": "geo::Reply"})
        self.open('const name: str = "🪐"; fn geo::draw() {}', dep.as_uri())
        self.open("fn geo::draw_new() {}", (app / "src/new.gd").as_uri())
        self.open("fn geo::outside() {}")
        found = self.call("workspace/symbol", {"query": "GEO::Dr"})
        self.assertCountEqual([s["name"] for s in found], ["geo::draw", "geo::draw_new"])
        draw = next(s for s in found if s["name"] == "geo::draw")
        self.assertEqual(draw["location"], {"uri": dep.as_uri(), "range": span(0, 27, 36)})
        self.assertEqual(self.call("workspace/symbol", {"query": "Point"}), [])
        self.call("workspace/symbol", {"query": None}, error=-32602)
        self.assertFalse((app / "gordon.lock").exists())
        self.stop()

    def test_workspace_symbol_virtual_members_and_folder_changes(self):
        app, lib = self.package_with_library()
        (app / "src/main.gd").write_text("fn same() {}")
        (lib / "src/lib.gd").write_text("fn same() {}")
        (self.root / "gordon.toml").write_text('[workspace]\nmembers = ["lib", "app"]\n')
        hidden = self.root / "other"
        (hidden / "src").mkdir(parents=True)
        (hidden / "gordon.toml").write_text('[package]\nname="other"\nversion="0.1.0"\n')
        (hidden / "src/lib.gd").write_text("fn unrelated() {}")
        self.start(initialize=False)
        folder = {"uri": self.root.as_uri(), "name": "root"}
        self.initialize(workspaceFolders=[folder, {"uri": lib.as_uri(), "name": "lib"}])
        self.open("fn unsaved() {}", (hidden / "src/lib.gd").as_uri())
        symbols = self.call("workspace/symbol", {"query": ""})
        self.assertEqual([s["name"] for s in symbols], ["same", "same"])
        self.assertEqual(len({s["location"]["uri"] for s in symbols}), 2)
        self.send("workspace/didChangeWorkspaceFolders", {"event": {
            "removed": [folder], "added": [{"uri": hidden.as_uri(), "name": "other"}]}})
        self.assertCountEqual([s["name"] for s in self.call("workspace/symbol", {"query": ""})],
                              ["same", "unsaved"])
        self.stop()

    def test_workspace_symbols_without_root_follow_open_packages(self):
        app, lib = self.package_with_library()
        main = app / "src/main.gd"
        main.write_text("fn saved() {}")
        (lib / "src/lib.gd").write_text("fn helper() {}")
        self.start()

        def names():
            return sorted(s["name"] for s in self.call("workspace/symbol", {"query": ""}))

        self.assertEqual(names(), [])
        self.open("fn standalone() {}")
        self.open("fn edited() {}", main.as_uri())
        self.assertEqual(names(), ["edited", "helper", "standalone"])
        (app / "gordon.toml").write_text("[invalid")
        self.change(2, {"text": "fn updated() {}"}, uri=main.as_uri())
        self.assertEqual(names(), ["standalone", "updated"])
        self.send("textDocument/didClose", {"textDocument": {"uri": main.as_uri()}})
        self.assertEqual(names(), ["standalone"])
        self.stop()

    def test_scopes_contracts_and_capture_avoidance(self):
        self.start()
        self.open("""fn f(p: i64) -> i64
    requires p >= 0;
{
    if n > 0 {
        let n = n + 1;
        println(n);
        let hidden = 2;
    }
    println("n"); // n
    return n;
}
fn g(n: i64) { println(n); }
const n: i64 = 1;""")
        self.assertEqual(self.feature("definition", pos(1, 13))["range"], span(0, 5, 6))
        for line, col in [(3, 7), (4, 16), (9, 11)]:
            self.assertEqual(self.feature("definition", pos(line, col))["range"], span(12, 6, 7))
        self.assertEqual(self.feature("definition", pos(5, 16))["range"], span(4, 12, 13))
        self.assertIsNone(self.feature("definition", pos(8, 13)))
        self.assertIsNone(self.feature("definition", pos(8, 21)))
        items = self.feature("completion", pos(9, 11))
        self.assertNotIn("hidden", [item["label"] for item in items])
        edits = self.feature("rename", pos(4, 12), newName="count")["changes"][self.uri]
        self.assertEqual([e["range"] for e in edits], [span(4, 12, 13), span(5, 16, 17)])
        self.assertEqual(self.feature("prepareRename", pos(5, 16))["placeholder"], "n")
        for bad in ("let", "println", "a-b", "é", "hidden"):
            self.feature("rename", pos(5, 16), newName=bad, error=-32602)
        self.stop()

    def test_postcondition_fields_and_completion_at_block_end(self):
        self.start()
        self.open("""struct Pair { x: i64, y: i64 }
fn identity(p: Pair) -> Pair
    ensures result.x == p.x;
{ return p; }
fn visit(arg1: Pair) {}""")
        hover = self.feature("hover", pos(2, 13))
        self.assertIn("Pair", hover["contents"]["value"])
        self.assertEqual(self.feature("definition", pos(2, 19))["range"], span(0, 14, 15))
        edits = self.feature("rename", pos(0, 14), newName="a")["changes"][self.uri]
        self.assertEqual([edit["range"] for edit in edits],
                         [span(0, 14, 15), span(2, 19, 20), span(2, 26, 27)])
        self.assertIn("arg1", {i["label"] for i in self.feature("completion", pos(4, 22))})
        self.assertNotIn("arg1", {i["label"] for i in self.feature("completion", pos(4, 23))})
        self.stop()

    def test_fields_outline_and_builtin_signature(self):
        self.start()
        self.open("""struct Point { x: i64, y: i64 }
struct Other { x: i64 }
fn make() -> Point { return Point(1, 2); }
fn main() {
    let p = make();
    print(p.x);
    print(Other(2).x);
    print(slice(concat("a,b", "c"), 0, 1));
}""")
        symbols = self.feature("documentSymbol")
        self.assertEqual([s["name"] for s in symbols[0]["children"]], ["x", "y"])
        self.assertEqual(self.feature("definition", pos(5, 12))["range"], span(0, 15, 16))
        self.assertEqual(self.feature("definition", pos(6, 19))["range"], span(1, 15, 16))
        changes = self.feature("rename", pos(5, 12), newName="u")["changes"][self.uri]
        self.assertEqual([edit["range"] for edit in changes], [span(0, 15, 16), span(5, 12, 13)])
        fields = self.feature("completion", pos(5, 12))
        self.assertEqual({i["label"] for i in fields}, {"x", "y"})
        self.assertIn("slice", {i["label"] for i in self.feature("completion", pos(7, 4))})
        self.assertIn("slice(s: str", self.feature("hover", pos(7, 11))["contents"]["value"])
        sig = self.feature("signatureHelp", pos(7, 39))
        self.assertIn("slice", sig["signatures"][0]["label"])
        self.assertEqual(sig["activeParameter"], 2)
        self.stop()

    def test_incomplete_nested_call_preserves_signature_and_local_scope(self):
        self.start()
        line = 'fn caller(data: str) { consume(slice(data, 0, 1), '
        self.open('fn consume(name: str, size: i64) {}\n' + line)
        cursor = pos(1, len(line))
        hint = self.feature("signatureHelp", cursor)
        self.assertEqual(hint["activeParameter"], 1)
        self.assertEqual(hint["signatures"][0]["parameters"][1]["label"], "size: i64")
        self.assertIn("data", {i["label"] for i in self.feature("completion", cursor)})
        self.feature("rename", pos(1, 11), newName="input", error=-32602)
        self.stop()

    def test_cross_file_enum_patterns_and_unsaved_payload_types(self):
        self.start(native=COMPILER.is_file())
        (self.root / "gordon.toml").write_text('[package]\nname="app"\nversion="0.1.0"\n')
        main, types = self.root / "src/main.gd", self.root / "src/types.gd"
        main.parent.mkdir()
        main.write_text("")
        declarations = ("struct Point { x: i64 }\n"
                        "enum Reply { Missing, Count(i64), Message(str, Point), }")
        types.write_text(declarations)
        self.uri = main.as_uri()
        self.open("""fn show(reply: Reply) {
    match reply {
        Missing => {}
        Count(n) => { print(n); },
        Message(s, n) => { print(n.x); }
    }
}
fn main() { show(Message("a", Point(1))); show(Missing()); }""")
        self.open(declarations, types.as_uri())
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        self.assertEqual(self.diagnostics(types.as_uri())["diagnostics"], [])
        outline = self.feature("documentSymbol", uri=types.as_uri())
        self.assertEqual([s["name"] for s in outline], ["Point", "Reply"])
        self.assertEqual([s["name"] for s in outline[1]["children"]], ["Missing", "Count", "Message"])
        self.assertEqual(self.feature("definition", pos(2, 9))["uri"], types.as_uri())
        self.assertEqual(self.feature("definition", pos(4, 33))["range"], span(4, 19, 20))
        self.assertEqual(self.feature("definition", pos(4, 35))["range"], span(0, 15, 16))
        self.assertEqual(self.feature("hover", pos(3, 28))["contents"]["value"], "n: i64")
        self.assertEqual(self.feature("hover", pos(4, 33))["contents"]["value"], "n: Point")
        labels = {item["label"] for item in self.feature("completion", pos(4, 8))}
        self.assertEqual(labels, {"Message"})
        edits = self.feature("rename", pos(4, 33), newName="p")["changes"][self.uri]
        self.assertEqual([e["range"] for e in edits], [span(4, 19, 20), span(4, 33, 34)])
        changes = self.feature("rename", pos(2, 9), newName="Empty")["changes"]
        self.assertEqual(len(changes[self.uri]), 2)
        self.assertEqual(len(changes[types.as_uri()]), 1)
        hint = self.feature("signatureHelp", pos(7, 30))
        self.assertEqual(hint["signatures"][0]["label"], "Message(str, Point) -> Reply")
        self.change(2, {"text": declarations.replace("str, Point", "str, bool")}, uri=types.as_uri())
        self.assertEqual(self.feature("hover", pos(4, 33))["contents"]["value"], "n: bool")
        self.assertIsNone(self.feature("definition", pos(4, 35)))
        self.stop()

    def test_for_scope_excludes_bounds_and_following_statements(self):
        self.start(native=COMPILER.is_file())
        self.open("""const i: i64 = 3;
fn main() {
    for i in 0..i { print(i); }
    print(i);
}""")
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        for position in (pos(2, 16), pos(3, 10)):
            self.assertEqual(self.feature("definition", position)["range"], span(0, 6, 7))
        self.assertEqual(self.feature("definition", pos(2, 26))["range"], span(2, 8, 9))
        self.assertEqual(self.feature("hover", pos(2, 26))["contents"]["value"], "i: i64")
        edits = self.feature("rename", pos(2, 8), newName="index")["changes"][self.uri]
        self.assertEqual([e["range"] for e in edits], [span(2, 8, 9), span(2, 26, 27)])
        self.feature("rename", pos(2, 8), newName="match", error=-32602)
        self.stop()

    def test_formatting_preserves_unicode_and_invalid_edits_are_atomic(self):
        self.start()
        self.open('fn f(){print("🪐");}')
        self.change(2, {"range": span(0, 3, 4), "text": "g"},
                    {"range": span(0, 15, 16), "text": ""})
        edit = self.feature("formatting")[0]
        self.assertEqual(edit["newText"], 'fn f() {\n    print("🪐");\n}\n')
        self.assertEqual(edit["range"], span(0, 0, 20))
        self.change(3, {"text": 'fn ok() {}\n"unterminated'})
        self.assertEqual(self.feature("formatting"), [])
        self.assertEqual(self.feature("documentSymbol")[0]["name"], "ok")
        self.stop()

    @unittest.skipUnless(COMPILER.is_file(), "requires gordonc")
    def test_native_cli_compiler(self):
        self.start(native=True)
        self.open('fn f() { print("🪐"); missing(); }')
        error = self.diagnostics()["diagnostics"][0]
        self.assertEqual(error["range"]["start"], pos(0, 22))
        self.change(2, {"text": 'fn f() { print("🪐"); }'})
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        self.stop()

    @unittest.skipUnless(COMPILER.is_file(), "requires gordonc")
    def test_compiler_checks_unsaved_files_with_the_same_basename(self):
        self.start(native=True)
        (self.root / "gordon.toml").write_text('[package]\nname="app"\nversion="0.1.0"\n')
        main = self.root / "src/main.gd"
        other = self.root / "src/nested/main.gd"
        other.parent.mkdir(parents=True)
        main.write_text("fn main() {}")
        other.write_text("fn val() -> bool { return true; }")
        self.uri = main.as_uri()
        self.open("fn main() -> i64 { return val(); }")
        self.assertIn("i64", self.diagnostics()["diagnostics"][0]["message"])
        self.open("fn val() -> i64 { return 7; }", other.as_uri())
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        self.assertEqual(self.diagnostics(other.as_uri())["diagnostics"], [])
        self.assertEqual(self.feature("definition", pos(0, 26))["uri"], other.as_uri())
        self.send("textDocument/didClose", {"textDocument": {"uri": other.as_uri()}})
        self.assertIn("i64", self.diagnostics()["diagnostics"][0]["message"])
        self.stop()

    def test_legacy_manifest_watch_refresh_and_no_legacy_config_fallback(self):
        self.start(native=COMPILER.is_file())
        legacy_dir = self.root / "legacy"
        main = legacy_dir / "src/main.gd"
        main.parent.mkdir(parents=True)
        (legacy_dir / "gordan.toml").write_text("[invalid\n")
        main.write_text("fn main() { var x = 1; x = x; }\n")
        self.uri = main.as_uri()
        self.open(main.read_text())
        initial = self.diagnostics()["diagnostics"]
        self.assertEqual(len(initial), 1)
        # Legacy configuration section must not silently configure Gordon LSP.
        self.send("workspace/didChangeConfiguration", {"settings": {"gordan": {"lint": "unused"}}})
        (legacy_dir / "gordan.toml").unlink()
        (legacy_dir / "gordon.toml").write_text('[package]\nname = "legacy"\nversion = "0.1.0"\n')
        self.send("workspace/didChangeWatchedFiles", {"changes": []})
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        self.stop()
