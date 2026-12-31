"""Run lint through the installed CLI and real compiler in temporary projects."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

BIN = Path(__file__).resolve().parents[1] / "bin"
CLI = BIN / "gordan"


@unittest.skipUnless(CLI.is_file() and (BIN / "gordanc").is_file(), "native toolchain has not been built")
class LintTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="gordan lint ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def cli(self, *args, status=0, cwd=None, **env):
        result = subprocess.run([CLI, *args], cwd=cwd or self.root, capture_output=True,
                                text=True, timeout=15, env={**os.environ, **env})
        self.assertEqual(result.returncode, status, f"{args}\n{result.stdout}\n{result.stderr}")
        self.assertNotIn("Traceback", result.stderr)
        return result

    def source(self, text, name="sample.gd"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def warnings(self, *args, **kwargs):
        result = self.cli("lint", "--json", *args, **kwargs)
        return json.loads(result.stdout)["warnings"]

    def test_match_expression_reads_subject_and_each_result(self):
        path = self.source("""
enum Part { Left, Right(i64) }
fn f(p: Part)->i64 {
    let a = 40;
    let b = 42;
    let extra = 5;
    let s = p;
    return match s { Left => {a}, Right(x) => {b+x} };
}
""")
        warnings = self.warnings("--unused", path)
        self.assertEqual(len(warnings), 1, warnings)
        self.assertIn("extra", warnings[0]["message"])

    def test_several_files_share_types_and_report_compiler_byte_columns(self):
        helper = self.source('''fn inc(x: i64) -> i64 {
    var n = x;
    print("雪"); n = (n);
    return n;
}''', "other file.gd")
        entry = self.source('''fn main() {
    write_file("ran", "yes");
    print(inc(1));
    len("ignored");
}''')
        before = entry.read_bytes()
        column = len('    print("雪"); '.encode()) + 1
        plain = self.cli("lint", helper, entry)
        self.assertIn(f"{helper}:3:{column}: warning[self-assignment]", plain.stderr)
        self.assertIn("len()", plain.stderr)
        result = self.cli("lint", helper.name, "--json", entry.name, "--deny-warnings", status=1)
        self.assertEqual(result.stderr, "")
        warnings = json.loads(result.stdout)["warnings"]
        self.assertEqual([(w["function"], w["file"], w["line"], w["column"], w["code"]) for w in warnings],
                         [("inc", str(helper), 3, column, "self-assignment"),
                          ("main", str(entry), 4, 5, "discarded-result")])
        self.assertEqual(before, entry.read_bytes())
        self.assertFalse((self.root / "ran").exists())
        self.assertFalse((self.root / "a.out").exists())
        self.assertEqual(self.cli("check", helper, entry).stderr, "")

    def test_branch_comparison_uses_structure_and_contiguous_tests(self):
        source = self.source('''struct Box { name: str }
fn size(b: Box, x: i64) -> i64 {
    if ! (len(b.name) > x) { return 1; }
    else if x < 0 { return 2; }
    else if !(len(b.name) > (x)) { return 3; }
    if x == 0 { return x + 1; } else { return (x + 1); }
}''')
        warnings = self.warnings(source)
        self.assertEqual([(w["line"], w["code"]) for w in warnings],
                         [(5, "duplicate-condition"), (6, "identical-branches")])
        self.assertIn("3:5", warnings[0]["message"])

    def test_overflow_predicates_are_discardable_only_with_safe_arguments(self):
        source = self.source('''fn bounds(x: i64, y: i64) {
    add_fits(x, y);
    checked_add(x, y);
    checked_sub(x, y);
    checked_mul(x, y);
    add_fits(checked_mul(x, y), 1);
    sub_fits(x, 1 / y);
    if mul_fits(x, y) {} else if mul_fits(x, y) {}
    if sub_fits(x, y) {} else if sub_fits(y, x) {}
    else if sub_fits(x, y) {}
}''')
        warnings = self.warnings(source, "--deny-warnings", status=1)
        self.assertEqual([(w["line"], w["code"]) for w in warnings],
                         [(2, "discarded-result"), (8, "duplicate-condition"), (10, "duplicate-condition")])

    def test_state_changes_traps_and_nontrivial_arguments_are_not_pure(self):
        source = self.source('''var ready: bool = false;
fn change() -> bool { ready = !ready; return false; }
fn read() -> str { return read_stdin(); }
fn sample(a: vec, i: i64) -> i64 {
    a[i] = a[i];
    parse_int("invalid");
    len(read());
    len(read_stdin());
    len(slice("x", 0, i));
    len(arg(i));
    vec(i);
    if ready {} else if change() {} else if ready {}
    if change() {} else if change() {}
    if ready {} else { ready = true; if ready {} }
    if i < 1 {} else if i <= 1 {}
    if change() { return 1; } else { return 1; }
}
fn divide(a: vec, i: i64) -> i64 {
    if 2 / i == 1 { return 0; } else { return 0; }
}
fn access(a: vec, i: i64) -> i64 {
    if ready { return a[i]; } else { return a[i]; }
}''')
        self.assertEqual(self.warnings(source, "--deny-warnings"), [])

    def test_block_exits_warn_once_per_tail_and_visit_every_match_arm(self):
        source = self.source('''enum Mode { Wait, Stop }
fn visit(mode: Mode, ok: bool) {
    match mode {
        Wait => {}
        Stop => { return; print(1); argc(); }
    }
    for i in 0..3 {
        if ok { continue; } else { break; }
        print(i);
    }
    argc();
    arena {
        match mode {
            Wait => { if ok { return; } else { panic("stop"); } }
            Stop => { exit(0); }
        }
    }
    print(2);
    print(3);
}''')
        warnings = self.warnings(source)
        self.assertEqual([(w["line"], w["code"]) for w in warnings],
                         [(5, "unreachable"), (9, "unreachable"), (11, "discarded-result"), (18, "unreachable")])

    def test_unused_locals_respect_scopes_contracts_writes_and_range_lowering(self):
        source = self.source('''var amount: i64 = 1;
fn sample(ok: bool, param: i64) {
    if ok { let amount = amount; } else { let amount = 1; print(amount); }
    let _ignored = 1;
    let a = vec(3);
    let index = 0;
    a[index] = 2;
    let high = 3;
    let goal = 0;
    while ok invariant high > 0; decreases goal; { break; }
    for unused in 0..2 {}
    let zero = 0;
    assert(forall(i in 0..2, i >= zero));
    var count = 0;
    count = 1;
    let input = read_stdin();
}''')
        self.assertEqual(self.warnings(source), [])
        warnings = self.warnings("--unused", source)
        self.assertEqual([(w["code"], w["line"]) for w in warnings],
                         [("unused-binding", 3), ("unused-binding", 14), ("unused-binding", 16)])
        self.assertIn("input", warnings[-1]["message"])

    def workspace(self):
        self.source('[workspace]\nmembers=["lib","app"]\n', "gordan.toml")
        self.source('[package]\nname="number"\nversion="0.1.0"\n', "lib/gordan.toml")
        self.source('[package]\nname="client"\nversion="0.1.0"\n'
                    '[dependencies]\nnumber={path="../lib"}\n', "app/gordan.toml")
        lib = self.source('fn answer() -> i64 { argc(); return 42; }', "lib/src/lib.gd")
        app = self.source('fn main() { var n = answer(); n = n; }', "app/src/main.gd")
        self.source('fn test_unused() { argc(); }', "app/tests/more.gd")
        return lib, app

    def test_workspace_outputs_one_report_and_limits_each_member_to_its_own_sources(self):
        lib, app = self.workspace()
        result = self.warnings("--workspace", "--deny-warnings", status=1)
        self.assertEqual([w["file"] for w in result], [str(lib), str(app)])
        self.assertEqual(self.warnings("--package", "client", cwd=lib.parent), result[1:])
        self.assertEqual(self.warnings("--package=client", "--package=number"), result)
        self.assertEqual(self.warnings("app"), result[1:])
        self.assertEqual(self.warnings(cwd=app.parent), result[1:])
        self.assertEqual(list(self.root.rglob("gordan.lock")), [])
        self.assertEqual(list(self.root.rglob("target")), [])
        self.assertIn("--workspace", self.cli("lint", "--json", status=1).stderr)
        self.cli("lint", "--workspace", app, status=2)
        self.cli("lint", "--locked", app, status=2)
        self.cli("lint", "app", lib, status=2)

    def test_locked_checks_dependency_contents_and_never_updates_locks(self):
        lib, app = self.workspace()
        self.assertIn("missing", self.cli("lint", "app", "--locked", status=1).stderr)
        self.assertFalse((self.root / "app/gordan.lock").exists())
        self.cli("lock", "--workspace")
        lock = self.root / "app/gordan.lock"
        original = lock.read_bytes()
        self.assertEqual(len(self.warnings("--locked", "--workspace")), 2)
        lib.write_text("fn answer() -> i64 { return 23; }")
        result = self.cli("lint", "--json", "--locked", "--workspace", status=1)
        self.assertIn("stale", result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(self.warnings("app")[0]["file"], str(app))
        self.assertEqual(lock.read_bytes(), original)
        lib.write_text("fn answer() -> i64 { return false; }")
        failed = self.cli("lint", "--json", "app", status=1)
        self.assertEqual(failed.stdout, "")
        self.assertIn(f"{lib}:1:", failed.stderr)

    def test_compiler_failures_are_not_clean_reports(self):
        source = self.source("fn f() {}")
        compiler = self.source("#!/bin/sh\nexit 23\n", "custom")
        compiler.chmod(0o755)
        failed = self.cli("lint", "--json", source, GORDANC="./custom", status=23)
        self.assertEqual(failed.stdout, "")
        compiler.write_text("""#!/bin/sh
echo '{"version":2,"functions":[]}'
""")
        result = self.cli("lint", "--json", source, GORDANC="./custom", status=1)
        self.assertIn("compiler IR", result.stderr)
        self.assertEqual(result.stdout, "")
