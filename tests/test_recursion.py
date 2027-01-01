"""Recursive induction, runtime descent and frame reuse on tail calls."""

from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/gordon"


class Recursion(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name) / "test.gd"
        self.program = self.source.with_suffix("")

    def invoke(self, *args, status=0):
        output = subprocess.run(args, text=True, capture_output=True, timeout=5)
        self.assertEqual(output.returncode, status, output.stderr + output.stdout)
        return output.stderr if status else output.stdout

    def test_prove_inductive_postcondition(self):
        path = ROOT / "examples/proofs/recursion.gd"
        report = self.invoke(CLI, "verify", path, "-o", self.program)
        self.assertIn("recursive decrease", report)
        self.assertIn("termination proved", report)
        self.invoke(self.program)

    def test_recursive_step_cannot_import_its_own_unproved_conclusion(self):
        for code, reason, trap in [
            ("fn f(x:i64)->i64 requires x>=0; decreases x; {return f(x);} fn main(){f(1);}",
             "recursive decrease", "function decreases"),
            ("fn f(x:i64)->i64 decreases x; {return x;} fn main(){f(-1);}",
             "nonnegative function measure", "function decreases"),
            ("""fn f(x:i64)->i64 requires x>=0; decreases x; ensures result==0; {
                    if x==0 {return 1;} return f(x-1);
                } fn main(){f(2);}""", "postcondition", "postcondition"),
            ("""fn f(x:i64)->i64 requires x>=1; decreases x; {
                    if x==0 {return x;} return f(x-1);
                } fn main(){f(3);}""", "precondition", "precondition"),
        ]:
            with self.subTest(reason=reason):
                self.source.write_text(code)
                result = self.invoke(CLI, "verify", self.source, "-o", self.program, status=1)
                self.assertIn(reason, result)
                self.invoke(CLI, "build", self.source, "-o", self.program)
                self.assertIn(trap, self.invoke(self.program, status=101))

    def test_mutual_calls_compare_entry_values_across_stack_and_register_abis(self):
        # The first edge is strictly descending. The second returns its
        # caller's measure unchanged but still reaches a finite base case.
        self.source.write_text("""
            fn start(n:i64) -> i64 decreases n; {
                if n==0 {return n;}
                return wide(1,2,3,4,5,6,7,n-1);
            }
            fn wide(a:i64,b:i64,c:i64,d:i64,e:i64,f:i64,g:i64,x:i64) -> i64
                decreases x;
            {
                return start(x);
            }
            fn main(){start(2);}
        """)
        self.invoke(CLI, "build", self.source, "-o", self.program)
        self.assertIn("function decreases", self.invoke(self.program, status=101))

    def test_independent_cycles_and_siblings_start_with_their_own_measure(self):
        self.source.write_text("""
            fn lower(n:i64)->i64 decreases n; {
                if n==0 {return first(41);}
                return next(n-1) + next(n-1);
            }
            fn first(x:i64)->i64 decreases x; {
                if x==0 {return 1;}
                return second(x-1);
            }
            fn next(n:i64)->i64 decreases n; {
                return lower(n-1);
            }
            fn second(y:i64)->i64 decreases y; {
                if y==0 {return 1;}
                return first(y-1);
            }
            fn main(){assert(lower(6)==8);}
        """)
        self.invoke(CLI, "build", self.source, "-o", self.program)
        self.invoke(self.program)

    def test_partial_annotations_still_check_each_measured_entry(self):
        self.source.write_text("""
            fn a(n:i64) decreases n; {if n>0 {b(n-1);} }
            fn b(n:i64) { c(n+8); }
            fn c(n:i64) decreases n; {a(n-8);}
            fn main(){a(4);}
        """)
        self.invoke(CLI, "build", self.source, "-o", self.program)
        self.invoke(self.program)

    def test_tail_rebinding_rotation_and_stack_arguments(self):
        self.source.write_text("""
            fn cycle(n:i64, a:i64,b:i64,c:i64,d:i64,e:i64,f:i64,g:i64) -> i64
                requires n >= 0;
                decreases n;
            {
                if n == 0 {return a*1000000+b*100000+c*10000+d*1000+e*100+f*10+g;}
                return cycle(n-1,b,c,d,e,f,g,a);
            }
            fn main() { assert(cycle(1000000,1,2,3,4,5,6,7) == 2345671); }
        """)
        self.invoke(CLI, "build", self.source, "-o", self.program)
        self.invoke(self.program)
        self.assertIn("recursive decrease",
                      self.invoke(CLI, "verify", self.source, "--function", "cycle", "--total"))

    def test_postconditions_apply_to_every_caller_and_mutual_cycles_fail_closed(self):
        self.source.write_text("""
            fn f(n:i64)->i64 requires n >= 0; decreases n; ensures result == n; {
                if n==0 {return n;} return f(n-1);
            }
            fn main() { f(5); }
        """)
        self.invoke(CLI, "build", self.source, "-o", self.program)
        self.assertIn("postcondition", self.invoke(self.program, status=101))
        self.source.write_text("""
            fn f(n:i64)->i64 requires n >= 0; decreases n; { return g(n); }
            fn g(n:i64)->i64 requires n >= 0; decreases n; { return f(n); }
            fn main() { f(1); }
        """)
        self.assertIn("recursive call", self.invoke(CLI, "verify", self.source, status=1))

    def test_trma_and_fast_tree_recursion_match_scalar_and_bounds(self):
        self.source.write_text("""
            const NONE: i64 = 0xffff_ffff;
            enum Node { Leaf, Branch(Node, Node) }

            fn sum_down(n: i64) -> i64 {
                if n <= 0 { return 0; }
                return n + sum_down(n - 1);
            }

            fn sum_right(n: i64, k: i64) -> i64 {
                if n <= 0 { return k; }
                return sum_right(n - 1, k) + n;
            }

            fn build_flat(nodes: vec32, cursor: vec, depth: i64) -> i64 {
                if depth == 0 {
                    let idx = cursor[0];
                    cursor[0] = idx + 1;
                    let off = idx << 1;
                    nodes[off] = NONE;
                    nodes[off + 1] = NONE;
                    return idx;
                }
                let d = depth - 1;
                let left = build_flat(nodes, cursor, d);
                let right = build_flat(nodes, cursor, d);
                let idx = cursor[0];
                cursor[0] = idx + 1;
                let off = idx << 1;
                nodes[off] = left;
                nodes[off + 1] = right;
                return idx;
            }

            fn check_flat(nodes: vec32, idx: i64) -> i64 {
                let off = idx << 1;
                let left = nodes[off];
                if left == NONE { return 1; }
                return 1 + check_flat(nodes, left) + check_flat(nodes, nodes[off + 1]);
            }

            fn build_enum(depth: i64) -> Node {
                if depth == 0 { return Leaf(); }
                let d = depth - 1;
                return Branch(build_enum(d), build_enum(d));
            }

            fn check_enum(t: Node) -> i64 {
                match t {
                    Leaf => { return 1; }
                    Branch(l, r) => { return 1 + check_enum(l) + check_enum(r); }
                }
            }

            fn main() {
                let depth = parse_int(arg(1));
                let cap = parse_int(arg(2));
                let cur_len = parse_int(arg(3));
                println(sum_down(100000));
                println(sum_right(100000, 7));
                let nodes = vec32(cap);
                let cursor = vec(cur_len);
                let root = build_flat(nodes, cursor, depth);
                println(root);
                println(check_flat(nodes, root));
                println(check_enum(build_enum(depth)));
            }
        """)
        scalar = self.program.with_name("scalar")
        subprocess.run([ROOT / "bin/gordonc", self.source, "-o", self.program], check=True, timeout=10)
        subprocess.run([ROOT / "bin/gordonc", "--scalar", self.source, "-o", scalar], check=True, timeout=10)
        for args, status in [
            (["0", "2", "1"], 0),
            (["1", "6", "1"], 0),
            (["2", "14", "1"], 0),
            (["7", "510", "1"], 0),
            (["0", "1", "1"], 101),
            (["1", "5", "1"], 101),
            (["1", "4", "1"], 101),
            (["1", "0", "1"], 101),
            (["0", "2", "0"], 101),
            (["1", "6", "0"], 101),
            (["2", "14", "0"], 101),
        ]:
            with self.subTest(args=args):
                ref = subprocess.run([scalar, *args], capture_output=True, timeout=5)
                got = subprocess.run([self.program, *args], capture_output=True, timeout=5)
                self.assertEqual(got.returncode, status)
                self.assertEqual(got.returncode, ref.returncode)
                if status == 0:
                    self.assertEqual(got.stdout, ref.stdout)
                else:
                    self.assertIn(b"index out of bounds", got.stderr)

    def test_trma_does_not_reorder_global_reads(self):
        self.source.write_text("""
            var g: i64 = 1;

            fn right_global(n: i64) -> i64 {
                if n == 0 {
                    g = 10;
                    return 0;
                }
                return right_global(n - 1) + g;
            }

            fn left_global(n: i64) -> i64 {
                if n == 0 {
                    g = 10;
                    return 0;
                }
                return g + left_global(n - 1);
            }

            fn nested_global(n: i64) -> i64 {
                if n == 0 {
                    g = 7;
                    return 0;
                }
                return nested_global(n - 1) + (g + n);
            }

            fn main() {
                g = 1;
                println(right_global(3));
                g = 1;
                println(left_global(3));
                g = 1;
                println(nested_global(3));
            }
        """)
        scalar = self.program.with_name("trma_scalar")
        subprocess.run([ROOT / "bin/gordonc", self.source, "-o", self.program], check=True, timeout=10)
        subprocess.run([ROOT / "bin/gordonc", "--scalar", self.source, "-o", scalar], check=True, timeout=10)
        expected = b"30\n3\n27\n"
        self.assertEqual(subprocess.check_output([scalar], timeout=5), expected)
        self.assertEqual(subprocess.check_output([self.program], timeout=5), expected)
