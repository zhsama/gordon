"""Exercise the publication boundary between a native build and its proof."""

import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

from gordon.verify.solver import Solver

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/gordon"


class VerifiedBuild(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="verified gordon ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.file = self.root / "main.gd"
        self.program = self.root / "binary"

    def verify(self, *args, status=0):
        result = subprocess.run([CLI, "verify", *args], capture_output=True, text=True,
                                timeout=15, cwd=self.root)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        return result.stdout if not status else result.stderr

    def test_exact_native_image_and_all_reachable_proofs(self):
        self.file.write_text("""
            fn value(x: i64) -> i64 ensures result == x + 1; { return x + 1; }
            fn unused() { println("not linked"); }
            fn main() -> i64 { assert(value(6) == 7); return value(22); }
        """)
        report = self.verify(self.file, "-o", self.program)
        self.assertIn("verified value", report)
        self.assertIn("verified main", report)
        self.assertNotIn("unused", report)
        plain = self.root / "plain"
        subprocess.run([CLI, "build", self.file, "-o", plain], check=True)
        self.assertEqual(self.program.read_bytes(), plain.read_bytes())
        self.assertEqual(subprocess.run([self.program], timeout=5).returncode, 23)

    def test_failed_obligations_leave_old_output_untouched(self):
        self.program.write_text("previous output")
        for source, error in [
            ("fn main() { assert(false); }", "cannot prove assertion"),
            ('fn main() { println("hello"); }', "unsupported"),
            ("fn spin(n:i64) { var i=n; while i>0 { i=i-1; } } fn main(){ spin(3); }", "termination"),
            ("var state: i64 = 1; fn main() {}", "mutable globals"),
            ("fn main() { return 3; }", "compilation failed"),
        ]:
            with self.subTest(source=source):
                self.file.write_text(source)
                self.assertIn(error, self.verify(self.file, "-o", self.program, status=1))
                self.assertEqual(self.program.read_text(), "previous output")
                self.assertEqual(set(self.root.iterdir()), {self.file, self.program})

    def test_contract_erasure_preserves_assertion_calls_and_requires_a_total_proof(self):
        self.file.write_text("""
            fn read_once() -> bool ensures result; {
                println(len(read_stdin()));
                return true;
            }
            fn down(x: i64) -> i64
                requires x >= 0;
                decreases x;
                ensures result == 7;
            {
                if x == 0 { return 7; }
                return down(x-1);
            }
            fn main() -> i64 {
                assert(read_once());
                return down(100);
            }
        """)
        self.assertIn("requires -o", self.verify(self.file, "--erase-contracts", status=2))
        plain = self.root / "regular"
        trace = self.root / "proof"
        self.verify(self.file, "--allow-io", "-o", plain)
        self.verify(self.file, "--allow-io", "--erase-contracts", "-o", self.program,
                    "--emit-smt", trace)
        self.assertIs(json.loads((trace / "report.json").read_text())["contracts_erased"], True)
        self.assertLess(self.program.stat().st_size, plain.stat().st_size)
        for program in (self.program, plain):
            result = subprocess.run([program], input=b"example", capture_output=True, timeout=3)
            self.assertEqual((result.returncode, result.stdout), (7, b"7\n"))
        previous = self.program.read_bytes()
        self.file.write_text(self.file.read_text().replace("return down(100)", "return down(-1)"))
        self.assertIn("precondition of down", self.verify(self.file, "--allow-io",
                      "--erase-contracts", "-o", self.program, status=1))
        self.assertEqual(self.program.read_bytes(), previous)

    def test_codegen_waits_for_driver_and_keeps_the_tree_it_printed(self):
        for response in (b"", b"invalid\n", b"keep-contracts\n", b"erase-contracts\n"):
            self.file.write_text("fn main() -> i64 ensures result == 11; { return 11; }")
            with subprocess.Popen([ROOT / "bin/gordonc", "--emit-ir", "--await-proof",
                                   self.file, "-o", self.program],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
                tree = json.loads(process.stdout.readline())
                self.assertEqual(len(tree["functions"][0]["ensures"]), 1)
                self.assertFalse(self.program.exists())
                self.file.write_text("fn main() -> i64 { return 42; }")
                process.communicate(response, timeout=3)
            if response in (b"", b"invalid\n"):
                self.assertNotEqual(process.returncode, 0)
                self.assertFalse(self.program.exists())
            else:
                self.assertEqual(process.returncode, 0)
                self.assertEqual(subprocess.run([self.program], timeout=3).returncode, 11)
                self.program.unlink()

    def test_source_alias_and_filtered_proof_cannot_publish(self):
        source = "fn main() {}"
        self.file.write_text(source)
        self.program.hardlink_to(self.file)
        self.assertIn("overwrite", self.verify(self.file, "-o", self.program, status=1))
        self.assertIn("not allowed", self.verify(self.file, "-o", self.program,
                                                "--function", "main", status=2))
        self.assertEqual(self.program.read_text(), source)

    def test_locked_package_requires_matching_lock_before_emitting(self):
        (self.root / "gordon.toml").write_text('[package]\nname = "proof"\nversion = "0.1.0"\n')
        (self.root / "src").mkdir()
        (self.root / "src/main.gd").write_text("fn main() { assert(2 * 2 == 4); }")
        self.assertIn("missing or stale", self.verify("--locked", "-o", self.program, status=1))
        self.assertFalse(self.program.exists())
        subprocess.run([CLI, "lock"], cwd=self.root, check=True, capture_output=True)
        self.assertIn("verified main", self.verify("--locked", "-o", self.program))
        subprocess.run([self.program], timeout=5, check=True)

    def test_smt_export_replays_with_the_recorded_results_and_exact_image_hash(self):
        trace = self.root / "trace"
        file = ROOT / "examples/proofs/choices.gd"
        self.verify(file, "--emit-smt", trace, "-o", self.program)
        run = json.loads((trace / "report.json").read_text())
        self.assertEqual(run["executable_sha256"], hashlib.sha256(self.program.read_bytes()).hexdigest())
        scripts = list(trace.glob("*.smt2"))
        self.assertEqual(len(scripts), len(run["reports"]))
        self.assertEqual(len(scripts), 4)
        for script in scripts:
            commands = script.read_text()
            expected = re.findall(r"^; expected (.+)$", commands, re.M)
            with Solver(5000) as z3:
                self.assertEqual(z3._eval(commands).splitlines(), expected)
        self.verify(file, "--emit-smt", trace, status=1)
        self.assertEqual(run, json.loads((trace / "report.json").read_text()))

    def test_project_outputs_cannot_replace_manifests_or_locks(self):
        self.invoke_new("new", "logic", "--lib")
        self.invoke_new("new", "app")
        app = self.root / "app"
        (app / "src/main.gd").write_text("fn main() { assert(true); }")
        subprocess.run([CLI, "add", "--path", "../logic"], cwd=app, check=True, capture_output=True)
        dependency = self.root / "logic"
        alias = self.root / "alias"
        alias.hardlink_to(dependency / "gordon.toml")
        (dependency / "gordon.lock").unlink(missing_ok=True)
        for output in (app / "gordon.toml", app / "gordon.lock",
                       dependency / "gordon.toml", dependency / "gordon.lock", alias):
            before = output.read_bytes() if output.exists() else None
            self.assertIn("overwrite", self.verify(app, "--locked", "-o", output, status=1))
            self.assertEqual(output.read_bytes() if output.exists() else None, before)

        # Managed new/legacy build caches are also protected for -o and --emit-smt,
        # while ordinary target/<name> paths outside target/gord[ao]n remain valid.
        for cache in ("target/gordon", "target/gordan"):
            sentinel = app / cache / "app"
            sentinel.parent.mkdir(parents=True)
            sentinel.write_bytes(b"cached-sentinel")
            self.assertIn("overwrite", self.verify(app, "--locked", "-o", sentinel, status=1))
            self.assertEqual(sentinel.read_bytes(), b"cached-sentinel")
            trace_dir = app / cache / "trace"
            self.assertIn("overwrite", self.verify(app, "--locked", "--emit-smt", trace_dir, status=1))
            self.assertFalse(trace_dir.exists())
        allowed = app / "target/verified_app"
        self.verify(app, "--locked", "-o", allowed)
        self.assertTrue(allowed.is_file())

    def test_termination_without_a_reachable_loop_backedge(self):
        self.file.write_text("""
            fn once(x: i64) {
                while true {
                    if x == 3 { return; }
                    if x != 3 { break; }
                    continue;
                }
            }
            fn main() { while true { break; } once(4); }
        """)
        self.verify(self.file, "-o", self.program)
        subprocess.run([self.program], check=True, timeout=3)
        self.file.write_text(self.file.read_text().replace("x != 3", "x != 4"))
        self.assertIn("termination", self.verify(self.file, "-o", self.program, status=1))

    def test_project_verification_excludes_only_unreachable_dependencies(self):
        self.invoke_new("new", "lib", "--lib")
        self.invoke_new("new", "app")
        (self.root / "lib/src/lib.gd").write_text("""
            fn lib_answer() -> i64 ensures result == 42; { return 42; }
            fn unused() { assert(false); }
        """)
        app = self.root / "app"
        subprocess.run([CLI, "add", "--path", "../lib"], cwd=app, check=True, capture_output=True)
        file = app / "src/main.gd"
        file.write_text("fn main() { assert(lib_answer() == 42); }")
        out = self.verify(app, "--locked")
        self.assertIn("verified lib_answer", out)
        self.assertNotIn("unused", out)
        self.assertIn("unused", self.verify(app, "--all", status=1))
        file.write_text("fn main() { unused(); }")
        self.assertIn("unused", self.verify(app, status=1))

    def invoke_new(self, *args):
        subprocess.run([CLI, *args], cwd=self.root, check=True, capture_output=True)
