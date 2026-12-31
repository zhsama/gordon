"""Prove pattern control flow and cross-check counterexamples against native execution."""

from pathlib import Path
import subprocess
import tempfile
import unittest


CLI = Path(__file__).resolve().parents[1] / "bin/gordon"


class PatternProofs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name) / "main.gd"
        self.binary = self.source.with_suffix("")

    def cli(self, *args, status=0):
        proc = subprocess.run([CLI, *args], text=True, capture_output=True, timeout=25)
        self.assertEqual(proc.returncode, status, proc.stdout + proc.stderr)
        return proc.stderr if status else proc.stdout

    def check(self, source, *flags):
        self.source.write_text(source)
        report = self.cli("verify", self.source, "--total", "-o", self.binary, *flags)
        subprocess.run([self.binary], check=True, timeout=3)
        return report

    def reject(self, source, reason, trap=None):
        self.source.write_text(source)
        error = self.cli("verify", self.source, "--total", "--function", "main", status=1)
        self.assertIn(reason, error)
        if trap:
            self.assertIn(trap, self.cli("run", self.source, status=101))
        return error

    def test_else_if_let_only_probes_again_after_a_miss(self):
        source = """
            enum Reply { Hit(i64), Miss }
            fn probe(calls:vec, wanted:i64)->Reply
                requires len(calls)==1;
                modifies calls;
                ensures calls[0]==old(calls)[0]+1;
                ensures match result {
                    Hit(n)=>{n==calls[0] && n==wanted}, Miss=>{calls[0]!=wanted}
                };
            {
                calls[0]=calls[0]+1;
                if calls[0]==wanted { return Hit(calls[0]); }
                return Miss();
            }
            fn check(wanted:i64) {
                let calls=vec(1);
                var found=0;
                if let Hit(x) = probe(calls,wanted) { found=x; }
                else if let Hit(y) = probe(calls,wanted) { found=y; }
                else { found=-1; }
                assert(calls[0]==(if wanted==1 {1} else {2}));
                assert(found==(if wanted==1 || wanted==2 {wanted} else {-1}));
            }
            fn main() { check(1); check(2); check(3); }
        """
        self.check(source)
        error = self.reject(source.replace("found=y;", "found=y+1;"),
                            "cannot prove assertion", "assertion failed")
        self.assertIn("wanted=2", error)

    def test_let_else_keeps_effects_on_both_returns_and_replays_generic_discards(self):
        source = """
            enum Entry[T] { Data(i64,T,bool), Empty }
            fn tick[T](calls:vec, e:Entry[T])->Entry[T]
                requires len(calls)==1;
                modifies calls;
                ensures result==e && calls[0]==old(calls)[0]+1;
            { calls[0]=calls[0]+1; return e; }
            fn value_or[T](calls:vec, entry:Entry[T], fallback:T)->T
                requires len(calls)==1;
                modifies calls;
                ensures calls[0]==old(calls)[0]+1;
                ensures match entry { Data(_,v,_)=>{result==v}, Empty=>{result==fallback} };
            {
                let _=calls[0];
                let Data(_,x,_) = tick(calls,entry) else { return fallback; };
                assert(calls[0]==_+1);
                return x;
            }
            fn main() {
                let calls=vec(1);
                assert(value_or(calls,Data(3,42,false),-1)==42);
                assert(value_or(calls,Empty[i64](),-1)==-1);
                assert(value_or(calls,Data(1,"abc",true),"z")[2]=='c');
                assert(value_or(calls,Empty[str](),"z")=="z");
                assert(calls[0]==4);
            }
        """
        trace = self.source.parent / "trace"
        report = self.check(source, "--erase-contracts", "--emit-smt", trace)
        self.assertIn("value_or[i64]", report)
        self.assertIn("value_or[str]", report)
        replay = self.cli("replay", trace, "--source", self.source, "--binary", self.binary)
        self.assertIn("rebuilt executable SHA-256 matched", replay)
        error = self.reject(source.replace("return fallback;", "calls[0]=0; return fallback;"),
                            "cannot prove postcondition", "postcondition failed")
        self.assertIn("entry.tag=1", error)

    def test_while_let_checks_the_head_before_advancing_and_keeps_the_final_write(self):
        source = """
            enum Step { Item(i64), Done }
            enum Action { Skip, Check }
            fn next(pos:vec, values:vec)->Step
                requires len(pos)==1 && pos[0]>=0;
                modifies pos;
                ensures pos[0]==old(pos)[0]+1;
                ensures match result {
                    Item(n)=>{old(pos)[0]<len(values) && n==values[old(pos)[0]]},
                    Done=>{old(pos)[0]>=len(values)}
                };
            {
                let i=pos[0];
                pos[0]=i+1;
                if i>=len(values) { return Done(); }
                return Item(values[i]);
            }
            fn scan(cursor:vec, values:vec)
                requires len(cursor)==1 && cursor[0]==0;
                modifies cursor;
                ensures cursor[0]==len(values)+1;
            {
                let alias=cursor;
                var seen=0;
                while let Item(x) = next(alias,values)
                    invariant seen>=0 && seen<=len(values);
                    invariant seen==cursor[0];
                    decreases len(values)-cursor[0];
                {
                    assert(x==values[seen]);
                    seen=seen+1;
                    let action=if x==0 {Skip()} else {Check()};
                    let Check() = action else { continue; };
                    assert(x!=0 && alias[0]==seen);
                }
                assert(alias[0]==seen+1);
            }
            fn main() {
                let empty=vec(1);
                scan(empty,vec(0));
                assert(empty[0]==1);
                let a=vec(2);
                a[1]=9;
                let p=vec(1);
                scan(p,a);
                assert(p[0]==3);
            }
        """
        self.check(source)
        self.reject(source.replace("alias[0]==seen+1", "alias[0]==seen"),
                    "cannot prove assertion", "assertion failed")
        self.reject(source.replace("continue;", "seen=seen-1; continue;"),
                    "cannot prove invariant preservation", "loop invariant failed")
        measure = "decreases len(values)-cursor[0];"
        self.reject(source.replace(measure, ""), "cannot prove termination of scan")
        self.reject(source.replace(measure, "decreases 0;"),
                    "cannot prove strict decrease", "loop decreases check failed")
        # The measure must be nonnegative even at the final, unsuccessful probe.
        self.reject(source.replace(measure, "decreases len(values)-cursor[0]-1;"),
                    "cannot prove nonnegative decreases", "loop decreases check failed")
        self.reject(source.replace("modifies cursor;", ""), "next requires a named writable")
        self.reject(source.replace("next(alias,values)", "next(alias,cursor)"),
                    "aliased writable argument to next", "precondition failed")

    def test_single_variant_loop_exits_only_on_the_explicit_break(self):
        source = """
            enum Cursor { At(i64) }
            enum State { Running, Done }
            pure fn value(c:Cursor)->i64 { return match c { At(n)=>{n} }; }
            fn drain(n:i64) requires n>=0; {
                var cursor=At(n);
                while let At(k) = cursor
                    invariant value(cursor)>=0;
                    decreases value(cursor);
                {
                    let phase=if k==0 {Done()} else {Running()};
                    if let Done = phase { break; }
                    cursor=At(k-1);
                }
                if let At(last) = cursor { assert(last==0); }
            }
            fn main() { drain(0); drain(3); }
        """
        self.check(source, "--erase-contracts")
        self.reject(source.replace("k==0", "k<=1"), "cannot prove assertion", "assertion failed")
