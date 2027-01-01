"""Replay model suggestions and solver strategies across proof versions."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from unittest.mock import patch

from gordon.replay import _replay
from gordon.verify.engine import VerificationError, verify
from gordon.verify.solver import Solver

if __package__:
    from .test_replay import ROOT, ReplayCase
else:
    from test_replay import ROOT, ReplayCase


class ReplayModels(ReplayCase):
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

    def test_timeout_fallback_cannot_shift_recorded_models(self):
        data = self.emit("""
            fn check(a:vec)
                requires len(a)==1;
                requires forall(i in 0..len(a), exists(j in 0..len(a), a[j]%len(a)==i));
            {
                let r=3%len(a);
                for k in 0..1 {}
                assert(r==0);
            }
        """, "--total")
        # The fallback for range progress requests an extra candidate.
        trial = ("(not (bvsgt ", "(check-sat-using qfaufbv)")
        self.replay_with_timeouts(1, *trial)
        with self.assertRaisesRegex(VerificationError, "range progress.*unknown.*timeout"):
            self.replay_with_timeouts(2, *trial)

        # A clean retry must still check the last recorded proposal.
        models = data["reports"][0]["models"]
        original = models[-1]
        models[-1] = original[:-1]
        self.update_report(data)
        with self.assertRaisesRegex(VerificationError, "invalid model candidate"):
            self.replay_with_timeouts(1, *trial)
        models[-1] = original

        ir = json.loads(self.ir.read_bytes())
        ir["functions"][0]["body"][-1]["value"]["args"][0]["op"] = "!="
        self.ir.write_text(json.dumps(ir))
        self.update_report(dict(data, program_sha256=hashlib.sha256(self.ir.read_bytes()).hexdigest()))
        with self.assertRaisesRegex(VerificationError, "cannot prove assertion; counterexample"):
            self.replay_with_timeouts(2, *trial)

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
        trial = ("(then simplify propagate-values solve-eqs simplify smt)", "(forall ")
        self.replay_with_timeouts(1, *trial)
        with self.assertRaisesRegex(VerificationError, "unknown.*timeout"):
            self.replay_with_timeouts(2, *trial)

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
        data["reports"][0]["propagated_divisors"] = True
        self.update_report(data)
        self.assertIn("SMT trace mismatch", self.cli("replay", self.trace, status=1))
