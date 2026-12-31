"""Run the RV64GC emitter through Zig's assembler and qemu-riscv64."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CC = Path(os.environ.get("GORDONC", ROOT / "bin/gordonc")).resolve()
ZIG = shutil.which(os.environ.get("GORDON_ZIG", "zig"))
QEMU = shutil.which("qemu-riscv64") or shutil.which("qemu-riscv64-static")
MIN = -(1 << 63)
MAX = (1 << 63) - 1


@unittest.skipUnless(CC.is_file() and ZIG and QEMU, "requires gordonc, Zig and qemu-riscv64")
class Riscv64(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="gordon riscv64 ")
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name)
        self.asm = self.work / "program.s"
        self.exe = self.work / "program"

    def build(self, *sources):
        subprocess.run([CC, "--emit-riscv64", *sources, "-o", self.asm], check=True, timeout=60)
        subprocess.run([ZIG, "cc", "-target", "riscv64-linux-musl", "-O2", self.asm,
                        ROOT / "runtime/llvm.c", "-lm", "-o", self.exe], check=True, timeout=300)

    def compare(self, source, cases):
        path = self.work / "source.gd"
        path.write_text(source)
        self.build(path)
        native = self.work / "native"
        subprocess.run([CC, path, "-o", native], check=True, timeout=60)
        for values, status in cases:
            with self.subTest(values=values):
                args = list(map(str, values))
                ref = subprocess.run([native, *args], capture_output=True, timeout=10)
                self.assertEqual(ref.returncode, status, ref.stderr)
                got = subprocess.run([QEMU, self.exe, *args], capture_output=True, timeout=30)
                self.assertEqual((got.returncode, got.stdout, got.stderr),
                                 (status, ref.stdout, ref.stderr))

    def test_integer_limits_and_checked_results(self):
        self.compare("""
            fn main() {
                let x = parse_int(arg(1));
                let y = parse_int(arg(2));
                println(add_fits(x,y));
                println(sub_fits(x,y));
                println(mul_fits(x,y));
                println(x << y);
                println(x >> y);
                println(x / y);
                println(x % y);
                if arg(3) == "+" { println(checked_add(x,y)); }
                if arg(3) == "-" { println(checked_sub(x,y)); }
                if arg(3) == "*" { println(checked_mul(x,y)); }
            }
        """, [((MIN, -1, "*"), 101), ((MIN, 1, "*"), 0), ((MAX, 1, "+"), 101),
              ((MIN, -1, "+"), 101), ((-1, MIN, "+"), 101), ((MIN, MIN, "-"), 0),
              ((0, MIN, "-"), 101), ((MIN, 1, "-"), 101), ((-127, 65, "+"), 0),
              ((MAX, -65, "*"), 101), ((0, 0, "-"), 101)])

    def test_float_payload_ordering_and_conversion(self):
        self.compare("""
            fn main() {
                let x = f64_from_bits(parse_int(arg(1)));
                let y = to_f64(parse_int(arg(2)));
                println(f64_bits(-x));
                println(f64_bits(x / y));
                println(f64_bits(sqrt(x)));
                println(x == y);
                println(x != y);
                println(x < y);
                println(x <= y);
                println(x > y);
                println(x >= y);
                println(x * y + y);
                println(to_i64(x));
            }
        """, [((MIN, 0), 0), ((0x7ff0000000000123, 1), 101), ((0x43e0000000000000, 2), 101),
              ((0x43dfffffffffffff, MAX), 0), ((-0x3c20000000000000, MIN), 0),
              ((-0x3c1fffffffffffff, 1), 101), ((-0x4004000000000000, -1), 0)])

    def test_store_target_precedes_rhs(self):
        self.compare("""
            var data: vec32 = vec32(1);
            fn replace() -> i64 {
                println("rhs");
                data = vec32(1);
                return -1;
            }
            fn main() {
                let original = data;
                data[parse_int(arg(1))] = replace();
                println(original[0]);
                println(data[0]);
            }
        """, [((0,), 0), ((-1,), 101), ((1,), 101)])

    def test_snapshot_and_nested_loop_exits(self):
        self.compare("""
            fn count(a:vec, mode:i64) -> i64
                modifies a;
                ensures a[0] == old(a)[0] + result;
            {
                var i = 0;
                while i < 3
                    invariant a[0] == old(a)[0] + i;
                    decreases 3 - i;
                {
                    arena {
                        let b = buf(1);
                        b[0] = 1;
                        arena {
                            if mode == 0 { return i; }
                            if mode == 1 { break; }
                            if mode == 2 { continue; }
                            a[0] = a[0] + b[0];
                            if mode == 3 { return i; }
                            i = i + 1;
                            if mode == 4 { a[0] = 0; }
                            continue;
                        }
                    }
                }
                return i;
            }
            fn main() {
                let a = vec(1);
                a[0] = 7;
                println(count(a, parse_int(arg(1))));
            }
        """, [((0,), 0), ((1,), 0), ((2,), 101), ((3,), 101), ((4,), 101), ((5,), 0)])

    def test_large_frame_and_outgoing_area(self):
        # Both positive and negative displacements exceed 12 signed bits.
        params = ",".join(f"x{i}:i64" for i in range(300))
        args = ",".join("next()" for _ in range(300))
        body = "\n".join(f"h = h * 31 + x{i};" for i in range(300))
        self.compare(f"""
            var counter: i64 = 0;
            fn next() -> i64 {{ counter = counter + 1; return counter; }}
            fn wide({params}) -> i64 {{ var h = 0; {body} return h; }}
            fn main() {{ println(wide({args})); }}
        """, [((), 0)])

    def test_long_branch_and_loop_backedge(self):
        # Place the forward exit and the backedge beyond JAL range even with RVC.
        body = "x = (x ^ 0x1122334455667788) + n;\n" * 36001
        self.compare("""
            fn start(n:i64) -> i64 { println(n); return n; }
            fn main() {
                var n = parse_int(arg(1));
                var x = start(n);
                while n > 0 {
        """ + body + """
                    n = n - 1;
                }
                println(x);
            }
        """, [((0,), 0), ((1,), 0)])

    def test_self_compilation(self):
        sources = [*sorted((ROOT / "compiler").glob("*.gd")), ROOT / "build/runtime.gd"]
        self.build(*sources)
        for options in (["--emit-riscv64"], ["--emit-arm64"], ["--emit-llvm"], []):
            with self.subTest(options=options):
                ref = self.asm
                if options != ["--emit-riscv64"]:
                    ref = self.work / "reference"
                    subprocess.run([CC, *options, *sources, "-o", ref], check=True, timeout=60)
                cross = self.work / "rebuilt"
                subprocess.run([QEMU, self.exe, *options, *sources, "-o", cross],
                               check=True, timeout=120)
                self.assertTrue(ref.read_bytes() == cross.read_bytes(), "compiler output differs")
