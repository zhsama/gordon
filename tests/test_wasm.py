"""Compare standalone WASI commands with the Linux x86-64 ELF emitter."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from tools.check_targets import WASI, runner_prefix
from tools.gordon.binary import check_format


ROOT = Path(__file__).resolve().parents[1]
CC = Path(os.environ.get("GORDONC", ROOT / "bin/gordonc")).resolve()
MIN = -(1 << 63)
MAX = (1 << 63) - 1


@unittest.skipUnless(CC.is_file(), "build bin/gordonc first")
class Wasm(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.node = shutil.which("node")
        if cls.node:
            probe = "new (require('node:wasi').WASI)({version:'preview1'}).getImportObject()"
            if subprocess.run([cls.node, "--no-warnings", "-e", probe],
                              capture_output=True, timeout=10).returncode:
                cls.node = None

    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="gordon wasm ")))
        self.wasm = self.work / "program.wasm"
        self.native = self.work / "program"

    def emit(self, *sources):
        paths = []
        for i, source in enumerate(sources):
            path = self.work / f"source{i}.gd"
            path.write_text(source, encoding="utf-8")
            paths.append(path)
        subprocess.run([CC, "--emit-wasm", "-o", self.wasm, *paths], cwd=self.work,
                       env={"PATH": ""}, check=True, timeout=30)
        check_format(self.wasm, WASI)
        return paths

    def test_emit_without_external_toolchain(self):
        self.emit('fn message() -> str { return "hello"; }', 'fn main() { println(message()); }')

    def build(self, *sources):
        if not self.node:
            self.skipTest("requires Node.js with WASI Preview 1 and WASI.getImportObject()")
        paths = self.emit(*sources)
        subprocess.run([CC, "-o", self.native, *paths], cwd=self.work, env={"PATH": ""},
                       check=True, timeout=30)
        self.guest = self.work / "guest"
        self.guest.mkdir()
        self.runner = runner_prefix("node", self.node, self.guest)

    def check(self, *args, data=b"", out=None, err=b"", status=0, trap=None, wasm_only=False):
        with self.subTest(args=args, size=len(data)):
            argv = list(map(str, args))
            if trap:
                status, err = 101, b"runtime error: " + trap + b"\n"
            if not wasm_only:
                ref = subprocess.run([self.native, *argv], cwd=self.work, input=data,
                                     capture_output=True, timeout=10)
                self.assertEqual((ref.returncode, ref.stderr), (status, err))
                if out is None:
                    out = ref.stdout
                else:
                    self.assertEqual(ref.stdout, out)
            got = subprocess.run([*self.runner, self.wasm, *argv], cwd=self.guest, input=data,
                                 capture_output=True, timeout=10)
            self.assertEqual((got.returncode, got.stderr), (status, err))
            self.assertEqual(got.stdout, out)

    def test_cli_runs_wasi_in_the_callers_directory_without_a_driver(self):
        if not self.node:
            self.skipTest("requires Node.js with WASI Preview 1 and WASI.getImportObject()")
        source = self.work / "app.gd"
        source.write_text("""
            fn main() -> i64 { print(read_file(arg(1))); print(read_stdin()); return 18; }
            fn test_input() { assert(read_file("input file") == "abc"); }
        """)
        (self.work / "input file").write_bytes(b"abc")
        cli = ROOT / "bin/gordon"
        env = dict(os.environ, GORDON_ZIG="missing")
        args = [source, "--target", "wasm32-wasip1"]
        run = subprocess.run([cli, "run", *args, "--", "input file"], cwd=self.work, env=env,
                             input=b"\0\xff", capture_output=True, timeout=20)
        self.assertEqual((run.returncode, run.stdout, run.stderr), (18, b"abc\0\xff", b""))
        suite = subprocess.run([cli, "test", *args], cwd=self.work, env=env,
                               capture_output=True, timeout=20)
        self.assertEqual(suite.returncode, 0, suite.stderr)
        self.assertIn(b"1 passed, 0 failed", suite.stdout)

    def test_nested_loop_exits_and_arena_reuse(self):
        self.build("""
            fn scan(n:i64, step:i64, stop:i64) -> i64 {
                let live = buf(n);
                live[n-1] = 17;
                var sum = 0;
                for i in 0..24 invariant i <= 24; decreases 24-i; {
                    arena {
                        let a = vec32(n);
                        assert(a[n-1] == 0);
                        a[n-1] = -1;
                        if i % 4 == 0 { continue; }
                        var j = 3;
                        while j > 0 invariant j >= 1; decreases j; {
                            arena {
                                let b = buf(n+1);
                                assert(b[n] == 0);
                                b[n] = j;
                                if j == 3 { j = j-step; continue; }
                                if j == 1 { break; }
                                if i == stop { return sum + live[n-1]; }
                                sum = sum + b[n] + a[n-1];
                                j = j-1;
                            }
                        }
                        if i == 19 { break; }
                    }
                }
                return sum + live[n-1];
            }
            fn main() { println(scan(parse_int(arg(1)), parse_int(arg(2)), parse_int(arg(3)))); }
        """)
        for stop, visits in ((-1, 15), (5, 3)):
            self.check(65537, 1, stop, out=f"{17 + visits * (0xffffffff + 2)}\n".encode())
        self.check(17, 0, -1, trap=b"loop decreases check failed")
        self.check(17, 3, -1, trap=b"loop invariant failed")

    def test_tail_rebinding_and_live_reference_arguments(self):
        self.build("""
            fn rotate(n:i64, a:i64, b:i64, c:i64, step:i64) -> i64
                requires n >= 0;
                decreases n;
            {
                let t = buf(257 + (n & 1));
                assert(t[256] == 0);
                t[256] = a;
                if n == 0 { return a*100+b*10+c; }
                return rotate(n-step, b, c, t[256], step);
            }
            fn collect(n:i64, s:str) -> i64 decreases n; {
                let next = concat(s, str_int(n));
                if n == 0 { println(next); return len(s); }
                return collect(n-1, next);
            }
            fn main() {
                println(rotate(100001, 1, 2, 3, parse_int(arg(1))));
                println(collect(5, "x"));
            }
        """)
        self.check(1, out=b"312\nx543210\n6\n")
        self.check(0, out=b"", trap=b"function decreases check failed")

    def test_parameter_packs_preserve_tail_order_and_hidden_measure(self):
        functions = []
        calls = []
        expected = []
        for count in (62, 63, 1050):
            # The depth and hidden measure make the first two signatures
            # straddle the direct/indirect boundary. The last exceeds 1000.
            params = ",".join(f"x{i}:i64" for i in range(count))
            rotated = ",".join(f"x{(i+1) % count}" for i in range(count))
            args = ",".join(map(str, range(count)))
            functions.append(f"""
                fn rotate{count}(n:i64,{params}) -> i64 decreases n; {{
                    if n>0 {{ return rotate{count}(n-1,{rotated}); }}
                    return x0*10000+x{count-1};
                }}
            """)
            calls.append(f"println(rotate{count}(7,{args}));")
            expected.append("70006\n")
        self.build("".join(functions) + "fn main() {" + "".join(calls) + "}")
        self.check(out="".join(expected).encode())

    def test_quantified_short_circuit_and_nested_folds(self):
        self.build("""
            fn main() {
                let s = arg(1);
                let n = len(s);
                let hi = 9223372036854775807;
                println(1 + fold_left(i in 0..n, acc=7,
                    acc*10 + count_if(j in i..n, s[i] == s[j])));
                println(count_if(i in hi-n..hi, exists(j in 0..i-(hi-n), s[j] == s[i-(hi-n)])));
                println(fold_left(i in n..n-1, acc=123, acc+s[i]));
                println(forall(i in 0..n+1, s[i] != 'x'));
                println(exists(i in 0..n+1, s[i] == 'z'));
            }
        """)
        self.check("xzx", out=b"7212\n1\n123\nfalse\ntrue\n")
        self.check("x", out=b"72\n0\n123\nfalse\n", trap=b"index out of bounds")
        self.check("", out=b"8\n0\n123\n", trap=b"index out of bounds")

    def test_full_width_series_inside_expression(self):
        self.build("""
            fn main() {
                let lo = parse_int(arg(1));
                let hi = parse_int(arg(2));
                assert(forall(i in lo..hi, true) && !exists(i in lo..hi, false));
                assert(count_if(i in lo..hi, false) == 0);
                println(count_if(i in lo..hi, true));
                var total = lo;
                for i in total..hi { total = total - (3 * i + 1); }
                println(total + fold_left(j in lo..hi, x=hi, x + (2 * j + 1)));
                var squares=0;
                for i in lo..hi { squares=squares+i*i; }
                println(squares + fold_left(k in lo..hi, s=0, s - k*k*k));
            }
        """)
        for lo, hi in [(MIN, MAX), (MIN, 0), (-13, 7), (MAX - 1, MAX), (MAX, MIN)]:
            indices = max(0, hi - lo) * (lo + hi - 1) // 2
            want = (lo + hi - indices - MIN) % (1 << 64) + MIN
            lower = min(lo, hi)
            squares = (hi * (hi - 1) * (2 * hi - 1) - lower * (lower - 1) * (2 * lower - 1)) // 6
            cubes = (hi * (hi - 1) // 2) ** 2 - (lower * (lower - 1) // 2) ** 2
            second = (squares - cubes - MIN) % (1 << 64) + MIN
            count = (max(0, hi - lo) - MIN) % (1 << 64) + MIN
            self.check(lo, hi, out=f"{count}\n{want}\n{second}\n".encode())

    def test_evaluation_order_and_wide_store_index(self):
        self.build("""
            var words: vec32 = vec32(1);
            enum Event { Empty, Pair(i64, i64) }
            fn mark(x:i64) -> i64 { print(x); return x; }
            fn index(x:i64) -> i64 { print("i"); words = vec32(2); return x; }
            fn combine(e:Event) -> i64 {
                match e {
                    Empty => { return 0; }
                    Pair(a,b) => { return a*10+b; }
                }
            }
            fn main() -> i64 {
                let x = parse_int(arg(1));
                let original = words;
                let ok = mark(1) > 0 || mark(9) == 0;
                if !ok && mark(8) != 0 { panic("unreachable"); }
                words[index(x)] = if ok && mark(2) == 2 {
                    combine(Pair(mark(3), mark(4))) - mark(5)
                } else { 1 / x };
                println(original[0]);
                println(words[0]);
                return 293;
            }
        """)
        self.check(0, status=37, out=b"1i234529\n0\n")
        for i in (-1, 1, 1 << 32):
            self.check(i, out=b"1i", trap=b"index out of bounds")

    def test_recursive_snapshots_and_alias_groups(self):
        # The byte fields use a single comparison. Nine writable vectors plus
        # two inputs exercise the loop that compares a writable prefix.
        self.build("""
            struct State {
                a:vec, b:vec, c:vec, d:vec, e:vec, f:vec, g:vec, h:vec, last:vec,
                bytes:buf, words:vec32, floats:vecf, tag:str
            }
            struct Read { other:vec, extra:buf }
            fn bump(src:vec, s:State, r:Read, n:i64) -> i64
                modifies s;
                ensures s.last[0] == old(s).last[0] + n*(src[0]+r.other[0]);
                ensures s.bytes[0] == ((old(s).bytes[0]+n) & 255);
                ensures s.words[0] == ((old(s).words[0]-n) & 0xffffffff);
                ensures s.floats[0] == old(s).floats[0] + to_f64(n);
                ensures s.tag == old(s).tag && result == n;
            {
                if n == 0 { return 0; }
                print(s.tag);
                s.last[0] = s.last[0]+src[0]+r.other[0];
                s.bytes[0] = s.bytes[0]+1;
                s.words[0] = s.words[0]-1;
                s.floats[0] = s.floats[0]+1.0;
                return 1 + bump(src, s, r, n-1);
            }
            fn main() {
                let mode = arg(1);
                let last = vec(1);
                let src = vec(1);
                src[0] = 7;
                let s = State(vec(1), vec(1), vec(1), vec(1), vec(1), vec(1), vec(1),
                    if mode == "own" { last } else { vec(1) }, last, buf(1), vec32(1), vecf(1), "x");
                s.bytes[0] = 255;
                if mode == "byte" { bump(src, s, Read(src, s.bytes), 3); }
                let input = if mode == "other" { last } else { src };
                println(bump(src, s, Read(input, buf(1)), 3));
                println(last[0]); println(s.bytes[0]); println(s.words[0]); println(s.floats[0]);
            }
        """)
        self.check("shared", out=b"xxx3\n42\n2\n4294967293\n3.0\n")
        for mode in ("byte", "own", "other"):
            self.check(mode, out=b"", trap=b"precondition failed")

    def test_snapshot_release_keeps_returned_allocations_alive(self):
        self.build("""
            fn update(a:vec, b:vec, bad:bool) -> str
                modifies a;
                ensures a[len(a)-1] == old(a)[len(a)-1] + b[0];
            {
                let i = len(a)-1;
                println(a[i]);
                a[i] = a[i]+b[0];
                if bad { a[i] = 0; }
                let pad = buf(len(a)*8);
                pad[len(pad)-1] = a[i];
                return text(pad, len(pad));
            }
            fn main() {
                let a = vec(32769);
                let b = vec(1);
                b[0] = 7;
                if arg(1) == "alias" { update(a, a, false); }
                let first = update(a, b, arg(1) == "bad");
                let second = update(a, b, false);
                println(first[len(first)-1]); println(second[len(second)-1]);
            }
        """)
        self.check("ok", out=b"0\n7\n7\n14\n")
        self.check("alias", out=b"", trap=b"precondition failed")
        self.check("bad", out=b"0\n", trap=b"postcondition failed")

    def test_signed_limits_and_checked_arithmetic(self):
        self.build("""
            fn main() {
                let x = parse_int(arg(1));
                let y = parse_int(arg(2));
                if arg(3) == "%" { println(x % y); return; }
                println(x / y); println(x % y); println(x >> y); println(x << y);
                println(add_fits(x,y)); println(sub_fits(x,y)); println(mul_fits(x,y));
                if arg(3) == "+" { println(checked_add(x,y)); }
                if arg(3) == "-" { println(checked_sub(x,y)); }
                if arg(3) == "*" { println(checked_mul(x,y)); }
            }
        """)
        self.check(MIN, -1, "+", trap=b"signed integer overflow")
        self.check(MIN, -1, "*", trap=b"signed integer overflow")
        self.check(MIN, 1, "-", trap=b"signed integer overflow")
        self.check(MAX, 1, "+", trap=b"signed integer overflow")
        self.check(1 << 32, 1 << 32, "*", trap=b"signed integer overflow")
        self.check(-(1 << 32), 1 << 31, "*")
        self.check(-17, 67, "+")
        self.check(MIN, MIN, "-")
        for op in ("/", "%"):
            self.check(1, 0, op, out=b"", trap=b"division by zero")

    def test_float_bits_rounding_and_trapping_conversion(self):
        self.build("""
            fn main() {
                let x = f64_from_bits(parse_int(arg(1)));
                println(f64_bits(-x)); println(f64_bits(x+0.0)); println(f64_bits(sqrt(x)));
                println(x == x); println(x != x); println(x < 0.0); println(x >= 0.0);
                println(x); println(f64_bits(parse_float(str_float(x))));
                println(to_i64(x));
            }
        """)
        for bits in (MIN, 1, 0x43dfffffffffffff, -0x3c20000000000000, -0x4004000000000000):
            self.check(bits)
        for bits in (0x7ff0000000000123, 0x43e0000000000000, -0x3c1fffffffffffff):
            self.check(bits, trap=b"f64 cannot be represented as i64")

    def test_shared_literal_and_globals_across_pages(self):
        literal = "a" * 65537 + r"\0\xff" + "雪"
        self.build(f"""
            var title: str = "{literal}";
            var flags: buf = buf(65537);
            var words: vec = vec(16385);
            fn original() -> str {{ return "{literal}"; }}
        """, """
            fn main() {
                let keep = original();
                title = slice(title, 65535, len(title));
                flags[65536] = -2;
                words[16384] = 0x8000000000000001;
                let copy = concat(slice(keep, 0, 65535), title);
                assert(copy == keep && title != keep && flags[0] == 0 && words[0] == 0);
                print(title); println(flags[65536]); println(words[16384]);
            }
        """)
        self.check(out=b"aa\0\xff" + "雪".encode() + b"254\n-9223372036854775807\n")

    def test_binary_streams_paths_and_truncation(self):
        self.build(r"""
            fn main() {
                let path = arg(1);
                if argc() == 2 { print(read_file(path)); return; }
                let start = monotonic_ns();
                let data = read_stdin();
                assert(arg(2) == "" && len(read_stdin()) == 0);
                write_file(path, data);
                write_file("copy", data);
                assert(same_file(path, concat("./", path)));
                assert(!same_file(path, "copy") && !same_file(path, "absent"));
                print(read_file(path));
                write_file(path, "x\0");
                eprint(read_file(path));
                assert(monotonic_ns() >= start);
            }
        """)
        name = "data 雪 🌍"
        for data in (bytes(range(256)) * 1025, b""):
            self.check(name, "", data=data, out=data, err=b"x\0")
            self.assertEqual((self.guest / name).read_bytes(), b"x\0")
        self.check("missing", out=b"", status=101, err=b"missing\nruntime error: read failed\n")

    def test_diagnostic_bytes_and_early_exit(self):
        self.build(r"""
            fn main() {
                print("start\0");
                eprint("trace ");
                if arg(1) == "panic" { panic("oops\0\xff"); }
                if arg(1) == "path" { print(read_file("file\0name")); }
                if arg(1) == "arg" { print(arg(4294967296)); }
                exit(-2);
                print("unreachable");
            }
        """)
        self.check("panic", out=b"start\0", status=101, err=b"trace panic: oops\0\xff\n")
        self.check("path", out=b"start\0", status=101, err=b"trace runtime error: invalid path\n")
        self.check("arg", out=b"start\0", status=101, err=b"trace runtime error: index out of bounds\n")
        self.check("exit", out=b"start\0", status=254, err=b"trace ")

    def test_wasi_limits_before_pointer_truncation_or_file_changes(self):
        self.build("""
            fn main() {
                if arg(1) == "exe" { write_exe("old", "new"); return; }
                let n = parse_int(arg(1));
                println(len(vec(n)));
            }
        """)
        for n in (-1, 1 << 61):
            self.check(n, out=b"", trap=b"invalid allocation size")
        self.check(1 << 29, out=b"", trap=b"invalid allocation size", wasm_only=True)
        original = self.guest / "old"
        original.write_bytes(b"keep")
        self.check("exe", out=b"", trap=b"write failed", wasm_only=True)
        self.assertEqual(original.read_bytes(), b"keep")
