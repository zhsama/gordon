"""Exercise the bootstrap path without requiring a native Gordan compiler."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BOOTSTRAP = Path(__file__).resolve().parents[1] / "bootstrap"


class SeedTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def translate(self, *sources):
        paths = []
        for i, source in enumerate(sources):
            path = self.root / f"part{i}.gd"
            path.write_text(source, encoding="utf-8")
            paths.append(path)
        return subprocess.run([sys.executable, BOOTSTRAP / "seed.py", *paths],
                              cwd=self.root, capture_output=True)

    def build(self, *sources):
        result = self.translate(*sources)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        if len(sources) > 1:
            self.assertEqual(result.stdout, self.translate(*reversed(sources)).stdout)
        exe = self.root / "stage0"
        cc = subprocess.run(["gcc", "-std=gnu11", "-O1", "-Wall", "-Wextra", "-Werror",
                             "-ffp-contract=off", "-fno-fast-math", "-I", BOOTSTRAP, "-x", "c", "-", "-o", exe, "-lm"],
                            input=result.stdout, capture_output=True)
        self.assertEqual(cc.returncode, 0, cc.stderr.decode())
        return exe

    def test_embedded_runtime_and_forward_references(self):
        image = bytes(range(256)) * 48
        literal = "".join(f"\\x{b:02x}" for b in image)
        exe = self.build(r'''
            var binary: buf = buf(CAPACITY);
            var offsets: vec = vec(COUNT);
            const IMAGE: str = RT_IMAGE;
            fn main() -> i64 {
                assert(argc() == 2 && len(arg(0)) > 0);
                emit(IMAGE,);
                let copy = text(binary, offsets[1]);
                binary[0] = 0xff;
                assert(copy == RT_IMAGE);
                let path = arg(1);
                write_file(path, concat(copy, "extra"));
                write_exe(path, copy);
                write_exe(path, read_file(path));
                write_exe(arg(0), copy);
                print(read_stdin());
                eprintln(len(copy));
                return 7;
            }
        ''', r'''
            const CAPACITY: i64 = SIZE;
            const COUNT: i64 = 2;
            fn emit(s: str,) {
                var i: i64 = 0;
                while i < len(s) {
                    // All offsets start at zero.
                    if s[i] == '\0' {
                        i = i + 1;
                        continue;
                    } else if i >= len(binary) {
                        break;
                    } else {
                        binary[i] = s[i] + 256;
                    }
                    i = i + 1;
                }
                offsets[1] = offsets[0] + i;
            }
        ''', f'const RT_IMAGE: str = "{literal}"; const SIZE: i64 = {len(image)};')
        output = self.root / "output"
        result = subprocess.run([exe, output], input=image, capture_output=True, umask=0o027)
        self.assertEqual(result.returncode, 7, result.stderr)
        self.assertEqual(result.stdout, image)
        self.assertEqual(result.stderr, b"12288\n")
        self.assertEqual(output.read_bytes(), image)
        self.assertEqual(exe.read_bytes(), image)
        self.assertEqual(output.stat().st_mode & 0o777, 0o750)

    def test_conditional_values_are_lazy_and_keep_their_type(self):
        exe = self.build('''
            var count: i64 = 0;
            fn next() -> i64 { count = count + 1; return count; }
            fn main() {
                let s = if next() == 1 { "yes" } else { arg(99) };
                println(s);
                println(if next() == 1 { next() } else if next() == 3 { next() } else { 1/0 });
                println(if false { next() == 4 } else { count == 4 });
                let a = vec(1);
                let v = if count == 4 { a } else { vec(0) };
                v[0] = 9;
                println(a[0]);
            }
        ''')
        self.assertEqual(subprocess.check_output([exe]), b"yes\n4\ntrue\n9\n")

    def test_evaluation_order_and_aliases(self):
        exe = self.build('''
            var counter: i64 = 0;
            var slots: vec = vec(8);
            fn main() {
                assert(counter + next() == 1);
                assert(next() - next() == -1);
                show(counter, next(), next(), next(), next(), counter);
                assert(false && next() > 0 || true);
                assert(true || next() > 0);
                assert(counter == 7);
                counter = 0;
                let old = slots;
                target()[next()] = replace();
                assert(old[2] == 3 && slots[2] == 0);
                let x = slots[2] + replace();
                assert(x == 4);
                while next() < 9 {
                    if counter == 6 { continue; }
                    if counter == 7 { break; }
                    println(counter);
                }
                println(counter);
                return;
            }
            fn next() -> i64 {
                counter = counter + 1;
                return counter;
            }
            fn target() -> vec {
                next();
                return slots;
            }
            fn replace() -> i64 {
                slots[2] = -1;
                slots = vec(8);
                return next();
            }
            fn show(a: i64, b: i64, c: i64, d: i64, e: i64, f: i64) {
                print(a); print(b); print(c); print(d); print(e); println(f);
            }
        ''')
        result = subprocess.run([exe], capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b"345677\n5\n7\n")

    def test_arithmetic_and_byte_literals(self):
        exe = self.build(r'''
            const MIN: i64 = -9223372036854775808;
            const MAX: i64 = 0x7fff_ffff_ffff_ffff;
            const CHECK: bool = true;
            fn main() {
                assert(MAX + 1 == MIN && MIN - 1 == MAX && -MIN == MIN);
                assert(MIN / -1 == MIN && MIN % -1 == 0);
                assert(-7 / 3 == -2 && -7 % 3 == -1);
                assert(-1 << -1 == MIN && MIN >> 127 == -1);
                assert(~0 == 0xffff_ffff_ffff_ffff && MIN * 2 == 0);
                assert((1 | 3 ^ 6 & 2) == 1 && 3 + 4 * 2 << 1 == 22);
                assert(parse_int(str_int(MIN)) == MIN && parse_int(str_int(MAX)) == MAX);
                let s = "水\x00a\xff\"\\\r\n\t";
                assert(len(s) == 11 && slice(s, 3, 6) == "\0a\xff");
                assert('\'' == 39 && '\\' == 92 && '\xff' == 255);
                var c = s[3];
                c = -1;
                eprint(c);
                eprintln(!CHECK);
                println(CHECK && (s != "水" || false));
                print(s);
            }
        ''')
        result = subprocess.run([exe], capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, b"-1false\n")
        self.assertEqual(result.stdout, "true\n水".encode() + b'\x00a\xff"\\\r\n\t')

    def test_traps(self):
        exe = self.build('''
            fn main() {
                let mode = arg(1);
                if mode == "div" { print(1 / 0); }
                if mode == "mod" { print(1 % 0); }
                if mode == "index" { vec(1)[-1] = 2; }
                if mode == "text" { print(text(buf(0), 1)); }
                if mode == "slice" { print(slice("abc", 2, 1)); }
                if mode == "size" { vec(0x4000000000000000); }
                if mode == "arg" { print(arg(argc())); }
                if mode == "assert" { assert(false); }
                if mode == "panic" { panic("stop"); }
                if mode == "exit" { print("a"); eprint("b"); exit(9); }
                parse_int(mode);
            }
        ''')
        for arg in ("div", "mod", "index", "text", "slice", "size", "arg", "assert", "panic",
                    "", "-", "+1", " 1", "1 ", "9223372036854775808", "-9223372036854775809"):
            with self.subTest(arg=arg):
                result = subprocess.run([exe, arg], capture_output=True)
                self.assertEqual(result.returncode, 101, result.stderr)
                self.assertTrue(result.stderr)
        result = subprocess.run([exe, "exit"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual((result.returncode, result.stdout), (9, b"ab"))

    def test_float_constant_evaluation_and_arena_scope(self):
        exe = self.build("""
            fn fold(x:f64) -> f64 { return sqrt(x*x + to_f64(7)); }
            fn main() {
                let value = f64_from_bits(0x4008000000000000);
                arena {
                    let zero = to_f64(0);
                    assert(to_i64(fold(value)) == 4);
                    assert(f64_bits(-zero) == 0x8000000000000000);
                    assert(f64_bits(zero/zero) == 0x7ff8000000000000);
                    assert(f64_bits(value/zero) == 0x7ff0000000000000);
                    assert(f64_bits(value/(-zero)) == 0xfff0000000000000);
                    assert(f64_bits(-value/(-zero)) == 0x7ff0000000000000);
                    assert(f64_bits(sqrt(-value)/zero) == 0x7ff8000000000000);
                    assert(f64_bits(sqrt(-zero)) == 0x8000000000000000);
                    assert(f64_bits(f64_from_bits(0xfff0123456789abc)) == 0xfff0123456789abc);
                    assert(-value != value && -value < zero);
                }
                println(to_i64(value));
            }
        """)
        self.assertEqual(subprocess.check_output([exe]), b"3\n")

    def test_unsupported_syntax_and_initializer_cycles(self):
        for source in ("struct Point { x: i64 } fn main() {}",
                       "fn main() requires true; {}",
                       "fn main() { for i in 0..3 {} }",
                       "const A: i64 = B; const B: i64 = A; fn main() {}"):
            with self.subTest(source=source):
                result = self.translate(source)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, b"")
                self.assertNotIn(b"Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
