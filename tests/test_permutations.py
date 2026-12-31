"""Cross-check multiplicities at joins, call boundaries, and non-injective stores."""

from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/gordon"
CC = ROOT / "bin/gordonc"


class Permutations(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "main.gd"

    def invoke(self, *command, status=0):
        process = subprocess.run(command, capture_output=True, text=True, timeout=20)
        self.assertEqual(process.returncode, status, process.stdout + process.stderr)
        return process.stderr if status else process.stdout

    def check(self, code, *, error=None):
        self.source.write_text(code)
        result = self.invoke(CLI, "verify", "--total", self.source, status=int(bool(error)))
        if error:
            self.assertIn(error, result)
            self.assertIn("counterexample", result)
        return result

    def test_reverse_induction_replay_and_native_erasure(self):
        code = (ROOT / "examples/proofs/permutation.gd").read_text()
        self.source.write_text(code)
        binary = self.root / "reverse"
        proof = self.root / "record"
        self.invoke(CLI, "verify", "--total", "--emit-smt", proof, self.source, "-o", binary)
        self.invoke(CLI, "replay", proof, "--binary", binary)
        self.invoke(binary)
        plain = self.root / "plain"
        # Removing the two whole-array predicates must leave code generation unchanged.
        self.source.write_text("\n".join(l for l in code.splitlines() if "permutation(" not in l))
        self.invoke(CC, self.source, "-o", plain)
        self.assertEqual(plain.read_bytes(), binary.read_bytes())

    def test_conditional_exchanges_and_equal_indices(self):
        code = """
            fn choose(a:vec, i:i64, j:i64, flag:bool)
                requires i>=0 && j>=0 && i<len(a) && j<len(a);
                modifies a;
                ghost ensures permutation(old(a), a);
            {
                if flag {
                    let x=a[i];
                    a[i]=a[j];
                    a[j]=x;
                }
            }
        """
        self.check(code)
        self.check(code.replace("a[j]=x", "a[j]=a[i]"), error="postcondition")

    def test_sorted_permutations_agree_only_under_full_order_and_equal_counts(self):
        source = """
            fn agree(a:vec, b:vec, k:i64)
                ghost requires permutation(a, b);
                requires 0 <= k && k < len(a);
                ghost requires forall(i in 0..len(a), forall(j in i..len(a), a[i] <= a[j]));
                ghost requires forall(i in 0..len(b), forall(j in i..len(b), b[i] <= b[j]));
            { assert(a[k] == b[k]); }
        """
        for kind in ("vec", "buf", "vec32"):
            with self.subTest(kind=kind):
                program = source.replace(":vec", ":" + kind)
                self.check(program)
                self.check(program.replace("j in i..len(b)", "j in i..len(b)-1"), error="assertion")
        self.check(source.replace("permutation(a, b)", "permutation(a, b) || len(a) == len(b)"),
                   error="assertion")

    def test_partition_count_needs_the_same_predicate_and_whole_range(self):
        source = """
            fn rank(a:vec, b:vec, cut:i64, key:i64)
                ghost requires permutation(a, b);
                requires 0 <= cut && cut <= len(b);
                ghost requires forall(i in 0..cut, b[i] < key);
                ghost requires forall(i in cut..len(b), b[i] >= key);
            { assert(count_if(i in 0..len(a), a[i] < key) == cut); }
        """
        self.check(source)
        self.check(source.replace("a[i] < key", "a[i] <= key"), error="assertion")
        self.check(source.replace("0..len(a)", "1..len(a)"), error="assertion")
        self.check(source.replace("b[i] < key", "b[i] <= key"), error="assertion")

    def test_membership_alone_does_not_preserve_multiplicity(self):
        source = """
            fn duplicate(a:vec)
                requires len(a)==3;
                requires a[0]==1 && a[1]==1 && a[2]==2;
                modifies a;
                ghost ensures permutation(old(a), a);
            { a[1]=2; }
        """
        self.check(source, error="postcondition")

    def test_havoc_discards_history_and_cannot_hide_overwrites(self):
        source = """
            fn change(v:vec) requires len(v)>0; modifies v; ensures v[0]==5;
            { v[0]=5; }
            fn caller(v:vec)
                requires len(v)==1 && v[0]==0;
                modifies v;
                ghost ensures permutation(v,old(v));
            { v[0]=0; change(v); }
        """
        self.check(source, error="postcondition")

    def test_stored_width_and_float_bits(self):
        for kind, update in (("buf", "v[i]+256"), ("vec32", "v[i]+4294967296"),
                             ("vecf", "f64_from_bits(f64_bits(v[i]))")):
            with self.subTest(kind=kind):
                self.check(f"""
                    fn same(v:{kind}, i:i64) requires i>=0 && i<len(v);
                        modifies v;
                        ghost ensures permutation(v,old(v));
                    {{ v[i]={update}; }}
                """)
        self.check("""
            fn zero(v:vecf) requires len(v)==1 && f64_bits(v[0])==0;
                modifies v;
                ghost ensures permutation(v,old(v));
            { v[0]=-0.0; }
        """, error="postcondition")

    def test_equal_zeroed_arrays_and_different_lengths(self):
        source = """
            fn compare(a:buf,b:buf) ghost requires permutation(a,b);
                ensures len(a)==len(b);
            {}
            fn main() {
                let a=buf(2);
                let b=buf(2);
                a[0]=-1;
                b[1]=255;
                compare(a,b);
            }
        """
        self.check(source)
        self.check(source.replace("b=buf(2)", "b=buf(3)"), error="precondition of compare")

    def test_only_proof_clauses_and_equal_array_types(self):
        for clause in (
            "ensures permutation(a,a);",
            "ghost ensures forall(i in 0..1, permutation(a,a));",
            "ghost ensures permutation(a,b);",
            "ghost ensures permutation(a);",
            "ghost ensures permutation(1,2);",
        ):
            with self.subTest(clause=clause):
                self.source.write_text(f"fn bad(a:buf,b:vec) {clause} {{}}")
                self.assertIn("error:", self.invoke(CC, "--lib", "--check", self.source, status=1))


if __name__ == "__main__":
    unittest.main()
