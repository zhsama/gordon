"""Execute the self-hosted AArch64 emitter with a real assembler and Linux runner."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CC = Path(os.environ.get("GORDONC", ROOT / "bin/gordonc")).resolve()
ZIG = shutil.which(os.environ.get("GORDON_ZIG", "zig"))
QEMU = shutil.which("qemu-aarch64") or shutil.which("qemu-aarch64-static")


@unittest.skipUnless(CC.is_file() and ZIG and QEMU, "requires gordonc, Zig and qemu-aarch64")
class Arm64(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="gordon arm64 ")
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name)
        self.asm = self.work / "program.s"
        self.exe = self.work / "program"

    def build(self, *sources):
        subprocess.run([CC, "--emit-arm64", *sources, "-o", self.asm], check=True, timeout=60)
        subprocess.run([ZIG, "cc", "-target", "aarch64-linux-musl", "-O2", self.asm,
                        ROOT / "runtime/llvm.c", "-lm", "-o", self.exe], check=True, timeout=300)

    def compare(self, source, cases):
        path = self.work / "source.gd"
        path.write_text(source)
        self.build(path)
        native = self.work / "x86"
        subprocess.run([CC, path, "-o", native], check=True, timeout=30)
        for arg, status in cases:
            with self.subTest(arg=arg):
                ref = subprocess.run([native, arg], capture_output=True, timeout=10)
                self.assertEqual(ref.returncode, status, ref.stderr)
                got = subprocess.run([QEMU, self.exe, arg], capture_output=True, timeout=30)
                self.assertEqual((got.returncode, got.stdout, got.stderr),
                                 (status, ref.stdout, ref.stderr))

    def test_stack_arguments_and_tail_rebinding(self):
        self.compare("""
            var counter: i64 = 0;
            fn next() -> i64 { counter = counter + 1; return counter; }
            fn rotate(n:i64, a:i64,b:i64,c:i64,d:i64,e:i64,f:i64,g:i64,h:i64,i:i64,j:i64,k:i64)
                -> i64 requires n >= 0; decreases n;
            {
                if n > 0 { return rotate(n-1,b,c,d,e,f,g,h,i,j,k,a); }
                return a + (b<<4) + (c<<8) + (d<<12) + (e<<16) + (f<<20)
                         + (g<<24) + (h<<28) + (i<<32) + (j<<36) + (k<<40);
            }
            fn mixed(a:f64,b:i64,c:i64,d:i64,e:i64,f:i64,g:i64,h:f64,i:f64,j:i64,k:i64,l:f64)
                -> f64
            {
                let keep = sqrt(a) + h;
                println(b+c+d+e+f+g+j+k);
                return keep * i - l;
            }
            fn main() {
                println(rotate(parse_int(arg(1)),next(),next(),next(),next(),next(),next(),
                               next(),next(),next(),next(),next()));
                println(mixed(2.0,1,2,3,4,5,6,0.25,to_f64(next()),next(),next(),0.75));
            }
        """, [("0", 0), ("1000000", 0)])

    def test_snapshot_and_arena_exits(self):
        self.compare("""
            struct State { a:vec32, b:vec32, prior:i64 }
            fn update(s:State, limit:i64) -> i64
                modifies s;
                ensures result == fold_left(j in 0..len(s.a), z=0, z+s.a[j]);
                ensures old(s).prior == s.prior;
                ensures forall(j in 0..len(s.a), old(s).a[j] == 0 && s.b[j] == old(s).b[j]);
            {
                var sum = 0;
                for i in 0..len(s.a) {
                    let scratch = buf(len(s.a));
                    arena {
                        scratch[i] = i + 1;
                        arena {
                            if i == limit { return sum; }
                            if i == 7 { break; }
                            if i % 2 == 0 { continue; }
                            s.a[i] = scratch[i] + s.prior;
                            sum = sum + s.a[i];
                        }
                    }
                }
                return sum;
            }
            fn main() {
                let n = parse_int(arg(1));
                let a = vec32(10);
                println(update(State(a, if n < 0 { a } else { vec32(10) }, 3), n));
                println(count_if(j in 0..len(a), exists(k in 0..j, a[k] > 0)));
            }
        """, [("5", 0), ("9", 0), ("-1", 101)])

    def test_checked_operations_and_hidden_ninth_argument(self):
        self.compare("""
            fn descend(n:i64,a:i64,b:i64,c:i64,d:i64,e:i64,f:i64,g:i64) -> i64
                decreases n;
                ensures result == 0;
            {
                if n == 0 { return 0; }
                return descend(n,b,c,d,e,f,g,a);
            }
            fn probe(x:i64, y:i64, z:f64) {
                println(mul_fits(x,y));
                println(f64_bits(-z));
                println(f64_bits(z + 1.0));
                println(z < 0.0 || z >= 0.0);
                println(checked_mul(x,y));
                println(to_i64(z));
            }
            fn main() {
                let n = parse_int(arg(1));
                if n == 1 { descend(n,1,2,3,4,5,6,7); }
                if n == 2 { probe(-9223372036854775808,-1,-0.0); }
                if n == 3 { probe(2,3,f64_from_bits(0xfff0000000000012)); }
                probe(-9223372036854775808,1,f64_from_bits(0xc3e0000000000000));
            }
        """, [("0", 0), ("1", 101), ("2", 101), ("3", 101)])

    def test_self_compilation(self):
        sources = [*sorted((ROOT / "compiler").glob("*.gd")), ROOT / "build/runtime.gd"]
        self.build(*sources)
        rebuilt = self.work / "rebuilt.s"
        subprocess.run([QEMU, self.exe, "--emit-arm64", *sources, "-o", rebuilt],
                       check=True, timeout=120)
        self.assertTrue(self.asm.read_bytes() == rebuilt.read_bytes(), "assembly differs")
        x86 = self.work / "native"
        cross = self.work / "cross"
        subprocess.run([CC, *sources, "-o", x86], check=True, timeout=60)
        subprocess.run([QEMU, self.exe, *sources, "-o", cross], check=True, timeout=120)
        self.assertTrue(x86.read_bytes() == cross.read_bytes(), "x86 ELF differs")
