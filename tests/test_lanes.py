"""Integer lane selection, memory order and checked scalar fallbacks."""

from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CC = ROOT / "bin/gordonc"
MASK = 0xffffffff


def signed(x):
    return (x + 2**63) % 2**64 - 2**63


class Lanes(unittest.TestCase):
    def programs(self, source, lanes, narrow, *, registers=0):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        work = Path(folder.name)
        src = work / "loop.gd"
        src.write_text(source)
        # Even without a runner, check actual code selection on AArch64.
        qemu = shutil.which("qemu-aarch64") or shutil.which("qemu-aarch64-static")
        for name, capacity in (("native", 30), ("avx2", 14), ("sse2", 0), ("scalar", 0),
                               ("emit-arm64-elf", 20)):
            flags = [] if name == "native" else ["--" + name]
            binary = work / name
            run = subprocess.run([CC, src, *flags, "--stats", "-o", binary],
                                 capture_output=True, text=True, check=True, timeout=5)
            stats = dict(field.split("=") for field in run.stderr.split())
            active = capacity and registers <= capacity
            self.assertEqual(int(stats["lane_loops"]), lanes if active else 0, name)
            self.assertEqual(int(stats["dword_loops"]), narrow if active else 0, name)
            if name != "emit-arm64-elf":
                yield [binary]
            elif qemu:
                yield [qemu, "-cpu", "cortex-a53", binary]

    def test_block_reductions_and_inclusive_cursor(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        work = Path(folder.name)
        src = work / "count.gd"
        src.write_text("""
            fn count(data:buf, low:i64, high:i64, key:i64) {
                var n = 7;
                var other = -12;
                for i in low..high { if data[i] == key { n = n + 1; } }
                var j = low;
                let last = high - 1;
                while j <= last {
                    if data[j] != key { other = other + 1; }
                    j = j + 1;
                }
                println(n); println(other); println(j);
                println(count_if(i in low..high, key == data[i]) + n);
                let eq = count_if(i in low..high, data[i] != key);
                let seed = fold_left(i in low..high, a=eq, data[i]+a);
                println(fold_left(i in low..high, a=seed, a+data[i]));
            }
            fn main() {
                let high = parse_int(arg(1));
                let b = buf(1050);
                let d = vec32(1050);
                let w = vec(1050);
                for i in 0..1050 {
                    b[i] = if i % 3 == 0 { i } else { 255 };
                    d[i] = -1 - i;
                    w[i] = i * 0x8000000000000001;
                }
                count(b, 3, high, 255);
                count(b, 3, high, -1);
                count(b, 3, high, 256);
                var x = -33;
                var y = 0x7ffffffffffffffe;
                var z = 42;
                for i in 3..high { x = x + b[i]; }
                for i in 3..high { y = d[i] + y; }
                for i in 3..high { z = z + w[i]; }
                println(x); println(y); println(z);
                println(fold_left(i in 3..high, a=y, a+d[i]));
                println(fold_left(i in 3..high, a=z, w[i]+a));
                var matches = 0;
                for i in 3..high { if 255 == b[i] { matches = matches+1; } }
                println(matches);
            }
        """)
        for target in ("arm64-pe", "arm64-macho", "arm64-elf", "x86_64-pe", "x86_64-macho", "i686-elf"):
            result = subprocess.run([CC, src, "--stats", "--emit-" + target, "-o", work / target],
                                    capture_output=True, text=True, check=True, timeout=5)
            self.assertIn("vector_loops=12", result.stderr.split(), target)
        subprocess.run([CC, src, "--scalar", "-o", work / "ref"], check=True, timeout=5)
        # Start at index 3 so no element width is 16-byte aligned. INT64_MIN
        # makes the inclusive bound INT64_MAX, forcing the checked path.
        for arch, cpu, target in (("aarch64", "cortex-a53", "arm64-elf"),
                                  ("i386", "pentium3,+sse2", "i686-elf")):
            qemu = shutil.which(f"qemu-{arch}") or shutil.which(f"qemu-{arch}-static")
            if not qemu:
                continue
            for high in [0, 3, 6, 7, 8, 10, 11, 12, 34, 35, 36, 1028, 1050, 1051, -(1 << 63)]:
                with self.subTest(target=target, high=high):
                    ref = subprocess.run([work / "ref", str(high)], capture_output=True, timeout=3)
                    self.assertEqual(ref.returncode, 101 if high in (1051, -(1 << 63)) else 0)
                    got = subprocess.run([qemu, "-cpu", cpu, work / target, str(high)],
                                         capture_output=True, timeout=3)
                    self.assertEqual((got.returncode, got.stdout, got.stderr),
                                     (ref.returncode, ref.stdout, ref.stderr))

    def test_narrow_store_then_alias_reload_and_widening_sum(self):
        source = """
            fn update(a:vec32,b:vec32,start:i64,stop:i64,scale:i64) -> i64 {
                var sum = -7;
                for i in start..stop {
                    let x = a[i] ^ (scale - i);
                    a[i] = x * x + (x << 33);
                    let masked = b[i] | 0x80000000;
                    b[i] = (masked >> 64) + (masked >> 32);
                    sum = sum + masked;
                }
                return sum;
            }
            fn main() {
                let a = vec32(91);
                let b = vec32(91);
                for i in 0..91 { a[i]=1879048209*i; b[i]=i-157; }
                let lo = parse_int(arg(1));
                let hi = parse_int(arg(2));
                let scale = 0xfacefeed00000037;
                if argc()==4 { println(update(a,a,lo,hi,scale)); }
                else { println(update(a,b,lo,hi,scale)); }
                for i in 0..91 { println(a[i]); println(b[i]); }
            }
        """
        for exe in self.programs(source, 1, 1):
            for alias in (False, True):
                for lo, hi in [(9, 2), (-3, -3), (1, 16), (1, 17), (5, 38), (3, 91)]:
                    a = [1879048209 * i & MASK for i in range(91)]
                    b = [(i - 157) & MASK for i in range(91)]
                    dst = a if alias else b
                    total = -7
                    for i in range(lo, hi):
                        x = a[i] ^ (0xfacefeed00000037 - i)
                        a[i] = (x * x) & MASK
                        dst[i] |= 1 << 31
                        total += dst[i]
                    got = subprocess.check_output([*exe, str(lo), str(hi), *(["alias"] if alias else [])],
                                                  text=True, timeout=3)
                    self.assertEqual(list(map(int, got.split())), [total, *(v for p in zip(a, b) for v in p)])
            for lo, hi in ((-1, 20), (3, 92), (3, 2**63 - 1), (-2**63, 2**63 - 1)):
                fail = subprocess.run([*exe, str(lo), str(hi)], capture_output=True, timeout=3)
                self.assertEqual((fail.returncode, fail.stdout, fail.stderr),
                                 (101, b"", b"runtime error: index out of bounds\n"))

    def test_high_product_bits_sign_extension_and_truncating_store(self):
        source = """
            fn main() {
                let a = vec32(257);
                let b = buf(257);
                for i in 0..257 { a[i] = i * 0xfeddeedb; }
                var sum = 0x7fffffffffffffff;
                for i in 5..257 {
                    let v = a[i] * a[i];
                    let high = (v >> 37) ^ (~v >> 1);
                    sum = high + sum;
                    b[i] = -high;
                }
                println(sum);
                print(text(b,len(b)));
            }
        """
        expected = bytearray(257)
        total = 2**63 - 1
        for i in range(5, 257):
            v = signed((i * 0xfeddeedb & MASK)**2)
            high = (v >> 37) ^ (~v >> 1)
            total += high
            expected[i] = -high & 255
        for exe in self.programs(source, 1, 0):
            self.assertEqual(subprocess.check_output(exe, timeout=3), f"{signed(total)}\n".encode() + expected)

    def test_shift_or_sum_observes_overflow_out_of_the_low_word(self):
        source = """
            fn main() {
                let a = vec32(100);
                let b = vec32(100);
                for i in 0..100 { a[i] = i - 42; }
                for i in 0..100 { b[i] = (a[i] + 0x80000000) >> 32; }
                var total = 0;
                for i in 0..100 { total = total + (a[i] - 255); }
                println(total);
                for i in 0..100 { println(b[i]); }
            }
        """
        a = [(i - 42) & MASK for i in range(100)]
        expected = [sum(a) - 25500, *((x + 2**31) >> 32 for x in a)]
        for exe in self.programs(source, 2, 0):
            self.assertEqual(list(map(int, subprocess.check_output(exe, timeout=3).split())), expected)

    def test_ordered_dependencies_and_extra_effects_are_not_hoisted(self):
        source = """
            fn main() {
                let a = vec32(256);
                var s = 1;
                for i in 1..256 { a[i] = a[i - 1] + 1; }
                for i in 0..256 {
                    let saved = s;
                    s = s + a[i];
                    a[i] = saved ^ i;
                }
                println(s);
                println(a[255]);
                for i in 0..256 invariant i != 111; { a[i] = a[i] + 1; }
            }
        """
        for exe in self.programs(source, 0, 0):
            run = subprocess.run(exe, capture_output=True, timeout=3)
            self.assertEqual(run.returncode, 101)
            self.assertEqual(run.stdout, f"{1+sum(range(256))}\n{(1+sum(range(255)))^255}\n".encode())
            self.assertIn(b"invariant", run.stderr)

    def test_register_pressure_keeps_live_values_or_falls_back(self):
        for count in (14, 15, 20, 21, 30, 31):
            # Each literal is kept across iterations and the load needs one
            # register. The sum can overwrite it after its final use.
            terms = " + ".join(["a[i]", *(str(k) for k in range(1, count))])
            source = f"""
                fn main() {{
                    let a = vec32(51);
                    for i in 0..51 {{ a[i] = i; }}
                    for i in 0..51 {{ a[i] = {terms}; }}
                    for i in 0..51 {{ println(a[i]); }}
                }}
            """
            loops = int(count <= 30)
            for exe in self.programs(source, loops, loops, registers=count):
                got = subprocess.check_output(exe, text=True, timeout=3)
                self.assertEqual(list(map(int, got.split())), [i + sum(range(count)) for i in range(51)])

    def test_logical_right_shifts_and_non_matching_masks_across_widths(self):
        source = """
            fn main() {
                let a = vec(43);
                let out = vec(43);
                let b = vec32(43);
                let c = vec32(43);
                let d = vec32(43);
                let e = vec32(43);
                for i in 0..43 {
                    let v = if i == 0 { -9223372036854775808 }
                        else if i == 1 { -9223372036854775807 }
                        else if i == 2 { -1 }
                        else if i == 3 { 0 }
                        else if i == 4 { 1 }
                        else if i == 5 { 9223372036854775807 }
                        else if i == 6 { 0x80000000 }
                        else if i == 7 { 0x7fffffff }
                        else { (i * 0x517cc1b727220a95) ^ (0 - i) };
                    a[i] = v;
                    b[i] = v;
                    c[i] = (i * 0x9e3779b1) ^ 0x80000001;
                }
                var sum = 0;
                for i in 3..43 {
                    let x = a[i];
                    let s0 = -(x >> 63) + -(x >> -1) + -(x >> 127) + -(x >> 62);
                    let s1 = ((x >> 1) & 0x7fffffffffffffff) ^ (0x01ffffffffffffff & (x >> 7));
                    let s2 = ((x >> 31) & 0x1ffffffff) ^ ((x >> 32) & 0xffffffff) ^ ((x >> 33) & 0x7fffffff);
                    let s3 = ((x >> 63) & 1) ^ ((x >> 16) & 255) ^ (255 & (x >> 8));
                    let bad = ((x >> 16) & 0x0001000000000000) ^ ((x >> 63) & 2)
                            ^ ((x >> 1) & -1) ^ ((x >> 0) & 0) ^ ((x >> 64) & 0) ^ ((x >> 64) & -1);
                    out[i] = s0 + s1 + s2 + s3 + bad;
                    sum = sum + out[i];
                }
                // Unsigned vec32 inputs keep dword_lanes=true for LANE_LSR.
                for i in 3..43 {
                    let y = b[i];
                    d[i] = -(y >> 63) + ((y >> 7) & 0x01ffffffffffffff) + ((y >> 32) & 0xffffffff);
                }
                // Signed subtraction can go negative, so LANE_LSR must widen to 64-bit.
                for i in 3..43 {
                    e[i] = ((b[i] - c[i]) >> 1) & 0x7fffffffffffffff;
                }
                println(sum);
                for i in 0..43 { println(out[i]); println(d[i]); println(e[i]); }
            }
        """
        a = []
        for i in range(43):
            if i == 0:
                v = -(1 << 63)
            elif i == 1:
                v = -(1 << 63) + 1
            elif i == 2:
                v = -1
            elif i == 3:
                v = 0
            elif i == 4:
                v = 1
            elif i == 5:
                v = (1 << 63) - 1
            elif i == 6:
                v = 0x80000000
            elif i == 7:
                v = 0x7fffffff
            else:
                v = signed((i * 0x517cc1b727220a95) ^ (-i))
            a.append(v)
        b = [v & MASK for v in a]
        c = [((i * 0x9e3779b1) ^ 0x80000001) & MASK for i in range(43)]
        out = [0] * 43
        d = [0] * 43
        e = [0] * 43
        total = 0
        for i in range(3, 43):
            x = a[i]
            s0 = -(x >> 63) + -(x >> 63) + -(x >> 63) + -(x >> 62)
            s1 = ((x >> 1) & 0x7fffffffffffffff) ^ (0x01ffffffffffffff & (x >> 7))
            s2 = ((x >> 31) & 0x1ffffffff) ^ ((x >> 32) & 0xffffffff) ^ ((x >> 33) & 0x7fffffff)
            s3 = ((x >> 63) & 1) ^ ((x >> 16) & 255) ^ (255 & (x >> 8))
            bad = (((x >> 16) & (1 << 48)) ^ ((x >> 63) & 2) ^ ((x >> 1) & -1)
                   ^ ((x >> 0) & 0) ^ ((x >> 0) & 0) ^ ((x >> 0) & -1))
            out[i] = signed(s0 + s1 + s2 + s3 + bad)
            total = signed(total + out[i])
            d[i] = (-(b[i] >> 63) + ((b[i] >> 7) & 0x01ffffffffffffff) + ((b[i] >> 32) & 0xffffffff)) & MASK
            e[i] = (((b[i] - c[i]) >> 1) & 0x7fffffffffffffff) & MASK
        expected = [total]
        for i in range(43):
            expected.extend((out[i], d[i], e[i]))
        for exe in self.programs(source, 3, 1):
            got = subprocess.check_output(exe, text=True, timeout=3)
            self.assertEqual(list(map(int, got.split())), expected)

        # Verify AArch64 direct emission uses USHR (0x6f...) and not SSHR (0x4f...) for LANE_LSR.
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        work = Path(folder.name)
        lsr_src = work / "lsr.gd"
        lsr_src.write_text("""
            fn main() {
                let a = vec(32); let out = vec(32);
                for i in 0..32 { a[i] = -i - 1; }
                for i in 0..32 { out[i] = -(a[i] >> 63); }
                println(out[5]);
            }
        """)
        for target in ("--emit-arm64-elf", "--emit-arm64-pe", "--emit-arm64-macho"):
            out_bin = work / target.removeprefix("--emit-")
            subprocess.run([CC, lsr_src, target, "-o", out_bin], check=True, timeout=5)
            words = struct.unpack(f"<{len(out_bin.read_bytes()) // 4}I",
                                  out_bin.read_bytes()[: len(out_bin.read_bytes()) // 4 * 4])
            ushr = [w for w in words if (w & 0xfffffc00) == 0x6f410400]
            sshr = [w for w in words if (w & 0xfffffc00) == 0x4f410400]
            self.assertTrue(ushr, target)
            self.assertFalse(sshr, target)

    def test_ternary_bitwise_ops_symmetry_and_register_aliasing(self):
        # Cover all 18 (op1, op2, inv) shapes in both operand orders, 2-input AND-NOT,
        # live-operand preservation across dst==a/b/c/distinct, self-aliasing, and nested LANE_LSR.
        source = """
            fn main() {
                let n = 41;
                let a = vec(n); let b = vec(n); let c = vec(n);
                let out1 = vec(n); let out2 = vec(n); let out3 = vec(n);
                for i in 0..n {
                    a[i] = (i * 0x123456789abcdef1) ^ -0x5555555555555555;
                    b[i] = (i * 0x0fedcba987654321) + 0x7000000000000003;
                    c[i] = -(i * 0x243f6a8885a308d3) ^ i;
                }
                for i in 3..n {
                    let x = a[i];
                    let y = b[i];
                    let z = c[i];
                    // Both operand orders across &/|/^ and negated inners.
                    let t0 = (x & (y & z)) ^ ((y | z) & x);
                    let t1 = t0 ^ (x & (y ^ z)) ^ (x | (y & z));
                    let t2 = t1 ^ (x | (y | z)) ^ ((y ^ z) | x);
                    let t3 = t2 ^ (x ^ (y & z)) ^ ((y | z) ^ x);
                    let t4 = t3 ^ (x ^ (y ^ z)) ^ (x & ~(y & z));
                    let t5 = t4 ^ (~(y | z) & x) ^ (x & ~(y ^ z));
                    let t6 = t5 ^ (x | ~(y & z)) ^ (~(y | z) | x);
                    let t7 = t6 ^ (x | ~(y ^ z)) ^ (x ^ ~(y & z));
                    let t8 = t7 ^ (~(y | z) ^ x) ^ (x ^ ~(y ^ z));
                    let t9 = t8 ^ (x & ~y) ^ (~z & x);
                    // Live-value preservation: x, y, z are all used again below.
                    out1[i] = t9 ^ x ^ y ^ z;
                }
                // Force dst == a, dst == b, dst == c, self-aliasing, and nested LANE_LSR.
                for i in 3..n {
                    let x = a[i] + 1;
                    let y = b[i] - 3;
                    let z = c[i] + 5;
                    let ka = (x + 1) | ~(y | z);
                    let kb = ka ^ (x | ~((y + 1) | z));
                    let kc = kb ^ (x | ~(y | (z + 1)));
                    let s0 = kc ^ (x | ~(x | y)) ^ (y ^ (z & z));
                    let s1 = s0 ^ (z & ~(x ^ x)) ^ (x & ~x);
                    let s2 = s1 ^ (x ^ ((y >> 63) & 1)) ^ (y ^ ((z >> 16) & 255));
                    out2[i] = s2 ^ (z & ~((x >> 63) & 1));
                    out3[i] = x + y + z;
                }
                for i in 0..n { println(out1[i]); println(out2[i]); println(out3[i]); }
            }
        """
        n = 41
        a = [signed((i * 0x123456789abcdef1) ^ -0x5555555555555555) for i in range(n)]
        b = [signed((i * 0x0fedcba987654321) + 0x7000000000000003) for i in range(n)]
        c = [signed(-(i * 0x243f6a8885a308d3) ^ i) for i in range(n)]
        out1, out2, out3 = [0] * n, [0] * n, [0] * n
        for i in range(3, n):
            x, y, z = a[i], b[i], c[i]
            t0 = (x & (y & z)) ^ ((y | z) & x)
            t1 = (x & (y ^ z)) ^ (x | (y & z))
            t2 = (x | (y | z)) ^ ((y ^ z) | x)
            t3 = (x ^ (y & z)) ^ ((y | z) ^ x)
            t4 = (x ^ (y ^ z)) ^ (x & ~(y & z))
            t5 = (~(y | z) & x) ^ (x & ~(y ^ z))
            t6 = (x | ~(y & z)) ^ (~(y | z) | x)
            t7 = (x | ~(y ^ z)) ^ (x ^ ~(y & z))
            t8 = (~(y | z) ^ x) ^ (x ^ ~(y ^ z))
            t9 = (x & ~y) ^ (~z & x)
            out1[i] = signed(t0 ^ t1 ^ t2 ^ t3 ^ t4 ^ t5 ^ t6 ^ t7 ^ t8 ^ t9 ^ x ^ y ^ z)
            x2, y2, z2 = signed(a[i] + 1), signed(b[i] - 3), signed(c[i] + 5)
            ka = signed(x2 + 1) | ~(y2 | z2)
            kb = x2 | ~(signed(y2 + 1) | z2)
            kc = x2 | ~(y2 | signed(z2 + 1))
            self_ops = (x2 | ~(x2 | y2)) ^ (y2 ^ (z2 & z2)) ^ (z2 & ~(x2 ^ x2)) ^ (x2 & ~x2)
            with_lsr = (x2 ^ ((y2 >> 63) & 1)) ^ (y2 ^ ((z2 >> 16) & 255)) ^ (z2 & ~((x2 >> 63) & 1))
            out2[i] = signed(ka ^ kb ^ kc ^ self_ops ^ with_lsr)
            out3[i] = signed(x2 + y2 + z2)
        expected = []
        for i in range(n):
            expected.extend((out1[i], out2[i], out3[i]))
        for exe in self.programs(source, 2, 0):
            got = subprocess.check_output(exe, text=True, timeout=3)
            self.assertEqual(list(map(int, got.split())), expected)

    def test_ternary_bitwise_preserves_dword_lanes_and_tracks_upper_bits(self):
        # Loops 1 and 2 must keep dword_lanes=true; loop 3 observes sign-extended high bits
        # from ~(b|c) through >> 1 and a widening sum, so it must fall back to 64-bit lanes.
        source = """
            fn main() {
                let n = 67;
                let a = vec32(n); let b = vec32(n); let c = vec32(n);
                let out1 = vec32(n); let out2 = buf(n); let out3 = vec32(n);
                for i in 0..n {
                    a[i] = i * 0x10203041 + 7;
                    b[i] = i * 0x05060709 - 13;
                    c[i] = i * 0x80000003 ^ 0x5a5a5a5a;
                }
                var sum1 = 0;
                for i in 3..n {
                    let v = a[i] ^ (b[i] & c[i]);
                    let w = a[i] & ~(b[i] | c[i]);
                    out1[i] = (v >> 1) ^ (a[i] | ~(b[i] | c[i]));
                    sum1 = sum1 + (v ^ w);
                }
                var sum2 = 0;
                for i in 3..n {
                    let u = (a[i] & 255) & ~(b[i] | c[i]);
                    out2[i] = u ^ (c[i] & ~b[i]);
                    sum2 = sum2 + u;
                }
                var sum3 = 0;
                for i in 3..n {
                    let neg = a[i] | ~(b[i] | c[i]);
                    out3[i] = neg >> 1;
                    sum3 = sum3 + neg;
                }
                println(sum1); println(sum2); println(sum3);
                for i in 0..n { println(out1[i]); println(out2[i]); println(out3[i]); }
            }
        """
        n = 67
        a = [(i * 0x10203041 + 7) & MASK for i in range(n)]
        b = [(i * 0x05060709 - 13) & MASK for i in range(n)]
        c = [((i * 0x80000003) ^ 0x5a5a5a5a) & MASK for i in range(n)]
        out1, out2, out3 = [0] * n, [0] * n, [0] * n
        sum1 = sum2 = sum3 = 0
        for i in range(3, n):
            v = a[i] ^ (b[i] & c[i])
            w = a[i] & ~(b[i] | c[i])
            out1[i] = ((v >> 1) ^ (a[i] | ~(b[i] | c[i]))) & MASK
            sum1 = signed(sum1 + (v ^ w))
            u = (a[i] & 255) & ~(b[i] | c[i])
            out2[i] = (u ^ (c[i] & ~b[i])) & 255
            sum2 = signed(sum2 + u)
            neg = a[i] | ~(b[i] | c[i])
            out3[i] = (neg >> 1) & MASK
            sum3 = signed(sum3 + neg)
        expected = [sum1, sum2, sum3]
        for i in range(n):
            expected.extend((out1[i], out2[i], out3[i]))
        for exe in self.programs(source, 3, 2):
            got = subprocess.check_output(exe, text=True, timeout=3)
            self.assertEqual(list(map(int, got.split())), expected)

    def test_qword_trip_count_threshold_tails_aliasing_and_traps(self):
        source = """
            fn run(a:vec, b:vec, lo:i64, hi:i64) -> i64 {
                var total = -19;
                for i in lo..hi {
                    let x = a[i];
                    let y = b[i];
                    let t = (x | ~(y | i)) ^ (-(x >> 63));
                    a[i] = t + ((y >> 5) & 0x07ffffffffffffff);
                    b[i] = (a[i] ^ (x & y)) + 1;
                    total = total + b[i];
                }
                return total;
            }
            fn main() {
                let n = 40;
                let a = vec(n); let b = vec(n);
                for i in 0..n { a[i] = i * 0x1122334455667789 - 100; b[i] = -i * 17 - 3; }
                let lo = parse_int(arg(1));
                let hi = parse_int(arg(2));
                if argc() == 4 { println(run(a, a, lo, hi)); }
                else { println(run(a, b, lo, hi)); }
                for i in 0..n { println(a[i]); println(b[i]); }
            }
        """
        for exe in self.programs(source, 1, 0):
            for alias in (False, True):
                for count in (0, 1, 7, 8, 9, 12, 15, 16, 17, 23, 24, 31, 32, 33):
                    lo, hi = 3, 3 + count
                    a = [signed(i * 0x1122334455667789 - 100) for i in range(40)]
                    b = [signed(-i * 17 - 3) for i in range(40)]
                    dst_b = a if alias else b
                    total = -19
                    for i in range(lo, hi):
                        x, y = a[i], dst_b[i]
                        t = (x | ~(y | i)) ^ (-(x >> 63))
                        a[i] = signed(t + ((y >> 5) & 0x07ffffffffffffff))
                        dst_b[i] = signed((a[i] ^ (x & y)) + 1)
                        total = signed(total + dst_b[i])
                    got = subprocess.check_output(
                        [*exe, str(lo), str(hi), *(["alias"] if alias else [])],
                        text=True, timeout=3,
                    )
                    self.assertEqual(
                        list(map(int, got.split())),
                        [total, *(v for p in zip(a, b) for v in p)],
                        (exe, alias, count),
                    )
            for lo, hi in ((-1, 12), (3, 41), (3, 2**63 - 1), (-2**63, 2**63 - 1)):
                fail = subprocess.run([*exe, str(lo), str(hi)], capture_output=True, timeout=3)
                self.assertEqual((fail.returncode, fail.stdout, fail.stderr),
                                 (101, b"", b"runtime error: index out of bounds\n"))

    def test_ternary_and_lsr_under_register_pressure_and_parallel_workers(self):
        # Verify lane_c liveness release at exact register limits 14/15, 20/21, 30/31.
        for count in (14, 15, 20, 21, 30, 31):
            # Left-associative additions keep each literal in its own splat register.
            terms = " + ".join(["b[i]", *(str(k) for k in range(1, count - 2))])
            source = f"""
                fn main() {{
                    let a = vec(35); let b = vec(35);
                    for i in 0..35 {{ a[i] = -i - 1; b[i] = i * 13 + 7; }}
                    for i in 0..35 {{
                        let u = -(a[i] >> 63);
                        let v = (b[i] >> 3) & 0x1fffffffffffffff;
                        let w = {terms};
                        a[i] = u | ~(v | w);
                    }}
                    for i in 0..35 {{ println(a[i]); }}
                }}
            """
            expected = []
            extra_sum = sum(range(1, count - 2))
            for i in range(35):
                ai, bi = -i - 1, i * 13 + 7
                u = -(ai >> 63)
                v = (bi >> 3) & 0x1fffffffffffffff
                w = signed(bi + extra_sum)
                expected.append(signed(u | ~(v | w)))
            # Peak registers = (count - 3) literals + 3 live temps (u, v, w) = count.
            for exe in self.programs(source, int(count <= 30), 0, registers=count):
                got = subprocess.check_output(exe, text=True, timeout=3)
                self.assertEqual(list(map(int, got.split())), expected, (count, exe))

        # Parallel workers combined with LANE_LSR + LANE_TERN + wrapping reduction.
        par_source = """
            fn main() {
                let n = 40971;
                let a = vec(n); let b = vec(n);
                for i in 0..n { a[i] = i * 0x1020304050607081 - 19; b[i] = -i * 11 - 1; }
                var sum = 13;
                for i in 5..n {
                    let x = a[i];
                    let y = b[i];
                    let t = (x | ~(y | i)) ^ ((x >> 1) & 0x7fffffffffffffff) ^ (-(y >> 63));
                    a[i] = t ^ (x & ~y);
                    sum = sum + a[i];
                }
                println(sum);
                println(a[5]); println(a[20480]); println(a[n - 1]);
            }
        """
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        work = Path(folder.name)
        src = work / "par.gd"
        src.write_text(par_source)
        ref_bin = work / "scalar"
        subprocess.run([CC, src, "--scalar", "-o", ref_bin], check=True, timeout=5)
        ref_out = subprocess.check_output([ref_bin], text=True, timeout=5)
        for flags in ([], ["--avx2"], ["--sse2"]):
            exe = work / ("par_" + "_".join(flags or ["native"]))
            res = subprocess.run([CC, src, "--workers", "4", *flags, "--stats", "-o", exe],
                                 capture_output=True, text=True, check=True, timeout=5)
            stats = dict(field.split("=") for field in res.stderr.split())
            self.assertEqual(int(stats["parallel_loops"]), 2, flags)
            self.assertEqual(int(stats["lane_loops"]), 0 if flags == ["--sse2"] else 1, flags)
            self.assertEqual(subprocess.check_output([exe], text=True, timeout=5), ref_out, flags)
