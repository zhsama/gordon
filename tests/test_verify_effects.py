"""Check native and symbolic entry snapshots, isolation and call effects."""

from pathlib import Path
import resource
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/gordan"


def bounded_memory():
    resource.setrlimit(resource.RLIMIT_AS, (8 << 20, 8 << 20))


class ArrayEffects(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="gordan modifies ")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.source = self.root / "program.gd"
        self.exe = self.root / "program"

    def cli(self, command, *args, status=0):
        result = subprocess.run([CLI, command, self.source, *args], cwd=self.root,
                                text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, status, result.stderr)
        return result.stdout if status == 0 else result.stderr

    def run_native(self, trap=None, limited=False):
        result = subprocess.run([self.exe], cwd=self.root, text=True, capture_output=True,
                                timeout=10, preexec_fn=bounded_memory if limited else None)
        self.assertEqual(result.returncode, 101 if trap else 0, result.stderr)
        if trap:
            self.assertIn(trap, result.stderr)

    def test_verified_updates_preserve_other_cells_and_use_entry_values(self):
        self.source.write_bytes((ROOT / "examples/proofs/updates.gd").read_bytes())
        self.cli("build", "-o", self.exe)
        checked = self.exe.read_bytes()
        self.run_native()
        self.cli("verify", "-o", self.exe)
        self.assertEqual(self.exe.read_bytes(), checked)
        trace = self.root / "proof"
        self.cli("verify", "-o", self.exe, "--erase-contracts", "--emit-smt", trace)
        self.assertLess(self.exe.stat().st_size, len(checked))
        self.run_native()
        subprocess.run([CLI, "replay", trace, "--binary", self.exe],
                       capture_output=True, check=True, timeout=30)

    def test_aliases_fail_at_compile_time_in_proofs_and_at_runtime_in_ordinary_builds(self):
        self.source.write_text("""
            fn copy(dst: vec, src: vec)
                requires len(dst) > 0 && len(src) > 0;
                modifies dst;
                ensures dst[0] == src[0];
            { dst[0] = src[0]; }
            fn main() { let a = vec(1); copy(a, a); }
        """)
        self.cli("build", "-o", self.exe)
        self.run_native("precondition failed")
        saved = self.exe.read_bytes()
        self.assertIn("aliased writable argument", self.cli(
            "verify", "-o", self.exe, "--erase-contracts", status=1))
        self.assertEqual(self.exe.read_bytes(), saved)
        self.source.write_text(self.source.read_text().replace("copy(a, a)", "copy(a, vec(1))"))
        self.cli("verify", "-o", self.exe)
        self.run_native()

    def test_reject_incorrect_postcondition_at_every_return(self):
        self.source.write_text("""
            fn bump(a: buf, skip: bool)
                requires len(a) == 1;
                ensures a[0] == ((old(a)[0] + 1) & 255);
                modifies a;
            { if skip { return; } a[0] = a[0] + 1; }
            fn main() { let a = buf(1); bump(a, true); }
        """)
        self.assertIn("cannot prove postcondition", self.cli("verify", "--total", status=1))
        self.cli("build", "-o", self.exe)
        self.run_native("postcondition failed")

    def test_calls_forget_contents_and_are_part_of_the_loop_write_set(self):
        for block in (
            "change(v);",
            "for j in 0..2 { change(v); }",
            "var i=0; while i<1 { if i==0 { arena { change(v); } } i=i+1; }",
        ):
            with self.subTest(block=block):
                self.source.write_text("""
                    fn change(a: vec)
                        requires len(a) > 0;
                        modifies a;
                    { a[0]=7; }
                    fn main() {
                        let v=vec(1); assert(v[0]==0);
                        BLOCK
                        assert(v[0]==0);
                    }
                """.replace("BLOCK", block))
                self.assertIn("cannot prove assertion", self.cli("verify", status=1))
                self.cli("build", "-o", self.exe)
                self.run_native("assertion failed")

    def test_writable_permission_cannot_be_forwarded_from_shared_storage_or_aliased(self):
        for body, error in (
            ("fn f(x:buf){clear(x);}", "named writable array"),
            ("fn f(x:buf){let y=x; clear(y);}", "named writable array"),
            ("fn f(x:buf) modifies x; {clear(buf(1));}", "named writable array"),
            ("fn f(x:buf,y:buf) modifies x; {clear(y);}", "named writable array"),
            ("fn f(x:buf,y:buf) modifies x; {y[0]=1;}", "unsupported write"),
        ):
            with self.subTest(body=body):
                self.source.write_text("fn clear(b:buf) modifies b; {} " + body)
                self.assertIn(error, self.cli("verify", status=1))

    def test_recursive_modification_and_loop_invariant_refer_to_function_entry(self):
        self.source.write_text("""
            fn add(a: vec, n: i64)
                requires len(a) > 0;
                requires n >= 0;
                modifies a;
                decreases n;
                ensures a[0] == old(a)[0] + n;
            {
                if n == 0 { return; }
                a[0] = a[0] + 1;
                add(a, n-1);
            }
            fn twice(a: vec)
                requires len(a) > 0;
                modifies a;
                ensures a[0] == old(a)[0] + 6;
            {
                var i=0;
                while i < 2
                    invariant i >= 0 && i <= 2;
                    invariant a[0] == old(a)[0] + 3*i;
                    decreases 2-i;
                {
                    add(a, 3);
                    i=i+1;
                }
            }
            fn main() {
                let a=vec(1);
                a[0]=9223372036854775807;
                twice(a);
                assert(a[0]==-9223372036854775803);
            }
        """)
        for flags in ([], ["--erase-contracts"]):
            self.cli("verify", "-o", self.exe, *flags)
            self.run_native()

    def test_snapshots_release_storage_on_early_and_fallthrough_returns(self):
        self.source.write_text("""
            fn touch(a:buf, skip:bool)
                modifies a;
                ensures len(old(a)) == len(a);
                ensures len(a)==0 || skip || a[0] == ((old(a)[0]+1) & 255);
            {
                if skip || len(a)==0 { return; }
                arena {
                    let scratch=buf(128);
                    scratch[0]=a[0]+1;
                    a[0]=scratch[0];
                }
            }
            fn main(){
                let a=buf(1048576);
                let b=buf(0);
                touch(b, false);
                for i in 0..64 { touch(a, (i&1)==0); }
                assert(a[0]==32);
            }
        """)
        self.cli("build", "-o", self.exe)
        self.run_native(limited=True)

    def test_mutating_expressions_observe_left_to_right_evaluation(self):
        self.source.write_text("""
            fn put(a: buf, v: i64) -> i64
                requires len(a)==2;
                modifies a;
                ensures a[0]==old(a)[0] && a[1]==(v & 255);
                ensures result==1;
            { a[1]=v; return 1; }
            fn observe(a: buf, before: i64, i: i64) -> bool
                requires len(a)==2 && i==1;
                ensures result==(a[i]==before+1);
            { return a[i]==before+1; }
            fn main() {
                let a=buf(2);
                assert(a[put(a,65)]==65);
                assert(observe(a,a[1],put(a,66)));
                a[0]=put(a,67);
                assert(a[0]==1 && a[1]==67);
                let previous=text(a,2);
                let next=text(a,put(a,68)+1);
                assert(previous[1]==67 && next[1]==68);
                a[put(a,69)]=a[1]+1;
                assert(a[1]==70);
            }
        """)
        for flags in ([], ["--erase-contracts"]):
            self.cli("verify", "-o", self.exe, *flags)
            self.run_native()
        self.source.write_text(self.source.read_text().replace("next[1]==68", "next[1]==67"))
        self.assertIn("cannot prove assertion", self.cli("verify", status=1))

    def test_conditional_calls_keep_writes_on_the_taken_path_only(self):
        self.source.write_text("""
            fn bump(x:vec) -> bool
                requires len(x)==1;
                modifies x;
                ensures x[0]==old(x)[0]+1 && result;
            { x[0]=x[0]+1; return true; }
            fn check(flag:bool) {
                let x=vec(1);
                let first=flag && bump(x);
                assert(first==flag);
                if flag { assert(x[0]==1); } else { assert(x[0]==0); }
                assert(flag || bump(x));
                assert(x[0]==1);
                while !bump(x) { assert(false); }
                assert(x[0]==2);
            }
            fn main(){check(true); check(false);}
        """)
        for flags in ([], ["--erase-contracts"]):
            self.cli("verify", "-o", self.exe, *flags)
            self.run_native()
        self.source.write_text(self.source.read_text().replace("x[0]==2", "x[0]==1"))
        self.assertIn("cannot prove assertion", self.cli("verify", status=1))

    def test_nested_call_write_sets_and_condition_progress(self):
        source = """
            fn reset(x:vec) -> bool
                requires len(x)==1;
                modifies x;
                ensures x[0]==1 && result;
            { x[0]=1; return true; }
            fn main() {
                let x=vec(1);
                BODY
            }
        """
        for body in (
            "for i in 0..2 { let changed = !reset(x); } assert(x[0]==0);",
            "for i in 0..2 { if reset(x) { continue; } } assert(x[0]==0);",
            "for i in 0..2 { assert(reset(x)); } assert(x[0]==0);",
            "while reset(x) { break; } assert(x[0]==0);",
        ):
            with self.subTest(body=body):
                self.source.write_text(source.replace("BODY", body))
                self.assertIn("cannot prove assertion", self.cli("verify", status=1))
                self.cli("build", "-o", self.exe)
                self.run_native("assertion failed")
        # An arbitrary number of decreases inside the body cannot prove
        # termination if the guard resets the measure at every iteration.
        self.source.write_text(source.replace(
            "BODY", "while reset(x) decreases x[0]; { x[0]=0; }"))
        self.assertIn("strict decrease across loop condition", self.cli("verify", "--total", status=1))

    def test_repeated_argument_is_still_an_alias_after_nested_modification(self):
        self.source.write_text("""
            fn update(a:buf) -> i64
                requires len(a)>0;
                modifies a;
                ensures result==1;
            { a[0]=1; return 1; }
            fn write(a:buf, b:buf, k:i64)
                requires len(a)>0;
                modifies a;
            { a[0]=k; }
            fn main() { let b=buf(1); write(b,b,update(b)); }
        """)
        self.assertIn("aliased writable argument", self.cli("verify", status=1))
        self.cli("build", "-o", self.exe)
        self.run_native("precondition failed")

    def test_stack_round_trip_preserves_the_active_prefix(self):
        original = (ROOT / "examples/proofs/stack.gd").read_text()
        self.source.write_text(original)
        for flags in ([], ["--erase-contracts"]):
            self.cli("verify", "-o", self.exe, *flags)
            self.run_native()
        # This change preserves the size and last element but corrupts history.
        self.source.write_text(original.replace("s.data[n] = value;",
                                                 "s.data[0] = 0; s.data[n] = value;"))
        self.assertIn("cannot prove postcondition", self.cli("verify", status=1))
        self.cli("build", "-o", self.exe)
        self.run_native("postcondition failed")

    def test_record_fields_snapshots_and_forwarding_a_single_field(self):
        self.source.write_text("""
            struct Row { id:i64, a:buf, name:str, b:vec32, c:vec, flag:bool }
            fn advance(n:vec32)
                requires len(n)>0;
                modifies n;
                ensures n[0]==((old(n)[0]-1)&4294967295);
            { n[0]=n[0]-1; }
            fn update(row:Row) -> i64
                requires len(row.a)==1 && len(row.b)==1 && len(row.c)==1;
                modifies row;
                ensures row.a[0]==((old(row).a[0]+1)&255);
                ensures row.b[0]==((old(row).b[0]-1)&4294967295);
                ensures row.c[0]==old(row).c[0]+2 && result==old(row).c[0];
                ensures row.name==old(row).name && row.id==old(row).id && row.flag==old(row).flag;
            {
                row.a[0]=row.a[0]+1;
                advance(row.b);
                let before=row.c[0];
                row.c[0]=before+2;
                return before;
            }
            fn main(){
                let r=Row(11,buf(1),"text",vec32(1),vec(1),true);
                assert(update(r)==0);
                assert(update(r)==2);
                assert(r.a[0]==2 && r.b[0]==4294967294 && r.c[0]==4);
                assert(r.name=="text" && r.id==11 && r.flag);
            }
        """)
        for flags in ([], ["--erase-contracts"]):
            self.cli("verify", "-o", self.exe, *flags)
            self.run_native()

    def test_overlaps_with_a_field_are_not_separate_arguments(self):
        decl = """
            struct Pair { a:vec, b:vec }
            fn take(p:Pair, v:vec) modifies p; {}
            fn change(v:vec, p:Pair) modifies v; {}
            fn pair(x:Pair, y:Pair) modifies x; {}
        """
        for code, reason in [
            ("let a=vec(1); take(Pair(a,a),vec(1));", "fresh, unnamed"),
            ("let p=Pair(vec(1),vec(1)); take(p,p.a);", "aliased writable argument"),
            ("let p=Pair(vec(1),vec(1)); change(p.b,p);", "aliased writable argument"),
            ("let p=Pair(vec(1),vec(1)); pair(p,p);", "aliased writable argument"),
        ]:
            with self.subTest(code=code):
                self.source.write_text(decl + "fn main() { " + code + " }")
                self.assertIn(reason, self.cli("verify", status=1))
                self.cli("build", "-o", self.exe)
                self.run_native("precondition failed")

    def test_only_fresh_arrays_can_leave_their_frame(self):
        for source, reason in [
            ("fn f(a:buf)->buf {return a;}", "borrowed"),
            ("fn f(a:buf)->buf modifies a; {return a;}", "borrowed"),
            ("fn f(r:R)->vec modifies r; {return r.items;}", "borrowed"),
            ("fn f(r:R)->R modifies r; {return r;}", "borrowed"),
            ("fn f(x:vec)->R {return R(x);}", "fresh, unnamed"),
            ("fn f(r:R)->vec modifies r; {let a=r.items; return a;}", "borrowed"),
            ("fn f(){var r=R(vec(1));r=R(vec(2));}", "unsupported sequence rebinding"),
        ]:
            with self.subTest(source=source):
                self.source.write_text("struct R {items:vec} " + source)
                self.assertIn(reason, self.cli("verify", status=1))

    def test_immutable_aliases_share_updates_across_scopes_and_old_snapshots(self):
        self.source.write_text("""
            struct R { a: vec, b: vec }
            fn add(x:vec)->i64
                requires len(x)>0;
                modifies x;
                ensures x[0]==old(x)[0]+1 && result==old(x)[0];
            { x[0]=x[0]+1; return x[0]-1; }
            fn observe(x:vec, before:i64)
                requires len(x)>0 && x[0]==before+1;
            {}
            fn work(r:R, inc:bool)
                requires len(r.a)>0 && len(r.b)>0;
                modifies r;
                ensures r.a[0]==old(r).a[0]+(if inc {2} else {1});
                ensures r.b[0]==old(r).b[0]+1;
            {
                let owner=r;
                let a=owner.a;
                let again=a;
                let initial=again[0];
                if inc { let b=owner.a; b[0]=initial+1; }
                arena { let b=owner.b; add(b); }
                observe(again, add(r.a));
                assert(again[0]==initial+(if inc {2} else {1}));
            }
            fn main() {
                let r=R(vec(1),vec(1));
                let alias=r;
                work(alias,true);
                work(r,false);
                assert(r.a[0]==3 && alias.b[0]==2);
            }
        """)
        proof = self.root / "trace"
        self.cli("verify", "-o", self.exe, "--erase-contracts", "--emit-smt", proof)
        self.run_native()
        subprocess.run([CLI, "replay", proof, "--source", self.source, "--binary", self.exe],
                       capture_output=True, check=True, timeout=30)

    def test_scan_bound_survives_read_only_and_writable_field_aliases(self):
        self.source.write_text("""
            struct Row { items:vec }
            fn copy(source:Row,dst:Row)
                requires len(source.items)==len(dst.items);
                modifies dst;
            {
                let data=source.items;
                let out=dst.items;
                var i=0;
                while i<len(data) decreases len(data)-i; {
                    out[i]=data[i];
                    i=i+1;
                }
                i=0;
                while i<len(out) decreases len(dst.items)-i; {
                    dst.items[i]=out[i]+1;
                    i=i+1;
                }
            }
            fn main(){
                let a=Row(vec(3));
                let b=Row(vec(3));
                copy(a,b);
            }
        """)
        self.cli("verify", "--total", "-o", self.exe)
        self.run_native()

    def test_counterexample_labels_the_alias_at_the_read(self):
        self.source.write_text("""
            struct Row { items:vec }
            fn wrong(r:Row) requires len(r.items)>0; {
                let data=r.items;
                assert(data[0]==0);
            }
        """)
        self.assertRegex(self.cli("verify", status=1), r"data@5:\d+\[0\]=-?[1-9]")

    def test_alias_inside_a_loop_invalidates_the_owner_before_induction(self):
        code = """
            struct Box { a:vec }
            fn main(){
                let x=Box(vec(1));
                let first=x.a;
                for i in 0..5
                    invariant first[0]==i;
                {
                    let owner=x;
                    let data=owner.a;
                    data[0]=data[0]+1;
                }
                assert(x.a[0]==5);
            }
        """
        self.source.write_text(code)
        self.cli("verify", "-o", self.exe)
        self.run_native()
        self.source.write_text(code.replace("invariant first[0]==i;", "").replace("x.a[0]==5", "x.a[0]==0"))
        self.assertIn("cannot prove assertion", self.cli("verify", status=1))
        self.cli("build", "-o", self.exe)
        self.run_native("assertion failed")

    def test_local_aliases_cannot_hide_overlap_or_rebinding(self):
        decl = """
            struct R { a:vec, b:vec }
            fn observe(r:R,a:vec) modifies a; {}
            fn main(){var r=R(vec(1), vec(1)); let other=r; let a=other.a;
        """
        for code, reason in [
            ("observe(r,a);", "aliased writable argument"),
            ("observe(other,r.a);", "aliased writable argument"),
            ("r=R(vec(2), vec(2));", "unsupported sequence rebinding"),
            ("let fresh=R(a,vec(1));", "fresh, unnamed"),
            ("let x=if true { a } else { vec(0) };", "conditional alias"),
        ]:
            with self.subTest(code=code):
                self.source.write_text(decl + code + "}")
                self.assertIn(reason, self.cli("verify", status=1))

    def test_changed_field_in_nested_loop_is_not_assumed_unchanged(self):
        self.source.write_text("""
            struct R { items:vec }
            fn set(a:vec) requires len(a)>0; modifies a; { a[0]=3; }
            fn main() {
                let r=R(vec(1));
                for i in 0..2 { set(r.items); }
                assert(r.items[0]==0);
            }
        """)
        self.assertIn("cannot prove assertion", self.cli("verify", status=1))
        self.cli("build", "-o", self.exe)
        self.run_native("assertion failed")

    def test_old_and_modifies_are_lexically_restricted(self):
        for source, error in (
            ("fn f(a:i64) modifies a; {}", "buf, vec32, vec or vecf parameter"),
            ("fn f(a:buf) modifies a; modifies a; {}", "duplicate modifies"),
            ("fn f(a:buf) modifies a; requires len(old(a))>0; {}", "only valid in ensures"),
            ("fn f(a:buf) ensures len(old(a))>0; {}", "declared by modifies"),
            ("fn f(a:buf,b:buf) modifies a; ensures len(old(b))>0; {}", "declared by modifies"),
            ("fn f(a:buf) modifies a; {let b=old(a);}", "only valid in ensures"),
            ("fn f(a:buf) modifies a; ensures len(old(a,a))>0; {}", "wrong number"),
            ("var g:vec=vec(1); fn f() modifies g; {}", "buf, vec32, vec or vecf parameter"),
        ):
            with self.subTest(source=source):
                self.source.write_text(source + " fn main(){}")
                self.assertIn(error, self.cli("check", status=1))
