"""Enum bindings share the normal match semantics and lexical scope rules."""

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

CC = Path(__file__).resolve().parents[1] / "bin/gordonc"


class Patterns(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "main.gd"
        self.binary = self.file.with_suffix("")

    def run_source(self, source, expected):
        self.file.write_text(source)
        for flags in ((), ("--scalar",)):
            with self.subTest(flags=flags):
                subprocess.run([CC, *flags, self.file, "-o", self.binary], check=True, timeout=5)
                result = subprocess.run([self.binary], capture_output=True, timeout=5)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, expected, b""))

    def reject(self, source, message):
        self.file.write_text(source)
        result = subprocess.run([CC, "--check", "--lib", self.file], capture_output=True,
                                text=True, timeout=5)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(message, result.stderr)

    def test_chained_guards_only_run_remaining_initializers_on_success(self):
        self.run_source("""
            use net::Data as Hit;
            enum Reply[T] { net::Data(str, T, bool), Empty }
            fn fetch(i:i64, stop:i64)->Reply[i64] {
                print(i);
                if i==stop { return Empty(); }
                return Hit("ok", i+1, true);
            }
            fn read(stop:i64)->i64 {
                let Hit(_, next, _) = fetch(1, stop) else { return -1; };
                let net::Data(_, n, _) = fetch(next, stop) else { return -next; };
                if let Empty = fetch(n, stop) { return 0; }
                else if let Hit(_, result, _) = fetch(n+1, stop) { return result; }
                else { return 7; }
            }
            fn main() {
                for i in 1..6 { let r=read(i); print(":"); println(r); }
            }
        """, b"1:-1\n12:-2\n123:0\n1234:7\n1234:5\n")

    def test_loop_control_across_nested_arena_guards(self):
        self.run_source("""
            enum Step { Yield(i64), Skip, Stop }
            fn pick(n:i64)->Step {
                if n==6 { return Stop(); }
                if n%2==1 { return Skip(); }
                return Yield(n);
            }
            fn main() {
                var i=0;
                var total=0;
                while true {
                    arena {
                        let data=buf(1024);
                        let step=pick(i);
                        i=i+1;
                        let Yield(number)=step else {
                            if let Skip()=step { continue; }
                            break;
                        };
                        data[0]=number;
                        total=total+data[0];
                    }
                }
                println(total);
                println(i);
                let Skip()=pick(1) else { panic("expected skip"); };
            }
        """, b"6\n7\n")

    def test_payload_alias_and_ignored_slots_in_all_patterns(self):
        self.run_source("""
            enum Entry[T] { Row(i64,T,bool), Gone }
            fn main() {
                let _=37;
                let numbers=vec(2);
                let record=Row(1,numbers,false);
                if let Row(_, xs, _)=record { xs[0]=_; }
                match record { Row(_,xs,_)=>{xs[1]=5;} else=>{panic("gone");} }
                let Row(_, xs, _)=record else { return; };
                println(numbers[0]+xs[1]);
                println(match record { Row(_, _, _) => {_}, Gone=>{0} });
            }
        """, b"42\n37\n")

    def test_an_underscore_import_does_not_conflict_with_an_ignored_slot(self):
        self.run_source("""
            use shape::Pair as _;
            enum Object { shape::Pair(i64,i64), Point }
            fn main() {
                let pair=_(7,9);
                if let shape::Pair(_, y)=pair { println(y); }
                let _(x, _)=pair else { return; };
                println(x);
            }
        """, b"9\n7\n")

    def test_single_variant_and_nonreturning_guard(self):
        self.run_source("""
            enum Entry { Item(i64) }
            enum Option { Some(Entry), None }
            fn value(e:Option)->i64 {
                let Some(item)=e else { while true {} };
                if let Item(x)=item { return x; }
            }
            fn main() {
                let item=Item(7);
                while let Item(x)=item {
                    println(value(Some(Item(x+2))));
                    break;
                }
                if let Item(y)=item { println(y); }
                let x=11;
                println(x);
            }
        """, b"9\n7\n11\n")

    def test_invalid_patterns_never_introduce_names_in_the_wrong_scope(self):
        cases = (
            ("let Pair(x,y)=p else {};", "let-else must exit"),
            ("let Pair(x,y)=p else { if n==0 {return;} };", "let-else must exit"),
            ("let Pair(x,y)=p else {while true {break;}};", "let-else must exit"),
            ("let Pair(x,y)=p;", "expected 'else'"),
            ("let Pair(x,y)=p else {print(x);return;};", "unknown variable: x"),
            ("if let Pair(x,y)=p {} else {print(y);}", "unknown variable: y"),
            ("if let Pair(x,y)=p {} print(x);", "unknown variable: x"),
            ("while let Pair(x,y)=p invariant x>0; {break;}", "unknown variable: x"),
            ("while let Pair(x,y)=p {break;} print(y);", "unknown variable: y"),
            ("let Pair(x,x)=p else {return;};", "duplicate local binding: x"),
            ("let Pair(n,_)=p else {return;};", "duplicate local binding: n"),
            ("if let Pair(_,_)=p { print(_); }", "unknown variable: _"),
            ("if let Pair(_,j)=p {j=2;}", "cannot reassign immutable binding: j"),
            ("while let Pair(x)=p {break;}", "wrong number of bindings"),
            ("if let Other=p {}", "unexpected variant"),
            ("if let Pair(_, _)=n {}", "match expects an enum"),
            ("let Empty()=p else {break;};", "require an enclosing loop"),
            ("if let Only=Only() {} else {}", "unreachable else"),
            ("let Only()=Only() else {return;};", "unreachable else"),
        )
        for body, message in cases:
            with self.subTest(body=body):
                self.reject("enum P { Pair(i64,i64), Empty } enum One { Only } "
                            "fn f(p:P,n:i64) { " + body + " }", message)

    def test_guard_cannot_return_a_reference_to_an_inner_arena(self):
        self.reject("""
            enum Box { Put(vec), Gone }
            fn f()->vec {
                arena {
                    let Put(value)=Put(vec(2)) else { panic("gone"); };
                    return value;
                }
            }
        """, "escape its arena")

    @unittest.skipUnless(sys.platform == "linux", "requires Linux address space limits")
    def test_sparse_matches_use_space_proportional_to_source_size(self):
        import resource

        def limit_memory():
            resource.setrlimit(resource.RLIMIT_AS, (32 << 20, 32 << 20))

        # A byte per variant at each site would require 64 MiB just for coverage.
        variants = ",".join(f"V{i}" for i in range(16384))
        stmt = "match x { V0=>{n=n-1;} V16383=>{n=n+1;} else=>{} }\n"
        self.file.write_text(f"enum E {{ {variants} }} fn main() {{ let x=V16383(); var n=0;\n"
                             + stmt * 4096 + "println(n); }")
        subprocess.run([CC, self.file, "-o", self.binary], preexec_fn=limit_memory,
                       check=True, timeout=10)
        self.assertEqual(subprocess.check_output([self.binary], timeout=5), b"4096\n")

    def test_coverage_is_local_to_each_match_on_the_same_generic_enum(self):
        self.reject("""
            enum Reply[T] { Value(T), Empty, Waiting }
            fn f(x:Reply[i64]) {
                match x { Value(v)=>{} Empty=>{} else=>{} }
                match x { Empty=>{} Waiting=>{} }
            }
        """, "non-exhaustive match, missing Value")

    def test_long_guard_chain_preserves_bindings_and_respects_the_nesting_limit(self):
        def program(n):
            return ("enum E { Some(i64), None } fn main() { let x0=0;" +
                    "".join(f"let Some(x{i+1})=Some(x{i}+1) else {{return;}};" for i in range(n)) +
                    f"println(x{n});" + "}")

        self.run_source(program(128), b"128\n")
        self.reject(program(600), "nesting limit exceeded")
