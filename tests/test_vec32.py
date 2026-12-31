"""Exercise narrow storage across code generation, contracts and SMT arrays."""

from pathlib import Path
import resource
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/gordon"
CC = ROOT / "bin/gordonc"


def limit_address_space():
    resource.setrlimit(resource.RLIMIT_AS, (8 << 20, 8 << 20))


class PackedIntegers(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="gordon vec32 ")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "data.gd"
        self.exe = self.root / "program"

    def programs(self, text):
        self.source.write_text(text)
        for flags in ([], ["--scalar"]):
            subprocess.run([CC, self.source, "-o", self.exe, *flags], check=True, timeout=5)
            yield self.exe

    def test_indexed_stores_survive_rebinding_and_do_not_touch_neighbors(self):
        code = """
            var data:vec32=vec32(4);
            fn redirect() -> i64 { data=vec32(1); return 0x1234567880000000; }
            fn expensive() -> i64 { print("unexpected"); return 9; }
            fn main(){
                let prior=data;
                data[0]=-1;
                data[2]=0xfedcba9876543210;
                data[1]=redirect();
                println(prior[0]);
                println(prior[1]);
                println(prior[2]);
                println(prior[3]);
                println(data[0]);
                if argc()>1 {data[parse_int(arg(1))]=expensive();}
            }
        """
        for exe in self.programs(code):
            for args in ([], ["-1"], ["1"]):
                result = subprocess.run([exe, *args], capture_output=True, timeout=3)
                self.assertEqual(result.stdout, b"4294967295\n2147483648\n1985229328\n0\n0\n")
                self.assertEqual(result.returncode, 101 if args else 0)
                if args:
                    self.assertIn(b"index out of bounds", result.stderr)

    def test_computed_store_addresses_survive_nested_reads_and_fallbacks(self):
        code = """
            var state:i64 = 0;
            fn mark(i:i64) -> i64 { state = state + 1; println(state); return i; }
            fn copy(dst:vec32, src:vec, offsets:buf, i:i64, j:i64) {
                dst[mark(i) + 1] = ((src[offsets[j + 1] >> 1] * 3 + state) << 65) >> -63;
                println(dst[1]);
                dst[i + 2] = src[(mark(j) + 1) >> 1] + state;
                println(dst[2]);
                println(mark(100) - ((dst[i + 2] ^ state) * 7));
            }
            fn main() {
                let dst = vec32(3);
                let src = vec(2);
                src[0] = 4294967299;
                src[1] = 9223372036854775806;
                let offsets = buf(3);
                offsets[1] = 3;
                offsets[2] = 4;
                copy(dst, src, offsets, parse_int(arg(1)), parse_int(arg(2)));
            }
        """
        for exe in self.programs(code):
            for i, j in ((0, 0), (-2, 0), (1, 0), (2, 0), (0, -2), (0, 1), (0, 2)):
                with self.subTest(i=i, j=j):
                    result = subprocess.run([exe, str(i), str(j)], capture_output=True, timeout=3)
                    if i == j == 0:
                        self.assertEqual((result.returncode, result.stderr), (0, b""))
                        self.assertEqual(result.stdout, b"1\n4294967291\n2\n5\n3\n58\n")
                    else:
                        prefix = b"1\n0\n" if i == 1 else b"1\n"
                        self.assertEqual((result.returncode, result.stdout), (101, prefix))
                        self.assertIn(b"index out of bounds", result.stderr)

    def test_strides_reductions_and_quantified_access_use_the_same_width(self):
        code = """
            fn fill(a:vec32, start:i64, stride:i64, value:i64) {
                var i=start;
                while i<len(a) {a[i]=value; i=i+stride;}
                println(i);
            }
            fn main(){
                let n=parse_int(arg(1));
                let step=parse_int(arg(2));
                let data=vec32(n);
                fill(data, 0, 1, 0x100000001);
                fill(data, 1, step, -256);
                var count=0;
                var sum=0;
                for i in 0..len(data) {
                    let word=data[i];
                    if word == 1 { count=count+1; }
                }
                for i in 0..n { sum=sum+data[i]; }
                println(count); println(sum);
                assert(forall(j in 0..n, data[j]!=0));
                assert(!exists(j in 0..n, data[j]==255));
            }
        """
        for exe in self.programs(code):
            for n in (0, 1, 9, 64, 257, 4095):
                for step in (1, 2, 13, 257):
                    marks = len(range(1, n, step))
                    values = subprocess.check_output([exe, str(n), str(step)], timeout=3)
                    self.assertEqual(list(map(int, values.split())),
                                     [n, 1 + marks * step, n - marks, n - marks + marks * (2**32 - 256)])

    def test_footprint_and_zeroing_when_reusing_an_arena(self):
        code = """
            fn main(){
                for i in 0..10 {
                    arena {
                        let a=vec32(1200000);
                        assert(a[1199999]==0 && a[0]==0);
                        a[0]=i+1;
                        a[1199999]=-1;
                        assert(a[1199999]==0xffffffff);
                    }
                }
            }
        """
        for exe in self.programs(code):
            subprocess.run([exe], preexec_fn=limit_address_space, check=True, timeout=3)

    def test_too_large_or_incompatible_storage_is_rejected(self):
        for program in (
            "var a:vec32=vec32(2305843009213693952); fn main(){}",
            "fn main(){let a:vec=vec32(1);}",
            "fn main(){let a=vec32(1); println(text(a,1));}",
            "fn f()->vec32{arena{return vec32(1);}} fn main(){}",
        ):
            self.source.write_text(program)
            result = subprocess.run([CC, "--check", self.source], capture_output=True, timeout=3)
            self.assertEqual(result.returncode, 1, program)
            self.assertIn(b"error:", result.stderr)
        for exe in self.programs("fn main(){let a=vec32(parse_int(arg(1))); println(len(a));}"):
            for n in (-1, (2**63 - 4136) // 4 + 1, 2**61, 2**62):
                result = subprocess.run([exe, str(n)], capture_output=True, timeout=3)
                self.assertEqual(result.returncode, 101, n)
                self.assertIn(b"invalid allocation size", result.stderr)

    def test_writable_snapshot_replay_and_false_full_width_claim(self):
        source = """
            fn set(a:vec32,i:i64,x:i64)
                requires 0<=i && i<len(a);
                modifies a;
                ensures a[i]==(x & 0xffffffff);
                ensures forall(k in 0..len(a), k==i||a[k]==old(a)[k]);
            {a[i]=x;}
            fn main() {
                let a=vec32(4);
                set(a,2,-1);
                set(a,1,0x1f004cafe);
                assert(a[0]==0 && a[1]==0xf004cafe && a[2]==0xffffffff && a[3]==0);
            }
        """
        for exe in self.programs(source):
            subprocess.run([exe], check=True, timeout=3)
        trace = self.root / "trace"
        subprocess.run([CLI, "verify", self.source, "-o", self.exe, "--emit-smt", trace,
                        "--erase-contracts"], check=True, capture_output=True, timeout=15)
        subprocess.run([CLI, "replay", trace, "--binary", self.exe],
                       check=True, capture_output=True, timeout=15)
        subprocess.run([self.exe], check=True, timeout=3)
        self.source.write_text(source.replace("(x & 0xffffffff)", "x"))
        result = subprocess.run([CLI, "verify", self.source, "--function", "set"],
                                capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"cannot prove postcondition", result.stderr)

    def test_compact_vec_aliases_snapshots_strides_copies_and_sums_agree(self):
        code = """
            fn change(a:vec) modifies a;
                ensures a[1]==old(a)[2] && a[2]==old(a)[1];
            {
                let x=a[1];
                a[1]=a[2];
                a[2]=x;
            }
            fn main(){
                let a=vec(129);
                let alias=a;
                var i=1;
                while i<len(a) { a[i]=0xffffffff; i=i+2; }
                change(alias);
                let b=vec(129);
                for j in 0..len(a) { b[j]=a[j]; }
                var sum=0;
                for j in 0..len(b) { sum=sum+b[j]; }
                println(b[1]); println(b[2]); println(sum);
            }
        """
        for exe in self.programs(code):
            output = subprocess.check_output([exe], timeout=3)
            self.assertEqual(list(map(int, output.split())), [0, 2**32-1, 64*(2**32-1)])

    def test_wide_writes_through_aliases_and_stale_locals_cannot_be_truncated(self):
        for store in ("let y=x; x=x&255; a[0]=y;",
                      "if argc()>1 { x=x&255; } a[0]=x;",
                      "let alias=a; alias[0]=x;"):
            code = "fn main(){let a=vec(2); var x=-4294967297; a[1]=9;" + store + "println(a[0]);}"
            for exe in self.programs(code):
                self.assertEqual(subprocess.check_output([exe], timeout=3), b"-4294967297\n")

    def test_compact_destination_is_checked_before_any_rhs_effects(self):
        code = """
            fn value() -> i64 { print("rhs"); return 1/0; }
            fn main() {
                let a=vec(2);
                a[parse_int(arg(1))]=value() & 65535;
            }
        """
        for exe in self.programs(code):
            for i in ("-1", "0", "2"):
                run = subprocess.run([exe, i], capture_output=True, timeout=3)
                self.assertEqual(run.returncode, 101)
                self.assertEqual(run.stdout, b"rhs" if i == "0" else b"")
                self.assertIn(b"division by zero" if i == "0" else b"index out of bounds", run.stderr)
