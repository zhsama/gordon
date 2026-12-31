"""File-local spelling must disappear before specialization, proof and code generation."""

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/gordon"
CC = ROOT / "bin/gordonc"


class Imports(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="gordon imports ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.app = self.root / "main.gd"
        self.lib = self.root / "lib.gd"
        self.out = self.root / "app"

    def invoke(self, *args, status=0):
        proc = subprocess.run(args, cwd=self.root, capture_output=True, text=True, timeout=45)
        self.assertEqual(proc.returncode, status, proc.stdout + proc.stderr)
        return proc.stderr if status else proc.stdout

    def test_file_scope_order_and_template_identity(self):
        self.lib.write_text("""
            use right::Point;
            use name::take as unwrap;
            struct left::Point { x: i64 }
            struct right::Point { x: i64, y: i64 }
            enum name::Box[T] { name::Some(T), name::Empty }
            fn name::take[T](value: name::Box[T], fallback: T) -> T {
                match value {
                    name::Some(v) => {return v;}
                    name::Empty => {return fallback;}
                }
            }
            fn other() -> i64 {
                let p = unwrap(name::Some(Point(4, 5)), Point(0, 0));
                return p.x + p.y;
            }
        """)
        self.app.write_text("""
            use left::Point;
            use right::Point as Screen;
            use name::Box;
            use name::Some as Entry;
            use name::take;
            fn main() {
                let p: Box[Screen] = Entry(Screen(3, 32));
                let q = take[right::Point](p, Screen(0, 0));
                println(other() + q.y + Point(1).x);
            }
        """)
        for inputs in ((self.lib, self.app), (self.app, self.lib)):
            ir = json.loads(self.invoke(CC, "--dump-ir", *inputs))
            self.assertEqual({t["name"]: t["instances"] for t in ir["templates"]},
                             {"name::Box": 1, "name::take": 1})
            self.assertIn("name::take[right::Point]", [fn["name"] for fn in ir["functions"]])
            self.invoke(CC, *inputs, "-o", self.out)
            self.assertEqual(self.invoke(self.out), "42\n")

    def test_locked_dependencies_proof_and_replay(self):
        source = ROOT / "examples/names"
        shutil.copytree(source, self.root, dirs_exist_ok=True, ignore=shutil.ignore_patterns("target"))
        path = self.root / "src/main.gd"
        path.write_text("""
            use metric::Point;
            use pixels::Point as Pixel;
            use metric::x;
            use pixels::x as column;
            fn main() {
                let paper = Point(7, 4);
                let screen = Pixel(14, 8);
                assert(column(screen) == x(paper) * 2);
            }
        """)
        proof = self.root / "proof"
        report = self.invoke(CLI, "verify", "--total", "--locked", "--emit-smt", proof,
                             "--erase-contracts", "-o", self.out)
        self.assertIn("verified metric::x", report)
        self.assertIn("verified pixels::x", report)
        self.invoke(self.out)
        self.invoke(CLI, "replay", proof, "--source", ".", "--locked", "--binary", self.out)
        self.invoke(CLI, "verify", "--locked", "--function", "pixels::x")
        self.assertIn("column", self.invoke(CLI, "verify", "--locked", "--function", "column", status=1))

    def test_contextual_names_and_fields_with_the_same_spelling(self):
        self.app.write_text("""
            use // trailing comment
                nested::api::use as as;
            use nested::len as length;
            use state::answer;
            use state::limit as _;
            struct Row { as: i64, answer: i64 }
            fn nested::api::use(v: Row) -> i64 {return v.as + v.answer;}
            fn nested::len() -> i64 {return 2;}
            fn use() -> i64 {return length();}
            var state::answer: i64 = 0;
            const state::limit: i64 = 40;
            fn main() {answer = as(Row(_, use())); println(answer);}
        """)
        self.invoke(CC, self.app, "-o", self.out)
        self.assertEqual(self.invoke(self.out), "42\n")

    def test_aliases_are_not_declarations_or_entry_points(self):
        self.app.write_text("""
            use lib::normal as test_alias;
            use lib::work as bench_alias;
            fn lib::normal() {assert(1 == 1);}
            fn lib::work() {}
            fn suite::test_actual() {test_alias();}
            fn bench_actual() {bench_alias();}
        """)
        self.assertEqual(self.invoke(CLI, "test", self.app, "--list").splitlines(), ["suite::test_actual"])
        self.assertEqual(self.invoke(CLI, "bench", self.app, "--list").splitlines(), ["bench_actual"])
        self.invoke(CLI, "test", self.app)
        self.invoke(CC, "--entry", "lib::normal", self.app, "-o", self.out)
        self.invoke(CC, "--entry", "test_alias", self.app, "-o", self.out, status=1)
        self.lib.write_text("fn other() {test_alias();}")
        self.assertIn("test_alias", self.invoke(CC, "--check", "--lib", self.app, self.lib, status=1))

    def test_conflicts_in_every_binding_context(self):
        self.lib.write_text("const lib::x: i64 = 1;")
        for decl in (
            "fn f(x:i64){}",
            "fn f(){let x=2;}",
            "fn f(){var x=2;}",
            "fn f(){for x in 0..2{}}",
            "fn f(){assert(forall(x in 0..1, x == 0));}",
            "fn f(){let y=fold_left(i in 0..2, x=0, x+i);}",
            "enum E{Some(i64)} fn f(e:E){match e{Some(x)=>{}}}",
            "struct S[x]{v:x}",
            "fn f[x](v:x){}",
        ):
            with self.subTest(decl=decl):
                self.app.write_text("use lib::x;\n" + decl)
                error = self.invoke(CC, "--check", "--lib", self.app, self.lib, status=1)
                self.assertIn("main.gd:2:", error)
                self.assertIn("local name conflicts with import: x", error)
        for decl in ("fn x(){}", "struct x[T]{v:T}", "enum E{x}", "enum E[T]{x(T)}"):
            with self.subTest(decl=decl):
                self.app.write_text("use lib::x;\n")
                extra = self.root / "later.gd"
                extra.write_text(decl)
                error = self.invoke(CC, "--check", "--lib", self.app, self.lib, extra, status=1)
                self.assertIn("main.gd:1:5: error: import conflicts with top-level name: x", error)

    def test_deferred_diagnostics_distinguish_alias_and_target_locations(self):
        self.app.write_text("use m::f as\n    taken;\n")
        self.lib.write_text("fn m::f(){} fn taken(){}")
        error = self.invoke(CC, "--check", "--lib", self.app, self.lib, status=1)
        self.assertIn("main.gd:2:5: error: import conflicts with top-level name: taken", error)
        self.lib.write_text("fn other(){}")
        error = self.invoke(CC, "--check", "--lib", self.app, self.lib, status=1)
        self.assertIn("main.gd:1:5: error: unknown import: m::f", error)

    def test_invalid_prefix_and_unknown_targets_even_if_unused(self):
        for source, message in (
            ("use x;", "expected a qualified name"),
            ("use a::x as a::b;", "expected an unqualified alias"),
            ("use a::x as let;", "expected an unqualified alias"),
            ("use a::assert;", "reserved import name"),
            ("use a::x; use b::x;", "duplicate import name: x"),
            ("use a::x as y; use b::y;", "duplicate import name: y"),
            ("fn f(){} use a::x;", "must precede"),
            ("// 用户注释\r\nuse missing::X;", "main.gd:2:5: error: unknown import: missing::X"),
        ):
            with self.subTest(source=source):
                self.app.write_text(source, encoding="utf-8")
                self.assertIn(message, self.invoke(CC, "--check", "--lib", self.app, status=1))

    def test_name_pool_growth_does_not_leak_aliases_to_next_file(self):
        n = 8400
        self.app.write_text("".join(f"use lib::item{i};\n" for i in range(n)) +
                            f"fn main(){{println(item1 + item{n-1} + pick());}}")
        self.lib.write_text("use lib::item0 as item1;\n" +
                            "".join(f"const lib::item{i}:i64={i};\n" for i in range(n)) +
                            "fn pick()->i64{return item1;}")
        self.invoke(CC, self.app, self.lib, "-o", self.out)
        self.assertEqual(self.invoke(self.out), f"{n}\n")


if __name__ == "__main__":
    unittest.main()
