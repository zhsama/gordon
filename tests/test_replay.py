"""Recheck real proofs offline and bind them to recompiled sources on request."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from gordon.replay import _replay
from gordon.verify.engine import VerificationError
from gordon.verify.solver import Solver


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/gordon"


class ReplayCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="gordon replay ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.trace = self.root / "trace"
        self.binary = self.root / "image"
        self.source = self.root / "输入 'quoted'.gd"
        self.report = self.trace / "report.json"
        self.ir = self.trace / "program.json"

    def cli(self, command, *args, status=0):
        env = os.environ.copy()
        if command == "replay" and "--source" not in args:
            env["GORDONC"] = str(self.root / "missing compiler")
        result = subprocess.run([CLI, command, *args], cwd=self.root, env=env,
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        if status:
            self.assertEqual(result.stdout, "")
            return result.stderr
        return result.stdout

    def emit(self, source="fn main() { assert(true); }", *flags):
        self.source.write_text(source)
        self.cli("verify", self.source, *flags, "--emit-smt", self.trace)
        self.source.unlink()
        return json.loads(self.report.read_bytes())

    def update_report(self, data):
        self.report.write_text(json.dumps(data))
        digest = hashlib.sha256(self.report.read_bytes()).hexdigest()
        (self.trace / "report.sha256").write_text(digest + "\n")

    def replay_with_timeouts(self, count, *fragments):
        evaluate = Solver._eval
        hits = set()

        def interrupt(solver, commands):
            if (len(hits) < count and solver not in hits
                    and all(fragment in commands for fragment in fragments)):
                hits.add(solver)
                # Keep the declarations and push/pop balanced in the real solver.
                evaluate(solver, commands.split("(check-sat", 1)[0])
                return "unknown"
            if commands == "(get-info :reason-unknown)":
                return "timeout"
            return evaluate(solver, commands)

        try:
            with patch.object(Solver, "_eval", interrupt):
                _replay(self.trace, None)
        finally:
            self.assertEqual(len(hits), count)


class ReplayTests(ReplayCase):
    def test_filtered_nested_calls_preserve_entry_order_locations_and_io(self):
        self.emit("""
            fn entry() { middle(read_stdin()); }
            fn unused() { assert(false); }
            fn middle(data: str) { leaf::check(len(data)); }
            fn leaf::check(n: i64) requires n >= 0; { assert(n >= 0); }
        """, "--function", "entry", "--allow-io", "--total", "--timeout-ms", "3210")
        moved = self.trace.rename(self.root / "moved")
        before = {p: p.read_bytes() for p in moved.iterdir()}
        out = self.cli("replay", moved)
        self.assertIn("assumption: standard I/O", out)
        self.assertIn("leaf::check", out)
        self.assertIn("replayed 3", out)
        self.assertNotIn("unused", out)
        self.assertEqual(before, {p: p.read_bytes() for p in moved.iterdir()})

    def test_quantified_trace_and_optional_binary_digest(self):
        self.cli("verify", ROOT / "examples/proofs/quantified.gd",
                 "-o", self.binary, "--erase-contracts", "--emit-smt", self.trace)
        self.binary.chmod(0o600)
        out = self.cli("replay", self.trace, "--binary", self.binary)
        self.assertIn("verified first_negative", out)
        self.assertIn("--erase-contracts", out)
        self.assertIn("SHA-256 matched", out)
        self.binary.write_bytes(self.binary.read_bytes() + b"!")
        self.assertIn("SHA-256 mismatch",
                      self.cli("replay", self.trace, "--binary", self.binary, status=1))
        self.binary.unlink()
        self.assertIn("not checked", self.cli("replay", self.trace))

    def test_source_matches_typed_program_and_rebuilds_without_running_images(self):
        program = "fn main() { assert(true); } fn unused() -> i64 { return 3; }"
        data = self.emit(program, "-o", self.binary, "--erase-contracts")
        self.binary.chmod(0o600)
        before = self.binary.read_bytes()
        moved = self.root / "elsewhere" / self.source.name
        moved.parent.mkdir()
        moved.write_text(program + "\n// packaged copy\n")
        args = ("replay", self.trace, "--source", moved)
        out = self.cli(*args, "--binary", self.binary)
        self.assertIn("source matched", out)
        self.assertIn("rebuilt executable SHA-256 matched", out)
        self.assertIn("--erase-contracts", out)
        moved.write_text(program.replace("return 3", "return 4"))
        self.assertIn("does not match", self.cli(*args, status=1))
        moved.write_text("fn main(")
        self.assertIn("compilation failed", self.cli(*args, status=1))
        moved.unlink()
        self.cli(*args, status=1)
        self.assertEqual(before, self.binary.read_bytes())
        self.assertEqual(data, json.loads(self.report.read_bytes()))

    def test_rebuilt_digest_is_independent_of_the_recorded_digest_and_external_image(self):
        program = "fn main() -> i64 { return 12; }"
        data = self.emit(program, "-o", self.binary)
        self.source.write_text(program)
        self.binary.unlink()
        self.update_report(dict(data, executable_sha256="0" * 64))
        self.assertIn("not checked", self.cli("replay", self.trace))
        self.assertIn("rebuilt executable SHA-256 mismatch",
                      self.cli("replay", self.trace, "--source", self.source, status=1))

    def test_source_preserves_basename_and_file_partition_for_multiple_inputs(self):
        first, second = (self.root / sub / "lib.gd" for sub in ("foo", "bar"))
        for path, name in ((first, "left"), (second, "right")):
            path.parent.mkdir()
            path.write_text(f"fn {name}() {{}}\n")
        self.cli("verify", first, second, "--emit-smt", self.trace)
        args = ("replay", self.trace, "--source", first)
        self.assertIn("source matched", self.cli(*args, second))
        renamed = second.rename(second.with_name("other.gd"))
        self.assertIn("does not match", self.cli(*args, renamed, status=1))
        self.cli(*args, "--locked", status=2)
        self.cli("replay", self.trace, "--locked", status=2)
        ir = json.loads(self.ir.read_bytes())
        ir["functions"][1]["file"] = ir["functions"][0]["file"]
        self.ir.write_text(json.dumps(ir))
        data = json.loads(self.report.read_bytes())
        self.update_report(dict(data, program_sha256=hashlib.sha256(self.ir.read_bytes()).hexdigest()))
        self.assertIn("does not match", self.cli(*args, renamed.rename(second), status=1))

    def test_relocated_generic_project_and_locked_replay(self):
        project = ROOT / "examples/generics"
        self.cli("verify", project, "--locked", "--allow-io", "-o", self.binary, "--emit-smt", self.trace)
        moved = self.root / "project"
        shutil.copytree(project / "src", moved / "src")
        for name in ("gordon.toml", "gordon.lock"):
            shutil.copyfile(project / name, moved / name)
        args = ("replay", self.trace, "--source", moved)
        self.assertIn("rebuilt executable SHA-256 matched", self.cli(*args, "--locked"))
        lock = moved / "gordon.lock"
        old = lock.read_bytes() + b"# stale\n"
        lock.write_bytes(old)
        self.assertIn("missing or stale", self.cli(*args, "--locked", status=1))
        self.assertEqual(old, lock.read_bytes())
        self.assertIn("source matched", self.cli(*args))

    def test_transient_timeout_cannot_change_successful_evidence(self):
        data = self.emit("""
            fn scalar(n: i64) { assert(n == n); }
            fn lemma(n: i64) requires forall(i in 0..n, i >= 0); {
                assert(forall(j in 0..n, j >= 0));
            }
        """)
        for query in ("(check-sat)", "(check-sat-using (then", "(check-sat-using qfaufbv)"):
            with self.subTest(query=query):
                self.replay_with_timeouts(1, query)
                with self.assertRaisesRegex(VerificationError, "unknown.*timeout"):
                    self.replay_with_timeouts(2, query)

        # An inconclusive trial cannot mask a counterexample on the final pass.
        ir = json.loads(self.ir.read_bytes())
        ir["functions"][1]["body"][0]["value"]["args"][0]["body"]["op"] = ">"
        self.ir.write_text(json.dumps(ir))
        self.update_report(dict(data, program_sha256=hashlib.sha256(self.ir.read_bytes()).hexdigest()))
        with self.assertRaisesRegex(VerificationError, "cannot prove assertion; counterexample"):
            self.replay_with_timeouts(2, "(check-sat-using qfaufbv)")

    def test_erasure_requires_an_executable_record_and_an_explicit_boolean(self):
        data = self.emit()
        for value in (True, 0, None):
            with self.subTest(value=value):
                self.update_report(dict(data, contracts_erased=value))
                self.assertIn("contracts_erased", self.cli("replay", self.trace, status=1))
        del data["contracts_erased"]
        self.update_report(data)
        self.cli("replay", self.trace, status=1)

    def test_project_roots_include_unused_local_functions_but_not_unused_dependencies(self):
        for name in ("app", "lib"):
            directory = self.root / name
            (directory / "src").mkdir(parents=True)
            manifest = f'[package]\nname = "{name}"\nversion = "1.0.0"\n'
            if name == "app":
                manifest += '[dependencies]\nlib = { path = "../lib" }\n'
            (directory / "gordon.toml").write_text(manifest)
        (self.root / "app/src/main.gd").write_text("fn main() { entry(); } fn local() { assert(true); }")
        (self.root / "lib/src/lib.gd").write_text("fn entry() {} fn invalid() { assert(false); }")
        self.cli("verify", "app", "--emit-smt", self.trace)
        out = self.cli("replay", self.trace)
        self.assertIn("verified local", out)
        self.assertIn("checked entry", out)
        self.assertNotIn("invalid", out)

    def test_total_and_binary_require_the_recorded_guarantees(self):
        data = self.emit("fn spin(n: i64) { var i=n; while i>0 { i=i-1; } }")
        self.assertIn("partial correctness only", self.cli("replay", self.trace))
        self.assertIn("no executable", self.cli("replay", self.trace, "--binary", CLI, status=1))
        self.update_report(dict(data, total=True))
        self.assertIn("termination", self.cli("replay", self.trace, status=1))
        self.update_report(dict(data, executable_sha256="0" * 64))
        self.assertIn("executable", self.cli("replay", self.trace, status=1))

    def test_ir_is_reproved_even_if_both_digests_are_updated(self):
        data = self.emit()
        ir = json.loads(self.ir.read_bytes())
        ir["functions"][0]["body"][0]["value"]["args"][0]["value"] = False
        self.ir.write_text(json.dumps(ir))
        self.assertIn("program.json SHA-256 mismatch", self.cli("replay", self.trace, status=1))
        self.update_report(dict(data, program_sha256=hashlib.sha256(self.ir.read_bytes()).hexdigest()))
        self.assertIn("cannot prove assertion", self.cli("replay", self.trace, status=1))

    def test_report_digest_scope_and_exact_statistics(self):
        data = self.emit("fn main() { assert(true); } fn helper() {}")
        self.report.write_text(json.dumps(dict(data, allow_io=True)))
        self.assertIn("report.json SHA-256 mismatch", self.cli("replay", self.trace, status=1))
        for changes in (dict(roots=["main"]), dict(roots=["main", "main"]), dict(allow_io=1),
                        dict(timeout_ms=True), dict(version=2), dict(reports=data["reports"][1:])):
            with self.subTest(changes=changes):
                self.update_report(dict(data, **changes))
                self.cli("replay", self.trace, status=1)
        data["reports"][0]["obligations"]["assertion"] = True
        self.update_report(data)
        self.assertIn("results differ", self.cli("replay", self.trace, status=1))

    def test_whole_script_including_labels_responses_and_trailing_bytes(self):
        self.emit()
        script, = self.trace.glob("*.smt2")
        original = script.read_bytes()
        for changed in (original.replace(b"assertion", b"other"),
                        original.replace(b"expected unsat", b"expected sat"),
                        original.replace(b"\n", b"\r\n"), original + b"(exit)\n"):
            with self.subTest(tail=changed[-20:]):
                script.write_bytes(changed)
                self.assertIn("SMT trace mismatch", self.cli("replay", self.trace, status=1))
                self.assertEqual(script.read_bytes(), changed)

    def test_incomplete_and_extraneous_files(self):
        self.emit()
        for path in sorted(self.trace.iterdir()):
            with self.subTest(missing=path.name):
                saved = path.rename(self.root / path.name)
                self.cli("replay", self.trace, status=1)
                saved.rename(path)
        (self.trace / "extra.smt2").touch()
        self.assertIn("unexpected", self.cli("replay", self.trace, status=1))

    def test_links_and_special_files_never_substitute_for_evidence(self):
        self.emit("fn main() {}", "-o", self.binary)
        alias = self.root / "alias"
        alias.symlink_to(self.root)
        self.cli("replay", alias / self.trace.name, status=1)
        self.cli("replay", self.trace, "--binary", alias / self.binary.name, status=1)
        script, = self.trace.glob("*.smt2")
        for path in (self.report, self.ir, script, self.binary):
            with self.subTest(link=path.name):
                saved = path.rename(self.root / "saved")
                path.symlink_to(saved)
                self.cli("replay", self.trace, "--binary", self.binary, status=1)
                path.unlink()
                saved.rename(path)
        (self.root / "duplicate").hardlink_to(script)
        self.cli("replay", self.trace, status=1)
        script.unlink()
        os.mkfifo(script)
        self.cli("replay", self.trace, status=1)
