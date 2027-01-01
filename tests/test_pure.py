"""Native semantics and effect checks for definitions used in contracts."""

import json
from pathlib import Path
import subprocess
import tempfile
import unittest


CC = Path(__file__).resolve().parents[1] / "bin/gordonc"


class PureFunctions(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "pure.gd"
        self.app = self.root / "app"

    def compile(self, code, *args, status=0):
        self.source.write_text(code)
        result = subprocess.run([CC, *args, self.source, "-o", self.app], text=True,
                                capture_output=True, timeout=20)
        self.assertEqual(result.returncode, status, result.stderr)
        return result.stderr if status else result.stdout

    def test_contracts_snapshot_and_return_registers(self):
        code = """
            pure fn equal[T](a:T, b:T) -> bool { return a == b; }
            pure fn check::changed(v:vec, before:vec) -> bool {
                return len(v)==len(before) &&
                    forall(i in 0..len(v), equal[i64](before[i]+1,v[i]));
            }
            fn bump(v:vec, skip:bool) -> str
                modifies v;
                requires exists(k in 0..len(v), equal[i64](v[k],0));
                ensures equal[str](result,"done") && check::changed(v,old(v));
            {
                for j in 0..len(v)
                    invariant forall(k in 0..j, equal[i64](v[k],1));
                { v[j]=v[j]+1; }
                if skip { v[0]=3; }
                return "done";
            }
            fn main(){ println(bump(vec(27),argc()>1)); }
        """
        ir = json.loads(self.compile(code, "--dump-ir"))
        names = {f["name"] for f in ir["functions"] if f.get("pure")}
        self.assertEqual(names, {"equal[i64]", "equal[str]", "check::changed"})
        for flags in ((), ("--scalar",)):
            self.compile(code, *flags)
            self.assertEqual(subprocess.check_output([self.app], timeout=5), b"done\n")
            failed = subprocess.run([self.app, "change"], capture_output=True, timeout=5)
            self.assertEqual(failed.returncode, 101)
            self.assertIn(b"postcondition", failed.stderr)

    def test_forward_calls_read_current_contents_and_evaluate_arguments_once(self):
        code = """
            struct Sample { v:vec, scale:f64 }
            pure fn metric(p:Sample, x:i64) -> f64 {
                return weight(p, x) + weight(p, x);
            }
            pure fn weight(p:Sample, x:i64) -> f64 {
                return p.scale * sqrt(to_f64(p.v[x]));
            }
            fn pick(p:Sample) -> i64 { p.v[0]=p.v[0]+9; return 0; }
            fn main(){
                let p=Sample(vec(1),0.25);
                println(metric(p,pick(p)));
                println(p.v[0]);
            }
        """
        for flags in ((), ("--scalar",)):
            self.compile(code, *flags)
            self.assertEqual(subprocess.check_output([self.app], timeout=5), b"1.5\n9\n")

    def test_ghost_callees_need_no_runtime_code(self):
        source = """
            pure fn all_positive(v:vec)->bool { return forall(i in 0..len(v), v[i]>0); }
            fn size(v:vec)->i64 CLAUSE {return len(v);}
            fn main(){println(size(vec(3)));}
        """
        self.compile(source.replace("CLAUSE", ""))
        baseline = self.app.read_bytes()
        self.compile(source.replace("CLAUSE", "ghost requires all_positive(v);"))
        self.assertEqual(self.app.read_bytes(), baseline)
        self.assertEqual(subprocess.check_output([self.app], timeout=5), b"3\n")

    def test_shared_and_recursive_return_types_check_every_payload(self):
        parts = "".join(f"struct Part{i} {{ n:i64 }}\n" for i in range(128))
        fields = ",".join(f"p{i}:Part{i}" for i in range(128))
        source = parts + f"""
            enum Tree[T] {{ More(Tree[T]), Leaf(T) }}
            struct Group[T] {{ {fields}, tail:Tree[T] }}
            pure fn keep(x:Group[i64])->Group[i64] {{ return x; }}
            pure fn copy(x:Group[str])->Group[str] {{ return x; }}
        """
        self.compile(source, "--check", "--lib")
        source += "pure fn reject(x:Group[vec])->Group[vec] { return x; }"
        self.assertIn("immutable value", self.compile(source, "--check", "--lib", status=1))

    def test_no_effects_or_recursive_specifications(self):
        bad = [
            ("pure fn a()->i64{return a();}", "recursive"),
            ("pure fn a()->bool{return b();} pure fn b()->bool{return a();}", "recursive"),
            ("pure fn a[T](x:T)->T{return a[T](x);} fn f() {a[i64](0);}", "recursive"),
            ("var x:i64=4; pure fn a()->i64{return x;}", "mutable global"),
            ("pure fn f()->str{return read_stdin();}", "pure fn"),
            ("pure fn f()->i64{return len(vec(8));}", "pure fn"),
            ("fn g()->bool{return true;} pure fn f()->bool{return g();}", "pure fn"),
            ("pure fn f(v:vec)->i64{v[0]=3;return 3;}", "one return"),
            ("pure fn f()->vec{return vec(4);}", "must return"),
            ("struct A{v:buf} enum Wrap[T]{N,S(T)} pure fn f(x:Wrap[A])->Wrap[A]{return x;}",
             "immutable value"),
            ("enum B{End,Node(B),Bytes(vec32)} pure fn bad(x:B)->B{return x;}", "immutable value"),
            ("struct Pt{x:i64} pure fn alloc(x:i64)->Pt{return Pt(x);}", "pure fn"),
            ("pure fn f()->i64 requires true; {return 1;}", "cannot declare"),
            ("pure fn f()->i64{return 2;return 3;}", "one return"),
            ("fn g()->bool{return true;} fn f() requires g(); {}", "contract"),
            ("pure fn id(b:bool)->bool{return b;} fn f() requires id(argc()>0); {}", "contract"),
        ]
        for source, error in bad:
            with self.subTest(source=source):
                result = self.compile(source, "--check", "--lib", status=1)
                self.assertIn(error, result)
