"""Regression checks for shared pure computations in structural comparisons."""

from pathlib import Path
import subprocess
import tempfile
import unittest


CLI = Path(__file__).resolve().parents[1] / "bin/gordon"


class EqualityProofs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name) / "example.gd"
        self.trace = self.source.parent / "trace"

    def cli(self, *args, failure=None):
        proc = subprocess.run([CLI, *args], capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, int(failure is not None), proc.stdout + proc.stderr)
        if failure:
            self.assertIn(failure, proc.stderr)

    def test_shared_calls_have_small_replayable_proofs(self):
        code = ["struct T0 { v:i64 }"]
        for i in range(1, 9):
            code.append(f"struct T{i} {{ a:T{i - 1}, b:T{i - 1} }}")
        for depth in (3, 8):
            code.append(f"fn check{depth}(a:i64,b:i64) {{")
            for arg in ("a", "b"):
                code.append(f"let {arg}0=T0({arg});")
                for i in range(1, depth + 1):
                    code.append(f"let {arg}{i}=T{i}({arg}{i - 1},{arg}{i - 1});")
            code.append(f"assert((a{depth}==b{depth})==(a==b)); }}")
        code.append("fn main() { check3(0,1); check8(1,1); }")
        self.source.write_text("\n".join(code))
        executable = self.source.with_suffix("")
        self.cli("verify", self.source, "--total", "--emit-smt", self.trace,
                 "--erase-contracts", "-o", executable)
        subprocess.run([executable], check=True, timeout=15)
        small, = self.trace.glob("*-check3.smt2")
        large, = self.trace.glob("*-check8.smt2")
        # Five more levels multiply the field count by 32. A shared value
        # should require only one new comparison per level in the caller.
        self.assertLess(large.stat().st_size, 4 * small.stat().st_size)
        self.cli("replay", self.trace, "--jobs", "2", "--source", self.source, "--binary", executable)

    def test_guarded_comparison_reinstates_visible_byte_witness(self):
        source = """
            struct Text { s:str }
            pure fn same(a:Text,b:Text)->bool { return a==b && a==b; }
            fn check(x:str,y:str,p:bool) requires len(x)==0 && len(y)==0; {
                let a=Text(x);
                let b=Text(y);
                assert(!p || same(a,b));
                assert(same(a,b));
                assert(forall(i in 0..2, same(a,b)));
            }
        """
        self.source.write_text(source)
        self.cli("verify", self.source)
        self.source.write_text(source.replace("assert(same(a,b));", "assert(same(a,b)); assert(p);"))
        self.cli("verify", self.source, failure="cannot prove assertion")

    def test_arguments_run_again_and_reads_observe_the_current_array(self):
        source = """
            struct Box { v:i64 }
            pure fn first(xs:vec)->i64 { return if len(xs)>0 { xs[0] } else { 0 }; }
            fn bump(xs:vec)->bool requires len(xs)==1; modifies xs;
                ensures xs[0]==old(xs)[0]+1;
            { xs[0]=xs[0]+1; return true; }
            fn check() {
                let xs=vec(1);
                let x=Box(1);
                assert(first(xs)==0);
                assert(x==(if bump(xs) {x} else {x}));
                assert(x==(if bump(xs) {x} else {x}));
                assert(first(xs)==2);
            }
        """
        self.source.write_text(source)
        self.cli("verify", self.source)
        self.source.write_text(source.replace("modifies xs;", "requires xs[0]==0; modifies xs;"))
        self.cli("verify", self.source, failure="cannot prove precondition of bump")
        self.source.write_text(source.replace("first(xs)==2", "first(xs)==1"))
        self.cli("verify", self.source, failure="cannot prove assertion")

    def test_wide_feasibility_falls_back_for_nonzero_bytes(self):
        fields = ",".join(f"s{i}:str" for i in range(64))
        self.source.write_text(f"struct Wide {{ {fields} }}" + """
            fn check(x:Wide) requires len(x.s0)==1 && x.s0[0]==42; {
                assert(x==x);
            }
        """)
        self.cli("verify", self.source)
