"""Native, symbolic and differential checks for bounded modular counting."""

from pathlib import Path
import random
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/gordan"


class Counts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="gordan counts ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.file = self.root / "main.gd"

    def run_cli(self, *args, status=0):
        result = subprocess.run([CLI, *args], cwd=self.root, capture_output=True,
                                timeout=30, text=True)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        return result.stdout if status == 0 else result.stderr

    def test_byte_predicate_matches_scalar_in_both_orders(self):
        self.file.write_text("""
            fn main() {
                let s=read_stdin();
                for i in 0..4 {
                    for b in -1..257 {
                        println(count_if(k in i..len(s), b==s[k]));
                        println(count_if(k in i..len(s), s[k]!=b));
                    }
                }
            }
        """)
        inputs = [b"", bytes(range(256)) * 2, b"x" * 32641, random.Random(61).randbytes(32785)]
        expected = []
        for raw in inputs:
            lines = []
            for start in range(4):
                tail = raw[start:]
                counts = [0] * 256
                for byte in tail:
                    counts[byte] += 1
                for n in [0, *counts, 0]:
                    lines.extend([n, len(tail)-n])
            expected.append("".join(f"{n}\n" for n in lines).encode())
        for mode in ([], ["--avx2"], ["--sse2"], ["--scalar"]):
            binary = self.root / "count"
            self.run_cli("build", self.file, *mode, "-o", binary)
            for data, want in zip(inputs, expected):
                actual = subprocess.check_output([binary], input=data, timeout=10)
                self.assertEqual(actual, want)

    def test_signed_extremes_and_quantified_middle_values(self):
        self.file.write_text("""
            fn main() {
                assert(count_if(i in -9223372036854775808..9223372036854775807,true)==-1);
                assert(count_if(i in -9223372036854775808..0,true)==-9223372036854775808);
                assert(count_if(i in 0..-9223372036854775808,true)==0);
                assert(count_if(i in 2..2, 1/0==i)==0);
                assert(count_if(i in -4..4, i<0)==4);
                assert(count_if(i in 0..7, i%2==0)==4);
                assert(count_if(i in 0..9, i==8)==1);
                assert(count_if(i in 9223372036854775804..9223372036854775807, i%2==0)==2);
            }
        """)
        self.run_cli("verify", self.file, "--total")
        self.run_cli("run", self.file)
        self.file.write_text("fn main(){ assert(count_if(i in 0..6, i==3)==0); }")
        self.assertIn("cannot prove assertion", self.run_cli("verify", self.file, status=1))
        self.assertIn("assertion", self.run_cli("run", self.file, status=101))

    def test_exact_contract_rejects_undercounting_two_matches(self):
        source = (ROOT / "examples/proofs/line_count.gd").read_text()
        self.file.write_text(source.replace("lines = lines + 1;", "lines = 1;"))
        error = self.run_cli("verify", self.file, "--function", "line_count", status=1)
        self.assertIn("cannot prove invariant preservation", error)
        self.assertIn("counterexample", error)
        self.assertIn("i@loop", error)
        self.assertNotIn("$index", error)

    def test_bindings_are_captured_by_value_and_observation_range(self):
        self.file.write_text("""
            fn update(a:buf)
                requires len(a)==1;
                modifies a;
                ensures count_if(i in 0..1, a[i]==1)==1;
                ensures count_if(i in 0..1, old(a)[i]==0)==0 || old(a)[0]==0;
            { a[0]=1; }
            fn main() {
                let b=buf(1);
                update(b);
                assert(count_if(k in 0..1,b[k]==1)==1);
                let s="xxY";
                var target='x';
                let before=count_if(i in 0..3,s[i]==target);
                target='Y';
                let after=count_if(i in 0..3,s[i]==target);
                assert(before!=after);
                assert(count_if(i in 0..2,s[i]==target)==0);
                assert(count_if(i in 1..3,s[i]==target)==1);
            }
        """)
        self.run_cli("verify", self.file, "--total")
        self.run_cli("run", self.file)
        self.file.write_text(self.file.read_text().replace("before!=after", "before==after"))
        self.assertIn("cannot prove assertion", self.run_cli("verify", self.file, status=1))

    def test_short_circuits_traps_and_unsupported_nested_counts(self):
        self.file.write_text("""
            fn main(){
                assert(count_if(i in 0..1,i!=0 && 1/i>0)==0);
                assert(count_if(i in 0..1,true || 1/i>0)==1);
            }
        """)
        self.run_cli("verify", self.file, "--total")
        self.run_cli("run", self.file)
        for expr, reason, trap in [
            ('count_if(i in 0..17,"0123456789abcdef"[i]==48)', "index bounds", "out of bounds"),
            ("count_if(i in 0..3,1/(i-1)<2)", "nonzero divisor", "division by zero"),
        ]:
            self.file.write_text("fn main(){ let a=" + expr + "; }")
            self.assertIn(reason, self.run_cli("verify", self.file, status=1))
            self.assertIn(trap, self.run_cli("run", self.file, status=101))
        self.file.write_text("""
            fn main() {
                assert(count_if(i in 0..5,count_if(k in 0..i,k>=0)==i)==5);
            }
        """)
        self.run_cli("run", self.file)
        self.assertIn("count_if inside", self.run_cli("verify", self.file, status=1))

    def test_equivalent_captures_across_calls_and_quantifier_scopes(self):
        self.file.write_text("""
            fn agree(s:str) {
                assert(str_count_byte(s, 0)==str_count_byte(s, 0));
            }
        """)
        self.run_cli("verify", self.file, *sorted((ROOT / "std/src").glob("*.gd")),
                     "--function", "agree", "--total")
        self.file.write_text("""
            fn nested(n:i64)->i64
                requires n>=0;
                ensures result == count_if(k in 0..n, exists(j in 0..1, j==k));
            {
                var c=0;
                for i in 0..n
                    invariant c == count_if(p in 0..i, exists(q in 0..1, q==p));
                {
                    if exists(j in 0..1, j==i) { c=c+1; }
                }
                return c;
            }
            fn main() { assert(nested(2)==1); }
        """)
        proof = self.root / "proof"
        self.run_cli("verify", self.file, "--total", "--emit-smt", proof)
        self.run_cli("replay", proof)
        self.run_cli("run", self.file)
        # Swapping the inner and outer variables changes non-symmetric predicates.
        self.file.write_text("""
            fn main(){
                assert(count_if(i in 0..3,exists(j in 0..2,i<j))
                     ==count_if(k in 0..3,exists(m in 0..2,m<k)));
            }
        """)
        self.assertIn("cannot prove assertion", self.run_cli("verify", self.file, status=1))
        self.assertIn("assertion", self.run_cli("run", self.file, status=101))

    def test_impossible_counts_and_different_external_arrays(self):
        self.file.write_text("""
            fn same(a:str,b:str)
                requires len(a)==1 && len(b)==1;
            {
                assert(count_if(i in 0..1,a[i]==0)==count_if(i in 0..1,b[i]==0));
            }
        """)
        self.assertIn("counterexample", self.run_cli("verify", self.file, status=1))
        self.file.write_text("""
            fn impossible(a:str)
                requires count_if(j in 0..len(a),a[j]==42)>len(a);
            { assert(false); }
        """)
        self.assertIn("inconsistent preconditions", self.run_cli("verify", self.file, status=1))

    def test_all_buckets_and_projection_through_a_call(self):
        source = """
            fn tally(a:vec, bins:vec)
                requires len(bins)==2;
                ghost requires forall(b in 0..2, bins[b]==0);
                modifies bins;
                ghost ensures forall(b in 0..2, bins[b]==count_if(j in 0..len(a), (a[j]&1)==b));
            {
                for i in 0..len(a)
                    ghost invariant forall(x in 0..2, bins[x]==count_if(k in 0..i, (a[k]&1)==x));
                {
                    let d=a[i]&1;
                    bins[d]=bins[d]+1;
                }
            }
            fn lookup(a:vec, key:i64) requires key>=0 && key<2; {
                let bins=vec(2);
                tally(a,bins);
                assert(bins[key]==count_if(i in 0..len(a), (a[i]&1)==key));
                assert(bins[1]==count_if(i in 0..len(a), (a[i]&1)==1));
                assert(!exists(b in 0..2, count_if(i in 0..len(a), (a[i]&1)==b)!=bins[b]));
            }
            fn main(){ let v=vec(2); v[1]=1; lookup(v,1); }
        """
        self.file.write_text(source)
        proof, binary = self.root / "proof", self.root / "program"
        self.run_cli("verify", self.file, "--total", "--emit-smt", proof, "-o", binary)
        self.run_cli("replay", proof, "--source", self.file, "--binary", binary)
        subprocess.run([binary], timeout=3, check=True)
        self.file.write_text(source.replace("bins[d]+1", "bins[d]+if d==0 {1} else {0}"))
        self.assertIn("does not match", self.run_cli("replay", proof, "--source", self.file, status=1))
        error = self.run_cli("verify", self.file, status=1)
        self.assertIn("cannot prove invariant preservation", error)
        self.assertIn("counterexample", error)
        self.assertIn("assertion", self.run_cli("run", self.file, status=101))
        self.file.write_text(source.replace("tally(a,bins);", "tally(bins,bins);"))
        self.assertIn("aliased writable argument", self.run_cli("verify", self.file, status=1))

    def test_dependent_ranges_and_captured_values(self):
        source = """
            pure fn freq(a:vec, x:i64)->i64 {return count_if(k in 0..len(a), a[k]==x);}
            fn changed(a:vec)
                requires len(a)==3 && forall(i in 0..3, a[i]==0);
                modifies a;
                ghost ensures forall(b in 0..2, freq(a,b)!=freq(old(a),b));
            { a[1]=1; }
            fn main(){
                let a=vec(3);
                changed(a);
                let v=vec(3);
                v[1]=1;
                assert(forall(b in 0..3, count_if(i in b..3, v[i]==b)==2-b));
                assert(exists(b in 0..3, b!=0 && freq(v,b)==1));
                assert(!exists(b in 0..3, b==0 && freq(v,b)==1));
                assert(forall(b in -1..2, count_if(i in -3..3,b==0)==if b==0 {6} else {0}));
            }
        """
        self.file.write_text(source)
        self.run_cli("verify", self.file, "--total")
        self.run_cli("run", self.file)
        for bad in (source.replace("freq(old(a),b)", "freq(a,b)"),
                    source.replace("b..3, v[i]==b", "b..3, v[i]==0"),
                    source.replace("b!=0 &&", "b==0 &&")):
            self.file.write_text(bad)
            self.assertIn("counterexample", self.run_cli("verify", self.file, status=1))

    def test_signed_comparison_counts_and_reversed_ranges(self):
        self.file.write_text("""
            fn ranges(lo:i64, hi:i64)
                ghost ensures forall(b in lo..hi,count_if(i in lo..hi, i==b)==1);
                ghost ensures forall(b in lo..hi,count_if(i in lo..hi, b!=i)==hi-lo-1);
                ghost ensures forall(b in lo..hi,count_if(i in lo..hi, i<=b)==b-lo+1);
                ghost ensures forall(b in lo..hi,count_if(i in lo..hi, b>i)==b-lo);
                ghost ensures forall(b in lo..hi,count_if(i in lo..hi, i>b)==hi-b-1);
                ghost ensures forall(b in lo..hi,count_if(i in lo..hi, b<=i)==hi-b);
                ghost ensures !exists(b in lo..hi,count_if(i in b..lo, i<b)!=0);
            {}
            fn main(){
                let hi=9223372036854775807;
                let lo=-9223372036854775808;
                ranges(lo,hi);
                assert(forall(b in hi-3..hi,count_if(i in hi-3..hi,i<=b+1)>0));
                assert(forall(b in -2..3,count_if(i in b..b+3,i<b+2)==2));
            }
        """)
        self.run_cli("verify", self.file, "--total")
        self.run_cli("run", self.file)

        self.file.write_text("fn main(){assert(!forall(b in -2..1, count_if(i in b..b+2,(i&1)==0)==1));}")
        self.assertIn("counterexample", self.run_cli("verify", self.file, status=1))

    def test_quantified_count_safety_scope_and_feasibility(self):
        for expr, reason in (
            ('forall(b in 0..2,count_if(i in 0..b+1,"x"[i]==b)>=0)', "index bounds"),
            ('exists(b in 0..2,count_if(i in 0..2,1/(i-b)==b)>0)', "nonzero divisor"),
            ('forall(b in 0..2,exists(c in 0..2,count_if(i in 0..b,i==c)==0))', "count_if inside"),
            ('exists(b in 0..2,fold_left(i in 0..2,x=b,x+i)>0)', "fold_left inside"),
        ):
            self.file.write_text("fn main(){ assert(" + expr + "); }")
            self.assertIn(reason, self.run_cli("verify", self.file, status=1))
        self.file.write_text("""
            fn impossible(a:vec)
                requires len(a)==2;
                requires exists(b in 0..2, count_if(k in b..2, a[k]==b)>2-b);
            {}
        """)
        self.assertIn("inconsistent preconditions", self.run_cli("verify", self.file, status=1))
