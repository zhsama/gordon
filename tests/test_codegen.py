"""Run the same observable language contracts through each real code generator."""

import os
import platform
from pathlib import Path
import re
import resource
import shutil
import subprocess
import tempfile
import unittest

from tools.check_targets import direct_linux, qemu_name

ROOT = Path(__file__).resolve().parents[1]
GORDONC = ROOT / "bin/gordonc"
FLAGS = ("-O2", "-ffp-contract=off", "-fno-fast-math", "-fno-strict-aliasing")

PROGRAM = r"""
var target:vec = vec(1);

fn replace(n:i64) -> i64 {
    println(n);
    target = vec(2);
    target[0] = n + 10;
    return n;
}

enum Event { Empty, Changed(vec, i64, vec) }

fn show(first:vec, key:i64, event:Event) {
    match event {
        Empty => { panic("empty"); }
        Changed(middle, tag, last) => {
            println(first[0]); println(key); println(middle[0]); println(tag); println(last[0]);
        }
    }
}

fn mark(n:i64) -> i64 { print(n); return n; }

fn quantify(n:i64) {
    let a = vec(n);
    for i in 0..n { a[i] = i + 1; }
    println(fold_left(i in n..0, s=12/n, s+a[i]));
    println(fold_left(i in 0..n, s=7, s*10 + count_if(j in 0..i+1, a[j]%2 != 0)));
    println(forall(i in 0..n+1, a[i] != 1));
    println(exists(i in 0..n+1, a[i] == 3));
}

struct Row { bytes:buf, label:str, words:vec32, data:vec }

fn update(r:Row, src:vec, bad:bool) -> i64
    modifies r;
    ensures r.bytes[0] == ((old(r).bytes[0]+1) & 255);
    ensures r.words[0] == ((old(r).words[0]-1) & 0xffffffff);
    ensures forall(i in 0..len(r.data), r.data[i] == old(r).data[i]+src[0]);
    ensures result == old(r).data[1] && r.label == old(r).label;
{
    print(r.label);
    let before = r.data[1];
    r.bytes[0] = r.bytes[0]+1;
    r.words[0] = r.words[0]-1;
    for i in 0..len(r.data) { r.data[i] = r.data[i]+src[0]; }
    arena { return if bad { r.data[1] } else { before }; }
}

struct Batch {
    a:vec, b:vec, c:vec, d:vec, e:vec, stamp:i64, f:vec, g:vec, h:vec, i:vec, j:vec, tag:buf
}
struct Shared { other:vec, tag:buf }

fn change(read:vec, r:Batch, more:Shared, out:Shared, flag:buf)
    ensures r.j[0] == old(r).j[0] + read[0] + more.other[0];
    modifies flag, out, r;
    ensures out.other[0] == old(r).j[0] && out.tag[0] == old(out).tag[0]+1;
{
    out.other[0] = r.j[0];
    r.j[0] = r.j[0] + read[0] + more.other[0];
    out.tag[0] = out.tag[0]+1;
    flag[0] = r.stamp;
}

fn aliases(n:i64) {
    let first = vec(1);
    let last = vec(1);
    let src = vec(1);
    src[0] = 4;
    let r = Batch(first, vec(1), vec(1), vec(1), vec(1), 27, vec(1), vec(1), vec(1),
                  if n == 1 { last } else { vec(1) }, last, buf(1));
    let more = Shared(if n == 2 { first } else { src }, if n == 3 { r.tag } else { buf(0) });
    let out = Shared(if n == 5 { last } else if n == 6 { src } else { vec(1) }, buf(1));
    let flag = if n == 7 { out.tag } else { buf(1) };
    change(if n == 4 { last } else { src }, r, more, out, flag);
    println(flag[0]); println(last[0]); println(out.other[0]); println(out.tag[0]);
}

fn scoped(i:i64) -> i64 {
    arena {
        let v = vec(65536);
        assert(v[65535] == 0);
        v[65535] = i;
        arena { return v[65535]; }
    }
}

fn regions(step:i64) -> i64 {
    let live = vec(1);
    live[0] = 1;
    for i in 0..96 {
        var j = 2;
        while j > 0 invariant j >= 1; decreases j-step; {
            arena {
                let tmp = buf(524288);
                assert(tmp[17] == 0);
                tmp[17] = j;
                arena {
                    live[0] = live[0]+tmp[17];
                    if j == 2 { j = j-step; continue; }
                    break;
                }
            }
        }
        live[0] = live[0]+scoped(i);
    }
    return live[0];
}

fn implicit(n:i64) -> i64 {
    var i = 0;
    var total = 0;
    while i < n decreases n-i; {
        let b = buf(524288+i);
        assert(b[0] == 0);
        i = i+1;
        b[0] = i;
        if i%2 == 0 { continue; }
        total = total+b[0];
    }
    return total;
}

fn rotate(n:i64, a:i64, b:i64, step:i64) -> i64
    requires n >= 0;
    decreases n;
{
    let tmp = buf(65 + (n & 1));
    assert(tmp[0] == 0);
    tmp[0] = a;
    if n == 0 { return a*10+b; }
    return rotate(n-step, b, tmp[0], step);
}

fn main() -> i64 {
    let mode = arg(1);
    let n = parse_int(arg(2));
    if mode == "index" {
        let original = target;
        target[replace(n)] = replace(7) / (if n == 0 { 1 } else { 0 });
        println(original[0]); println(target[0]);
    } else if mode == "length" {
        var size = n;
        let a = vec32(mark(size));
        size = size+1;
        var other = a;
        other = vec32(size);
        print(len(a)); print(len(other));
        a[size-1] = mark(7);
    } else if mode == "lookup" {
        let size = 256;
        let table = vec(size);
        let digits = buf(1);
        digits[0] = n;
        let key = digits[0];
        table[key] = 43;
        println(table[n & 255]);
        println(table[i64(u64(n) % 256u64)]);
        println(table[i64(u64(n) >> 56u64)]);
        let bits = buf(65);
        bits[count_ones(n)] = 7;
        println(bits[leading_zeros(~n)]);
        table[n % 256] = mark(9);
    } else if mode == "rebound" {
        var source = buf(1);
        let size = len(source);
        let dest = vec(size);
        source = buf(n);
        for i in 0..len(source) { dest[i] = mark(i); }
    } else if mode == "cursor" {
        let t = buf(1);
        t[0] = 1;
        if n == 0 { println(fold_left(i in 0..3, acc=0, t[acc])); }
        if n == 1 { println(fold_left(i in 0..3, acc=0, t[i])); }
        if n == 2 { println(forall(i in 0..3, t[i] == 1)); }
    } else if mode == "branch" {
        let x = f64_from_bits(n);
        if !(x >= 0.0 || (x < 0.0 && mark(1) == 1)) && x != x {
            print(2);
        }
        println(x == x);
    } else if mode == "shift" {
        let a = vec32(3);
        let base = if n < 0 { n } else { -n };
        let stop = if n < 0 { n+2 } else { 4 };
        for i in n..stop {
            arena {
                if i == 3 { break; }
                a[base+i+1] = mark(a[base+i]+1);
            }
        }
        println(a[2]);
    } else if mode == "capture" {
        show(target, replace(1), Changed(target, replace(2), target));
    } else if mode == "choice" {
        let x = if mark(n) == 0 || (mark(1) == n && mark(2) > 0) {
            if n == 0 { mark(3) } else { checked_add(mark(4), 30/n) }
        } else { mark(5) + 8/(n-2) };
        eprintln(x);
        return x;
    } else if mode == "series" {
        var a = n;
        for i in a..7 { a = a - ((~i + 3) << 1); }
        println(a);
        println(17 + fold_left(i in n..7, x=n, (i * 2 - 4) + x));
        println(fold_left(i in n..7, x=5, x - n));
        var squares = n;
        for i in squares..7 { squares = squares - ((i + 1) * (i - 1) * n); }
        println(squares);
        println(13 + fold_left(i in n..7, x=n, i * i * (i - 2) + x));
        println(fold_left(i in n..7, x=~0u64, x + u64(i*i) * (u64(i) - 1u64)));
        var unsigned = u64(n);
        for j in n..7 { unsigned = unsigned - u64(j*j); }
        println(unsigned);
        assert(forall(i in n..7, true) && !exists(i in n..7, false));
        assert(forall(i in n..7, false) == (n >= 7));
        assert(exists(i in n..7, true) == (n < 7));
        assert(count_if(i in n..7, false) == 0);
        println(count_if(i in n..7, true));
    } else if mode == "bounds" {
        let a = vec(1);
        println(forall(i in 1/n..a[if n < 0 { 0 } else { 1 }], true));
        println(exists(i in 2..1/(n+1), false));
        println(count_if(i in 2..1/(n+2), false));
    } else if mode == "typed_fold" {
        if fold_left(i in 0..n, state=false, !state) {
            println("odd");
        } else {
            println("even");
        }
        let total = fold_left(i in 0..n, acc=9007199254740992.0, acc + 1.0);
        println(to_i64(total));
        println(fold_left(i in 0..n, sum=~0u64, sum + u64(i)));
    } else if mode == "quantify" {
        quantify(n);
    } else if mode == "snapshot" {
        let r = Row(buf(1), "r\0", vec32(1), vec(2));
        r.bytes[0] = 255;
        r.data[1] = 8;
        let src = vec(1);
        src[0] = 3;
        println(update(r, if n == 1 { r.data } else { src }, n == 2));
        println(r.bytes[0]); println(r.words[0]); println(r.data[1]);
    } else if mode == "aliases" {
        aliases(n);
    } else if mode == "regions" {
        println(regions(n)); println(implicit(96));
    } else if mode == "tail" {
        println(rotate(1000001, 3, 7, n));
    } else if mode == "word" {
        println(-n); println(n / -1); println(n % -1);
        println(-2 >> n); println(1 << n);
        println(checked_mul(n, -1));
    } else if mode == "unsigned" {
        let top = 0x8000000000000000u64;
        let x = u64(n);
        let y = parse_uint("18446744073709551615");
        println(y / x); println(y % x);
        println(x >> 1u64); println(top >> x);
        println(str_uint((x << x) + y));
        println(x < top && x <= top);
        eprintln(if x >= top { x } else { y });
        assert(i64(x) == n);
    } else if mode == "ucheck" {
        let x = u64(n);
        println(add_fits(x, 1u64)); println(sub_fits(x, 1u64)); println(mul_fits(x, 2u64));
        if n == -1 {
            checked_add(x, 1u64);
        } else if n == 0 {
            checked_sub(x, 1u64);
        } else {
            let doubled = checked_mul(x, 2u64);
            println(checked_sub(checked_add(doubled, 1u64), x));
        }
    } else if mode == "float" {
        let values = vecf(1);
        values[0] = f64_from_bits(n);
        let x = values[0];
        println(f64_bits(-x)); println(f64_bits(x+x));
        println(to_i64(x));
    }
    return 0;
}
"""


