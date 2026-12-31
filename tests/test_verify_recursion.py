"""Induction and termination across concrete recursive call groups."""

import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from gordan.verify import VerificationError, require_total, verify
from gordan.verify.engine import Program


BIN = Path(__file__).resolve().parents[1] / "bin"

RANKS = """
    pure fn natural(x:i64)->bool { return x>=0; }
    pure fn rank(x:i64)->i64 { return if to_f64(1)==1.0 {x-1} else {0}; }
    fn first(n:i64)->i64 requires natural(n); decreases n; ensures result==n; {
        if n==0 { return 0; }
        return 1+second(n);
    }
    fn second(m:i64)->i64 requires m>=1; decreases rank(m); ensures result==m-1; {
        if m==1 { return 0; }
        return 1+first(m-2);
    }
    fn main() decreases 0; { assert(first(5)==5); }
    fn unused() { assert(false); }
"""


class RecursiveProofs(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.source = Path(temp.name) / "proof.gd"

    def ir(self, source):
        self.source.write_text(source)
        result = subprocess.run([BIN / "gordanc", "--dump-ir", "--lib", self.source],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_distinct_measures_and_pure_helpers_survive_offline_replay(self):
        # Only second's measure imports floating-point terms into first's proof.
        self.source.write_text(RANKS)
        trace = self.source.parent / "trace"
        subprocess.run([BIN / "gordan", "verify", self.source, "--function", "main", "--total",
                        "--emit-smt", trace], check=True, capture_output=True, timeout=10)
        self.source.unlink()
        subprocess.run([BIN / "gordan", "replay", trace], check=True, capture_output=True, timeout=10)
        reports = json.loads((trace / "report.json").read_bytes())["reports"]
        steps = {r["name"]: r["obligations"].get("recursive decrease", 0) for r in reports}
        self.assertEqual(steps, {"main": 0, "first": 1, "second": 1, "rank": 0, "natural": 0})

    def test_parallel_diamond_and_recursive_group_match_serial_proofs_byte_for_byte(self):
        self.source.write_text(RANKS.replace("assert(first(5)==5);", """
            assert(first(5)==5);
            assert(a(10) + b(12) == 22);
        """) + """
            fn shared(n:i64) -> i64 ensures result==n; { return n; }
            fn a(n:i64) -> i64 ensures result==n; { return shared(n); }
            fn b(n:i64) -> i64 ensures result==n; { return shared(n); }
        """)
        directories = []
        for jobs in ("1", "4"):
            directory = self.source.parent / jobs
            directories.append(directory)
            subprocess.run([BIN / "gordan", "verify", self.source, "--total", "--function", "main",
                            "-j", jobs, "--emit-smt", directory], check=True, timeout=15, capture_output=True)
        first, second = ({p.name: p.read_bytes() for p in d.iterdir()} for d in directories)
        self.assertEqual(first.keys(), second.keys())
        for key in first:
            self.assertEqual(first[key], second[key], key)
        self.assertEqual(len(json.loads(first["report.json"])["reports"]), 8)
        for jobs, directory in zip(("4", "1"), directories):
            subprocess.run([BIN / "gordan", "replay", directory, "--jobs", jobs, "--source", self.source],
                           check=True, capture_output=True, timeout=15)

    def test_parallel_failure_does_not_release_the_caller_or_replace_its_binary(self):
        self.source.write_text(RANKS.replace("if m==1 { return 0; }", "if m==1 { return 1; }")
                               .replace("assert(first(5)==5);", "assert(first(5)==5); unused();"))
        image = self.source.with_suffix(".out")
        image.write_bytes(b"existing")
        trace = self.source.parent / "failed"
        run = subprocess.run([BIN / "gordan", "verify", self.source, "--jobs", "3", "-o", image,
                              "--emit-smt", trace], capture_output=True, text=True, timeout=15)
        self.assertEqual(run.returncode, 1, run.stderr)
        self.assertIn("second: cannot prove postcondition", run.stderr)
        self.assertFalse((trace / "report.json").exists())
        self.assertFalse(list(trace.glob("*-main.smt2")))
        self.assertEqual(image.read_bytes(), b"existing")

    def test_later_missing_measure_does_not_hide_an_earlier_counterexample(self):
        ir = self.ir("""
            fn bad() { assert(false); }
            fn cycle() { cycle(); }
            fn start() { bad(); cycle(); }
        """)
        for roots in (["bad", "cycle"], ["start"]):
            for jobs in (1, 2):
                with self.subTest(roots=roots, jobs=jobs):
                    with self.assertRaisesRegex(VerificationError, "bad: cannot prove assertion"):
                        verify(ir, roots=roots, jobs=jobs)

    def test_parallel_imports_previously_proved_and_transitive_contracts(self):
        # Workers need both the proofs cached before scheduling and the
        # helpers that become visible only through an imported contract.
        program = Program(self.ir("""
            pure fn twice(n:i64) -> i64 { return n*2; }
            pure fn bump(n:i64) -> i64 { return twice(n)+1; }
            fn positive(n:i64) -> i64 ensures result == bump(n); { return 2*n+1; }
            fn wait(n:i64) { while n==1 {} }
            fn main() {
                wait(0);
                assert(positive(4)==9);
            }
        """), 5000, False, None)
        program.verify("twice")
        program.run(["main"], 3)
        self.assertEqual({r.name for r in program.reports.values() if not r.terminates}, {"main", "wait"})
        self.assertEqual(program.reports["main"].obligations["assertion"], 1)

    def test_every_edge_needs_its_own_precondition_and_nonnegative_descent(self):
        for before, after, failure in [
            ("m>=1", "m>=2", "first: cannot prove precondition of second"),
            ("decreases rank(m)", "decreases m", "recursive call to second"),
            ("decreases rank(m)", "decreases m-2", "recursive call to second.*measure=-1"),
            ("first(m-2)", "first(m-1)", "recursive call to first"),
            ("return 1+second(n);", "if n==1 { return first(n); } return 1+second(n);",
             "first: cannot prove recursive decrease"),
            ("decreases rank(m);", "", "second: unsupported recursive call"),
        ]:
            with self.subTest(change=after), self.assertRaisesRegex(VerificationError, failure):
                verify(self.ir(RANKS.replace(before, after)), "first")

    def test_bad_peer_cannot_leave_a_successful_proof_in_the_cache(self):
        ir = self.ir(RANKS.replace("if m==1 { return 0; }", "if m==1 { return 1; }"))
        program = Program(ir, 5000, False, None)
        for name in ("first", "main", "second"):
            with self.subTest(name=name):
                with self.assertRaisesRegex(VerificationError, "second: cannot prove postcondition"):
                    program.verify(name)

    def test_partial_member_or_dependency_reaches_all_callers_in_any_order(self):
        source = """
            fn helper(n:i64) { BODY }
            fn hub(n:i64) requires n>=0; decreases n; {
                if n>0 { left(n-1); right(n-1); }
            }
            fn left(n:i64) requires n>=0; decreases n; {
                if n>0 { hub(n-1); }
            }
            fn right(n:i64) requires n>=0; decreases n; {
                if n>0 { hub(n-1); }
                helper(n);
                LOOP
            }
            fn entry(k:i64) requires k>=0; decreases k; {
                left(4);
                if k>0 { entry(k-1); }
            }
            fn other() { right(2); }
        """
        loop = "while n==1 {}"
        for outside in (False, True):
            ir = self.ir(source.replace("BODY", loop if outside else "").replace("LOOP", "" if outside else loop))
            partial = {"hub", "left", "right", "entry", "other"}
            if outside:
                partial.add("helper")
            for roots in (["entry", "other"], ["other", "entry"], ["hub", "entry", "other", "hub"]):
                with self.subTest(outside=outside, roots=roots):
                    ir["functions"].reverse()
                    reports = verify(ir, roots=roots)
                    self.assertEqual(len(reports), 6)
                    self.assertEqual({r.name for r in reports if not r.terminates}, partial)
                    with self.assertRaisesRegex(VerificationError, "cannot prove termination"):
                        require_total(reports)

    def test_writable_measure_precedes_effects_and_snapshots_belong_to_each_call(self):
        source = """
            fn step(a:vec,b:vec)
                requires len(a)==1 && len(b)==1 && a[0]>=0;
                modifies a,b;
                decreases a[0];
                ensures a[0]==0 && b[0]==old(a)[0]+old(b)[0];
            {
                if a[0]==0 { return; }
                a[0]=a[0]-1;
                b[0]=b[0]+1;
                other(b,a);
            }
            fn other(sum:vec,counter:vec)
                requires len(sum)==1 && len(counter)==1 && counter[0]>=0;
                modifies counter,sum;
                decreases counter[0];
                ensures counter[0]==0 && sum[0]==old(counter)[0]+old(sum)[0];
            {
                if counter[0]==0 { return; }
                counter[0]=counter[0]-1;
                sum[0]=sum[0]+1;
                step(counter,sum);
            }
        """
        require_total(verify(self.ir(source), "step"))
        with self.assertRaisesRegex(VerificationError, "recursive call to other"):
            verify(self.ir(source.replace("a[0]=a[0]-1;", "")), "step")
        with self.assertRaisesRegex(VerificationError, "aliased writable argument"):
            verify(self.ir(source.replace("other(b,a)", "other(a,a)")), "step")

    def test_only_the_selected_concrete_group_is_checked(self):
        ir = self.ir("""
            fn g::a[T](x:T,n:i64)->T requires n>=0; decreases n; ensures result==x; {
                if n==0 { return x; }
                return g::b[T](n-1,x);
            }
            fn g::b[T](n:i64,x:T)->T requires n>=0; decreases n; ensures result==x; {
                if n==0 { return x; }
                return g::a[T](x,n-1);
            }
            fn main() { assert(g::a[bool](true,6)); assert(g::a[i64](123,3)==123); }
        """)
        reports = verify(ir, "g::b[bool]")
        self.assertEqual({r.name for r in reports}, {"g::a[bool]", "g::b[bool]"})
        require_total(reports)

    def test_restored_ir_cannot_invoke_recursive_code_in_a_specification(self):
        ir = self.ir(RANKS)
        first = next(fn for fn in ir["functions"] if fn["name"] == "first")
        call = first["body"][-1]["value"]["right"]
        for key in ("requires", "ensures", "decreases"):
            with self.subTest(key=key), self.assertRaisesRegex(VerificationError, "impure call"):
                value = call if key == "decreases" else [dict(first["ensures"][0], left=call)]
                functions = [{**fn, key: value} if fn is first else fn for fn in ir["functions"]]
                verify(dict(ir, functions=functions), "second")
        first["pure"] = True
        with self.assertRaisesRegex(VerificationError, "recursive call"):
            verify(ir, "second")

    def test_deep_call_chain_reaches_the_failing_leaf(self):
        source = "".join(f"fn step{i}() {{ step{i+1}(); }}\n" for i in range(1500))
        ir = self.ir(source + "fn step1500() { assert(false); }")
        with self.assertRaisesRegex(VerificationError, "step1500: cannot prove assertion"):
            verify(ir, "step0")
