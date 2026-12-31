"""Exhaustive match expressions across symbolic execution, native code and replay."""

import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from gordon.verify import VerificationError, verify


CLI = Path(__file__).resolve().parents[1] / "bin/gordon"


class MatchProofs(unittest.TestCase):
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
        report = self.cli("verify", self.source, "-o", self.binary, *flags)
        subprocess.run([self.binary], check=True, timeout=3)
        return report

    def failure(self, source, reason, *, trap=None):
        self.source.write_text(source)
        error = self.cli("verify", self.source, "--total", "--function", "main", status=1)
        self.assertIn(reason, error)
        if trap:
            self.assertIn(trap, self.cli("run", self.source, status=101))
        return error

    def test_nested_generics_contract_only_dependency_and_replay(self):
        source = """
            enum Maybe[T] { Some(T), None }
            pure fn pick[T](x:Maybe[T],fallback:T)->T {
                return match x { Some(v)=>{v} None=>{fallback} };
            }
            fn unwrap(x:Maybe[Maybe[i64]])->i64
                ensures match x { None=>{result==-2}, Some(inner)=>{result==pick(inner,-1)} };
            {
                return match x {
                    Some(v)=>{match v { None=>{-1}, Some(n)=>{n} }},
                    None=>{-2}
                };
            }
            fn unused() { assert(false); }
            fn main() {
                assert(unwrap(None[Maybe[i64]]())==-2);
                assert(unwrap(Some(None[i64]()))==-1);
                assert(unwrap(Some(Some(41)))==41);
                assert(pick(Some[str]("abc"),"x")[2]=='c');
                assert(match None[i64]() { Some(n)=>{8/n==0}, None=>{true} });
            }
        """
        report = self.check(source, "--jobs", "2", "--erase-contracts", "--emit-smt", self.trace)
        self.assertIn("pick[i64]", report)
        self.assertIn("pick[str]", report)
        self.assertNotIn("unused", report)
        self.assertIn("1 unreachable obligations", report)
        replay = self.cli("replay", self.trace, "--source", self.source, "--binary", self.binary)
        self.assertIn("replayed 4 functions", replay)
        self.assertIn("rebuilt executable SHA-256 matched", replay)
        self.failure(source.replace("match None[i64]()", "match Some(0)"),
                     "cannot prove nonzero divisor", trap="division by zero")

    def test_subject_and_one_arm_update_once_and_keep_only_their_facts(self):
        source = """
            const k:i64=9;
            enum Step { First(i64), Second(i64), Skip }
            fn begin(a:vec,code:i64)->Step
                requires len(a)==1;
                modifies a;
                ensures a[0]==old(a)[0]+1;
                ensures match result {
                    First(n)=>{code==0 && n==a[0]},
                    Second(n)=>{code==1 && n==a[0]+1},
                    Skip=>{code!=0 && code!=1}
                };
            {
                a[0]=a[0]+1;
                return if code==0 {First(a[0])} else if code==1 {Second(a[0]+1)} else {Skip()};
            }
            fn append(a:vec,n:i64)->i64
                requires len(a)==1 && n>0;
                modifies a;
                ensures result==a[0] && a[0]==old(a)[0]*10+n;
            { a[0]=a[0]*10+n; return a[0]; }
            fn check(code:i64) {
                let a=vec(1);
                let x=match begin(a,code) {
                    Second(k)=>{append(a,k)}, Skip=>{a[0]+k}, First(k)=>{append(a,k)}
                };
                assert(k==9);
                assert(a[0]==(if code==0 {11} else if code==1 {12} else {1}));
                assert(x==(if code==0 {11} else if code==1 {12} else {10}));
            }
            fn main() { check(0); check(1); check(2); }
        """
        self.check(source)
        error = self.failure(source.replace("else {10}", "else {11}"),
                             "cannot prove assertion", trap="assertion failed")
        self.assertIn("code=", error)

    def test_imported_index_safety_does_not_exclude_the_empty_path(self):
        source = """
            enum Access { At(i64), Skip }
            fn get(a:vec,e:Access)->i64
                requires match e { At(i)=>{i>=0 && i<len(a)}, Skip=>{true} };
                ensures match e { At(i)=>{a[i]==result}, Skip=>{result==-1} };
            { return match e { At(i)=>{a[i]}, Skip=>{-1} }; }
            fn head(a:vec) {
                let key=if len(a)>0 {At(0)} else {Skip()};
                let n=get(a,key);
                assert(if len(a)>0 {n==a[0]} else {n==-1});
            }
            fn main() { head(vec(0)); head(vec(1)); }
        """
        self.check(source)
        error = self.failure(source.replace("n==-1", "n==1"), "cannot prove assertion", trap="assertion failed")
        self.assertIn("len(a)=0", error)

    def test_enum_results_merge_shared_and_distinct_tags_before_a_statement(self):
        source = """
            enum Input { Decimal(f64), Whole(i64), Blank }
            enum Reply { Missing, Number(f64,str) }
            fn check(e:Input) {
                let reply=match e {
                    Blank=>{Missing()}, Decimal(x)=>{Number(x,"raw")}, Whole(x)=>{Number(to_f64(x),"i")}
                };
                match reply {
                    Missing=>{assert(match e {Blank=>{true}, Decimal(x)=>{false}, Whole(x)=>{false}});}
                    Number(v,s)=>{
                        assert(match e {
                            Decimal(x)=>{f64_bits(v)==f64_bits(x) && s=="raw"},
                            Whole(x)=>{v==to_f64(x) && len(s)==1},
                            Blank=>{false}
                        });
                    }
                }
            }
            fn main() { check(Decimal(-0.0)); check(Whole(1)); check(Blank()); }
        """
        self.check(source)
        self.failure(source.replace('Number(x,"raw")', 'Number(-x,"raw")'),
                     "cannot prove assertion", trap="assertion failed")

    def test_pure_definition_is_checked_for_all_tags_and_only_active_payload_is_shown(self):
        source = """
            enum Op { Divide(i64), Keep(str) }
            pure fn apply(e:Op)->i64 {
                return match e { Keep(s)=>{len(s)}, Divide(n)=>{8/n} };
            }
            fn main() { assert(apply(Keep("ok"))==2); }
        """
        error = self.failure(source, "apply: cannot prove nonzero divisor")
        self.assertIn("e.Divide[0]=0", error)
        self.assertNotIn("e.Keep", error)
        self.check(source.replace("8/n", "if n==0 {0} else {8/n}"))

    def test_dynamic_tags_bind_each_quantified_index_and_guard_division(self):
        source = """
            enum Maybe { Some(i64), None }
            fn main() {
                let a=Some(8);
                let b=None();
                assert(forall(i in 0..4, match if i==0 {b} else {a} {
                    Some(n)=>{n/i>0}, None=>{i==0}
                }));
                assert(count_if(i in 0..4, match if i==2 {a} else {b} {
                    Some(n)=>{n==4*i}, None=>{false}
                })==1);
            }
        """
        self.check(source)
        self.failure(source.replace("if i==0", "if i==1"),
                     "cannot prove nonzero divisor", trap="division by zero")
        self.failure(source.replace("n==4*i", "n==3*i"), "cannot prove assertion", trap="assertion failed")

    def test_inlined_fold_step_matches_the_invariant_at_every_prefix(self):
        source = """
            enum Op { Add(i64), Reset }
            pure fn step(op:Op,x:i64)->i64 {
                return match op { Add(d)=>{x+d}, Reset=>{0} };
            }
            fn repeat(op:Op,n:i64)->i64
                requires n>=0;
                ghost ensures result==fold_left(i in 0..n, a=0, match op {Add(d)=>{a+d}, Reset=>{0}});
            {
                var total=0;
                for i in 0..n
                    ghost invariant total==fold_left(j in 0..i, s=0, step(op,s));
                { total=step(op,total); }
                return total;
            }
            fn main() { assert(repeat(Add(2),3)==6); assert(repeat(Reset(),3)==0); }
        """
        self.check(source)
        self.failure(source.replace("total=step(op,total)", "total=step(op,total)+1"),
                     "cannot prove invariant preservation")

    def test_absent_payload_does_not_change_fold_between_iterations(self):
        self.check("""
            enum Op { Skip, Add(i64) }
            fn repeat(n:i64)->i64 requires n>=0; ensures result==n; {
                let op=Skip();
                var total=0;
                for i in 0..n
                    ghost invariant total==fold_left(j in 0..i, s=0, match op {Add(d)=>{s+d}, Skip=>{s+1}});
                    invariant total==i;
                { total=total+1; }
                return total;
            }
            fn main() { assert(repeat(3)==3); }
        """)

    def test_decrease_is_checked_on_recursive_arm_with_bound_payload(self):
        source = """
            enum Size { Count(i64), Empty }
            fn down(s:Size)->i64
                requires match s { Count(n)=>{n>=0}, Empty=>{true} };
                decreases match s { Count(n)=>{n}, Empty=>{0} };
                ensures result==match s { Count(n)=>{n}, Empty=>{0} };
            {
                return match s {
                    Empty=>{0}, Count(n)=>{if n==0 {0} else {1+down(Count(n-1))}}
                };
            }
            fn main() { assert(down(Count(5))==5); }
        """
        self.assertIn("1 recursive decrease", self.check(source))
        self.failure(source.replace("Count(n-1)", "Count(n)"), "cannot prove recursive decrease")
        self.failure(source.replace("Count(5)", "Count(-1)"),
                     "cannot prove precondition of down", trap="precondition failed")

    def test_loop_write_set_includes_arms_and_condition_effects(self):
        source = """
            enum Action { Put(i64), Skip }
            fn set(a:vec,n:i64)->bool
                requires len(a)==1;
                modifies a;
                ensures a[0]==n && result;
            { a[0]=n; return true; }
            fn check(e:Action) {
                let a=vec(1);
                BODY
            }
            fn main() { check(Put(1)); }
        """
        self.failure(source.replace("BODY", """
            for i in 0..2 {
                let ok=match e { Put(x)=>{set(a,x)}, Skip=>{false} };
            }
            assert(a[0]==0);
        """), "cannot prove assertion", trap="assertion failed")
        self.failure(source.replace("BODY", """
            while match e { Put(x)=>{set(a,1)}, Skip=>{false} }
                decreases a[0];
            { a[0]=0; }
        """), "cannot prove strict decrease across loop condition")

    def test_fresh_arrays_can_transfer_but_named_writable_references_cannot_escape(self):
        source = """
            struct Box { data:vec }
            enum Flag { Left, Right }
            fn check(f:Flag,shared:vec) {
                let a=match f { Left=>{vec(1)}, Right=>{vec(2)} };
                let b=Box(match f { Right=>{vec(1)}, Left=>{vec(2)} });
                a[0]=3;
                b.data[0]=4;
                assert(len(a)+len(b.data)==3);
                assert((match f { Left=>{a}, Right=>{b.data} })[0]==len(a)+2);
            }
            fn main() { check(Left(),vec(1)); check(Right(),vec(2)); }
        """
        self.check(source)
        self.failure(source.replace("Right=>{vec(1)}", "Right=>{a}"), "conditional alias")
        self.failure(source.replace("Right=>{vec(2)}", "Right=>{shared}"), "fresh and shared")

    def test_mutating_index_cannot_use_a_stale_selected_reference(self):
        self.failure("""
            enum Flag { Left, Right }
            fn write(a:vec)->i64 requires len(a)==1; modifies a; ensures result==0;
            { a[0]=9; return 0; }
            fn check(f:Flag) {
                let a=vec(1);
                let b=vec(1);
                assert((match f { Left=>{a}, Right=>{b} })[match f {Left=>{write(a)},Right=>{0}}]==0);
            }
            fn main() { check(Left()); }
        """, "conditional alias", trap="assertion failed")

    def test_fallback_rejoins_effects_and_proves_each_shared_arm_once(self):
        source = """
            enum Action { Put(i64), Clear, Skip, Ignore(str) }
            fn bump(a:vec)->i64 requires len(a)==1; modifies a;
                ensures result==a[0] && a[0]==old(a)[0]+1;
            { a[0]=a[0]+1; return a[0]; }
            fn check(e:Action) {
                let a=vec(1);
                let n=match e { Clear=>{0}, Put(v)=>{v}, else=>{bump(a)} };
                match e {
                    Put(v)=>{assert(n==v && a[0]==0);}
                    Clear=>{assert(n==0 && a[0]==0);}
                    else=>{assert(n==1 && a[0]==1); a[0]=2;}
                }
                assert(match e { Skip=>{a[0]==2}, Ignore(s)=>{a[0]==2}, else=>{a[0]==0} });
            }
            fn main() { check(Put(7)); check(Clear()); check(Skip()); check(Ignore("ok")); }
        """
        report = self.check(source, "--emit-smt", self.trace)
        self.assertIn("1 precondition of bump", report)
        self.assertIn("4 assertion", report)
        self.cli("replay", self.trace, "--source", self.source, "--binary", self.binary)
        error = self.failure(source.replace("Skip=>{a[0]==2}", "Skip=>{a[0]==0}"),
                             "cannot prove assertion", trap="assertion failed")
        self.assertIn("e.tag=2", error)

    def test_fallback_on_sparse_joins_excludes_only_present_explicit_tags(self):
        source = """
            enum Item { A(i64), B(i64), C, D }
            fn check(flag:bool) {
                let x=if flag { A(3) } else { C() };
                let first=match x { A(v)=>{v}, B(v)=>{1/v}, else=>{7} };
                assert(first==(if flag {3} else {7}));
                let second=match x { A(v)=>{v}, C=>{9}, else=>{1/0} };
                match x {
                    B(v)=>{assert(false);}
                    else=>{assert(second==(if flag {3} else {9}));}
                }
            }
            fn main() { check(true); check(false); }
        """
        report = self.check(source)
        self.assertIn("2 unreachable obligations", report)
        self.failure(source.replace("else { C() }", "else { B(0) }"),
                     "cannot prove nonzero divisor", trap="division by zero")
        self.failure(source.replace("else { C() }", "else { D() }"),
                     "cannot prove nonzero divisor", trap="division by zero")

    def test_only_else_still_evaluates_each_subject_once(self):
        source = """
            enum Signal { Go, Wait }
            fn tick(a:vec)->Signal requires len(a)==1; modifies a;
                ensures a[0]==old(a)[0]+1;
            { a[0]=a[0]+1; return Go(); }
            fn main() {
                let a=vec(1);
                let n=match tick(a) { else=>{a[0]} };
                match tick(a) { else=>{assert(n==1 && a[0]==2);} }
            }
        """
        self.check(source)
        self.failure(source.replace("a[0]==2", "a[0]==1"), "cannot prove assertion", trap="assertion failed")

    def test_quantified_fallback_guard_rebinds_the_index(self):
        source = """
            enum Entry[T] { Data(T), Skip, End }
            pure fn read(e:Entry[i64])->i64 {
                return match e { Data(v)=>{v}, else=>{0} };
            }
            fn main() {
                let a=Data(8);
                let b=Skip[i64]();
                let c=End[i64]();
                assert(forall(i in 0..4, match if i==0 {a} else if i==1 {b} else {c} {
                    Data(n)=>{n==8}, else=>{8/i>0}
                }));
                assert(count_if(i in 0..4, read(if i==0 {a} else {b})==0)==3);
            }
        """
        self.check(source)
        self.failure(source.replace("if i==0", "if i==1"),
                     "cannot prove nonzero divisor", trap="division by zero")
        self.failure(source.replace("else=>{0}", "else=>{1}"), "cannot prove assertion", trap="assertion failed")

    def test_invalid_constructors_and_dead_cases_are_rejected(self):
        self.check("""
            enum Maybe { Some(i64), None }
            fn main() { let n=match None() {Some(x)=>{x}, None=>{0}}; }
        """, "--emit-smt", self.trace)
        ir = json.loads((self.trace / "program.json").read_bytes())
        stmt, = ir["functions"][0]["body"]
        node = stmt["value"]
        some, none = node["cases"]
        fallback = dict(none, name="else")
        for change, reason in (
            (dict(value=dict(node["value"], name="Some")), "enum constructor"),
            (dict(value=dict(node["value"], name="Unknown")), "enum constructor"),
            (dict(cases=[none]), "pattern coverage"),
            (dict(cases=[some, none, none]), "pattern coverage"),
            (dict(cases=[some, none, fallback]), "pattern coverage"),
            (dict(cases=[fallback, some]), "pattern coverage"),
            (dict(cases=[fallback, fallback]), "pattern coverage"),
            (dict(cases=[some, some, fallback]), "pattern coverage"),
            (dict(cases=[dict(none, name="Unknown"), fallback]), "pattern coverage"),
            (dict(cases=[dict(fallback, bindings=some["bindings"])]), "pattern bindings"),
            (dict(cases=[dict(some, bindings=[]), none]), "pattern bindings"),
            (dict(cases=[dict(some, bindings=[dict(name="x", type="str")]), none]), "pattern bindings"),
            (dict(cases=[dict(some, value=None), none]), "invalid match expression"),
            (dict(cases=[dict(some, value=dict(some["value"], type="bool")), none]), "invalid match expression"),
            (dict(type="void"), "invalid match expression"),
        ):
            with self.subTest(change=change), self.assertRaisesRegex(VerificationError, reason):
                stmt["value"] = dict(node, **change)
                verify(ir)

        stmt["value"] = dict(node, cases=[some, none, fallback])
        ir["enums"][0]["variants"].append(dict(name="else", payload=[]))
        with self.assertRaisesRegex(VerificationError, "pattern coverage"):
            verify(ir)

    def test_malformed_unreachable_statement_fallback_is_rejected(self):
        self.check("""
            enum Item { A, B }
            fn main() { match A() { A=>{} else=>{assert(false);} } }
        """, "--emit-smt", self.trace)
        ir = json.loads((self.trace / "program.json").read_bytes())
        stmt, = ir["functions"][0]["body"]
        first, fallback = stmt["cases"]
        for cases, reason in (
            ([fallback, first], "pattern coverage"),
            ([first, dict(fallback, body=None)], "invalid match statement"),
            ([first, dict(fallback, bindings=[dict(name="n", type="i64")])], "pattern bindings"),
        ):
            with self.subTest(cases=cases), self.assertRaisesRegex(VerificationError, reason):
                stmt["cases"] = cases
                verify(ir)
