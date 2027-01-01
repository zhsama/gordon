"""Recheck real proofs offline and bind them to recompiled sources on request."""

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from gordon.replay import _replay
from gordon.verify.engine import VerificationError, verify
from gordon.verify.solver import Solver


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/gordon"


class ReplayTests(unittest.TestCase):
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

    def test_numeric_model_suggestions_are_rechecked_and_bound_to_the_script(self):
        data = self.emit("""
            fn check(a:vec, x:i64)
                requires len(a)==1;
                requires forall(i in 0..len(a), a[i]%len(a)==0);
            {
                let r=3%len(a);
                if a[0]==0 { assert(r==0); }
                if a[0]==1 { assert(r==0); }
                if x==3 { assert(r==0); }
            }
        """, "--total")
        models = data["reports"][0]["models"]
        original = models[0]
        self.assertIn("replayed 1 function", self.cli("replay", self.trace))

        # Z3 may return different values for unconstrained array slots on
        # another run. No proof or query should depend on that fresh choice.
        evaluate = Solver._eval
        def another_model(solver, commands):
            output = evaluate(solver, commands)
            if commands.startswith("(get-value"):
                output = re.sub(r"(\(select v\d+ #x000000000000000f\) #x)[0-9a-f]{16}",
                                r"\g<1>abcdef0123456789", output)
            return output

        with patch.object(Solver, "_eval", another_model):
            _replay(self.trace, None)

        for value in (True, original[:-1], original + "0", ";" + original[1:]):
            with self.subTest(candidate=str(value)[:16]):
                models[0] = value
                self.update_report(data)
                self.assertIn("invalid model candidate", self.cli("replay", self.trace, status=1))

        # Change a single unused cell and recompute the report checksum.
        # All obligations still succeed, but the queries no longer match.
        cell = 15 * 16  # Each 64-bit word occupies 16 hexadecimal digits.
        changed = "1" if original[cell] == "0" else "0"
        models[0] = original[:cell] + changed + original[cell + 1:]
        self.update_report(data)
        self.assertIn("SMT trace mismatch", self.cli("replay", self.trace, status=1))
        models[0] = original
        models.append(original)
        self.update_report(data)
        self.assertIn("results differ", self.cli("replay", self.trace, status=1))

    def test_nested_model_rechecks_outer_coverage_and_binds_the_strategy(self):
        # The divisor fits in a small model, but only the last outer
        # index rules out !flag. The other branch must remain reachable.
        data = self.emit("""
            fn check(n: i64, d: i64, flag: bool)
                requires n == 5 && 0 < d && d <= 2;
                requires forall(i in 0..n, exists(j in i..i+1, j == i && j % d >= 0 && (flag || i != 4)));
            {
                let r = 0 % d;
                if !flag { assert(r < d); }
                assert(r < d);
            }
        """, "--total")
        item = data["reports"][0]
        self.assertEqual(item["unreachable"], 1)
        self.assertEqual(item["obligations"]["assertion"], 1)
        self.assertIn("replayed 1 function", self.cli("replay", self.trace))

        del item["compact_models"]
        self.update_report(data)
        self.assertIn("SMT trace mismatch", self.cli("replay", self.trace, status=1))

    def test_sparse_fold_strategy_is_bound_and_old_records_replay_unchanged(self):
        # Short fold + unbounded forall triggers sparse_fold_induction on new runs
        # and still discharges via exact fallback when sparse_folds is absent.
        program = """
            fn check(a: vec, n: i64)
                requires len(a) == n && n >= 3;
                requires forall(k in 0..n, a[k] == 1);
            {
                assert(fold_left(i in 0..3, s = 0, s + a[i]) == 3);
            }
            fn plain(x: i64) requires x >= 0; { assert(x >= 0); }
        """
        data = self.emit(program, "--total")
        by_name = {item["name"]: item for item in data["reports"]}
        self.assertTrue(by_name["check"].get("sparse_folds"))
        self.assertNotIn("sparse_folds", by_name["plain"])
        self.assertIn("replayed 2 functions", self.cli("replay", self.trace))
        self.assertIn("replayed 2 functions", self.cli("replay", self.trace, "-j", "2"))

        # Removing, tampering, or swapping sparse_folds must fail strictly.
        for bad in (False, 0, 1, "true", None):
            with self.subTest(bad_sparse_folds=bad):
                by_name["check"]["sparse_folds"] = bad
                self.update_report(data)
                self.assertIn("replay:", self.cli("replay", self.trace, status=1))
        del by_name["check"]["sparse_folds"]
        self.update_report(data)
        self.assertIn("SMT trace mismatch", self.cli("replay", self.trace, status=1))
        by_name["plain"]["sparse_folds"] = True
        self.update_report(data)
        self.assertIn("results differ", self.cli("replay", self.trace, status=1))

        # An authentic legacy record (sparse_folds=False) replays unchanged,
        # and injecting sparse_folds=True into it is rejected.
        legacy = self.root / "legacy"
        legacy.mkdir()
        ir = json.loads(self.ir.read_bytes())
        shutil.copyfile(self.ir, legacy / "program.json")
        reports = verify(ir, timeout_ms=data["timeout_ms"], roots=data["roots"],
                         allow_io=data["allow_io"], trace=legacy, sparse_folds=False)
        legacy_data = dict(data, reports=[item.record() for item in reports])
        self.assertTrue(all("sparse_folds" not in item for item in legacy_data["reports"]))
        (legacy / "report.json").write_text(json.dumps(legacy_data))
        (legacy / "report.sha256").write_text(
            hashlib.sha256((legacy / "report.json").read_bytes()).hexdigest() + "\n"
        )
        self.assertIn("replayed 2 functions", self.cli("replay", legacy))
        legacy_data["reports"][0]["sparse_folds"] = True
        (legacy / "report.json").write_text(json.dumps(legacy_data))
        (legacy / "report.sha256").write_text(
            hashlib.sha256((legacy / "report.json").read_bytes()).hexdigest() + "\n"
        )
        self.assertIn("replay:", self.cli("replay", legacy, status=1))

    def test_pinned_divisions_strategy_is_bound_deterministic_and_legacy_compatible(self):
        # Wide-bound quantified division triggers pinned_divisions on new runs,
        # emits deterministic traces across PYTHONHASHSEED and -j, binds the
        # report flag strictly (including partial multi-function edits), and
        # replays legacy records without pinned_divisions unchanged.
        program = """
            pure fn div9(x: i64) -> i64 { return x / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10 / 10; }
            fn check_a(x: i64, a: vec)
                requires len(a) >= 24;
                requires forall(i in 0..len(a), a[i] == div9(x));
            {
                assert(len(a) >= 24);
            }
            fn check_b(y: i64, a: vec)
                requires len(a) >= 24;
                requires forall(i in 0..len(a), a[i] == div9(y));
            {
                assert(len(a) >= 24);
            }
            fn plain(x: i64) requires x >= 0; { assert(x >= 0); }
        """
        data = self.emit(program, "--total")
        by_name = {item["name"]: item for item in data["reports"]}
        self.assertTrue(by_name["check_a"].get("pinned_divisions"))
        self.assertTrue(by_name["check_b"].get("pinned_divisions"))
        self.assertNotIn("pinned_divisions", by_name["plain"])
        self.assertIn("replayed 4 functions", self.cli("replay", self.trace))
        self.assertIn("replayed 4 functions", self.cli("replay", self.trace, "-j", "2"))

        # Determinism across PYTHONHASHSEED values.
        src = self.root / "det_pinned.gd"
        src.write_text(program)
        base_env = os.environ.copy()
        base_env["PYTHONPATH"] = str(ROOT / "tools")
        base_env["GORDONC"] = str(ROOT / "bin/gordonc")
        cli_py = str(ROOT / "tools/cli.py")
        traces = {}
        for seed in ("1", "2", "7"):
            tdir = self.root / f"pin_seed_{seed}"
            res = subprocess.run(
                [sys.executable, "-B", cli_py, "verify", str(src), "--total", "--emit-smt", str(tdir)],
                cwd=self.root, env=dict(base_env, PYTHONHASHSEED=seed),
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            traces[seed] = {p.name: p.read_bytes() for p in sorted(tdir.iterdir()) if p.is_file()}
        self.assertEqual(traces["1"], traces["2"])
        self.assertEqual(traces["1"], traces["7"])

        # Transient timeout on a pinned trial retries cleanly; repeated timeouts fail.
        evaluate = Solver._eval
        def replay_with_pinned_timeouts(limit):
            hits = set()
            def interrupt(solver, commands):
                if (len(hits) < limit and id(solver) not in hits
                        and "(then simplify propagate-values solve-eqs simplify smt)" in commands
                        and "(forall " in commands):
                    hits.add(id(solver))
                    evaluate(solver, commands.split("(check-sat-using")[0])
                    return "unknown"
                if commands == "(get-info :reason-unknown)":
                    return "timeout"
                return evaluate(solver, commands)

            with patch.object(Solver, "_eval", interrupt):
                _replay(self.trace, None)
            self.assertEqual(len(hits), limit)

        replay_with_pinned_timeouts(1)
        with self.assertRaisesRegex(VerificationError, "unknown.*timeout"):
            replay_with_pinned_timeouts(2)

        # Removing, tampering, partially deleting, or swapping pinned_divisions must fail.
        for bad in (False, 0, 1, "true", None):
            with self.subTest(bad_pinned_divisions=bad):
                by_name["check_a"]["pinned_divisions"] = bad
                self.update_report(data)
                self.assertIn("replay:", self.cli("replay", self.trace, status=1))
        del by_name["check_a"]["pinned_divisions"]
        self.update_report(data)
        self.assertIn("results differ", self.cli("replay", self.trace, status=1))
        by_name["plain"]["pinned_divisions"] = True
        self.update_report(data)
        self.assertIn("results differ", self.cli("replay", self.trace, status=1))
        del by_name["plain"]["pinned_divisions"]
        del by_name["check_b"]["pinned_divisions"]
        self.update_report(data)
        self.assertIn("SMT trace mismatch", self.cli("replay", self.trace, status=1))

        # Authentic legacy record (pinned_divisions=False) replays unchanged,
        # and injecting pinned_divisions=True into it is rejected.
        legacy = self.root / "legacy_pinned"
        legacy.mkdir()
        ir = json.loads(self.ir.read_bytes())
        shutil.copyfile(self.ir, legacy / "program.json")
        reports = verify(ir, timeout_ms=data["timeout_ms"], roots=data["roots"],
                         allow_io=data["allow_io"], trace=legacy, pinned_divisions=False)
        legacy_data = dict(data, reports=[item.record() for item in reports])
        self.assertTrue(all("pinned_divisions" not in item for item in legacy_data["reports"]))
        (legacy / "report.json").write_text(json.dumps(legacy_data))
        (legacy / "report.sha256").write_text(
            hashlib.sha256((legacy / "report.json").read_bytes()).hexdigest() + "\n"
        )
        self.assertIn("replayed 4 functions", self.cli("replay", legacy))
        legacy_data["reports"][0]["pinned_divisions"] = True
        (legacy / "report.json").write_text(json.dumps(legacy_data))
        (legacy / "report.sha256").write_text(
            hashlib.sha256((legacy / "report.json").read_bytes()).hexdigest() + "\n"
        )
        self.assertIn("replay:", self.cli("replay", legacy, status=1))

    def test_sparse_guard_points_are_deterministic_across_hash_seeds_and_jobs(self):
        # Equal-value non-literal constant guard points across Fold.points
        # (induction and feasibility) and Quantifier.points must emit identical
        # SMT traces across PYTHONHASHSEED values and parallel replay workers.
        program = """
            fn fold_ind() {
                let x = 10;
                let p = x + 5;
                let q = x + 5;
                assert(fold_left(i in 0..100000, s = 0,
                    if i == p { s + 1 } else if i == q { s + 2 } else { s }) == 1);
            }
            fn fold_feas(seed: i64)
                requires seed >= 0;
                requires fold_left(i in 0..100000, s = seed,
                    if i == (10 + 5) { s } else { s }) >= 0;
            {
                let x = 10;
                let p = x + 5;
                let q = x + 5;
                if fold_left(i in 0..100000, s = seed,
                    if i == p { s + 1 } else if i == q { s + 2 } else { s }) == seed + 1 {
                    assert(seed >= 0);
                }
            }
            fn patch(a: vec, p: i64, q: i64)
                requires len(a) == 100000 && p == 42000 && q == 42000;
                modifies a;
                ghost ensures forall(k in 0..len(a),
                    a[k] == if k == p { 99 } else if k == q { 88 } else { old(a)[k] });
            {
                a[42000] = 99;
            }
            fn quant_pts() {
                let a = vec(100000);
                let base = 40000;
                let p = base + 2000;
                let q = base + 2000;
                patch(a, p, q);
                assert(fold_left(i in 0..len(a), s = 0, s + a[i]) == 99);
            }
        """
        src = self.root / "det_sparse.gd"
        src.write_text(program)
        base_env = os.environ.copy()
        base_env["PYTHONPATH"] = str(ROOT / "tools")
        base_env["GORDONC"] = str(ROOT / "bin/gordonc")
        cli_py = str(ROOT / "tools/cli.py")

        traces = {}
        for seed in ("1", "2", "7"):
            tdir = self.root / f"det_seed_{seed}"
            env = dict(base_env, PYTHONHASHSEED=seed)
            res = subprocess.run(
                [sys.executable, "-B", cli_py, "verify", str(src), "--total", "--emit-smt", str(tdir)],
                cwd=self.root, env=env, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            traces[seed] = {p.name: p.read_bytes() for p in sorted(tdir.iterdir()) if p.is_file()}

        self.assertEqual(traces["1"], traces["2"])
        self.assertEqual(traces["1"], traces["7"])
        for seed, jobs in (("2", "1"), ("7", "4")):
            env = dict(base_env, PYTHONHASHSEED=seed)
            res = subprocess.run(
                [sys.executable, "-B", cli_py, "replay", str(self.root / "det_seed_1"),
                 "--source", str(src), "-j", jobs],
                cwd=self.root, env=env, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertIn("replayed 4 functions", res.stdout)
            self.assertIn("source matched", res.stdout)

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

    def test_remainder_probes_replay_with_the_recorded_tactic(self):
        data = self.emit("""
            fn index(keys:vec, key:i64)
                requires len(keys)>0 && len(keys)<=2 && key>=0;
                requires forall(i in 0..len(keys), keys[i]>=0);
                requires forall(i in 0..len(keys), keys[i]<10);
                requires forall(i in 0..len(keys), keys[i]!=5);
                requires forall(i in 0..len(keys), keys[i]!=7);
            {
                let p = key % len(keys);
                assert(p>=0 && p<len(keys));
            }
        """)
        ir = json.loads(self.ir.read_bytes())
        current, = verify(ir)
        self.assertEqual(data["reports"], [current.record()])
        self.assertIs(data["reports"][0].pop("propagated_divisors"), True)
        self.update_report(data)
        self.assertIn("SMT trace mismatch", self.cli("replay", self.trace, status=1))

        # Regenerate the script as an older compiler would have done.
        script, = self.trace.glob("*.smt2")
        script.unlink()
        legacy, = verify(ir, trace=self.trace, propagated_divisors=False)
        self.assertEqual(data["reports"], [legacy.record()])
        self.assertIn("replayed 1 function", self.cli("replay", self.trace))

    def test_transient_timeout_cannot_change_successful_evidence(self):
        data = self.emit("""
            fn scalar(n: i64) { assert(n == n); }
            fn lemma(n: i64) requires forall(i in 0..n, i >= 0); {
                assert(forall(j in 0..n, j >= 0));
            }
        """)
        evaluate = Solver._eval

        def replay_with_timeouts(trial, count):
            def interrupt(solver, commands):
                nonlocal count
                if count and trial in commands:
                    count -= 1
                    evaluate(solver, commands.split("(check-sat", 1)[0])
                    return "unknown"
                if commands == "(get-info :reason-unknown)":
                    return "timeout"
                return evaluate(solver, commands)

            with patch.object(Solver, "_eval", interrupt):
                _replay(self.trace, None)
            self.assertEqual(count, 0)

        for query in ("(check-sat)", "(check-sat-using (then", "(check-sat-using qfaufbv)"):
            with self.subTest(query=query):
                replay_with_timeouts(query, 1)
                with self.assertRaisesRegex(VerificationError, "unknown.*timeout"):
                    replay_with_timeouts(query, 2)

        # An inconclusive trial cannot mask a counterexample on the final pass.
        ir = json.loads(self.ir.read_bytes())
        ir["functions"][1]["body"][0]["value"]["args"][0]["body"]["op"] = ">"
        self.ir.write_text(json.dumps(ir))
        self.update_report(dict(data, program_sha256=hashlib.sha256(self.ir.read_bytes()).hexdigest()))
        with self.assertRaisesRegex(VerificationError, "cannot prove assertion; counterexample"):
            replay_with_timeouts("(check-sat-using qfaufbv)", 2)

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
