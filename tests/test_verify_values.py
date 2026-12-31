"""Cross-check finite value proofs against native execution and real failures."""

from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/gordon"


class ValueProofs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "main.gd"
        self.binary = self.file.parent / "native"

    def check(self, code, *, failure=None, trap=True):
        self.file.write_text(code)
        result = subprocess.run([CLI, "verify", self.file, "-o", self.binary],
                                capture_output=True, text=True, timeout=15)
        if failure:
            self.assertEqual(result.returncode, 1, result.stdout)
            self.assertIn(failure, result.stderr)
            if not trap:
                return
            subprocess.run([CLI, "build", self.file, "-o", self.binary], check=True)
        else:
            self.assertEqual(result.returncode, 0, result.stderr)
        run = subprocess.run([self.binary], capture_output=True, timeout=5)
        self.assertEqual(run.returncode, 101 if failure else 0, run.stderr)
        if failure:
            self.assertIn(b"failed", run.stderr)
        return result.stderr if failure else result.stdout

    def test_verified_aggregate_example_and_library_contract(self):
        report = self.check((ROOT / "examples/proofs/choices.gd").read_text())
        self.assertIn("verified normalize", report)
        self.assertIn("range progress", report)
        out = subprocess.check_output([CLI, "verify", ROOT / "std", "--total",
                                       "--locked", "--function", "int_parse"], timeout=60)
        self.assertIn(b"verified int_parse", out)

    def test_product_return_postconditions_and_nested_field_witnesses(self):
        source = """
            struct Integer { n: i64 }
            struct Option { ok: bool, data: Integer }
            fn wrap(n: i64) -> Option
                ensures result.ok && result.data.n == n;
            { return Option(true, Integer(n)); }
            fn check(r: Option) {
                let s = wrap(r.data.n);
                assert(s.ok && s.data.n == r.data.n);
            }
            fn main() { check(Option(false, Integer(-1))); }
        """
        self.check(source)
        msg = self.check(source.replace("s.data.n == r.data.n", "s.data.n != r.data.n"),
                         failure="cannot prove assertion")
        self.assertIn("r.data.n=", msg)
        self.check(source.replace("Option(true,", "Option(false,"), failure="postcondition")

    def test_same_and_different_tags_merge_payloads_and_string_lengths(self):
        source = """
            struct Message { text: str, size: i64 }
            enum Reply { Nothing, Data(Message) }
            fn run(flag: bool, skip: bool) {
                var r = Data(Message("x", 1));
                if flag { r = Data(Message("longer", 6)); }
                if skip { r = Nothing(); }
                match r {
                    Nothing => { assert(skip); }
                    Data(m) => {
                        assert(!skip && len(m.text) == m.size);
                        if flag { assert(m.text[5] == 'r'); }
                    }
                }
            }
            fn main() { run(true, false); run(false, true); }
        """
        self.check(source)
        self.check(source.replace('"longer", 6', '"longer", 5'), failure="assertion")
        self.check(source.replace("assert(skip)", "assert(!skip)"), failure="assertion")

    def test_case_stores_are_in_loop_write_set_and_only_active_payload_is_reported(self):
        source = """
            enum Event { Set(i64), Ignore(str) }
            fn apply(e: Event) {
                let marks = buf(1);
                for i in 0..2 {
                    match e {
                        Set(v) => { marks[0] = v; }
                        Ignore(s) => { continue; }
                    }
                }
                assert(marks[0] == 0);
            }
            fn main() { apply(Set(1)); }
        """
        self.check(source, failure="assertion")
        source = source.replace("marks[0] = v;", "assert(v == 0);")
        msg = self.check(source, failure="assertion")
        self.assertIn("e.Set[0]=", msg)
        self.assertNotIn("e.Ignore", msg)

    def test_recursive_and_nested_mutable_payloads_fail_closed(self):
        for decl, value in [
            ("struct Owned { data: vec } struct Box { member: Owned }", "Box(Owned(vec(1)))"),
            ("enum Box { End, More(Box) }", "More(End())"),
            ("enum Box { Wrapped(buf) }", "Wrapped(buf(1))"),
        ]:
            with self.subTest(decl=decl):
                self.check(decl + " fn main() { let data = " + value + "; }",
                           failure="unsupported", trap=False)
