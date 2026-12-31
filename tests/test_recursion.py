"""Recursive induction, runtime descent and frame reuse on tail calls."""

from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/gordan"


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
