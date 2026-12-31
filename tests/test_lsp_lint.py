"""Typed warnings on editor overlays, through the real stdio protocol."""

import unittest

if __package__:
    from .test_lsp import COMPILER, LspSession, span
else:
    from test_lsp import COMPILER, LspSession, span


@unittest.skipUnless(COMPILER.is_file(), "native compiler required for lint diagnostics")
class LintDiagnostics(LspSession):
    def begin(self, mode):
        self.start(initialize=False, native=True)
        self.initialize(initializationOptions={"lint": mode})

    def test_generic_warning_uses_utf16_and_clears_on_edits(self):
        self.begin("on")
        prefix = '    print("雪🌱"); '
        text = ("fn copy[T](x: T) -> T {\r\n    var item = x;\r\n"
                + prefix + "item = item;\r\n    return item;\r\n}\r\n"
                + 'fn use() { copy[i64](7); copy[str]("x"); }\r\n')
        self.open(text)
        [warning] = self.diagnostics()["diagnostics"]
        self.assertEqual(warning["code"], "self-assignment")
        self.assertEqual((warning["severity"], warning["source"]), (2, "gordon lint"))
        offset = len(prefix.encode("utf-16-le")) // 2
        self.assertEqual(warning["range"], span(2, offset, offset + 4))
        self.change(2, {"text": text.replace("return item", "return false")})
        error = self.diagnostics()
        self.assertEqual(error["version"], 2)
        self.assertEqual([item["severity"] for item in error["diagnostics"]], [1])
        self.change(3, {"text": text.replace("item = item;", "item = x;")})
        self.assertEqual(self.diagnostics(), {"uri": self.uri, "version": 3, "diagnostics": []})
        self.assertFalse(self.file.exists())
        self.stop()

    def test_settings_and_project_scope_follow_live_buffers(self):
        app, lib = self.package_with_library()
        dep = lib / "src/lib.gd"
        dep.write_text("fn helper() -> i64 { var x = 2; x = x; return x; }")
        main = app / "src/main.gd"
        main.write_text("fn main() {}")
        self.uri = main.as_uri()
        self.begin("off")
        self.open("fn main() { let unused = helper(); }")
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        self.send("workspace/didChangeConfiguration", {"settings": {"gordon": {"lint": "unused"}}})
        [warning] = self.diagnostics()["diagnostics"]
        self.assertEqual(warning["code"], "unused-binding")
        self.send("workspace/didChangeConfiguration", {"settings": {"gordon": {"lint": "on"}}})
        self.assertEqual(self.diagnostics()["diagnostics"], [])
        self.assertEqual(self.pending, [])
        self.open(dep.read_text(), dep.as_uri())
        [warning] = self.diagnostics(dep.as_uri())["diagnostics"]
        self.assertEqual(warning["code"], "self-assignment")
        self.assertFalse((app / "gordon.lock").exists())
        self.assertEqual(main.read_text(), "fn main() {}")
        self.stop()
