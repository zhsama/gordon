"""Proof-only clauses are type checked and verified but never evaluated at runtime."""

import json
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/gordon"
CC = ROOT / "bin/gordonc"


class GhostContracts(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "proof.gd"
        self.app = self.root / "app"

    def run_command(self, *args, code=0):
        proc = subprocess.run(args, cwd=self.root, text=True, capture_output=True, timeout=20)
        self.assertEqual(proc.returncode, code, proc.stderr + proc.stdout)
        return proc.stderr if code else proc.stdout

    def test_verified_mutation_needs_no_snapshot_in_ordinary_builds(self):
        program = """
            fn update(a:vec, v:i64)
                requires len(a)>0;
                ghost requires v>=0;
                modifies a;
                ghost ensures forall(i in 1..len(a), a[i]==old(a)[i]);
                ensures a[0]==v;
            {
                a[0]=v;
            }
            fn main(){
                let xs=vec(3);
                xs[2]=5;
                update(xs,42);
                assert(xs[0]==42 && xs[2]==5);
            }
        """
        self.source.write_text(program)
        self.run_command(CC, self.source, "-o", self.app)
        data = self.app.read_bytes()
        record = self.root / "proof"
        self.run_command(CLI, "verify", self.source, "--emit-smt", record, "-o", self.app)
        self.run_command(CLI, "replay", record, "--binary", self.app)
        self.assertEqual(data, self.app.read_bytes())
        ir = json.loads((record / "program.json").read_bytes())
        update = ir["functions"][0]
        self.assertTrue(update["requires"][1]["ghost"])
        self.assertTrue(update["ensures"][0]["ghost"])
        self.assertNotIn("ghost", update["ensures"][1])
        self.source.write_text("\n".join(line for line in program.splitlines() if "ghost" not in line))
        self.run_command(CC, self.source, "-o", self.app)
        self.assertEqual(data, self.app.read_bytes())

    def test_unproved_static_checks_cannot_authorize_a_verified_binary(self):
        saved = b"previous executable"
        self.app.write_bytes(saved)
        for clause, error in [("ghost requires x < 0;", "precondition of id"),
                              ("ghost ensures result != x;", "postcondition")]:
            self.source.write_text(f"""
                fn id(x:i64)->i64 {clause} {{ return x; }}
                fn main() {{ assert(id(1)==1); }}
            """)
            self.run_command(CLI, "run", self.source)
            failure = self.run_command(CLI, "verify", self.source, "--erase-contracts", "-o", self.app, code=1)
            self.assertIn(error, failure)
            self.assertIn("counterexample", failure)
            self.assertEqual(self.app.read_bytes(), saved)

    def test_ghost_invariants_in_templates_and_checked_backedges(self):
        program = """
            fn count[T](value:T,n:i64)->i64
                requires n>=0;
                ghost ensures result==n;
            {
                var k = 0;
                for i in 0..n
                    ghost invariant i==k;
                    invariant i<3;
                { k=k+1; }
                return k;
            }
            fn main(){ assert(count[str]("x",4)==4); }
        """
        self.source.write_text(program)
        self.assertIn("loop invariant", self.run_command(CLI, "run", self.source, code=101))
        self.source.write_text(program.replace("invariant i<3;", ""))
        self.run_command(CLI, "verify", self.source, "--total")
        self.run_command(CLI, "run", self.source)
        self.source.write_text(program.replace("invariant i<3;", "").replace("i==k", "i==0"))
        self.assertIn("invariant preservation", self.run_command(CLI, "verify", self.source, code=1))
        self.run_command(CLI, "run", self.source)

    def test_static_clauses_still_check_types_purity_and_allowed_kinds(self):
        for clause in ["ghost modifies a;", "ghost decreases 1;", "ghost ensures 5;",
                       "ghost requires read_stdin() == \"\";", "ghost invariant true;",
                       "ghost ensures typo == 42;", "ghost ghost ensures true;"]:
            with self.subTest(clause=clause):
                self.source.write_text(f"fn f(a:vec) {clause} {{}}")
                self.assertIn("error:", self.run_command(CC, self.source, "--check", "--lib", code=1))

    def test_ghost_old_does_not_hide_an_executable_old_in_the_same_function(self):
        self.source.write_text("""
            fn change(a:vec)
                requires len(a)>0;
                modifies a;
                ghost ensures old(a)[0] == old(a)[0];
                ensures old(a)[0] == a[0];
            { a[0]=a[0]+1; }
            fn main() { change(vec(1)); }
        """)
        self.assertIn("postcondition", self.run_command(CLI, "run", self.source, code=101))

    def test_ghost_snapshot_and_intermediate_claims_in_verified_binary(self):
        source = ROOT / "examples/proofs/transfer.gd"
        record = self.root / "proof"
        result = self.run_command(CLI, "verify", source, "--total", "--emit-smt", record,
                                  "--erase-contracts", "-o", self.app)
        self.assertIn("2 ghost assertion", result)
        self.run_command(CLI, "replay", record, "--source", source, "--binary", self.app)
        self.run_command(self.app)
        # A typo confined to a proof step cannot publish a new binary.
        before = self.app.read_bytes()
        self.source.write_text(source.read_text().replace("== total);", "!= total);"))
        self.run_command(CLI, "run", self.source)
        error = self.run_command(CLI, "verify", self.source, "-o", self.app, code=1)
        self.assertIn("cannot prove ghost assertion", error)
        self.assertIn("counterexample", error)
        self.assertEqual(self.app.read_bytes(), before)

    def test_block_scoped_generic_values_and_loop_invariants(self):
        self.source.write_text("""
            enum Maybe[T] { None, Some(T) }
            fn count[T](input:Maybe[T], n:i64) -> i64
                requires n>=0;
                ensures result==n;
            {
                ghost let saved:Maybe[T] = input;
                var x = 0;
                ghost let origin = x;
                for i in 0..n
                    ghost invariant x-origin == i;
                {
                    ghost let before = x;
                    x = x + 1;
                    ghost assert(x == before+1);
                }
                match input {
                    Some(v) => {
                        ghost let seen = match saved { Some(y) => { y==v } else => { false } };
                        ghost assert(seen);
                    }
                    None => { ghost assert(saved == input); }
                }
                let before = x;
                return before;
            }
            fn main(){ assert(count(Some(42),3)==3); assert(count(None[i64](),0)==0); }
        """)
        self.run_command(CLI, "verify", self.source, "--total", "-o", self.app)
        self.run_command(self.app)

    def test_runtime_cannot_observe_even_nested_ghost_names(self):
        prefix = "fn f(x:i64) { ghost let p=x; "
        for use in ("assert(p==x);", "let y=p;", "p=0;", "if p>0 {}",
                    "while false invariant p==x; {}", "while false decreases p; {}",
                    "arena { let y=if false { p } else { 1 }; }",
                    "let q=forall(i in 1..3, i!=p);"):
            with self.subTest(use=use):
                self.source.write_text(prefix + use + "}")
                self.assertIn("ghost binding", self.run_command(CC, "--lib", "--check", self.source, code=1))

    def test_immutability_is_specific_to_the_full_recursive_instantiation(self):
        source = """
            enum Tree[T] { Empty, Branch(Tree[T], Tree[T]), Leaf(T) }
            fn read(x:Tree[i64]) { ghost let a=x; ghost let b=x; }
        """
        self.source.write_text(source)
        self.run_command(CC, "--lib", "--check", self.source)
        self.source.write_text(source + "fn reject(x:Tree[buf]) { ghost let bad=x; }")
        self.assertIn("immutable value", self.run_command(CC, "--lib", "--check", self.source, code=1))

    def test_ghost_scopes_immutability_purity_and_definedness(self):
        for statement in (
            "ghost var k=0;", "ghost assert();", "ghost assert(true,false);", "ghost assert(1);",
            "ghost assert(read_stdin()==\"\");", "ghost let k=argc();", "ghost let a=x;",
            "ghost let b=r;", "ghost let k=old(x)[0];", "ghost let k=0; let k=1;",
            "let k=0; ghost let k=1;", "if true { ghost let k=0; } ghost assert(k==0);",
        ):
            with self.subTest(statement=statement):
                self.source.write_text("struct R { data:vec } fn f(x:vec, r:R) {" + statement + "}")
                self.assertIn("error:", self.run_command(CC, "--lib", "--check", self.source, code=1))
        self.source.write_text("fn main(){ let a=vec(0); ghost let y=a[0]; }")
        self.run_command(CLI, "run", self.source)
        self.assertIn("index bounds", self.run_command(CLI, "verify", self.source, code=1))

    def test_erased_borrows_leave_stack_arrays_and_real_aliases_intact(self):
        program = """
            pure fn first(a:vec) -> i64 { return a[0]; }
            fn main() {
                let a=vec(2);
                ghost assert(first(a)==0);
                a[0]=17;
                let b=buf(400019);
                let alias=b;
                ghost let old_len=len(b);
                var i=0;
                while i<len(b) { b[i]=1; i=i+5; }
                assert(a[0]==17 && alias[5]==1 && alias[6]==0);
            }
        """
        self.source.write_text(program)
        self.run_command(CC, self.source, "-o", self.app)
        self.run_command(self.app)
        data = self.app.read_bytes()
        self.source.write_text("\n".join(line for line in program.splitlines() if "ghost" not in line))
        self.run_command(CC, self.source, "-o", self.app)
        self.assertEqual(data, self.app.read_bytes())
