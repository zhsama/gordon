"""Structural comparison through the public compiler and proof interfaces."""

from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/gordon"
CC = ROOT / "bin/gordonc"


class Equality(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="gordon equality ")
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name) / "main.gd"
        self.exe = self.source.with_suffix("")

    def invoke(self, *args, status=0):
        proc = subprocess.run(args, cwd=self.source.parent, text=True, capture_output=True, timeout=20)
        self.assertEqual(proc.returncode, status, proc.stdout + proc.stderr)
        return proc.stderr if status else proc.stdout

    def check(self, source, expected):
        self.source.write_text(source)
        for flags in ((), ("--scalar",)):
            self.invoke(CC, *flags, self.source, "-o", self.exe)
            self.assertEqual(self.invoke(self.exe), expected)

    def test_empty_fields_variant_tags_and_byte_contents(self):
        self.check(r"""
            use packet::Data as Send;
            use packet::Absent as Missing;
            struct Marker {}
            struct Entry[T] { key: str, value: T, end: Marker }
            enum Packet[T] { packet::Data(Entry[T], bool), packet::Absent, Null }
            enum Only { Single }
            pure fn same[T](a:T,b:T)->bool { return a==b; }
            fn main() {
                let item = Send(Entry("a\x00b", 9, Marker()), true);
                let copy = Entry(concat("a", "\x00b"), 9, Marker());
                let other = Entry("a\x00c", 9, Marker());
                let missing:Packet[i64]=Missing();
                assert(item == Send(copy, true));
                assert(item != Send(other, true));
                assert(item != Send(copy, false));
                assert(missing != item && item != Missing());
                assert(Missing() == missing && Null() != missing);
                assert(Missing() != Send(copy, true));
                assert(Single()==Single() && Marker()==Marker());
                println(same(missing, Missing[i64]()));
                println(same(copy, other));
            }
        """, "true\nfalse\n")

    def test_effects_once_in_source_order_even_when_checking_the_rhs_first(self):
        self.check("""
            enum Test[T] { Hit(T), Miss }
            var count:i64=0;
            fn tick[T]()->Test[T] {
                count=count+1;
                println(count);
                return Miss();
            }
            fn next()->Test[str] {
                count=count*10;
                println(count);
                return Hit("x");
            }
            fn main(){
                println(tick()==next());
                println(next()!=tick());
                assert(count==101);
            }
        """, "1\n10\nfalse\n100\n101\ntrue\n")

    def test_floating_comparisons_and_only_reusing_identical_pairs(self):
        self.check("""
            struct Item { cost:f64 }
            struct Pair { a:Item, b:Item }
            enum Batch { Two(Item, Item), Both(Pair) }
            fn main(){
                let nan=Item(0.0/0.0);
                let p=Item(0.0);
                let n=Item(-0.0);
                let x=Item(1.0);
                assert(Two(p,p)==Two(n,n));
                assert(Two(p,p)!=Two(n,x));
                assert(Two(p,x)!=Two(n,n));
                let same=Both(Pair(nan,nan));
                assert(same!=same);
                assert(Both(Pair(p,x))!=Both(Pair(p,n)));
                assert(Both(Pair(p,nan))!=Both(Pair(n,nan)));
                println(Pair(p,p)==Pair(n,n));
            }
        """, "true\n")

    def test_wide_types_and_aliases_preserve_the_last_difference(self):
        size = 1049
        fields = ",".join(f"x{i}:i64" for i in range(size))
        args = "0," * (size - 1)
        self.check(f"""
            struct Wide {{ {fields} }}
            enum Tag {{ Tuple({("i64," * (size - 1))}i64), NoData }}
            fn main(){{
                let a=Wide({args}3);
                let b=Tuple({args}6);
                assert(a!=Wide({args}4));
                assert(b!=Tuple({args}7));
                println(a==a && b==b);
            }}
        """, "true\n")

    def test_shared_subtrees_do_not_expand_per_path(self):
        # The source allocates 3 objects per level, but naive descent
        # through all paths would visit over a trillion leaves.
        code = ["struct Leaf { x:f64 }"]
        body = ["let a0=Leaf(0.0); let b0=Leaf(-0.0); let n0=Leaf(0.0/0.0);"]
        name = "Leaf"
        for depth in range(1, 43):
            code.append(f"struct T{depth} {{ left:{name}, depth:i64, right:{name} }}")
            name = f"T{depth}"
            for v in "abn":
                prev = f"{v}{depth - 1}"
                body.append(f"let {v}{depth}={name}({prev},{depth},{prev});")
        body.append("assert(n42!=n42); println(a42==b42);")
        self.check("\n".join(code + ["fn main(){", *body, "}"]), "true\n")

    def test_crossed_sharing_through_records_and_variants(self):
        # No siblings share a child. Each grandchild pair is reached via
        # both parents, giving 2**42 paths but only two pairs per level.
        types = ["struct L0 { value:f64 }"]
        body = ["let a0=L0(0.0); let b0=L0(1.0); let c0=L0(-0.0); let d0=L0(1.0);",
                "let n0=L0(0.0/0.0);"]
        for depth in range(1, 43):
            prev = depth - 1
            if depth % 2:
                ctor = f"L{depth}"
                types.append(f"struct {ctor} {{ l:L{prev}, r:L{prev} }}")
            else:
                ctor = f"Pair{depth}"
                types.append(f"enum L{depth} {{ {ctor}(L{prev}, L{prev}), Empty{depth} }}")
            for name, other in ("ab", "ba", "cd", "dc"):
                body.append(f"let {name}{depth}={ctor}({name}{prev},{other}{prev});")
            # The only NaN lies at the very end of the traversal.
            body.append(f"let n{depth}={ctor}(a{prev},n{prev});")
        source = "\n".join(types) + """
            var calls:i64=0;
            fn step(x:L42, n:i64)->L42 { calls=calls*10+n; return x; }
            pure fn same[T](x:T,y:T)->bool { return x==y; }
            fn main(){
        """ + "\n".join(body) + """
                assert(step(a42,1)==step(c42,2));
                assert(calls==12);
                arena { assert(same(a41,c41) && same(a42,c42)); }
                assert(a42!=Pair42(c41,c41));
                assert(Pair42(a41,a41)!=c42);
                assert(a42!=Empty42());
                assert(n42!=n42);
                println(calls);
            }
        """
        self.check(source, "12\n")
        self.assertEqual(self.invoke(CC, "--dump-ir", self.source),
                         self.invoke(CC, "--emit-ir", self.source, "-o", self.exe))
        self.assertEqual(self.invoke(self.exe), "12\n")

    def test_errors_identify_incompatible_anonymous_and_mutable_values(self):
        for source, message in (
            ("struct A{x:i64} struct B{x:i64} fn main(){println(A(0)==B(0));}", "expected A, got B"),
            ("enum E[T]{X(T),Y} fn main(){println(Y[i64]()!=Y[str]());}", "expected E[i64], got E[str]"),
            ("struct Box[T]{x:T} enum E{Nil,Some(Box[buf])} fn main(){println(Nil()==Nil());}",
             "mutable arrays"),
            ("enum Node { End, Next(Node) } pure fn eq[T](x:T)->bool{return x==x;}"
             "fn main(){println(eq(End()));}", "nonrecursive type"),
            ("struct X{} fn main(){X()==X();}", "expected an assignment or function call"),
            ("struct X{} fn main(){X()!=X();}", "expected an assignment or function call"),
            ("enum E[T] { None } fn main(){println(None()==None());}", "cannot infer T"),
        ):
            with self.subTest(source=source):
                self.source.write_text(source)
                self.assertIn(message, self.invoke(CC, "--check", self.source, status=1))

    def test_symbolic_objects_quantifiers_and_replay(self):
        source = """
            struct Entry[T] { value:T, note:str }
            enum Field[T] { Empty, Data(Entry[T]) }
            fn forward(a: Field[i64], b: Field[i64]) -> Field[i64]
                requires a == b;
                ensures result == b;
                ghost ensures forall(i in 0..2, result == a);
            { return a; }
            fn main() {
                let a = Data(Entry(9, "abc"));
                let b = Data(Entry(9, concat("a", "bc")));
                let absent:Field[i64] = Empty();
                assert(a != absent);
                assert(forward(a,b) == b);
            }
        """
        self.source.write_text(source)
        proof = self.source.parent / "proof"
        self.invoke(CLI, "verify", self.source, "--total", "--emit-smt", proof,
                    "--erase-contracts", "-o", self.exe)
        self.assertEqual(self.invoke(self.exe), "")
        self.invoke(CLI, "replay", proof, "--source", self.source, "--binary", self.exe)
        self.source.write_text(source.replace("requires a == b;", "requires a != b;"))
        why = self.invoke(CLI, "verify", self.source, "--function", "forward", status=1)
        self.assertIn("counterexample", why)
        self.assertIn("postcondition", why)

    def test_equality_growth_in_arena_and_constructor_only_scopes(self):
        # Exercise constructors in an arena, constructor-only allocation
        # propagation and transitive global publication outside the arena.
        fields = ", ".join(f"f{i}: i64" for i in range(24))
        vals = ", ".join(str(i) for i in range(24))
        compares = "".join(
            f"if Pair(Row({vals}), Row({vals})) == Pair(Row({vals}), Row({vals})) {{ hits = hits + 1; }}\n"
            for _ in range(18)
        )
        self.check(f"""
            struct Row {{ {fields} }}
            struct Pair {{ a: Row, b: Row }}
            struct Leaf {{ n: i64 }}
            var published: vec = vec(0);
            fn store_global(v: vec) {{ published = v; }}
            fn relay_global(v: vec) {{ store_global(v); }}
            fn make_leaf(n: i64) -> Leaf {{ return Leaf(n); }}
            fn use_leaf(n: i64) -> i64 {{
                var acc = 0;
                for i in 0..n {{
                    let item = make_leaf(i);
                    acc = acc + item.n;
                }}
                return acc;
            }}
            fn main() {{
                var hits = 0;
                arena {{
                    {compares}
                }}
                for i in 0..40 {{
                    let v = vec(1);
                    v[0] = i * 3;
                    if i == 25 {{ relay_global(v); }}
                }}
                println(hits + use_leaf(10) + published[0]);
            }}
        """, f"{18 + sum(range(10)) + 75}\n")


if __name__ == "__main__":
    unittest.main()
