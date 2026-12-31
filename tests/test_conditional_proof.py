"""Lazy conditional expressions across native execution, proofs and replay."""

import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from gordan.verify import VerificationError, verify


CLI = Path(__file__).resolve().parents[1] / "bin/gordan"


class ConditionalProofs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name) / "main.gd"
        self.binary = self.source.with_suffix("")
        self.trace = self.source.parent / "trace"

    def cli(self, *args, status=0):
        proc = subprocess.run([CLI, *args], text=True, capture_output=True, timeout=25)
        self.assertEqual(proc.returncode, status, proc.stdout + proc.stderr)
        return proc.stderr if status else proc.stdout

    def check(self, source, *flags):
        self.source.write_text(source)
        self.cli("verify", self.source, "-o", self.binary, *flags)
        subprocess.run([self.binary], check=True, timeout=3)

    def failure(self, source, reason, *, trap=None):
        self.source.write_text(source)
        error = self.cli("verify", self.source, "--total", status=1)
        self.assertIn(reason, error)
        if trap:
            self.assertIn(trap, self.cli("run", self.source, status=101))
        return error

    def test_guarded_reads_calls_and_definedness_across_contracts(self):
        source = """
            pure fn at(xs:vec,i:i64)->i64 {
                return if i<0 { -2 } else if i<len(xs) { xs[i] } else { -1 };
            }
            fn read(xs:vec)->i64
                requires len(xs)>0;
                ensures result==xs[0];
            { return xs[0]; }
            fn head(xs:vec)->i64
                ensures if len(xs)>0 { result==xs[0] } else { result==-1 };
            { return if len(xs)>0 { read(xs) } else { -1 }; }
            fn check(xs:vec) {
                let x=head(xs);
                assert(if len(xs)==0 { x==-1 } else { x==xs[0] });
                assert(forall(i in -1..len(xs), if i<0 { at(xs,i)==-2 } else { at(xs,i)==xs[i] }));
            }
            fn main() {
                check(vec(0));
                check(vec(2));
                assert(count_if(j in -2..3, if j==0 { false } else { 12/j!=0 })==4);
                assert((if false { 1/0 } else { 7 })==7);
            }
        """
        self.check(source)
        self.failure(source.replace("i<len(xs)", "i<=len(xs)"), "cannot prove index bounds")
        self.failure(source.replace("return if len(xs)>0", "return if len(xs)==0"),
                     "cannot prove precondition of read", trap="precondition failed")
        self.failure(source.replace("j==0", "j==1"), "cannot prove nonzero divisor", trap="division by zero")
        self.failure(source.replace("x==-1", "x==0"), "cannot prove assertion", trap="assertion failed")

    def test_condition_and_arms_update_once_and_rejoin_their_postconditions(self):
        source = """
            fn step(a:vec,n:i64)->i64
                requires len(a)==1;
                modifies a;
                ensures a[0]==old(a)[0]*10+n && result==a[0];
            { a[0]=a[0]*10+n; return a[0]; }
            fn check(flag:bool) {
                let a=vec(1);
                let b=vec(1);
                let x=if step(a,1)==1 && flag { step(a,2) }
                      else if step(b,3)==3 { step(a,4) } else { 1/0 };
                assert(a[0]==x && x==(if flag { 12 } else { 14 }));
                assert(b[0]==(if flag { 0 } else { 3 }));
                let y=if flag { step(a,5) } else { step(b,6) };
                assert(y==(if flag { 125 } else { 36 }));
                assert(a[0]==(if flag { 125 } else { 14 }));
                assert(b[0]==(if flag { 0 } else { 36 }));
            }
            fn main(){ check(true); check(false); }
        """
        self.check(source, "--erase-contracts")
        error = self.failure(source.replace("else { 14 }", "else { 15 }"),
                             "cannot prove assertion", trap="assertion failed")
        self.assertIn("flag=false", error)

    def test_calls_without_postconditions_still_invalidate_contents(self):
        for stmt in ("let n=if p { change(a) } else { 0 };",
                     "for i in 0..2 { let n=if p { 0 } else { change(a) }; }"):
            with self.subTest(stmt=stmt):
                self.failure("""
                    fn change(a:vec)->i64 requires len(a)==1; modifies a; { a[0]=7; return 1; }
                    fn check(p:bool) { let a=vec(1); STMT assert(a[0]==0); }
                    fn main(){ check(true); check(false); }
                """.replace("STMT", stmt), "cannot prove assertion", trap="assertion failed")

    def test_unbounded_maximum_prefix_and_replay(self):
        source = """
            pure fn max(x:i64,y:i64)->i64 { return if x>y { x } else { y }; }
            fn maximum(xs:vec,seed:i64)->i64
                ghost ensures result==fold_left(j in 0..len(xs), a=seed, if a>xs[j] { a } else { xs[j] });
            {
                var best=seed;
                for i in 0..len(xs)
                    ghost invariant best==fold_left(k in 0..i, m=seed, max(m,xs[k]));
                { best=if best>xs[i] { best } else { xs[i] }; }
                return best;
            }
            fn main(){
                let a=vec(2);
                a[0]=-8;
                a[1]=7;
                assert(maximum(a,0)==7);
                assert(maximum(vec(0),-2)==-2);
            }
        """
        self.check(source, "--erase-contracts", "--emit-smt", self.trace)
        self.cli("replay", self.trace, "--binary", self.binary)
        self.failure(source.replace("best>xs[i]", "best<xs[i]"), "cannot prove invariant preservation")
        self.failure("""
            fn wrong(n:i64) requires n>5000; {
                assert(forall(j in 0..n, if j==4901 { false } else { true }));
            }
        """, "cannot prove assertion")

    def test_payloads_string_lengths_and_float_bits(self):
        source = """
            struct Note { text:str, size:i64 }
            enum Reply { Nothing, Data(Note) }
            fn check(ok:bool,short:bool) {
                let r=if ok { Data(if short { Note("x",1) } else { Note("long",4) }) } else { Nothing() };
                match r {
                    Nothing => { assert(!ok); }
                    Data(x) => {
                        assert(ok && len(x.text)==x.size);
                        assert(x.text[x.size-1]==(if short { 'x' } else { 'g' }));
                    }
                }
                let y=if ok { -0.0 } else { 0.0 };
                assert(f64_bits(y)==(if ok { -9223372036854775808 } else { 0 }));
            }
            fn main(){ check(false,false); check(true,true); check(true,false); }
        """
        self.check(source)
        self.failure(source.replace('"long",4', '"long",5'), "cannot prove assertion", trap="assertion failed")

    def test_quantified_string_mismatches_need_distinct_byte_witnesses(self):
        self.failure("""
            fn check(a:str,b:str,c:str) {
                let same=forall(i in 0..2, (if i==0 { a } else { b })==c);
                assert(same || !(a=="ab" && b=="ba" && c=="aa"));
            }
            fn main(){ check("ab","ba","aa"); }
        """, "cannot prove assertion", trap="assertion failed")

    def test_fresh_allocations_and_read_only_views(self):
        self.check("""
            struct R { n:i64, data:vec }
            fn make(flag:bool)->R
                ensures len(result.data)==(if flag { 1 } else { 2 }) && result.n==len(result.data);
                ensures result.data[0]==33;
            {
                let r=if flag { R(1,vec(1)) } else { R(2,vec(2)) };
                r.data[0]=33;
                return r;
            }
            pure fn first(flag:bool,a:vec,b:vec)->i64 {
                return if len(if flag { a } else { b })>0 { (if flag { a } else { b })[0] } else { -1 };
            }
            fn check(flag:bool) {
                let r=make(flag);
                arena {
                    let v=if flag { vec(2) } else { vec(1) };
                    v[0]=r.data[0]+1;
                    assert(len(v)+r.n==3 && r.data[0]==33);
                    assert(first(flag,v,r.data)==(if flag { 34 } else { 33 }));
                    assert((if flag { v } else { r.data })[0]==(if flag { 34 } else { 33 }));
                    assert(len(if flag { v } else { r.data })==2);
                }
            }
            fn main(){ check(true); check(false); }
        """)

    def test_selections_cannot_launder_array_ownership(self):
        for code, reason in (
            ("let a=vec(1); let b=if p { a } else { vec(1) };", "conditional alias"),
            ("let r=R(vec(1)); let b=if p { R(vec(1)) } else { r };", "conditional alias"),
            ("let r=R(vec(1)); let b=R(if p { vec(1) } else { r.data });", "conditional alias"),
            ("let b=if p { vec(1) } else { xs };", "fresh and shared"),
            ("let b=if p { xs } else { vec(1) };", "fresh and shared"),
            ("let b=if p { xs } else { xs }; b[0]=4;", "unsupported write"),
        ):
            with self.subTest(code=code):
                self.failure("struct R { data:vec } fn check(p:bool,xs:vec) {" + code + "}", reason)

    def test_selected_reference_cannot_go_stale_during_index_or_argument_evaluation(self):
        for call in ("(if p { a } else { b })[set(a)]", "read(if p { a } else { b },set(a))"):
            with self.subTest(call=call):
                self.failure("""
                    fn set(x:vec)->i64 requires len(x)>0; modifies x; ensures result==0;
                    { x[0]=9; return 0; }
                    pure fn read(x:vec,k:i64)->i64 { return if len(x)>0 { x[0] } else { k }; }
                    fn check(p:bool) {
                        let a=vec(1);
                        let b=vec(1);
                        assert(CALL==0);
                    }
                    fn main(){ check(true); }
                """.replace("CALL", call), "conditional alias", trap="assertion failed")

    def test_invalid_typed_ir_is_rejected_even_for_a_dead_arm(self):
        self.check("fn main(){ let n=if true { 1 } else { 2 }; }", "--emit-smt", self.trace)
        ir = json.loads((self.trace / "program.json").read_bytes())
        stmt, = ir["functions"][0]["body"]
        node = stmt["value"]
        test, yes, no = node["args"]
        for typ, args in (
            ("i64", [test, yes]),
            ("i64", [yes, yes, no]),
            ("i64", [test, yes, test]),
            ("void", [test, dict(yes, type="void"), dict(no, type="void")]),
        ):
            with self.subTest(typ=typ, args=args):
                stmt["value"] = dict(node, type=typ, args=args)
                with self.assertRaisesRegex(VerificationError, "invalid if expression"):
                    verify(ir)
