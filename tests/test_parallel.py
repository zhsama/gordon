"""Automatic parallelization must preserve serial effects, checks and proofs."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from gordan.targets import HOST, NATIVE


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/gordan"
CC = Path(os.environ.get("GORDANC", ROOT / "bin/gordanc")).resolve()


class ParallelRanges(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="gordan parallel ")))
        self.source = self.root / "work.gd"
        self.out = self.root / "program"

    def invoke(self, *args, status=0, **options):
        result = subprocess.run(args, text=True, capture_output=True, timeout=30, **options)
        self.assertEqual(result.returncode, status, (args, result.stdout, result.stderr))
        return result

    def build(self, *options, loops):
        result = self.invoke(CC, self.source, *options, "--stats", "-o", self.out)
        stats = dict(item.split("=") for item in result.stderr.split())
        self.assertEqual(int(stats["parallel_loops"]), loops, options)
        return stats

    def test_compiler_options_validate_before_writing(self):
        self.source.write_text("fn main() {}\n")
        for args in (("0",), ("65",), ("-1",), ("٢",), ("1x",), ("9"*200,), ("2", "--workers", "3"),
                     ("4", "--debug"), ("4", "--scalar"), ("4", "--dump-ir"), ("4", "--emit-extern-header")):
            with self.subTest(args=args):
                result = subprocess.run([CC, self.source, "--workers", *args, "-o", self.out],
                                        text=True, capture_output=True, timeout=5)
                self.assertIn(result.returncode, (1, 2))
                self.assertIn("--workers", result.stderr)
                self.assertFalse(self.out.exists())

    def test_reject_dependencies_and_invisible_effects_on_all_backends(self):
        self.source.write_text("""
            var state:i64=1;
            fn observe(i:i64)->i64 { state = i; return state; }
            fn main() {
                let a=vec(70000);
                var total=0;
                var other=1;
                var floating=1.0;
                for i in 1..len(a) { a[i]=a[i-1]+1; }
                for i in 0..len(a) { total=total+a[i]; a[i]=total; }
                for i in 0..len(a) { a[i]=total; total=total+a[i]; }
                for i in 0..len(a) { if total==0 { total=total+1; } }
                for i in 0..len(a) { total=total+(total^a[i]); }
                for i in 0..len(a) { total=a[i]-total; }
                for i in 0..len(a) { total=total+a[i]; total=total^i; }
                for i in 0..len(a) { total=total+a[i]; other=other+a[i]; }
                for i in 0..len(a) { floating=floating+to_f64(a[i]); }
                for i in 0..len(a) { a[i]=observe(i); }
                for i in 0..len(a) { a[i]=checked_add(a[i], 1); }
                for i in 0..len(a) { a[i]=a[i]/state; }
                for i in 0..len(a) { if i==2 { break; } a[i]=i; }
                for i in 0..len(a) invariant i>=0; { a[i]=a[i]+1; }
                for i in 0..len(a) { if i==7 { return; } a[i]=i; }
            }
        """)
        for flags in ((), ("--emit-c",), ("--emit-llvm",)):
            with self.subTest(flags=flags):
                self.build(*flags, loops=0)
                serial = self.out.read_bytes()
                self.build(*flags, "--workers", "6", loops=0)
                self.assertEqual(self.out.read_bytes(), serial)

    @unittest.skipUnless(HOST == NATIVE, "requires the direct Linux x86-64 runtime")
    def test_integer_reductions_preserve_initial_values_and_empty_slices(self):
        self.source.write_text("""
            fn fold(a:vec, lo:i64, hi:i64, seed:i64) {
                var x=seed;
                for i in lo..hi { x=i^x; }
                println(x);
                for i in lo..hi { if i>=0 && i<len(a) { a[i]=i*37+seed; x=x+a[i]; } }
                println(x);
                for i in lo..hi {
                    if i>=0 && i<len(a) {
                        if (i&1)==0 { x=x-a[i]; } else { x=a[i]+x; }
                    }
                }
                println(x);
                var product=u64(x);
                for i in lo..hi { if (i&3)!=0 { product=(u64(i)|1u64)*product; } }
                println(i64(product));
                var bits=seed;
                for i in lo..hi { if i==lo+1 { bits=bits&0x55ff0000ffffffff; } }
                println(bits);
                for i in lo..hi { if i==hi-2 { bits=0x2004000000000001|bits; } }
                println(bits);
            }
            fn main() {
                let a=vec(65547);
                fold(a, 3, len(a), -17);
                fold(a, -3, 29, 0x7fffffffffffffff);
                fold(a, 7, 7, -1);
                fold(a, 8, -9, 0x123456789abcdef);
            }
        """)
        self.build("--scalar", loops=0)
        reference = self.invoke(self.out).stdout
        for workers in (2, 3, 64):
            stats = self.build("--workers", str(workers), loops=6)
            self.assertEqual(int(stats["parallel_reductions"]), 6)
            self.assertEqual(self.invoke(self.out).stdout, reference)

    @unittest.skipUnless(HOST == NATIVE, "requires the direct Linux x86-64 runtime")
    def test_reductions_keep_vector_prefix_and_constant_time_series(self):
        self.source.write_text("""
            fn count(bytes:buf, n:i64)->i64 {
                var total=19;
                for i in 7..n { if bytes[i]==66 { total=total+1; } }
                return total;
            }
            fn main() {
                let bytes=buf(131083);
                for i in 0..len(bytes) { bytes[i]=i; }
                println(count(bytes,len(bytes)));
                var s=12;
                for i in -9223372036854775808..9223372036854775807 { s=s+1; }
                println(s);
            }
        """)
        stats = self.build("--workers", "5", loops=2)
        self.assertGreaterEqual(int(stats["vector_loops"]), 1)
        self.assertEqual(int(stats["series"]), 1)
        self.assertEqual(self.invoke(self.out).stdout, "531\n11\n")

    @unittest.skipUnless(HOST == NATIVE, "requires the direct Linux x86-64 runtime")
    def test_nested_work_repeated_aliases_and_private_spills(self):
        self.source.write_text("""
            fn apply(a:vec,b:vec,c:vec32,lo:i64,hi:i64,p:i64,q:i64,r:i64,s:i64,t:i64)->i64 {
                for i in lo..hi {
                    var x = b[i] + i*p;
                    for j in 0..7 {
                        x = x*q + j + r;
                    }
                    a[i]=x;
                    c[i]=a[i]+b[i]+s;
                    a[i]=b[i] + c[i]*t;
                }
                return lo+hi+p+q+r+s+t;
            }
            fn main() {
                let a=vec(8197);
                let c=vec32(len(a));
                var pass=0;
                while pass<5 {
                    let kept=apply(a,a,c,3,len(a)-1,17,3,31,7,5);
                    assert(kept==8262);
                    pass=pass+1;
                }
                for i in 0..len(a) { println(a[i]); }
            }
        """)
        expected = [0] * 8197
        for _ in range(5):
            for i in range(3, 8196):
                x = expected[i] + 17*i
                for j in range(7):
                    x = x * 3 + j + 31
                x += ((x + x + 7) & 0xffffffff) * 5
                expected[i] = (x + (1 << 63)) % (1 << 64) - (1 << 63)
        for workers in (1, 3, 11):
            with self.subTest(workers=workers):
                self.build("--workers", str(workers), loops=int(workers != 1))
                self.assertEqual(list(map(int, self.invoke(self.out).stdout.splitlines())), expected)

    @unittest.skipUnless(HOST == NATIVE, "requires the direct Linux x86-64 runtime")
    def test_unproven_endpoints_preserve_conditional_access_and_traps(self):
        self.source.write_text("""
            fn fill(a:vec,lo:i64,hi:i64,guarded:bool) {
                for i in lo..hi {
                    if !guarded || (i>=0 && i<len(a)) { a[i]=i+3; }
                }
            }
            fn main() {
                let a=vec(65539);
                fill(a,parse_int(arg(1)),parse_int(arg(2)),arg(3)=="guard");
                println(a[0]+a[65538]);
            }
        """)
        self.build("--workers", "4", loops=1)
        for lo, hi, total in ((-2, 65540, 65544), (0, 65539, 65544), (1, 65539, 65541),
                              (0, 0, 0), (-3, -1, 0), (2**63-1, -2**63, 0)):
            result = self.invoke(self.out, str(lo), str(hi), "guard")
            self.assertEqual(int(result.stdout), total, (lo, hi))
        for lo, hi in ((-1, 65539), (0, 65540), (-2**63, 2**63-1)):
            result = self.invoke(self.out, str(lo), str(hi), "trap", status=101)
            self.assertIn("index out of bounds", result.stderr)
            self.assertEqual(result.stdout, "")

    @unittest.skipUnless(HOST == NATIVE, "requires the direct Linux x86-64 runtime")
    def test_simd_tail_alias_and_low_memory_fallback(self):
        import resource

        def limit_memory():
            # The data fits, but the auxiliary stacks cannot fit.
            resource.setrlimit(resource.RLIMIT_AS, (4 << 20, 4 << 20))

        self.source.write_text("""
            fn scale(a:vec32,b:vec32) {
                for i in 7..len(a) { a[i]=b[i]*3+i; b[i]=a[i]+5; }
            }
            fn main() {
                let a=vec32(524301);
                scale(a,a);
                for i in 7..len(a) { assert(a[i]==i+5); }
                assert(a[6]==0);
                var sum=73;
                for i in 7..len(a) { sum=sum+a[i]; }
                println(sum);
            }
        """)
        for flags in ((), ("--avx2",), ("--sse2",)):
            stats = self.build("--workers", "64", *flags, loops=2)
            self.assertEqual(int(stats["parallel_reductions"]), 1)
            if not flags:
                self.assertEqual(int(stats["lane_loops"]), 1)
            expected = 73 + sum(range(12, 524306))
            self.assertEqual(int(self.invoke(self.out).stdout), expected)
            self.assertEqual(int(self.invoke(self.out, preexec_fn=limit_memory).stdout), expected)

    @unittest.skipUnless(HOST == NATIVE, "requires the direct Linux x86-64 runtime")
    def test_replay_rebuilds_the_worker_choice_and_validates_the_manifest(self):
        source = ROOT / "examples/proofs/parallel.gd"
        trace = self.root / "trace"
        self.invoke(CLI, "verify", source, "--total", "-o", self.out, "--workers", "3", "-j", "2",
                    "--erase-contracts", "--emit-smt", trace)
        self.invoke(self.out)
        replay = (CLI, "replay", trace, "--source", source, "--binary", self.out)
        self.assertIn("rebuilt executable SHA-256 matched", self.invoke(*replay).stdout)
        path = trace / "report.json"
        data = json.loads(path.read_bytes())
        self.assertEqual(data["workers"], 3)
        for value in (True, 0, 65, "3", None, 4):
            data["workers"] = value
            path.write_text(json.dumps(data) + "\n")
            (trace / "report.sha256").write_text(hashlib.sha256(path.read_bytes()).hexdigest() + "\n")
            message = "rebuilt executable SHA-256 mismatch" if value == 4 else "invalid workers"
            self.assertIn(message, self.invoke(*replay, status=1).stderr)

    def test_invalid_verified_build_is_not_published(self):
        self.source.write_text("fn main(){ assert(false); }\n")
        self.out.write_bytes(b"previous")
        for flags in ((), ("-o", self.out, "--workers", "2")):
            result = self.invoke(CLI, "verify", self.source, *flags, "--workers", "4", status=2)
            self.assertIn("--workers", result.stderr)
        result = self.invoke(CLI, "verify", self.source, "--workers", "4", "-o", self.out, status=1)
        self.assertIn("cannot prove", result.stderr)
        self.assertEqual(self.out.read_bytes(), b"previous")