def memory_limit():
    # Each jump path alone allocates at least 48 MiB without reclamation.
    resource.setrlimit(resource.RLIMIT_AS, (24 << 20, 24 << 20))


def lines(*values):
    return "".join(f"{value}\n" for value in values).encode()


class Codegen(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="gordon codegen ")
        self.addCleanup(tmp.cleanup)
        self.cwd = Path(tmp.name)
        (self.cwd / "main.gd").write_text(PROGRAM)

    def build(self, *cmd):
        run = subprocess.run(cmd, cwd=self.cwd, capture_output=True, timeout=20)
        self.assertEqual(run.returncode, 0, (cmd, run.stderr))
        return run.stderr

    def test_bounded_keys_and_captured_lengths_need_no_duplicate_loop(self):
        (self.cwd / "lookup.gd").write_text("""
            fn main() {
                let input = read_stdin();
                let size = len(input);
                let out = vec(size);
                let buckets = 256;
                let table = vec(buckets);
                let counts = vec(65);
                for i in 0..len(input) {
                    let key = input[i];
                    table[key] = i;
                    counts[count_ones(i)] = key;
                    out[i] = table[255 & i] + table[i64(u64(i) >> 56u64)];
                }
                println(out[size-1]);
                println(counts[0]);
            }
        """)
        for emit in ([], ["--emit-c"], ["--emit-llvm"], ["--emit-wasm"], ["--emit-arm64-elf"]):
            with self.subTest(emit=emit):
                log = self.build(GORDONC, *emit, "--stats", "lookup.gd", "-o", "lookup")
                stats = dict(item.split(b"=") for item in log.split())
                # Six accesses in the loop plus counts[0]. The final out[size-1]
                # must still trap for empty input.
                self.assertEqual(int(stats[b"proven_indices"]), 7)
                self.assertEqual(int(stats[b"versioned_ranges"]), 0)
                if not emit:
                    run = subprocess.run([self.cwd / "lookup"], input=b"", capture_output=True, timeout=5)
                    self.assertEqual((run.returncode, run.stderr), (101, b"runtime error: index out of bounds\n"))
                    out = subprocess.check_output([self.cwd / "lookup"], input=b"\xff\0\x02", timeout=5)
                    self.assertEqual(out, lines(3, 255))

    def test_native(self):
        self.build(GORDONC, "main.gd", "-o", "program")
        self.check_cases()

    @unittest.skipUnless(platform.system() == "Linux" and platform.machine() == "x86_64",
                         "requires an x86-64 Linux C toolchain")
    def test_x86_64_assembly(self):
        self.build(GORDONC, "--emit-x86_64", "main.gd", "-o", "main.s")
        self.build("cc", *FLAGS, "main.s", ROOT / "runtime/llvm.c", "-lm", "-o", "program")
        self.check_cases()

    def test_direct_linux(self):
        for cpu, flag, runner in direct_linux():
            with self.subTest(cpu=cpu):
                self.build(GORDONC, flag, "main.gd", "-o", "program")
                if not runner:
                    self.skipTest(f"missing {qemu_name(cpu)}")
                self.check_cases(tuple(runner))

    def test_c(self):
        self.build(GORDONC, "--emit-c", "main.gd", "-o", "main.c")
        self.build("cc", "-std=c11", *FLAGS, "main.c", "-lm", "-o", "program")
        self.check_cases()

    def test_llvm(self):
        driver = os.environ.get("GORDON_CLANG")
        clang = shutil.which(driver) if driver else shutil.which("clang-19") or shutil.which("clang")
        if not clang:
            self.skipTest("Clang 17+ is unavailable")
        clang = Path(clang).absolute()
        banner = subprocess.check_output([clang, "--version"], timeout=5)
        version = re.search(rb"clang version (\d+)", banner)
        if not version or int(version[1]) < 17:
            self.skipTest("LLVM codegen requires Clang 17+")
        self.build(GORDONC, "--emit-llvm", "main.gd", "-o", "main.ll")
        self.build(clang, "-Wno-override-module", *FLAGS, "main.ll", ROOT / "runtime/llvm.c",
                   "-lm", "-o", "program")
        self.check_cases()

    def check_cases(self, prefix=()):
        def check(mode, n, stdout=b"", *, status=0, stderr=b"", trap=None):
            with self.subTest(mode=mode, n=n):
                if trap:
                    status, stderr = 101, b"runtime error: " + trap + b"\n"
                # A host address-space limit would also count the emulator itself.
                limit = memory_limit if not prefix and mode in ("regions", "tail") else None
                run = subprocess.run([*prefix, self.cwd / "program", mode, str(n)], cwd=self.cwd,
                                     capture_output=True, timeout=5, preexec_fn=limit)
                self.assertEqual((run.returncode, run.stdout, run.stderr), (status, stdout, stderr))

        # Independent sums of powers also cover ranges longer than INT64_MAX.
        for n in [-7, 4, 5, 6, 7, 12, -(1 << 63), 8 - (1 << 63)]:
            count = max(0, 7 - n)
            total = n + count * (n + 2)
            start = min(n, 7)
            squares = 91 - start * (start - 1) * (2 * start - 1) // 6
            cubes = 441 - (start * (start - 1) // 2) ** 2
            values = (total, total + 17, 5 - count * n,
                      n - (squares - count) * n, n + 13 + cubes - 2 * squares)
            unsigned = ((cubes - squares - 1) % (1 << 64), (n - squares) % (1 << 64))
            checked = [(v + (1 << 63)) % (1 << 64) - (1 << 63) for v in values]
            wrapped_count = (count + (1 << 63)) % (1 << 64) - (1 << 63)
            check("series", n, lines(*checked, *unsigned, wrapped_count))

        # Each addition rounds back to 2^53. Combining the ones first changes the result.
        for n in (-1, 0, 1, 2, 19):
            total = (sum(range(n)) - 1) % (1 << 64)
            check("typed_fold", n, lines("odd" if n > 0 and n % 2 else "even", 1 << 53, total))

        # The index replaces the global with a larger vector. An invalid store must skip the RHS.
        check("index", 0, lines(0, 7, 7, 17))
        for index in (-1, 1):
            check("index", index, lines(index), trap=b"index out of bounds")
        # Keep the original constructor argument, even after a mutable alias changes.
        check("length", 2, b"223", trap=b"index out of bounds")
        check("length", 0, b"001", trap=b"index out of bounds")
        check("length", -1, b"-1", trap=b"invalid allocation size")
        check("lookup", -1, lines(43, 43, 43, 7), trap=b"index out of bounds")
        check("lookup", 0, lines(43, 43, 43, 7) + b"9")
        check("lookup", 255, lines(43, 43, 0, 0) + b"9")
        check("rebound", 1, b"0")
        check("rebound", 2, b"0", trap=b"index out of bounds")
        # Neither the cursor nor the running value stays equal to its initial value.
        for index in range(3):
            check("cursor", index, trap=b"index out of bounds")
        check("branch", 0x7ff0000000000001, b"2false\n")
        check("branch", -0x4010000000000000, b"1true\n")
        check("branch", -(1 << 63), b"true\n")
        # An offset can wrap into range. A failed range guard still has
        # to respect the break, earlier writes and the checked store order.
        check("shift", -(1 << 63), b"122\n")
        check("shift", -1, trap=b"index out of bounds")
        check("shift", 1, b"122\n")
        check("shift", 0, b"12", trap=b"index out of bounds")
        check("shift", 4, b"0\n")
        check("capture", 0, lines(1, 2, 0, 1, 11, 2, 12))
        check("choice", 0, b"03", status=3, stderr=b"3\n")
        check("choice", 1, b"1124", status=34, stderr=b"34\n")
        check("choice", 2, b"215", trap=b"division by zero")
        check("choice", 3, b"315", status=13, stderr=b"13\n")

        check("quantify", 4, b"3\n71122\nfalse\ntrue\n")
        check("quantify", 1, b"12\n71\nfalse\n", trap=b"index out of bounds")
        check("quantify", 0, trap=b"division by zero")
        check("quantify", -1, trap=b"invalid allocation size")
        check("bounds", 0, trap=b"division by zero")
        check("bounds", 1, trap=b"index out of bounds")
        check("bounds", -1, b"true\n", trap=b"division by zero")
        check("bounds", -2, b"true\nfalse\n", trap=b"division by zero")
        check("snapshot", 0, b"r\0" + lines(8, 0, 0xffffffff, 11))
        check("snapshot", 1, trap=b"precondition failed")
        check("snapshot", 2, b"r\0", trap=b"postcondition failed")

        # Overlap in the two read-only parameters is allowed. A writable
        # field may overlap neither another writable field nor any input.
        check("aliases", 0, lines(27, 8, 0, 1))
        for variant in range(1, 8):
            check("aliases", variant, trap=b"precondition failed")

        check("regions", 1, lines(1 + sum(i + 3 for i in range(96)), sum(range(1, 97, 2))))
        check("regions", 0, trap=b"loop decreases check failed")
        check("regions", 2, trap=b"loop invariant failed")
        check("regions", 3, trap=b"loop decreases check failed")
        check("tail", 1, b"73\n")
        check("tail", 0, trap=b"function decreases check failed")
        check("tail", 1000002, trap=b"precondition failed")

        minimum = -(1 << 63)
        check("word", -1, lines(1, 1, 0, -1, minimum, 1))
        check("word", 64, lines(-64, -64, 0, -2, 1, -64))
        check("word", 65, lines(-65, -65, 0, -1, 2, -65))
        check("word", minimum, lines(minimum, minimum, 0, -2, 1), trap=b"signed integer overflow")
        mask = (1 << 64) - 1
        for n in (-1, minimum, -63, 3, 65, -minimum - 1):
            x = n & mask
            output = lines(mask // x, mask % x, x >> 1, (1 << 63) >> (x & 63),
                           ((x << (x & 63)) - 1) & mask, str(n >= 0).lower())
            check("unsigned", n, output, stderr=lines(x if n < 0 else mask))
        check("unsigned", 0, trap=b"division by zero")
        check("ucheck", -1, lines("false", "true", "false"), trap=b"unsigned integer overflow")
        check("ucheck", 0, lines("true", "false", "true"), trap=b"unsigned integer overflow")
        check("ucheck", minimum, lines("true", "true", "false"), trap=b"unsigned integer overflow")
        check("ucheck", -minimum - 1, lines("true", "true", "true", -minimum))
        check("float", minimum, lines(0, minimum, 0))
        # Negation preserves a signaling NaN's payload. Addition canonicalizes it.
        nan = 0x7ff0000000000001
        check("float", nan, lines(nan + minimum, 0x7ff8000000000000),
              trap=b"f64 cannot be represented as i64")
        upper = 0x43e0000000000000
        check("float", upper, lines(upper + minimum, 0x43f0000000000000),
              trap=b"f64 cannot be represented as i64")
