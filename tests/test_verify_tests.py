"""Prove project test entries and replay their evidence without running user code."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/gordan"


class TestEntryProofs(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="gordan tests "))).resolve()
        self.app = self.package("app", "fn helper() {}")
        self.suite = self.app / "tests/nested/cases.gd"
        self.suite.parent.mkdir(parents=True)
        self.trace = self.root / "trace"

    def package(self, name, source):
        path = self.root / name
        (path / "src").mkdir(parents=True)
        (path / "src/lib.gd").write_text(source)
        (path / "gordan.toml").write_text(f'[package]\nname = "{name}"\nversion = "1.0.0"\n')
        return path

    def cli(self, *args, cwd=None, status=0, **env):
        result = subprocess.run([CLI, *args], cwd=cwd or self.app, env={**os.environ, **env},
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, status, f"{args}\n{result.stdout}{result.stderr}")
        self.assertNotIn("Traceback", result.stderr)
        self.assertNotIn("RAN USER CODE", result.stdout + result.stderr)
        return result.stderr if status else result.stdout

    def test_discovery_matches_test_and_only_proves_the_local_entries_and_callees(self):
        dep = self.package("dep", """
            fn dep::answer() -> i64 ensures result == 42; { return 42; }
            fn dep::test_hidden() { assert(false); }
        """)
        (dep / "tests").mkdir()
        (dep / "tests/broken.gd").write_text("fn invalid(")
        with (self.app / "gordan.toml").open("a") as manifest:
            manifest.write('[dependencies]\ndep = {path = "../dep"}\n')
        (self.app / "src/main.gd").write_text("""
            fn main() { assert(false); }
            fn test_inline() { helper(); }
            extern "C" fn test_foreign() -> i64;
        """)
        self.suite.write_text("""
            // fn test_comment() {}
            fn unused() { assert(false); }
            fn bridge() { assert(dep::answer() == 42); }
            fn app::test_value() -> i64 ensures result == 0; { bridge(); return 0; }
        """)
        entries = self.cli("test", "--list").splitlines()
        self.assertEqual(entries, ["app::test_value", "test_inline"])
        self.cli("verify", "--tests", "--locked", status=1)
        self.cli("lock")
        self.cli("verify", self.app, "--tests", "--locked", "--total", "-j2", "--emit-smt", self.trace)
        report = json.loads((self.trace / "report.json").read_bytes())
        self.assertEqual(report["roots"], entries)
        self.assertCountEqual([r["name"] for r in report["reports"]],
                              [*entries, "helper", "bridge", "dep::answer"])
        self.assertIn("replayed 5 functions", self.cli("replay", self.trace, GORDANC="missing"))
        self.assertIn("source matched", self.cli("replay", self.trace, "--source", self.app, "--locked"))
        for name in ("helper", "dep::test_hidden", "test_foreign", "test_value"):
            with self.subTest(name=name):
                self.assertIn("not a test entry", self.cli("verify", "--tests", "--function", name, status=1))
        self.suite.write_text(self.suite.read_text().replace("== 42", "== 43"))
        self.assertIn("does not match", self.cli("replay", self.trace, "--source", self.app, "--locked", status=1))
        error = self.cli("verify", "--tests", "-j2", status=1)
        self.assertIn("bridge: cannot prove assertion", error)
        self.assertIn("counterexample", error)

    def test_only_selected_test_entries_must_return_zero_on_all_paths(self):
        self.suite.write_text("""
            fn test_bad() -> i64 ensures result == 7; { return 7; }
            fn test_ok() -> i64 {
                if test_bad() == 7 { return 0; }
                return -1;
            }
        """)
        out = self.cli("verify", "--tests", "--function", "test_ok", "--emit-smt", self.trace)
        self.assertIn("zero test result", out)
        self.assertIn("source matched", self.cli("replay", self.trace, "--source", self.app))
        error = self.cli("verify", "--tests", status=1)
        self.assertIn("test_bad: cannot prove zero test result", error)
        self.assertIn("test returned 7", error)
        self.suite.write_text("""
            fn test_input() -> i64 {
                if argc() != 3 { return 0; }
                return -1;
            }
        """)
        self.assertIn("cannot prove zero test result",
                      self.cli("verify", "--tests", "--allow-io", status=1))

    def test_exact_selection_and_io_are_preserved_across_relocation(self):
        self.suite.write_text("""
            fn test_ok() { println("RAN USER CODE"); }
            fn test_ok_extra() { assert(false); }
        """)
        args = ("verify", "--tests", "--function", "test_ok")
        self.assertIn("--allow-io", self.cli(*args, status=1))
        self.cli(*args, "--allow-io", "--emit-smt", self.trace)
        self.assertFalse((self.app / "target").exists())
        self.assertFalse((self.app / "gordan.lock").exists())
        moved = self.app.rename(self.root / "moved")
        out = self.cli("replay", self.trace, "--source", moved, "-j2", cwd=moved)
        self.assertIn("assumption: standard I/O", out)
        self.assertIn("replayed 1 function", out)
        self.assertIn("source matched", out)
        self.cli("replay", self.trace, "--source", "src/lib.gd", "tests/nested/cases.gd", cwd=moved, status=1)
        self.assertIn("cannot prove assertion", self.cli("verify", "--tests", "--allow-io", cwd=moved, status=1))
        suite = moved / self.suite.relative_to(self.app)
        suite.write_text(suite.read_text().replace("assert(false)", "assert(true)"))
        self.assertIn("does not match", self.cli("replay", self.trace, "--source", moved, cwd=moved, status=1))

    def test_record_cannot_promote_one_test_to_the_whole_suite(self):
        self.suite.write_text("fn test_one() {} fn test_two() { assert(false); }")
        self.cli("verify", "--tests", "--function", "test_one", "--emit-smt", self.trace)
        path = self.trace / "report.json"
        report = json.loads(path.read_bytes())
        for changes in ({"test_function": "test_two"}, {"roots": None}, {"executable_sha256": "0" * 64},
                        {"roots": ["helper"], "test_function": "helper"}, {"test_function": None}):
            with self.subTest(changes=changes):
                path.write_text(json.dumps({**report, **changes}))
                path.with_suffix(".sha256").write_text(hashlib.sha256(path.read_bytes()).hexdigest() + "\n")
                self.cli("replay", self.trace, "--source", self.app, status=1)

    def test_workspace_members_and_package_relative_record(self):
        self.package("other", "fn test_other() { assert(true); }")
        self.suite.write_text("fn test_local() { assert(true); }")
        (self.root / "gordan.toml").write_text('[workspace]\nmembers = ["app", "other"]\n')
        self.cli("lock", "--workspace")
        out = self.cli("verify", "--workspace", "--tests", "--locked", "--total", "-j2", cwd=self.root)
        self.assertLess(out.index("test_local"), out.index("test_other"))
        self.cli("verify", "--tests", "--workspace", "--emit-smt", "proof", status=1)
        self.cli("verify", "--package", "app", "--tests", "--emit-smt", "proof", cwd=self.root)
        self.assertIn("source matched", self.cli("replay", "app/proof", "--source", "app", cwd=self.root))
        self.suite.unlink()
        self.assertIn("no test_", self.cli("verify", "--tests", "--workspace", status=1))

    def test_project_only_no_executable_no_empty_or_invalid_entries(self):
        self.assertIn("no test_", self.cli("verify", "--tests", status=1))
        for args in (("--all",), ("-o", "image"), ("src/lib.gd",)):
            with self.subTest(args=args):
                self.assertIn("--tests", self.cli("verify", "--tests", *args, status=2))
        self.assertFalse((self.app / "image").exists())
        for declaration in ("fn test_bad(x:i64) {}", "fn test_bad()->bool { return true; }",
                            "fn test_bad[T](x:T) {}"):
            with self.subTest(declaration=declaration):
                self.suite.write_text(declaration)
                self.assertIn("test entry", self.cli("verify", "--tests", status=1))
        self.suite.write_text("fn test_loop() { var n = 2; while n > 0 { n = n - 1; } }")
        self.assertIn("partial correctness only", self.cli("verify", "--tests"))
        self.assertIn("cannot prove termination", self.cli("verify", "--tests", "--total", status=1))

    def test_ordinary_project_proof_still_ignores_the_suite(self):
        (self.app / "src/lib.gd").write_text("fn test_inline() { assert(true); }")
        self.suite.write_text("fn test_incomplete(")
        self.cli("verify", "--emit-smt", self.trace)
        self.assertIn("source matched", self.cli("replay", self.trace, "--source", "."))
        self.assertIn("compilation failed", self.cli("verify", "--tests", status=1))

    def test_contextual_generic_calls_in_std(self):
        out = self.cli("verify", ROOT / "std", "--tests", "--function", "test_result_optional_value",
                       "--locked", "--total", "--emit-smt", self.trace)
        self.assertIn("verified _check_optional_result", out)
        self.assertIn("std::is_ok[std::Option[i64],str]", out)
        self.assertIn("source matched", self.cli("replay", self.trace, "--source", ROOT / "std", "--locked"))
