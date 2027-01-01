"""A conditional evaluates its test once and exactly one value arm."""

from pathlib import Path
import subprocess
import tempfile
import unittest


CC = Path(__file__).resolve().parents[1] / "bin/gordonc"


class Conditional(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "main.gd"

    def check_program(self, code, cases):
        self.path.write_text(code)
        binary = self.path.with_suffix("")
        for flags in ((), ("--scalar",)):
            with self.subTest(flags=flags):
                subprocess.run([CC, self.path, *flags, "-o", binary], check=True, timeout=5)
                for args, expected in cases:
                    with self.subTest(args=args):
                        run = subprocess.run([binary, *args], capture_output=True, timeout=5)
                        self.assertEqual((run.returncode, run.stdout, run.stderr), (0, expected, b""))

    def test_match_subject_runs_once_and_only_one_arm_supplies_the_argument(self):
        self.check_program("""
            enum Action { Set(i64), Keep, Shift(i64, i64) }
            fn mark(x:i64)->i64 {print(x); return x;}
            fn select(i:i64)->Action {
                print("s");
                if i < 0 { return Set(i); }
                if i == 0 { return Keep(); }
                return Shift(i, 2);
            }
            fn combine(a:i64,b:i64,c:i64)->i64 {return 100*a + 10*b + c;}
            fn main() {
                let n = parse_int(arg(1));
                let t = combine(mark(1), match select(n) {
                    Set(x) => { mark(12 / x) },
                    Keep => { mark(3) },
                    Shift(x, y) => { mark(x + y) }
                }, mark(7));
                print(":");
                println(t);
            }
        """, [(["-2"], b"1s-67:47\n"), (["0"], b"1s37:137\n"), (["6"], b"1s87:187\n")])

    def test_nested_generic_match_selects_the_original_storage(self):
        self.check_program("""
            use wire::Ready as Some;
            use wire::Pending as None;
            struct Holder[T] { item:T }
            enum wire::State[T] { wire::Ready(T), wire::Pending }
            fn get[T](s:wire::State[T], fallback:T)->T {
                return match s { Some(v) => {v} None => {fallback} };
            }
            fn main() {
                let a = vec(3);
                let b = vec(3);
                let s = if argc()==1 { Some(Holder(a)) } else { None[Holder[vec]]() };
                let w = Some(s);
                (match w {
                    Some(inner)=>{match inner {
                        Some(row)=>{row}, None=>{Holder(b)}
                    }},
                    None=>{Holder(vec(0))}
                }).item[0] = 41;
                get(s, Holder(b)).item[1] = 1;
                println(a[0]+a[1]);
                println(b[0]+b[1]);
            }
        """, [([], b"42\n0\n"), (["x"], b"0\n42\n")])

    def test_match_predicates_postconditions_floats_and_binders(self):
        self.check_program("""
            enum Span { Range(i64,i64), Empty }
            enum Bits { Real(f64) }
            pure fn contains(s:Span, x:i64)->bool {
                return match s { Range(lo,hi)=>{lo<=x && x<hi}, Empty=>{false} };
            }
            fn count(s:Span)->i64
                requires match s { Range(lo,hi)=>{lo>=0 && hi>=lo && hi<=20}, Empty=>{true} };
                ensures match s { Range(a,b)=>{result==b-a}, Empty=>{result==0} };
            {
                let total = count_if(i in 0..20, contains(s,i));
                assert(forall(i in 0..20, match s {
                    Empty=>{!contains(s,i)}
                    Range(x,y)=>{contains(s,i)==(i>=x && i<y)}
                }));
                return total;
            }
            fn main() {
                let s = if argc()==1 { Empty() } else { Range(3,11) };
                let f = extract(Real(-0.0));
                println(f64_bits(f));
                if match s { Empty=>{true}, Range(x,y)=>{x==y} } {
                    assert(count(s)==0);
                }
                println(count(s));
            }
            fn extract(t:Bits)->f64 {return match t {Real(v)=>{v}};}
        """, [([], b"-9223372036854775808\n0\n"), (["range"], b"-9223372036854775808\n8\n")])

    def test_fallback_handles_unlisted_payloads_and_nested_matches(self):
        self.check_program("""
            enum Reply[T]{Value(T),Error(str),Empty}
            fn trace(x:Reply[i64])->Reply[i64] {print("!");return x;}
            fn read(x:Reply[i64])->i64 {
                match trace(x) { Value(n)=>{return n;} else=>{} }
                return match x { Error(s)=>{len(s)}, else=>{match trace(x) {else=>{0}}} };
            }
            fn main() {
                println(read(Value(42)));
                println(read(Error("bad")));
                println(read(Empty()));
            }
        """, [([], b"!42\n!3\n!!0\n")])

    def test_match_arm_types_scope_purity_and_regions(self):
        rejected = [
            ("return match x { A(v)=>{v} };", "non-exhaustive match"),
            ("return match x { else=>{0}, A(v)=>{v} };", "else must be the last"),
            ("return match x { A(v)=>{v}, B=>{2}, else=>{0} };", "unreachable else"),
            ("return match x { A(v)=>{v}, else(n)=>{n} };", "else pattern cannot bind"),
            ("match x { B=>{return 1;} else=>{} }", "not all paths return"),
            ("return match x { A(v)=>{v}, B=>{0}, B=>{1} };", "duplicate match arm"),
            ("return match x { A=>{1}, B=>{0} };", "wrong number of bindings"),
            ("return match x { A(v)=>{v}, B=>{v} };", "unknown variable: v"),
            ("return match x { A(x)=>{1}, B=>{0} };", "duplicate local binding: x"),
            ("return match A(1) { A(v)=>{v}, B=>{false} };", "expected i64"),
            ("return match x { A(v)=>{println(v)}, B=>{println(0)} };", "must produce a value"),
            ("return match 1 { A(v)=>{v}, B=>{0} };", "match expects an enum"),
            ("let y = match x {A(v)=>{v}, B=>{1}}; return v+y;", "unknown variable: v"),
        ]
        programs = [(f"fn f(x:E)->i64 {{ {code} }}", message) for code, message in rejected]
        programs.extend([
            ("""fn f(x:E)->i64 ensures match x { A(result)=>{result==0}, B=>{true} };
                 { return 0; }""", "result cannot be a pattern binding"),
            ("""fn impure()->i64 {return 5;}
                pure fn f(x:E)->i64 { return match x {A(v)=>{v}, B=>{impure()}}; }""", "pure functions"),
            ("""fn f(x:E)->vec { arena { return match x {A(v)=>{vec(v)}, B=>{vec(0)}}; } }""",
             "reference may escape"),
        ])
        for code, message in programs:
            with self.subTest(code=code):
                self.path.write_text("enum E { A(i64), B }\n" + code)
                run = subprocess.run([CC, "--check", "--lib", self.path],
                                     capture_output=True, text=True, timeout=10)
                self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
                self.assertIn(message, run.stderr)

    def test_constants_lazy_branches_and_order_of_operands(self):
        self.check_program("""
            const CAP: i64 = if STEP != 0 { 12 / STEP } else { 2 / 0 };
            const STEP: i64 = 3;
            fn mark(x: i64) -> i64 { print(x); return x; }
            fn main() {
                let i = parse_int(arg(1));
                let a = vec(CAP);
                a[0] = 11;
                let n = mark(1) + if mark(i) == 0 { mark(2) + a[i] }
                              else if mark(3) == i { mark(4) }
                              else { mark(5) + 20 / i } * 2;
                println(mark(6) + n);
            }
        """, [(["0"], b"102633\n"), (["3"], b"1334615\n"), (["5"], b"1535625\n")])

    def test_reference_choice_aliases_the_selected_storage(self):
        self.check_program("""
            struct Values { data: vec }
            enum E { Present(i64), Missing }
            fn pick[T](f:bool,a:T,b:T)->T { return if f { a } else { b }; }
            fn main() {
                let a = vec(5);
                let b = vec(5);
                let f = argc() > 1;
                (if f { a } else { b })[1] = 7;
                let r = if f { Values(a) } else { Values(b) };
                let t = if !f { "t" } else { "f" }[0];
                pick[vec](f,a,b)[1] = r.data[1] + t;
                let e = if f { Present(a[1]) } else { Missing() };
                match e { Present(x) => { println(x); } Missing => { println(b[1]); } }
                println(if f { b } else { a }[1]);
            }
        """, [([], b"123\n0\n"), (["x"], b"109\n0\n")])

    def test_pure_calls_reductions_and_unordered_float_comparisons(self):
        self.check_program("""
            pure fn max(x: i64, y: i64) -> i64 { return if x < y { y } else { x }; }
            fn select(x:f64,y:f64) -> f64 { return if x <= y { x } else { y }; }
            fn main() {
                let n = parse_int(arg(1));
                let nan = f64_from_bits(0x7ff8000000000001);
                println(f64_bits(select(nan, -0.0)));
                println(fold_left(i in 0..n, best = -1, max(best, if i%2==0 { i } else { -i })));
                assert(forall(i in 0..n, if i != 0 { n/i >= 1 } else { true }));
            }
        """, [(["10"], b"-9223372036854775808\n8\n"), (["0"], b"-9223372036854775808\n-1\n")])

    def test_checked_operands_in_both_arms_and_successive_updates(self):
        self.check_program("""
            fn choose(a:vec, b:vec32, positions:buf, i:i64, limit:i64) {
                var value = -1;
                var total = 0;
                if i >= 0 && limit < a[positions[i]] {
                    value = a[positions[i]];
                    total = value + i;
                }
                println(total);
                if i < 0 { return; }
                println(if a[positions[i]] > b[i] { a[positions[i]] } else { b[i] });
                println(if a[positions[i]] > b[i] { b[i] } else { a[positions[i]] });
                if a[positions[i]] < b[i] { value = b[i]; }
                println(value);
            }
            fn main() {
                let a = vec(2);
                let b = vec32(2);
                let indices = buf(2);
                a[0] = 4294967297;
                a[1] = -20;
                b[0] = -1;
                b[1] = 73;
                indices[0] = 1;
                choose(a,b,indices,parse_int(arg(1)),0);
            }
        """, [(["-1"], b"0\n"), (["0"], b"0\n4294967295\n-20\n4294967295\n"),
              (["1"], b"4294967298\n4294967297\n73\n4294967297\n")])

    def test_compared_loads_observe_calls_on_either_side(self):
        self.check_program("""
            fn change(a:vec, v:i64) -> i64 { print("X"); a[0] = v; return 10; }
            fn choose(a:vec, alias:vec, i:i64, other:i64) {
                println(if a[i] < change(alias,21) { a[i] } else { other });
                println(if change(alias,32) < a[i] { a[i] } else { other });
                var value = 0;
                if a[i] > change(alias,43) { value = a[i]; }
                println(value);
            }
            fn main() { let a = vec(1); choose(a,a,0,7); }
        """, [([], b"X21\nX32\nX43\n")])

    def test_branch_call_preserves_arguments_and_spills(self):
        self.check_program("""
            fn sum(a:i64,b:i64,c:i64,d:i64,e:i64,f:i64,g:i64) -> i64 {
                return a + b + c + d + e + f + g;
            }
            fn step(a:i64,b:i64,c:i64,d:i64,e:i64,f:i64,g:i64,h:i64) -> i64 {
                return sum(h, if a < 0 { 100/a } else { sum(a,b,c,d,e,f,g) }, c,d,e,f,g)
                     + a+b+c+d+e+f+g+h;
            }
            fn main() { println(step(parse_int(arg(1)),2,3,4,5,6,7,8)); }
        """, [(["0"], b"95\n"), (["-1"], b"-33\n")])

    def test_boolean_literal_selects_flow_but_both_blocks_are_checked(self):
        self.check_program("""
            enum Option { Some(i64), None }
            fn value(x:Option)->i64 {
                let Some(n) = x else { if true { return 0; } };
                while true {
                    if false { break; }
                    if true { return n; }
                }
            }
            fn other()->i64 { if false {} else { return 9; } }
            fn main() { println(value(Some(7))); println(value(None())); println(other()); }
        """, [([], b"7\n0\n9\n")])
        for body, message in [
            ("if false { return 3; }", "not all paths"),
            ("while true { if true { break; } }", "not all paths"),
            ("if true { return 1; } else { return false; }", "expected i64"),
        ]:
            with self.subTest(body=body):
                self.path.write_text("fn f()->i64 {" + body + "} fn main(){}")
                run = subprocess.run([CC, "--check", self.path], capture_output=True, text=True, timeout=5)
                self.assertEqual(run.returncode, 1, run.stderr)
                self.assertIn(message, run.stderr)

    def test_diagnostics_include_the_unselected_arm_and_limit_nesting(self):
        for expr, message in [
            ("if true { 1 }", "requires an else branch"),
            ("if 1 { 2 } else { 3 }", "expected bool"),
            ("if true { 1 } else { false }", "expected i64"),
            ("if false { println(1) } else { println(2) }", "must produce a value"),
            ("if true { 2 } else { absent }", "absent"),
            ("if false { 1 } else " * 600 + "{ 0 }", "nesting limit"),
        ]:
            with self.subTest(expr=expr[:40]):
                self.path.write_text("fn main() { let x = " + expr + "; }")
                run = subprocess.run([CC, "--check", self.path], capture_output=True, text=True, timeout=5)
                self.assertEqual(run.returncode, 1, run.stderr)
                self.assertIn(message, run.stderr)
