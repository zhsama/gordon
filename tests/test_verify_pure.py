"""Pure definitions, symbolic call frames and replay against native execution."""

import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from gordan.verify import VerificationError, verify


CLI = Path(__file__).resolve().parents[1] / "bin/gordan"


class PureProofs(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.source = Path(temp.name) / "proof.gd"
        self.binary = self.source.with_suffix("")
        self.trace = self.source.parent / "trace"

    def cli(self, *args, status=0):
        result = subprocess.run([CLI, *args], text=True, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        return result.stderr if status else result.stdout

    def check(self, source, *flags):
        self.source.write_text(source)
        out = self.cli("verify", self.source, "-o", self.binary, *flags)
        subprocess.run([self.binary], timeout=3, check=True)
        return out

    def failure(self, source, message):
        self.source.write_text(source)
        error = self.cli("verify", self.source, "--function", "main", status=1)
        self.assertIn(message, error)
        return error

    def test_ordering_precondition_and_concrete_instances_replay(self):
        source = """
            pure fn sorted(xs:vec)->bool {
                return forall(i in 1..len(xs), order::le[i64](xs[i-1],xs[i]));
            }
            pure fn order::le[T](a:T,b:T)->bool { return a<=b; }
            pure fn unused(x:i64)->i64 { return 1/x; }
            fn first(xs:vec)->i64
                requires len(xs)>=2;
                ghost requires sorted(xs);
                ensures result<=xs[1];
            { return xs[0]; }
            fn main() {
                let xs=vec(2);
                xs[1]=7;
                assert(first(xs)<=7);
            }
        """
        report = self.check(source, "--emit-smt", self.trace, "--erase-contracts")
        self.assertIn("verified sorted", report)
        self.assertIn("order::le[i64]", report)
        self.assertNotIn("unused", report)
        self.source.unlink()
        self.assertIn("replayed 4 functions", self.cli("replay", self.trace, "--binary", self.binary))
        self.failure(source.replace("xs[1]=7", "xs[0]=7"), "cannot prove precondition of first")

    def test_reachable_definitions_must_be_safe_even_for_other_inputs(self):
        for typ, expr, arg, reason in [
            ("i64", "1/x==1", "1", "nonzero divisor"),
            ("vec", "x[0]==0", "vec(1)", "index bounds"),
            ("f64", "to_i64(x)==1", "1.0", "to_i64 range"),
        ]:
            with self.subTest(expr=expr):
                error = self.failure(f"""
                    pure fn bad(x:{typ})->bool {{ return {expr}; }}
                    pure fn via(x:{typ})->bool {{ return bad(x); }}
                    fn use(x:{typ}) ghost ensures via(x); {{}}
                    fn main() {{ use({arg}); }}
                """, f"bad: cannot prove {reason}")
                self.assertIn("counterexample", error)

    def test_imported_argument_definedness_loop_head_and_decrease(self):
        source = """
            pure fn eq(x:i64,y:i64)->bool { return x==y; }
            pure fn remaining(i:i64,n:i64)->i64 { return n-i; }
            fn fresh()->vec ghost ensures eq(result[0],0); { return vec(1); }
            fn main() {
                let a=fresh();
                assert(len(a)>0 && a[0]==0);
                var i=0;
                while i<4
                    ghost invariant eq(a[0],i);
                    invariant i>=0 && i<=4;
                    decreases remaining(i,4);
                {
                    i=i+1;
                    a[0]=i;
                }
                assert(a[0]==4);
            }
        """
        self.check(source)
        self.failure(source.replace("a[0]=i;", "a[0]=i-1;"), "invariant preservation")

    def test_eager_arguments_preserve_scalar_reads_and_update_earlier_references(self):
        source = """
            pure fn advanced(xs:vec,before:vec)->bool {
                return len(xs)==1 && len(before)==1 && xs[0]==before[0]+1;
            }
            fn bump(xs:vec)->i64
                requires len(xs)==1;
                modifies xs;
                ensures advanced(xs,old(xs)) && result==xs[0];
            {
                xs[0]=xs[0]+1;
                return xs[0];
            }
            pure fn seen(xs:vec,before:i64,first:i64,second:i64,ignored:i64)->bool {
                return len(xs)==1 && before==0 && first==1 && first+1==second && xs[0]==3;
            }
            fn main() {
                let a=vec(1);
                assert(true || seen(a,a[0],bump(a),bump(a),bump(a)));
                assert(a[0]==0);
                assert(seen(a,a[0],bump(a),bump(a),bump(a)));
                assert(a[0]==3);
            }
        """
        self.check(source)
        self.failure(source.replace(",bump(a)));", ",1/0));"), "cannot prove nonzero divisor")

    def test_guarded_division_does_not_exclude_the_zero_argument(self):
        source = """
            pure fn unit(d:i64)->bool { return d!=0 && 1/d==1; }
            fn main() { assert(!unit(0)); assert(unit(1)); }
        """
        self.check(source)
        self.failure(source.replace("!unit(0)", "unit(0)"), "cannot prove assertion")

    def test_quantifiers_bind_by_value_without_capturing_callers_names(self):
        source = """
            const bias:i64=7;
            pure fn member(x:i64)->bool { return exists(i in 0..3, x==i+bias); }
            pure fn matches(i:i64)->bool { return member(i+7); }
            fn main() {
                let bias=1;
                assert(forall(i in 0..3,matches(i)));
                assert(!exists(i in 0..3,member(i+bias)));
                assert(count_if(i in 5..10,member(i))==3);
            }
        """
        self.check(source)
        self.failure(source.replace("forall(i in 0..3", "forall(i in 0..4"), "cannot prove assertion")

    def test_string_result_and_visible_equality_witness_survive_the_frame(self):
        self.check("""
            struct Box { s:str }
            pure fn unbox(b:Box)->str { return b.s; }
            pure fn same(a:str,b:str)->bool { return a==b; }
            fn compare(x:str,y:str) requires len(x)==0 && len(y)==0; {
                assert(same(x,y));
            }
            fn main() {
                compare("","");
                assert(unbox(Box("abc"))[1]=='b');
            }
        """)

    def test_immutable_record_and_enum_results_in_contracts_and_quantifiers(self):
        source = """
            struct Point { x:i64, name:str }
            enum Maybe[T] { Some(T), None }
            pure fn choose[T](a:T,b:T,first:bool)->T { return if first {a} else {b}; }
            pure fn value[T](m:Maybe[T],fallback:T)->T {
                return match m { Some(v)=>{v} None=>{fallback} };
            }
            fn sample(p:Point, a:Maybe[Point], b:Maybe[Point], first:bool)->i64
                ensures result==value(choose(a,b,first),p).x;
                ensures forall(i in 0..2, value(choose(a,b,i==0),p).name==
                        (if i==0 {value(a,p)} else {value(b,p)}).name);
            { return if first {value(a,p).x} else {value(b,p).x}; }
            fn main() {
                let d=Point(7,"fallback");
                let m:Maybe[Point]=Some(Point(42,"answer"));
                assert(sample(d,m,None(),true)==42);
                assert(sample(d,m,None(),false)==7);
            }
        """
        self.check(source, "--total", "--emit-smt", self.trace, "--erase-contracts")
        self.cli("replay", self.trace, "--source", self.source, "--binary", self.binary)
        self.failure(source.replace("if first {a}", "if first {b}"), "cannot prove postcondition")

    def test_float_terms_hidden_behind_integer_contracts(self):
        source = """
            pure fn decode(bits:i64)->f64 { return f64_from_bits(bits); }
            pure fn is_zero(x:i64)->bool { return decode(x)==0.0; }
            pure fn zero(bits:i64)->bool { return is_zero(bits); }
            fn supply()->i64 ghost ensures zero(result); { return -9223372036854775808; }
            fn main() { let bits=supply(); assert((bits<<1)==0); }
        """
        self.check(source, "--emit-smt", self.trace)
        self.cli("replay", self.trace)
        self.failure(source.replace("(bits<<1)==0", "bits==0"), "cannot prove assertion")

    def test_invalid_pure_ir_cannot_bypass_definition_checks(self):
        self.check("""
            pure fn read(x:i64)->i64 { return x; }
            fn main() { assert(read(3)==3); }
        """, "--emit-smt", self.trace)
        ir = json.loads((self.trace / "program.json").read_bytes())
        fn = next(f for f in ir["functions"] if f["name"] == "read")
        stmt, = fn["body"]
        call = dict(stmt["value"], kind="call", name="read", args=[stmt["value"]])
        for change, reason in [
            ({"pure": 1}, "invalid pure function"),
            ({"body": []}, "invalid pure function"),
            ({"requires": [stmt["value"]]}, "invalid pure function"),
            ({"body": [dict(stmt, value=call)]}, "recursive call"),
            ({"body": [dict(stmt, value=dict(call, name="argc", args=[]))]}, "impure call"),
        ]:
            with self.subTest(change=change), self.assertRaisesRegex(VerificationError, reason):
                functions = [{**f, **change} if f is fn else f for f in ir["functions"]]
                verify(dict(ir, functions=functions), function="main", allow_io=True)
