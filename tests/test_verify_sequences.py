"""Native execution checks for the verifier's sequence and loop reasoning."""

from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/gordon"
COMPILER = ROOT / "bin/gordonc"


@unittest.skipUnless(CLI.is_file() and COMPILER.is_file(), "build native Gordon first")
class SequenceProofs(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.source = Path(temp.name) / "test.gd"

    def verify(self, path, *args, failure=None):
        proc = subprocess.run([CLI, "verify", path, *args], capture_output=True, text=True)
        self.assertEqual(proc.returncode, int(failure is not None), proc.stdout + proc.stderr)
        if failure:
            self.assertIn(failure, proc.stderr)
            self.assertRegex(proc.stderr, r"\.gd:\d+:\d+: error:")
        return proc.stdout

    def execute(self, path, *, trap=None, entry="main"):
        binary = self.source.parent / "native"
        subprocess.run([COMPILER, "--entry", entry, "-o", binary, path], check=True)
        proc = subprocess.run([binary], capture_output=True, text=True, timeout=5)
        self.assertEqual(proc.returncode, 101 if trap else 0, proc.stderr)
        if trap:
            self.assertIn(trap, proc.stderr)

    def test_range_invariants_see_the_next_cursor_at_each_header(self):
        self.source.write_text("""
            fn visit(lo:i64, hi:i64)->i64
                ensures (result == hi && hi >= lo) || (result == lo && hi < lo);
            {
                var next=lo;
                for i in lo..hi
                    invariant next == i;
                {
                    next=i+1;
                    if i==0 { continue; }
                }
                return next;
            }
            fn main() {
                assert(visit(7,-2)==7);
                assert(visit(-1,2)==2);
                assert(visit(9223372036854775806,9223372036854775807)==9223372036854775807);
                for i in 4..5 invariant i == 4; { break; }
                for i in 2..6 invariant i >= 2; decreases 6-i; { continue; }
            }
        """)
        result = self.verify(self.source, "--total")
        self.assertIn("invariant preservation", result)
        self.assertIn("range progress", result)
        self.execute(self.source)

    def test_range_invariants_and_measures_are_never_skipped_by_bulk_code(self):
        for loop, failure, trap in [
            ("for i in 5..2 invariant i==2; {}", "invariant initiation", "invariant"),
            ("for i in 0..1024 invariant i!=15; { b[i]=i; }",
             "invariant preservation", "invariant"),
            ("for i in 0..1024 invariant i<1024; { x=x+i; }",
             "invariant preservation", "invariant"),
            ("for i in 0..1024 decreases 0; { x=x+b[i]; }",
             "strict decrease", "decrease"),
            ("for i in 0..1024 invariant i!=3; { if b[i]==0 { x=x+1; } }",
             "invariant preservation", "invariant"),
        ]:
            with self.subTest(loop=loop):
                self.source.write_text("fn main(){ let b=buf(1024); var x=0;" + loop + "}")
                self.verify(self.source, "--total", failure=failure)
                self.execute(self.source, trap=trap)

    def test_range_index_is_immutable_and_scoped_after_endpoints(self):
        for snippet, reason in [
            ("for i in i..7 invariant i>=0; {}", "unknown variable"),
            ("for i in 0..7 invariant i>=0; { i=1; }", "immutable"),
            ("for i in 0..7 invariant i>=0; {} println(i);", "unknown variable"),
            ("for i in 0..7 invariant forall(i in 0..1,i==0); {}", "duplicate"),
            ("let i=0; for i in 0..7 invariant i>=0; {}", "duplicate"),
        ]:
            with self.subTest(snippet=snippet):
                self.source.write_text("fn main(){" + snippet + "}")
                child = subprocess.run([COMPILER, "--check", self.source],
                                       capture_output=True, text=True, timeout=5)
                self.assertNotEqual(child.returncode, 0)
                self.assertIn(reason, child.stderr)

    def test_checked_lookup_and_loop_stores(self):
        path = ROOT / "examples/proofs/sequences.gd"
        self.assertIn("verified fill_last", self.verify(path))
        self.execute(path, entry="test_sequences")

    def test_half_open_ranges_prove_bounds_and_progress_without_subtraction(self):
        self.source.write_text("""
            fn scan(s: str) {
                for i in 0..len(s) {
                    if s[i] == 0 { continue; }
                    assert(s[i] > 0);
                }
            }
            fn range(lo: i64, hi: i64) {
                for i in lo..hi { assert(lo <= i && i < hi); }
            }
            fn main() {
                scan("test");
                range(10, 5);
                range(-9223372036854775808, -9223372036854775807);
            }
        """)
        out = self.verify(self.source, "--total")
        self.assertIn("range progress", out)
        self.assertIn("index bounds", out)
        self.execute(self.source)
        self.source.write_text(self.source.read_text().replace("s[i] == 0", "s[i+1] == 0"))
        self.verify(self.source, failure="index bounds")
        self.execute(self.source, trap="index out of bounds")

    def test_stdlib_scans_and_search(self):
        for name in ("str_count_byte", "vec_binary_search", "vec_is_sorted", "str_match_at"):
            with self.subTest(name=name):
                out = self.verify(ROOT / "std", "--function", name)
                self.assertIn("verified " + name, out)
                self.assertIn("index bounds", out)

    def test_symbolic_vector_length_cannot_exceed_the_runtime_representation(self):
        self.source.write_text("fn check(v:vec) { assert(len(v) < 0x1000000000000000); }")
        self.verify(self.source)
        self.source.write_text("fn check(v:vec) requires len(v) >= 0x1000000000000000; {}")
        self.verify(self.source, failure="vacuous")
        for kind, width in (("vec", 8), ("buf", 1)):
            limit = ((1 << 63) - 4136) // width
            self.source.write_text(f"fn check(v:{kind}) requires len(v) == {limit}; {{}}")
            self.verify(self.source)
            self.source.write_text(f"fn check(v:{kind}) requires len(v) == {limit + 1}; {{}}")
            self.verify(self.source, failure="vacuous")

    def test_byte_content_equality_and_string_results(self):
        self.source.write_text(r"""
            fn identity(s: str) -> str
                ensures result == s;
            { return s; }

            fn check(s: str) {
                assert((s == "") == (len(s) == 0));
                assert((s == "\xff") == (len(s) == 1 && s[0] == 255));
                assert(identity(s) == s);
            }

            fn main() {
                check("");
                check("\xff");
                check("\xff\0");
                check("中");
            }
        """)
        self.verify(self.source)
        self.execute(self.source)

    def test_guards_in_contracts_and_imported_postconditions(self):
        self.source.write_text("""
            fn head(b: buf) -> i64
                requires len(b) > 0 && b[0] > 0;
                ensures result == b[0];
            { return b[0]; }

            fn main() {
                let b = buf(1);
                b[0] = 300;
                assert(head(b) == 44);
            }
        """)
        self.verify(self.source)
        self.execute(self.source)
        for contract in ("requires b[0] == 0 && len(b) > 0;", "ensures b[0] == 0;"):
            with self.subTest(contract=contract):
                self.source.write_text(f"fn read(b: buf) {contract} {{}} fn main() {{ read(buf(0)); }}")
                self.verify(self.source, failure="index bounds")
                self.execute(self.source, trap="index out of bounds")

    def test_actual_traps_have_failed_proofs(self):
        for body, failure, trap in (
            ('assert("x"[-1] == 0);', "index bounds", "index out of bounds"),
            ("let v = vec(1); v[len(v)] = 0;", "index bounds", "index out of bounds"),
            ("let v = vec(1); assert(v[0] >= 0 && v[1] == 0);", "index bounds", "index out of bounds"),
            ("let v = buf(-1);", "allocation size", "invalid allocation size"),
            ("let v = vec(0x1000000000000000);", "allocation size", "invalid allocation size"),
            ('assert("a\\0b" == "a\\0c");', "assertion", "assertion failed"),
        ):
            with self.subTest(body=body):
                self.source.write_text("fn main() { " + body + " }")
                self.verify(self.source, failure=failure)
                self.execute(self.source, trap=trap)

    def test_counterexample_reports_observed_bytes_on_taken_path(self):
        self.source.write_text("""
            fn read(s: str) requires len(s) == 1; {
                assert(s[0] != 255 || (len(s) == 2 && s[1] == 0));
            }
            fn main() { read("\\xff"); }
        """)
        self.verify(self.source, failure="[0]=255")
        self.execute(self.source, trap="assertion failed")

    def test_branch_join_and_loop_havoc_do_not_keep_initial_contents(self):
        for update in (
            "if flag { b[0] = 7; }",
            "var i = 0; while i < 1 { if flag { b[0] = 7; } i = i + 1; }",
        ):
            with self.subTest(update=update):
                self.source.write_text(f"""
                    fn f(flag: bool) {{
                        let b = buf(1);
                        {update}
                        assert(b[0] == 0);
                    }}
                    fn main() {{ f(true); }}
                """)
                self.verify(self.source, failure="assertion")
                self.execute(self.source, trap="assertion failed")

    def test_unproved_scan_bound_cannot_constrain_loop_exit(self):
        source = """
            fn main() {
                let v = vec(1);
                var i = 0;
                while i < len(v) { i = i + 2; }
                assert(i == 1);
            }
        """
        self.source.write_text(source)
        self.verify(self.source, failure="assertion")
        self.execute(self.source, trap="assertion failed")
        self.source.write_text(source.replace("assert(i == 1);", ""))
        self.assertNotIn("inferred invariant", self.verify(self.source))

    def test_no_untracked_writes_or_aliases(self):
        for body, failure in (
            ("let a = b; a[0] = 1;", "assertion"),
            ("var a = buf(1); a = b; a[0] = 1;", "unsupported sequence rebinding"),
            ("modify(b);", "unsupported write"),
        ):
            with self.subTest(body=body):
                self.source.write_text(f"""
                    fn modify(a: buf) requires len(a) == 1; {{ a[0] = 1; }}
                    fn main() {{
                        let b = buf(1);
                        {body}
                        assert(b[0] == 0);
                    }}
                """)
                self.verify(self.source, "--function", "main", failure=failure)
                self.execute(self.source, trap="assertion failed")
