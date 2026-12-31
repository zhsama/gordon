"""Exclusive writes to multiple arguments, from compiler IR to native execution."""

import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from gordon.verify import VerificationError, verify


BIN = Path(__file__).resolve().parents[1] / "bin"


class MultiEffects(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.source = Path(temp.name) / "proof.gd"
        self.binary = self.source.with_suffix("")

    def ir(self, source):
        self.source.write_text(source)
        result = subprocess.run([BIN / "gordonc", "--dump-ir", "--lib", self.source],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def check(self, source, *flags):
        self.source.write_text(source)
        result = subprocess.run([BIN / "gordon", "verify", self.source, "-o", self.binary, *flags],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        subprocess.run([self.binary], check=True, timeout=5)
        return result.stdout

    def reject(self, source, reason):
        ir = self.ir(source)
        with self.assertRaisesRegex(VerificationError, reason):
            verify(ir)

    def test_ir_distinguishes_absent_single_and_multiple_effects(self):
        ir = self.ir("""
            fn read(a:vec) {}
            fn one(a:vec) modifies a; {}
            fn both(a:vec,n:i64,b:vec) modifies b,a; {}
        """)
        read, one, both = ir["functions"]
        self.assertNotIn("modifies", read)
        self.assertEqual(one["modifies"], "a")
        self.assertEqual(both["modifies"], ["b", "a"])
        verify(ir)
        for clause in (None, False, "", {}, [], ["a"], ["a", "a"], ["a", "missing"],
                       ["a", "n"], ["a", 1], ["a", ["b"]]):
            with self.subTest(clause=clause):
                both["modifies"] = clause
                with self.assertRaisesRegex(VerificationError, "modifies"):
                    verify(ir, function="both")

    def test_invalid_ir_cannot_borrow_an_undeclared_snapshot_or_skip_an_argument(self):
        ir = self.ir("""
            fn swap(a:vec,b:vec,c:vec)
                modifies b,a;
                ensures len(old(b))==len(b);
            {}
            fn main() {
                let a=vec(1);
                let b=vec(1);
                let bytes=buf(1);
                swap(a,b,vec(1));
            }
        """)
        swap, main = ir["functions"]
        swap["modifies"] = ["a", "c"]
        with self.assertRaisesRegex(VerificationError, "old expects a parameter declared by modifies"):
            verify(ir)
        swap["modifies"] = ["b", "a"]
        args = main["body"][-1]["value"]["args"]
        args[1]["name"] = "bytes"
        with self.assertRaisesRegex(VerificationError, "main: invalid writable argument type"):
            verify(ir)
        args[1]["name"] = "b"
        args.pop()
        with self.assertRaisesRegex(VerificationError, "main: invalid arguments to modifying call"):
            verify(ir)

    def test_records_fields_and_independent_entry_values_survive_forwarding(self):
        source = """
            struct Pair { a:vec, b:vec, id:i64 }
            fn exchange(x:vec,y:vec)->i64
                requires len(x)==1 && len(y)==1;
                modifies y,x;
                ensures x[0]==old(y)[0] && y[0]==old(x)[0] && result==old(x)[0];
            {
                let t=x[0];
                x[0]=y[0];
                y[0]=t;
                return t;
            }
            fn move(p:Pair,k:i64,q:Pair,log:vec)
                requires len(p.a)==1 && len(p.b)==1 && len(q.a)==1 && len(q.b)==1;
                requires len(log)==1;
                modifies log,q,p;
                ensures p.a[0]==old(p).b[0] && p.b[0]==old(q).a[0];
                ensures q.a[0]==old(p).a[0] && q.b[0]==old(q).b[0];
                ensures log[0]==old(log)[0]+old(p).a[0]+k;
            {
                log[0]=log[0]+exchange(p.a,p.b)+k;
                exchange(p.b,q.a);
            }
            fn main() {
                let p=Pair(vec(1),vec(1),8);
                let q=Pair(vec(1),vec(1),9);
                let log=vec(1);
                p.a[0]=1;
                p.b[0]=2;
                q.a[0]=3;
                q.b[0]=4;
                log[0]=5;
                move(p,6,q,log);
                assert(p.id==8 && q.id==9 && len(p.b)==1 && len(q.a)==1);
                assert(p.a[0]==2 && p.b[0]==3 && q.a[0]==1 && q.b[0]==4 && log[0]==12);
            }
        """
        trace = self.source.parent / "trace"
        self.check(source, "--emit-smt", trace)
        subprocess.run([BIN / "gordon", "replay", trace, "--binary", self.binary],
                       capture_output=True, check=True, timeout=30)
        self.check(source, "--erase-contracts")
        self.reject(source.replace("q.a[0]==old(p).a", "q.a[0]==old(p).b"),
                    "move: cannot prove postcondition.*counterexample")

    def test_alias_checks_use_all_arguments_before_any_writes(self):
        decl = """
            struct Pair { a:vec, b:vec }
            fn set(x:vec,y:vec,u:vec,v:vec) modifies y,x; {}
            fn change(p:Pair,y:vec) modifies p,y; {}
            fn view(p:Pair,x:vec,y:vec) modifies x,y; {}
            fn tick(a:vec,b:vec)->i64 modifies a,b; { return 0; }
            fn nested(a:vec,n:i64,b:vec) modifies a,b; {}
            fn main() {
                let p=Pair(vec(1),vec(1));
                let c=vec(1);
                CALL
            }
        """
        self.check(decl.replace("CALL", "set(p.a,p.b,c,c);"))
        for call in ("set(p.a,p.a,c,c);", "set(p.a,p.b,c,p.b);", "set(p.a,p.b,p.a,c);",
                     "change(p,p.b);", "view(p,c,p.a);", "nested(p.b,tick(p.a,p.b),p.b);"):
            with self.subTest(call=call):
                self.reject(decl.replace("CALL", call), "aliased writable argument")
        self.reject(decl.replace("CALL", "change(p,vec(1));"), "named writable array or record for y")

    def test_write_permissions_and_return_ownership_apply_to_every_parameter(self):
        decl = "fn both(x:vec,y:vec) modifies x,y; {} "
        self.reject(decl + "fn f(a:vec,b:vec) modifies a; { both(a,b); }",
                    "named writable array or record for y")
        self.reject(decl + "fn f(a:vec,b:vec,c:vec) modifies a,b; { c[0]=1; }",
                    "unsupported write")
        self.reject(decl + "fn f(a:vec,b:vec)->vec modifies a,b; { both(a,b); return b; }",
                    "cannot return an array borrowed")
        self.reject(decl + "fn f(a:vec,b:vec) modifies a,b; { let copy=b; both(copy, b); }",
                    "aliased writable argument")

    def test_left_to_right_arguments_refresh_references_and_preserve_scalars(self):
        source = """
            struct Pair { x:vec, y:vec }
            fn step(a:vec,b:vec)->i64
                requires len(a)==1 && len(b)==1;
                modifies a,b;
                ensures a[0]==old(a)[0]+1 && b[0]==old(b)[0]+2 && result==old(a)[0];
            {
                let v=a[0];
                a[0]=v+1;
                b[0]=b[0]+2;
                return v;
            }
            fn take(x:vec,before:i64,y:vec,t:i64,after:i64)
                requires len(x)==1 && len(y)==1;
                requires before==t && x[0]==before+1 && y[0]==after;
                modifies y,x;
                ensures x[0]==old(y)[0] && y[0]==old(x)[0];
            {
                y[0]=x[0];
                x[0]=after;
            }
            fn main() {
                let p=Pair(vec(1),vec(1));
                assert(p.y[step(p.x,p.y)]==2);
                take(p.x,p.x[0],p.y,step(p.x,p.y),p.y[0]);
                assert(p.x[0]==4 && p.y[0]==2);
                p.x[0]=step(p.x,p.y);
                assert(p.x[0]==4 && p.y[0]==4);
            }
        """
        self.check(source)
        self.reject(source.replace("p.y,step(p.x,p.y),p.y[0]", "p.y,p.x[0],p.y[0]"),
                    "cannot prove precondition of take.*counterexample")

    def test_short_circuit_merges_only_the_executed_writes_at_each_width(self):
        source = """
            fn bump(a:buf,b:vec32)->bool
                requires len(a)==1 && len(b)==1;
                modifies b,a;
                ensures a[0]==((old(a)[0]+1)&255) && b[0]==((old(b)[0]+1)&4294967295);
                ensures result;
            { a[0]=a[0]+1; b[0]=b[0]+1; return true; }
            fn check(flag:bool) {
                let a=buf(1);
                let b=vec32(1);
                a[0]=255;
                b[0]=255;
                let ran=flag && bump(a,b);
                assert(ran==flag);
                if flag { assert(a[0]==0 && b[0]==256); }
                else { assert(a[0]==255 && b[0]==255); }
            }
            fn main() { check(true); check(false); }
        """
        self.check(source)
        self.reject(source.replace("b[0]==255", "b[0]==256"), "cannot prove assertion.*flag=false")

    def test_recursive_and_loop_snapshots_are_frame_local(self):
        source = """
            fn advance(a:vec,b:vec,n:i64)
                requires len(a)==1 && len(b)==1 && n>=0;
                modifies b,a;
                decreases n;
                ensures a[0]==old(a)[0]+n && b[0]==old(b)[0]+n;
            {
                if n==0 { return; }
                a[0]=a[0]+1;
                b[0]=b[0]+1;
                advance(b,a,n-1);
            }
            fn repeat(x:vec,y:vec)
                requires len(x)==1 && len(y)==1;
                modifies x,y;
                ensures x[0]==old(x)[0]+6 && y[0]==old(y)[0]+6;
            {
                var i=0;
                while i<2
                    invariant i>=0 && i<=2;
                    invariant x[0]==old(x)[0]+3*i && y[0]==old(y)[0]+3*i;
                    decreases 2-i;
                {
                    advance(x,y,3);
                    i=i+1;
                }
            }
            fn main() {
                let x=vec(1);
                let y=vec(1);
                y[0]=10;
                repeat(x,y);
                assert(x[0]==6 && y[0]==16);
            }
        """
        report = self.check(source)
        self.assertIn("recursive decrease", report)
        self.assertIn("invariant preservation", report)
        self.reject(source.replace("n-1", "n"), "cannot prove recursive decrease")
        self.reject(source.replace("if n==0 { return;", "if n==0 { b[0]=0; return;"),
                    "advance: cannot prove postcondition.*counterexample")
        self.reject(source.replace("advance(x,y,3);", "advance(x,y,3); y[0]=0;"),
                    "cannot prove invariant preservation")

    def test_loop_write_set_distinguishes_fields_and_whole_records(self):
        source = """
            struct Row { a:vec, b:vec, spare:vec }
            fn set(x:vec,y:vec)
                requires len(x)==1 && len(y)==1;
                modifies y,x;
            { x[0]=1; y[0]=2; }
            fn clear(r:Row,z:vec)
                requires len(r.spare)==1;
                modifies r,z;
            { r.spare[0]=0; }
            fn main() {
                let r=Row(vec(1),vec(1),vec(1));
                let z=vec(1);
                r.spare[0]=3;
                for i in 0..2 { set(r.a,r.b); }
                assert(r.spare[0]==3);
            }
        """
        self.check(source)
        for field in ("a", "b"):
            with self.subTest(field=field):
                self.reject(source.replace("r.spare[0]==3", f"r.{field}[0]==0"), "cannot prove assertion")
        self.reject(source.replace("set(r.a,r.b);", "set(r.a,r.b); clear(r,z);"),
                    "cannot prove assertion")

    def test_unconstrained_writes_in_nested_expressions_and_loop_conditions(self):
        source = """
            fn reset(x:vec,y:vec)->i64
                requires len(x)>0 && len(y)>0;
                modifies y,x;
                ensures result==0;
            { x[0]=3; y[0]=4; return 0; }
            fn main() {
                let a=vec(1);
                let b=vec(1);
                let c=vec(1);
                BODY
            }
        """
        for body in (
            "reset(a,b); assert(a[0]==0);",
            "reset(a,b); assert(b[0]==0);",
            "for i in 0..2 { c[reset(a,b)]=1; } assert(a[0]==0);",
            "for i in 0..2 { if reset(a,b)==0 { continue; } } assert(b[0]==0);",
            "while reset(a,b)!=0 { break; } assert(b[0]==0);",
        ):
            with self.subTest(body=body):
                self.reject(source.replace("BODY", body), "cannot prove assertion.*counterexample")
        loop = "while reset(a,b)==0 decreases b[0]; { b[0]=0; }"
        self.reject(source.replace("BODY", loop).replace("ensures result==0;", "ensures result==0 && y[0]==4;"),
                    "strict decrease across loop condition")
