"""Behavioral regressions for x86-64 direct-destination emission, scaled LEA,
strided range versioning, SI/DI loop promotion, bound coalescing, and lanes coexistence."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CC = Path(os.environ.get("GORDONC", str(ROOT / "bin/gordonc")))
U64_MASK = (1 << 64) - 1
I64_MIN = -(1 << 63)


def s64(value: int) -> int:
    value &= U64_MASK
    return value - (1 << 64) if value >= (1 << 63) else value


class ScalarLoops(unittest.TestCase):
    def build_modes(self, source: str, *, modes=(("default", ()), ("avx2", ("--avx2",)),
                                                 ("sse2", ("--sse2",)), ("scalar", ("--scalar",)))):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        work = Path(tmp.name)
        src = work / "case.gd"
        src.write_text(source, encoding="utf-8")
        built = {}
        for name, flags in modes:
            exe = work / f"prog_{name}"
            res = subprocess.run(
                [CC, "--stats", *flags, src, "-o", exe],
                check=True,
                text=True,
                capture_output=True,
                timeout=15,
            )
            stats = dict(item.split("=", 1) for item in res.stderr.split() if "=" in item)
            built[name] = (exe, stats)
        return built

    def assert_all_match(self, built, args, expected=None):
        ref = expected
        for name, (exe, _) in built.items():
            res = subprocess.run([exe, *map(str, args)], capture_output=True, text=True, timeout=10)
            got = (res.returncode, res.stdout, res.stderr)
            if ref is None:
                ref = got
            else:
                self.assertEqual(got, ref, (name, args, ref, got))

    def test_signed_parity_reuse_and_nonnegative_quotients(self):
        built = self.build_modes("""
            fn check(x: i64) {
                var answer = 0;
                if x % 2 == 0 { answer = x * 3 + 1; } else { answer = x * 5; }
                if (x & 1) != 0 { answer = answer + 7; } else { answer = 0; }
                println(answer);
                println(if x % 2 != 0 { x % 2 } else { x });
                var total = 0;
                for i in 0..17 {
                    total = total + i / 8 + i % 4 + (x & 127) / 2 + x / 8 + x % 4;
                }
                println(total);
                while true {
                    if x % 2 == 0 { break; }
                    let r = x % 2;
                    println(r);
                    break;
                }
            }
            fn main() {
                check(-9223372036854775807 - 1);
                check(-11);
                check(0);
                check(65);
                check(9223372036854775807);
            }
        """)
        self.assert_all_match(built, ())

    def test_affine_skip_masks_and_loop_dependencies(self):
        built = self.build_modes("""
            fn jump(n: i64, s: i64, a: i64, b: i64) -> i64 {
                if n <= 0 { return s; }
                let t = (s * a + b) & 0x1ffffffff;
                return jump(n - 1, t, a, b);
            }
            fn main() {
                let a = parse_int(arg(1));
                let b = parse_int(arg(2));
                for trips in -1..39 {
                    var s = -9223372036854775807;
                    println(jump(trips, s, a, b));
                    var n = trips;
                    while n > 0 { s = (s * a + b) & 0x1ffffffff; n = n - 1; }
                    println(s); println(n);
                    for i in -1..trips { s = s * a + b; }
                    println(s);
                    for i in 0..trips { s = s * i + b; }
                    for i in 0..trips { s = (s * a + b) & 0x567; }
                    println(s);
                }
            }
        """)
        for args in [(0, -1), (1, 0), (-1, 9223372036854775807), (1103515245, 12345)]:
            self.assert_all_match(built, args)

    def test_repeated_sum_with_tails_wrapping_and_mutation(self):
        built = self.build_modes("""
            fn main() {
                let a = vec(333);
                for i in 0..333 { a[i] = (i * 7 + 15) % 39; }
                for i in 0..333 { println(a[i]); }
                for size in 0..34 {
                    let v = vec(size);
                    for i in 0..size { v[i] = i * 9223372036854775807; }
                    for passes in -1..4 {
                        var p = 0;
                        var s = -17;
                        while p < passes {
                            for i in 0..len(v) { s = s - v[i]; }
                            p = p + 1;
                        }
                        println(p); println(s);
                        var u = 1u64;
                        for j in 0..passes {
                            for i in 0..len(v) { u = u + u64(v[i]); }
                        }
                        println(i64(u));
                        for j in 0..passes {
                            for i in 0..len(v) { s = s + v[i]; v[i] = i; }
                        }
                        println(s);
                    }
                }
            }
        """)
        self.assert_all_match(built, ())

    def test_parity_signed_overflow_and_wrapped_counter(self):
        built = self.build_modes("""
            fn steps(start: i64) -> i64 {
                var n = start;
                var s = 0;
                while n != 1 {
                    if n % 2 == 0 { n = n / 2; } else { n = n * 3 + 1; }
                    s = s + 1;
                }
                return s;
            }
            fn stop(start: i64) {
                var n = start;
                var s = 9223372036854775806;
                while n > 1 {
                    if (n & 1) == 0 { n = n / 2; s = s + 1; }
                    else { n = n * 3 + 1; s = s + 1; }
                }
                println(n); println(s);
            }
            fn main() {
                // The first odd update wraps from a negative input to 2.
                for i in 0..513 { println(steps(if i == 0 { -6148914691236517205 } else { i })); }
                stop(-9223372036854775807 - 1); stop(-7); stop(0); stop(1); stop(27);
                stop(3074457345618258603); stop(6148914691236517205);
                stop(6148914691236517207);
            }
        """)
        self.assert_all_match(built, ())

    def test_adjacent_checked_stores_and_forwarded_loop_exit(self):
        built = self.build_modes("""
            fn main() {
                let n = parse_int(arg(1));
                let m = parse_int(arg(2));
                let a = vec(n);
                let b = vec(n);
                let c = vec32(m);
                var k = n - 1;
                b[k] = -9223372036854775807 - 1;
                while k >= 0 {
                    a[k] = 9;
                    b[k] = b[k] - 1;
                    if b[k] > 0 { break; }
                    k = k - 1;
                }
                println(k);
                for i in 0..n {
                    a[i] = 1;
                    c[i] = c[i] - 1;
                    if c[i] > 0 { continue; }
                    println(i);
                }
                println(c[k]);
            }
        """)
        for sizes in [(4, 4), (4, 5), (4, 3), (0, 0)]:
            self.assert_all_match(built, sizes)

    def test_fannkuch_small_permutations(self):
        source = ROOT / "bench/upstream/gordon/clbg/fannkuch-redux/main.gd"
        if not source.is_file():
            self.skipTest("upstream ports are excluded from the release archive")
        built = self.build_modes(source.read_text(encoding="utf-8"))
        for n in (0, 1, 2, 5, 7, 8):
            self.assert_all_match(built, (n,))

    def test_prefix_swaps_copy_and_shift_boundaries(self):
        source = """
            fn run(n: i64, bound: i64) {
                let a = vec(n);
                let b = vec(n);
                for i in 0..n { b[i] = (i + 1) % n; }
                for i in 0..n { a[i] = b[i]; }
                var flips = 0;
                while true {
                    let k = a[0];
                    if k == 0 { break; }
                    let half = (k + 1) >> 1;
                    for i in 0..half {
                        let tmp = a[i]; a[i] = a[k - i]; a[k - i] = tmp;
                    }
                    flips = flips + 1;
                }
                println(flips);
                for i in 0..n { println(a[i]); }
                var i = 0;
                while i < bound {
                    let j = i + 1;
                    a[i] = a[j];
                    i = j;
                }
                println(i);
                for j in 0..n { println(a[j]); }
                for j in 0..n {
                    let tmp = b[j]; b[j] = b[bound - j]; b[bound - j] = tmp;
                }
                for j in 0..n { println(b[j]); }
            }
            fn main() { run(parse_int(arg(1)), parse_int(arg(2))); }
        """
        for kind in ("vec", "vec32"):
            built = self.build_modes(source.replace("vec(", kind + "("))
            for n in (0, 1, 2, 7, 8, 9, 10, 15, 16, 17, 31):
                self.assert_all_match(built, (n, n - 1))
            for bound in (-1, 3, 8):
                self.assert_all_match(built, (8, bound))

    def test_checked_recursive_sort_and_visible_partition_effects(self):
        sort = """
            fn sort(a: vec, lo: i64, hi: i64) {
                if lo >= hi { return; }
                let pivot = a[lo + ((hi - lo) >> 1)];
                var l = lo;
                var r = hi;
                while l <= r {
                    while a[l] < pivot { l = l + 1; }
                    while a[r] > pivot { r = r - 1; }
                    if l <= r {
                        let t = a[l]; a[l] = a[r]; a[r] = t;
                        l = l + 1; r = r - 1;
                    }
                }
                if lo < r { sort(a, lo, r); }
                if l < hi { sort(a, l, hi); }
            }
        """
        main = """
            fn main() {
                let n = parse_int(arg(1));
                let a = vec(n + 2);
                for mode in 0..6 {
                    for i in 0..len(a) {
                        var x = 7;
                        if mode == 1 { x = i; }
                        if mode == 2 { x = n - i; }
                        if mode == 3 { x = i % 5; }
                        if mode == 4 { x = i * 0x9e3779b97f4a7c15; }
                        if mode == 5 { x = (i & 1) + 9223372036854775807; }
                        a[i] = x;
                    }
                    sort(a, 1, n);
                    for i in 0..len(a) { println(a[i]); }
                }
                sort(a, parse_int(arg(2)), parse_int(arg(3)));
            }
        """
        for program in [sort + main, sort + main.replace("a[i] = x;", "a[i] = x & 0xffffffff;")]:
            built = self.build_modes(program)
            for n in (0, 1, 64, 65, 66, 79, 80, 81, 127, 255, 511, 2049):
                self.assert_all_match(built, (n, n, 0))
            self.assert_all_match(built, (100, -1, 99))
            self.assert_all_match(built, (100, 0, 102))
        visible = sort.replace("if lo < r", "println(r); if lo < r")
        self.assert_all_match(self.build_modes(visible + main), (83, 0, 82))

    def test_scaled_lea_direct_dest_all_registers_and_u64_boundaries(self):
        # Exercises scaled_regs (*2/4/8, <<1/2/3, with/without base, disp8/disp32)
        # across >8 live registers including R12/R13, self-referential updates, and u64 ops.
        source = r"""
            fn lea_and_arith(a: i64, b: i64, c: i64, d: i64, e: i64, f: i64) -> i64 {
                var r0 = a; var r1 = b; var r2 = c; var r3 = d;
                var r4 = e; var r5 = f; var r6 = a ^ 5; var r7 = b + 7;
                var r8 = c - 3;
                var u = u64(a);
                var acc = 0;
                for i in 0..8 {
                    let s0 = r0 + r1 * 2;
                    let s1 = r1 + r2 * 4;
                    let s2 = r2 + r3 * 8;
                    let s3 = r3 * 4 + 17;
                    let s4 = r2 * 8 + 1000;
                    let s5 = r1 * 2 + 0;
                    let s6 = (r2 << 2) + r1;
                    let s7 = (r3 << 3) + r2;
                    let s8 = (r2 << 1) + 5;
                    let s9 = r4 + (r5 << 2);
                    let s10 = r6 + (r7 * 8);
                    let s11 = 33 + r8 * 4;
                    let s12 = 4 * r1 + r2;
                    r0 = (r0 ^ s0) + s1;
                    r1 = s2 - r1;
                    r2 = r2 - (s3 + s4);
                    r3 = (r3 * 1) ^ (r3 * 2) ^ (r3 * 4) ^ (r3 * 8) ^ (r3 * 16) ^ (r3 * 0);
                    r4 = ((r4 >> 1) & 0x7fffffffffffffff) ^ (0x01ffffffffffffff & (r5 >> 7));
                    r5 = r5 + r1 * 4;
                    u = (u >> 1u64) ^ (u >> 63u64) ^ (u << 1u64) ^ (u * 4u64) ^ (u + 0x80000000u64);
                    acc = acc ^ s5 ^ s6 ^ s7 ^ s8 ^ s9 ^ s10 ^ s11 ^ s12 ^ r0 ^ r1 ^ r2 ^ r3 ^ r4 ^ r5 ^ i64(u) ^ i;
                    r6 = r6 + 1; r7 = r7 + 2; r8 = r8 + 3;
                }
                return acc;
            }
            fn main() {
                println(lea_and_arith(-9223372036854775807 - 1, 9223372036854775807, -1, 11, 13, 17));
                println(lea_and_arith(3, 5, 7, 11, 13, 17));
            }
        """
        built = self.build_modes(source)
        self.assert_all_match(built, ())

    def test_eval_order_trap_precedence_and_str_avoids_register(self):
        # Preserves global mutation order, OOB vs div/0 trap precedence, a[oob] * 0/1/2,
        # generate_in_cx fallback, out-of-range shift counts, and STR equality in assigns.
        source = r"""
            var g: i64 = 10;
            fn bump(k: i64) -> i64 { print(k); print(":"); g = g + k; return g; }

            fn main() {
                let mode = arg(1);
                let a = vec(3);
                a[0] = -9223372036854775807 - 1;
                a[1] = 9223372036854775807;
                a[2] = -1;
                if mode == "order" {
                    var r = g + bump(1);
                    r = (g + bump(2)) + r;
                    var x = ((a[2] >> 65) & 0x7fffffffffffffff) ^ (a[1] * 2147483648) ^ (a[0] * -2147483648);
                    let eq = (arg(1) == "order");
                    x = (x + 1) + (if eq { 7 } else { 3 });
                    println(r);
                    println(x);
                } else if mode == "oob_div" {
                    var r = 0;
                    r = a[parse_int(arg(2))] + (10 / parse_int(arg(3)));
                    println(r);
                } else if mode == "div_oob" {
                    var r = 0;
                    r = (10 / parse_int(arg(3))) + a[parse_int(arg(2))];
                    println(r);
                } else if mode == "mul0" {
                    var r = 0;
                    r = a[parse_int(arg(2))] * 0;
                    println(r);
                } else if mode == "mul1" {
                    var r = 0;
                    r = a[parse_int(arg(2))] * 1;
                    println(r);
                }
            }
        """
        built = self.build_modes(source)
        for args in (("order",), ("oob_div", "5", "0"), ("div_oob", "5", "0"),
                     ("mul0", "5"), ("mul1", "5")):
            self.assert_all_match(built, args)

    def test_strided_version_range_guards_overflow_cse_and_error_order(self):
        source = r"""
            fn mark(tag: i64, x: i64) -> i64 { print(tag); print(":"); print(x); print(" "); return x; }
            fn mixed_guards(a: vec, b: vec, c: vec, base: i64, stride: i64, lo: i64, hi: i64) -> i64 {
                var s = 0;
                for i in lo..hi {
                    s = s + a[base + i * stride] + b[base + (i << 2)] + c[base + (i + 1) * 3] + a[base + i];
                }
                return s;
            }
            fn unit_cse(a: vec, b: vec, c: vec, base: i64, lo: i64, hi: i64) -> i64 {
                var s = 0;
                for i in lo..hi {
                    s = s + a[base + i] + b[base + i] + c[base + i];
                }
                return s;
            }
            fn err_order(a: vec, b: vec, lo: i64, hi: i64, div_at: i64) -> i64 {
                var s = 0;
                for i in lo..hi {
                    a[i * 4] = mark(1, i);
                    if i == div_at { s = s + 10 / (i - div_at); }
                    b[i * 4] = mark(2, i);
                    s = s + a[i * 4] + b[i * 4];
                }
                return s;
            }
            fn main() {
                let mode = arg(1);
                let p1 = parse_int(arg(2));
                let p2 = parse_int(arg(3));
                let p3 = parse_int(arg(4));
                let p4 = parse_int(arg(5));
                let p5 = parse_int(arg(6));
                if mode == "mix" {
                    let a = vec(p5); let b = vec(24); let c = vec(24);
                    for i in 0..p5 { a[i] = i + 1; }
                    for i in 0..24 { b[i] = i + 2; c[i] = i + 3; }
                    println(mixed_guards(a, b, c, p1, p2, p3, p4));
                } else if mode == "cse" {
                    let a = vec(p4); let b = vec(p5); let c = vec(p4);
                    for i in 0..p4 { a[i] = i + 1; c[i] = i + 3; }
                    for i in 0..p5 { b[i] = i + 2; }
                    println(unit_cse(a, b, c, p1, p2, p3));
                } else {
                    let a = vec(p1); let b = vec(p2);
                    println(err_order(a, b, 0, 5, p3));
                }
            }
        """
        built = self.build_modes(source)
        self.assertGreaterEqual(int(built["default"][1]["versioned_ranges"]), 3)

        def mix_sum(base, stride, lo, hi):
            return sum((base + i * stride + 1) + (base + i * 4 + 2) + (base + (i + 1) * 3 + 3) + (base + i + 1)
                       for i in range(lo, hi))

        cases = [
            (("mix", "0", "3", "0", "4", "10"), (0, f"{mix_sum(0, 3, 0, 4)}\n", "")),
            (("mix", "10", "-2", "0", "3", "13"), (0, f"{mix_sum(10, -2, 0, 3)}\n", "")),
            (("mix", "2", "0", "0", "4", "10"), (0, f"{mix_sum(2, 0, 0, 4)}\n", "")),
            (("mix", "0", "2", str(I64_MIN), str(I64_MIN + 2), "20"),
             (101, "", "runtime error: index out of bounds\n")),
            (("mix", "0", str(1 << 40), "0", str(1 << 30), "20"),
             (101, "", "runtime error: index out of bounds\n")),
            (("cse", "0", "0", "5", "10", "4"), (101, "", "runtime error: index out of bounds\n")),
            (("cse", "0", "0", "5", "5", "5"), (0, f"{sum(3 * i + 6 for i in range(5))}\n", "")),
            (("err", "20", "8", "99", "0", "0"),
             (101, "1:0 2:0 1:1 2:1 1:2 ", "runtime error: index out of bounds\n")),
            (("err", "20", "8", "2", "0", "0"),
             (101, "1:0 2:0 1:1 2:1 1:2 ", "runtime error: division by zero\n")),
            (("err", "8", "20", "2", "0", "0"),
             (101, "1:0 2:0 1:1 2:1 ", "runtime error: index out of bounds\n")),
        ]
        for args, exp in cases:
            self.assert_all_match(built, args, exp)

    def test_strided_recurrence_does_not_trigger_unit_carry_element(self):
        # Strided versioned loops must never cache shifted bases or trigger unit-stride carry_element.
        source = r"""
            fn step2(a: vec, base: i64, lo: i64, hi: i64) {
                for i in lo..hi { a[base + i * 2] = a[base + i * 2 - 1] + 10; }
            }
            fn step4(a: vec32, lo: i64, hi: i64) {
                for i in lo..hi { a[i << 2] = a[(i << 2) - 1] * 3; }
            }
            fn step8(a: buf, lo: i64, hi: i64) {
                for i in lo..hi { a[i * 8] = a[i * 8 - 1] ^ 5; }
            }
            fn unit_with_strided_term(a: vec, b: vec, lo: i64, hi: i64) {
                for i in lo..hi { a[i] = a[i - 1] + b[i * 4]; }
            }
            fn main() {
                let mode = arg(1);
                let base = parse_int(arg(2));
                let lo = parse_int(arg(3));
                let hi = parse_int(arg(4));
                if mode == "s2" {
                    let a = vec(20);
                    for k in 0..20 { a[k] = k + 1; }
                    step2(a, base, lo, hi);
                    for k in 0..20 { println(a[k]); }
                } else if mode == "s4" {
                    let a = vec32(20);
                    for k in 0..20 { a[k] = k + 1; }
                    step4(a, lo, hi);
                    for k in 0..20 { println(a[k]); }
                } else if mode == "s8" {
                    let a = buf(40);
                    for k in 0..40 { a[k] = k + 1; }
                    step8(a, lo, hi);
                    for k in 0..40 { println(a[k]); }
                } else {
                    let a = vec(8); let b = vec(32);
                    for k in 0..8 { a[k] = k + 1; }
                    for k in 0..32 { b[k] = k * 2 + 1; }
                    unit_with_strided_term(a, b, lo, hi);
                    for k in 0..8 { println(a[k]); }
                }
            }
        """
        built = self.build_modes(source)
        self.assertGreaterEqual(int(built["default"][1]["versioned_ranges"]), 4)

        def oracle(mode, base, lo, hi):
            if mode == "s2":
                a = [k + 1 for k in range(20)]
                for i in range(lo, hi):
                    idx, prev = s64(base + i * 2), s64(base + i * 2 - 1)
                    if not (0 <= idx < 20 and 0 <= prev < 20):
                        return (101, "", "runtime error: index out of bounds\n")
                    a[idx] = s64(a[prev] + 10)
                return (0, "".join(f"{v}\n" for v in a), "")
            if mode == "s4":
                a = [k + 1 for k in range(20)]
                for i in range(lo, hi):
                    a[i * 4] = (a[i * 4 - 1] * 3) & 0xFFFFFFFF
                return (0, "".join(f"{v}\n" for v in a), "")
            if mode == "s8":
                a = [k + 1 for k in range(40)]
                for i in range(lo, hi):
                    a[i * 8] = (a[i * 8 - 1] ^ 5) & 0xFF
                return (0, "".join(f"{v}\n" for v in a), "")
            a = [k + 1 for k in range(8)]
            b = [k * 2 + 1 for k in range(32)]
            for i in range(lo, hi):
                a[i] = s64(a[i - 1] + b[i * 4])
            return (0, "".join(f"{v}\n" for v in a), "")

        for mode, base, lo, hi in (("s2", 0, 1, 8), ("s2", 100, -49, -41),
                                   ("s2", 20000000, -9999999, -9999991), ("s2", 0, 1, 11),
                                   ("s4", 0, 1, 5), ("s8", 0, 1, 5), ("mix", 0, 1, 8)):
            self.assert_all_match(built, (mode, base, lo, hi), oracle(mode, base, lo, hi))

    def test_loop_promotion_set_flags_packed_stats_and_body_locals(self):
        # Covers T_OR set_flags (positive/negative set_low) with spilled scalars and pointers,
        # exact packed_reads/packed_writes stats, >=3 spilled body-locals in both versioned
        # for-loops and plain while-loops, S_IF branch-local declarations, and reroll loops.
        source = r"""
            fn set_flags_pressure(a: vec, c: buf, n: i64) -> i64 {
                var s0 = 10; var s1 = 20; var s2 = 30; var s3 = 40;
                var s4 = 50; var s5 = 60; var s6 = 70; var s7 = 80;
                var s8 = 90; var s9 = 100; var s10 = 110; var s11 = 120;
                var hit = false;
                for i in 0..n {
                    let v = a[i];
                    hit = hit || ((v >= 100 && v <= 105) || v == 120) || (i == -5 || i == -2 || i == 0);
                    s0 = s0 + v + c[i]; s1 = s1 ^ s0; s2 = s2 + s1; s3 = s3 ^ s2;
                    s4 = s4 + s3; s5 = s5 ^ s4; s6 = s6 + s5; s7 = s7 ^ s6;
                    s8 = s8 + s7; s9 = s9 ^ s8; s10 = s10 + s9; s11 = s11 ^ s10;
                }
                return (s0 ^ s1 ^ s2 ^ s3 ^ s4 ^ s5 ^ s6 ^ s7 ^ s8 ^ s9 ^ s10 ^ s11) + (if hit { 1 } else { 0 });
            }
            fn packed_with_frame(bs: buf, out: buf, n: i64) -> i64 {
                var s0 = 1; var s1 = 2; var s2 = 3; var s3 = 4;
                var s4 = 5; var s5 = 6; var s6 = 7; var s7 = 8;
                var s8 = 9; var s9 = 10;
                for i in 0..n {
                    let off = i * 4;
                    let w = bs[off] | (bs[off + 1] << 8) | (bs[off + 2] << 16) | (bs[off + 3] << 24);
                    out[off] = w; out[off + 1] = w >> 8; out[off + 2] = w >> 16; out[off + 3] = w >> 24;
                    s0 = s0 + w; s1 = s1 ^ s0; s2 = s2 + s1; s3 = s3 ^ s2;
                    s4 = s4 + s3; s5 = s5 ^ s4; s6 = s6 + s5; s7 = s7 ^ s6;
                    s8 = s8 + s7; s9 = s9 ^ s8;
                }
                return s0 ^ s1 ^ s2 ^ s3 ^ s4 ^ s5 ^ s6 ^ s7 ^ s8 ^ s9;
            }
            fn body_locals_and_while(a: vec, n: i64) -> i64 {
                var s0 = 1; var s1 = 2; var s2 = 3; var s3 = 4;
                var s4 = 5; var s5 = 6; var s6 = 7; var s7 = 8;
                var s8 = 9; var s9 = 10;
                for i in 0..n {
                    let b0 = a[i * 2] + 1;
                    let b1 = a[i * 2 + 1] + 2;
                    var b2 = b0 ^ b1;
                    b2 = b2 + 5;
                    if (b2 & 1) == 0 {
                        let branch_tmp = b2 + s8;
                        s0 = s0 + branch_tmp;
                    } else {
                        let alt_tmp = b2 ^ s9;
                        s0 = s0 + alt_tmp;
                    }
                    s1 = s1 ^ s0; s2 = s2 + s1; s3 = s3 ^ s2; s4 = s4 + s3;
                    s5 = s5 ^ s4; s6 = s6 + s5; s7 = s7 ^ s6; s8 = s8 + s7; s9 = s9 ^ s8;
                }
                var j = 0;
                while j < n {
                    let w0 = a[j] + 3;
                    let w1 = w0 ^ s7;
                    var w2 = w0 + w1;
                    w2 = w2 + 7;
                    if (w2 & 1) != 0 {
                        let inner = w2 + w1;
                        s0 = s0 ^ inner;
                    }
                    s1 = s1 + w2; s2 = s2 ^ s1; s3 = s3 + s2; s4 = s4 ^ s3;
                    s5 = s5 + s4; s6 = s6 ^ s5; s7 = s7 + s6; s8 = s8 ^ s7; s9 = s9 + s8;
                    j = j + 1;
                }
                // Rerolled run (>=8 repeated assignments) inside high-pressure loop.
                for i in 0..n {
                    var x = a[i] ^ s0;
                    x = (x + 1) ^ 3; x = (x + 2) ^ 3; x = (x + 3) ^ 3; x = (x + 4) ^ 3;
                    x = (x + 5) ^ 3; x = (x + 6) ^ 3; x = (x + 7) ^ 3; x = (x + 8) ^ 3;
                    s0 = s0 + x; s8 = s8 ^ x; s9 = s9 + x;
                }
                return s0 ^ s1 ^ s2 ^ s3 ^ s4 ^ s5 ^ s6 ^ s7 ^ s8 ^ s9;
            }
            fn main() {
                let n = parse_int(arg(1));
                let cap = if n > 0 { n * 4 + 4 } else { 4 };
                let a = vec(cap); let c = buf(cap); let out = buf(cap);
                for i in 0..cap { a[i] = 95 + i; c[i] = (i * 13 + 7) & 255; }
                println(set_flags_pressure(a, c, n));
                println(packed_with_frame(c, out, n));
                println(body_locals_and_while(a, n));
            }
        """
        built = self.build_modes(source)
        self.assertEqual(int(built["default"][1]["packed_reads"]), 1)
        self.assertEqual(int(built["default"][1]["packed_writes"]), 1)
        for n in ("0", "1", "7", "20"):
            self.assert_all_match(built, (n,))

    def test_bound_alias_match_stacked_params_workers_and_lanes_coexistence(self):
        # Covers match-arm D_PARAM bound_alias, >6 stacked parameters, --workers 2,
        # and combined lanes prefix + promoted scalar tail across trip thresholds and aliasing.
        source = r"""
            enum Span { Nil, One(i64), Two(i64, i64) }
            fn stacked_kernel(
                a: vec, b: vec, c: vec, out: vec, lo: i64, hi: i64,
                p0: i64, p1: i64, p2: i64
            ) -> i64 {
                var sum = p0 ^ p1 ^ p2;
                for i in lo..hi {
                    let x = a[i]; let y = b[i]; let z = c[i];
                    let s0 = -(x >> 63) ^ ((y >> 1) & 0x7fffffffffffffff);
                    let s1 = (0x01ffffffffffffff & (z >> 7)) ^ ((x >> 32) & 0xffffffff);
                    let t0 = (x | ~(y | z)) ^ (x & ~y) ^ (z ^ (x & y));
                    out[i] = (t0 + p0) ^ (s0 + p1) ^ (s1 + p2) ^ (i * 2);
                    sum = sum + out[i];
                }
                return sum;
            }
            fn match_and_parallel(sp: Span, a: vec, out: vec) -> i64 {
                var s0 = 11; var s1 = 22; var s2 = 33; var s3 = 44;
                var s4 = 55; var s5 = 66; var s6 = 77; var s7 = 88;
                var s8 = 99; var s9 = 111;
                match sp {
                    Two(lo, hi) => {
                        for i in lo..hi {
                            out[i] = a[i] ^ (i * 4 + 3);
                        }
                        for i in lo..hi {
                            s0 = s0 + out[i] + hi; s1 = s1 ^ s0; s2 = s2 + s1; s3 = s3 ^ s2;
                            s4 = s4 + s3; s5 = s5 ^ s4; s6 = s6 + s5; s7 = s7 ^ s6;
                            s8 = s8 + s7; s9 = s9 ^ s8;
                        }
                    }
                    One(hi) => {
                        for i in 0..hi { s0 = s0 + a[i]; }
                    }
                    Nil => { s9 = s9 ^ 777; }
                }
                return s0 ^ s1 ^ s2 ^ s3 ^ s4 ^ s5 ^ s6 ^ s7 ^ s8 ^ s9;
            }
            fn main() {
                let n = 36;
                let a = vec(n); let b = vec(n); let c = vec(n); let out = vec(n);
                for i in 0..n {
                    a[i] = if i == 0 { -9223372036854775807 - 1 } else { (i * 0x517cc1b727220a95) ^ (0 - i) };
                    b[i] = (a[i] << 1) ^ 0x5555555555555555;
                    c[i] = (a[i] >> 3) + i;
                }
                let lo = parse_int(arg(1));
                let hi = parse_int(arg(2));
                if parse_int(arg(3)) == 1 {
                    println(stacked_kernel(a, a, a, a, lo, hi, 11, 22, 33));
                    for i in 0..n { println(a[i]); }
                } else {
                    println(stacked_kernel(a, b, c, out, lo, hi, 11, 22, 33));
                    println(match_and_parallel(Two(lo, hi), a, out));
                    println(match_and_parallel(One(if hi > n { n } else if hi < 0 { 0 } else { hi }), a, out));
                    println(match_and_parallel(Nil(), a, out));
                    for i in 0..n { println(out[i]); }
                }
            }
        """
        built = self.build_modes(
            source,
            modes=(("default", ()), ("avx2", ("--avx2",)), ("sse2", ("--sse2",)),
                   ("scalar", ("--scalar",)), ("w2", ("--workers", "2"))),
        )
        for args in (("0", "0", "0"), ("0", "1", "0"), ("0", "7", "0"), ("0", "8", "0"),
                     ("0", "9", "0"), ("3", "19", "0"), ("3", "20", "1"), ("0", "36", "0"),
                     ("-1", "10", "0"), ("0", "37", "0")):
            self.assert_all_match(built, args)

    def test_sparse_nested_loop_uses_survive_spill_slot_reuse(self):
        # Interleave the outer bindings so each loop reads a different sparse
        # subset. The inner temporaries must not overwrite next iteration's inputs.
        width, groups = 19, 5
        inputs = range(width * groups)
        declarations = " ".join(f"let v{i} = n + {i};" for i in inputs)
        temps = " ".join(f"let t{i} = j + {i};" for i in range(width))
        temp_sum = " + ".join(f"t{i}" for i in range(width))
        loops = []
        for group in range(groups):
            values = " + ".join(f"v{i}" for i in inputs[group::groups])
            loops.append(f"""
                for i in 0..n {{
                    let offset = i + n;
                    for j in 0..3 {{
                        total = total + offset + {values};
                        {temps}
                        total = total + {temp_sum};
                    }}
                }}
            """)
        built = self.build_modes(f"""
            fn main() {{
                let n = parse_int(arg(1));
                var total = 0;
                {declarations}
                {"".join(loops)}
                println(total);
            }}
        """)
        for n in (0, 1, 4):
            expected = sum(i + n + sum(n + x for x in inputs[g::groups])
                           + sum(j + x for x in range(width))
                           for g in range(groups) for i in range(n) for j in range(3))
            self.assert_all_match(built, [n], (0, f"{expected}\n", ""))

    def test_compacted_slots_rex_byte_stores_flags_six_param_and_over_promo_cap(self):
        # Complementary regressions from register/liveness review:
        #   - compacted frame slot reuse across disjoint pre/post locals & versioned loops
        #   - 1B/4B stores directly from SI/DI promoted locals (REX sil/dil)
        #   - 6-param R8/R9 protect=true with bound_alias + while-let / let-else
        #   - packed_flags (rt_flush_flags), compact_vec, and > PROMO_CAP (36 spilled vars)
        v_decls = " ".join(f"var v{k} = {k};" for k in range(36))
        v_step = " ".join(
            f"v{k} = v{k} {'^' if k % 2 else '+'} v{k - 1};" for k in range(1, 36)
        )
        v_xor = " ^ ".join(f"v{k}" for k in range(36))
        source = f"""
            enum Opt {{ None, Pair(i64, i64) }}
            fn step_opt(rem: i64) -> Opt {{ if rem > 0 {{ return Pair(rem, 3); }} return None(); }}
            fn helper(x: i64, y: i64) -> i64 {{ return (x * 13 + y * 7) ^ (x >> 1); }}

            fn compacted_and_rex_stores(a: vec, ob: buf, ow: vec32, n: i64) -> i64 {{
                var pre0 = 101; var pre1 = 202; var pre2 = 303; var pre3 = 404;
                let pre_mix = (pre0 ^ pre1) + (pre2 ^ pre3);
                var s0 = 1; var s1 = 2; var s2 = 3; var s3 = 4;
                var s4 = 5; var s5 = 6; var s6 = 7; var s7 = 8;
                var s8 = 0x123456789abcdef1; var s9 = 0x0fedcba987654321;
                for i in 0..n {{
                    let b0 = a[i * 2] + 1; let b1 = a[i * 2 + 1] + 2;
                    var b2 = (b0 ^ b1) + 17; b2 = b2 ^ (b0 + 3);
                    s8 = s8 + b2; s9 = s9 ^ (b1 * 3);
                    ob[i] = s8; ow[i] = s9;
                    s0 = s0 + b2; s1 = s1 ^ s0; s2 = s2 + s1; s3 = s3 ^ s2;
                    s4 = s4 + s3; s5 = s5 ^ s4; s6 = s6 + s5; s7 = s7 ^ s6;
                }}
                var post0 = pre_mix + s0; var post1 = post0 ^ s1;
                for j in 0..n {{
                    let c0 = a[j * 2 + 1]; let c1 = a[j * 2];
                    var c2 = (c0 + c1) ^ 0x55; c2 = c2 + c0;
                    s0 = s0 + c2; s1 = s1 ^ s0;
                }}
                return post0 ^ post1 ^ s0 ^ s1 ^ s2 ^ s3 ^ s4 ^ s5 ^ s6 ^ s7 ^ s8 ^ s9;
            }}

            fn six_param_flags_and_cap(a: vec, p1: i64, p2: i64, p3: i64, n4: i64, n5: i64) -> i64 {{
                let fl = buf(n4 + 8);
                var p = 2;
                while p * p < n4 + 8 {{
                    if fl[p] == 0 {{
                        var j = p * p;
                        while j < n4 + 8 {{ fl[j] = 1; j = j + p; }}
                    }}
                    p = p + 1;
                }}
                let Pair(lim, bias) = Pair(n4, p1) else {{ return -1; }};
                var acc = p1 + p2 + p3;
                for i in 0..n4 {{
                    acc = acc + helper(i, p2) + fl[i];
                    for j in 0..n5 {{ acc = acc ^ helper(j, p3); }}
                }}
                var rem = lim;
                while let Pair(cnt, st) = step_opt(rem) {{
                    for i in 0..cnt {{ acc = acc + a[i % len(a)] + bias + st; }}
                    rem = rem - 3;
                }}
                {v_decls}
                for i in 0..lim {{
                    v0 = v0 + a[i] + fl[i];
                    {v_step}
                }}
                return acc ^ {v_xor};
            }}

            fn main() {{
                let n = parse_int(arg(1));
                let cap = if n > 0 {{ n * 2 + 4 }} else {{ 4 }};
                let a = vec(cap); let ob = buf(cap); let ow = vec32(cap);
                for i in 0..cap {{ a[i] = (i * 17 + 3) & 0xffff; }}
                println(compacted_and_rex_stores(a, ob, ow, n));
                var hb = 0; var hw = 0;
                for i in 0..cap {{ hb = hb * 31 + ob[i]; hw = hw * 31 + ow[i]; }}
                println(hb); println(hw);
                println(six_param_flags_and_cap(a, 1, 2, 3, n, if n > 2 {{ n - 2 }} else {{ n }}));
            }}
        """
        built = self.build_modes(
            source,
            modes=(("default", ()), ("avx2", ("--avx2",)), ("sse2", ("--sse2",)),
                   ("scalar", ("--scalar",)), ("debug", ("--debug",)), ("w2", ("--workers", "2"))),
        )
        for n in ("0", "1", "8", "16"):
            self.assert_all_match(built, (n,))

    def test_nested_logical_right_shift_reentrancy(self):
        # Regression for non-reentrant shift count clobbering across nested logical
        # right shifts in generate_binary, generate_in_cx, E_INDEX, K_IF, inline_leaf,
        # u64, and vectorizable lanes loops with scalar tails.
        source = r"""
            fn leaf_lsr(x: i64) -> i64 {
                return (x >> 2) & 0x3fffffffffffffff;
            }
            fn nested_binary(x: i64, y: i64) -> i64 {
                let d2 = (((x >> 3) & 0x1fffffffffffffff) >> 9) & 0x007fffffffffffff;
                let d3 = (((((x >> 1) & 0x7fffffffffffffff) >> 5) & 0x07ffffffffffffff) >> 11) & 0x001fffffffffffff;
                let swapped = 0x003fffffffffffff & (((0x3fffffffffffffff & (x >> 2)) ^ y) >> 10);
                return d2 ^ d3 ^ swapped;
            }
            fn nested_in_cx(x: i64, y: i64, z: i64) -> i64 {
                let a = (x * 3 + y * 5) + (((((x >> 1) & 0x7fffffffffffffff) ^ z) >> 7) & 0x01ffffffffffffff);
                let b = (z * 7 - y) ^ (0x000fffffffffffff & ((((x >> 4) & 0x0fffffffffffffff) + y) >> 12));
                return a + b;
            }
            fn nested_index_if_leaf_and_u64(arr: vec, x: i64, y: i64, flag: bool) -> i64 {
                let a = (arr[((x >> 1) & 0x7fffffffffffffff) & 7] >> 5) & 0x07ffffffffffffff;
                let b = ((if flag { (x >> 1) & 0x7fffffffffffffff } else { (y >> 3) & 0x1fffffffffffffff }) >> 8) & 0x00ffffffffffffff;
                let c = ((leaf_lsr(x) + y) >> 10) & 0x003fffffffffffff;
                let u = ((((u64(x) >> 1u64) & 0x7fffffffffffffffu64) ^ u64(y)) >> 7u64) & 0x01ffffffffffffffu64;
                return a ^ b ^ c ^ i64(u);
            }
            fn nested_lanes_and_tail(arr: vec, out: vec, n: i64) -> i64 {
                var s = 0;
                for i in 0..n {
                    let x = arr[i];
                    let v = ((((x >> 1) & 0x7fffffffffffffff) ^ x) >> 7) & 0x01ffffffffffffff;
                    out[i] = v;
                    s = s + v;
                }
                return s;
            }
            fn main() {
                let arr = vec(12);
                let out = vec(12);
                let x = -9223372036854775807 - 1;
                let y = 0x123456789abcdef0;
                let z = -1;
                for i in 0..12 { arr[i] = x + i * 0x123456789abc; }
                println(nested_binary(x, y));
                println(nested_in_cx(x, y, z));
                println(nested_index_if_leaf_and_u64(arr, x, y, true));
                println(nested_index_if_leaf_and_u64(arr, x, y, false));
                println(nested_lanes_and_tail(arr, out, 10));
                for i in 0..10 { println(out[i]); }
            }
        """
        built = self.build_modes(
            source,
            modes=(("default", ()), ("avx2", ("--avx2",)), ("sse2", ("--sse2",)),
                   ("scalar", ("--scalar",)), ("debug", ("--debug",)), ("w2", ("--workers", "2"))),
        )

        def lshr(v, sh):
            return (v & U64_MASK) >> (sh & 63)

        x = I64_MIN
        y = 0x123456789ABCDEF0
        z = -1
        arr = [s64(x + i * 0x123456789ABC) for i in range(12)]
        r_bin = s64(lshr(lshr(x, 3), 9) ^ lshr(lshr(lshr(x, 1), 5), 11) ^ lshr(lshr(x, 2) ^ y, 10))
        r_cx = s64(
            s64(s64(x * 3) + s64(y * 5) + lshr(lshr(x, 1) ^ z, 7))
            + s64(s64(s64(z * 7) - y) ^ lshr(s64(lshr(x, 4) + y), 12))
        )

        def r_misc(flag):
            a = lshr(arr[lshr(x, 1) & 7], 5)
            b = lshr(lshr(x, 1) if flag else lshr(y, 3), 8)
            c = lshr(s64(lshr(x, 2) + y), 10)
            u = lshr(lshr(x, 1) ^ y, 7)
            return s64(a ^ b ^ c ^ u)

        out = [s64(lshr(lshr(arr[i], 1) ^ arr[i], 7)) for i in range(10)]
        s_lanes = s64(sum(out))
        expected_lines = [r_bin, r_cx, r_misc(True), r_misc(False), s_lanes, *out]
        self.assert_all_match(built, (), (0, "".join(f"{v}\n" for v in expected_lines), ""))

    def test_strided_short_threshold_span_reuse_cse_and_boundaries(self):
        # Covers strided threshold boundaries (pow2: 3 vs 4; need_mul: 15 vs 16),
        # uniform-stride DX span reuse without stack spill, mixed-stride stack spill,
        # strided same-index CSE across distinct lengths/widths, leaf no-FP stack balance,
        # empty/negative ranges, signed/u64 overflow, aliasing, and exact first-error order.
        source = r"""
            fn mark(tag: i64, x: i64) -> i64 { print(tag); print(":"); print(x); print(" "); return x; }
            fn uniform_pow2_nofp(a: vec, b: vec, base: i64, lo: i64, hi: i64) -> i64 {
                var s = 0;
                for i in lo..hi {
                    s = s + a[base + i * 4] + b[base + i * 4 + 1] - a[base + i * 4 + 2] + b[base + i * 4 + 3];
                }
                return s;
            }
            fn uniform_mul_nofp(a: vec, b: vec32, c: buf, base: i64, lo: i64, hi: i64) -> i64 {
                var s = 0;
                for i in lo..hi {
                    s = s + a[base + i * 3] + b[base + i * 3] + c[base + i * 3 + 2];
                }
                return s;
            }
            fn uniform_var_cse(a: vec, b: vec, base: i64, stride: i64, lo: i64, hi: i64) -> i64 {
                var s = 0;
                for i in lo..hi {
                    s = s + a[base + i * stride] + b[base + i * stride];
                }
                return s;
            }
            fn mixed_all_nofp(a: vec, b: vec, c: vec, base: i64, lo: i64, hi: i64) -> i64 {
                var s = 0;
                for i in lo..hi {
                    s = s + a[base + i * 3] + b[base + i * 4] + c[base + i] + a[base + i * 3 + 1];
                }
                return s;
            }
            fn mixed_pow2_asc_desc(a: vec, b: vec, base: i64, lo: i64, hi: i64) -> i64 {
                var s = 0;
                for i in lo..hi {
                    s = s + a[base + i * 2] + b[base + i * 8] + a[base + i * 4] + b[base + i * 4] + a[base + i];
                }
                return s;
            }
            fn aliased_nested(a: vec, b: vec, outer_n: i64, inner_n: i64) -> i64 {
                var acc = 0;
                for r in 0..outer_n {
                    let base = r * 2;
                    for i in 0..inner_n {
                        a[base + i * 3] = b[base + i * 3 + 1] + r + i;
                        acc = acc ^ a[base + i * 3];
                    }
                }
                return acc;
            }
            fn err_boundary(a: vec, b: vec, lo: i64, hi: i64, div_at: i64) -> i64 {
                var s = 0;
                for i in lo..hi {
                    a[i * 3] = mark(1, i);
                    if i == div_at { s = s + 10 / (i - div_at); }
                    b[i * 3] = mark(2, i);
                    s = s + a[i * 3] + b[i * 3];
                }
                return s;
            }
            fn main() {
                let mode = arg(1);
                let p1 = parse_int(arg(2));
                let p2 = parse_int(arg(3));
                let p3 = parse_int(arg(4));
                let p4 = parse_int(arg(5));
                let a = vec(128); let b = vec(128); let c = vec(128);
                let v32 = vec32(128); let bf = buf(128);
                for k in 0..128 {
                    a[k] = k * 5 + 1; b[k] = k * 7 + 2; c[k] = k * 11 + 3;
                    v32[k] = k * 3 + 4; bf[k] = (k * 13 + 5) & 255;
                }
                if mode == "pow2" {
                    println(uniform_pow2_nofp(a, b, p1, p2, p3));
                } else if mode == "mul" {
                    let b_short = vec32(p4);
                    for k in 0..p4 { b_short[k] = k + 1; }
                    println(uniform_mul_nofp(a, b_short, bf, p1, p2, p3));
                } else if mode == "var" {
                    let b_short = vec(p4);
                    for k in 0..p4 { b_short[k] = k * 2 + 1; }
                    println(uniform_var_cse(a, b_short, p1, p2, p3, parse_int(arg(6))));
                } else if mode == "mix" {
                    println(mixed_all_nofp(a, b, c, p1, p2, p3));
                } else if mode == "mp2" {
                    println(mixed_pow2_asc_desc(a, b, p1, p2, p3));
                } else if mode == "alias" {
                    println(aliased_nested(a, a, p1, p2));
                    for k in 0..48 { println(a[k]); }
                } else {
                    let aa = vec(p1); let bb = vec(p2);
                    println(err_boundary(aa, bb, 0, p3, p4));
                }
            }
        """
        built = self.build_modes(
            source,
            modes=(("default", ()), ("avx2", ("--avx2",)), ("sse2", ("--sse2",)),
                   ("scalar", ("--scalar",)), ("debug", ("--debug",)), ("w2", ("--workers", "2"))),
        )
        self.assertGreaterEqual(int(built["default"][1]["versioned_ranges"]), 7)
        i64_max = (1 << 63) - 1
        cases = [
            # pow2: empty, negative, 1, 3 (below 4), 4 (at 4), 5, 16, negative lo, last-iter OOB, overflow
            ("pow2", "0", "0", "0", "0"),
            ("pow2", "0", "5", "2", "0"),
            ("pow2", "0", "0", "1", "0"),
            ("pow2", "0", "0", "3", "0"),
            ("pow2", "0", "0", "4", "0"),
            ("pow2", "0", "0", "5", "0"),
            ("pow2", "0", "0", "16", "0"),
            ("pow2", "40", "-10", "-7", "0"),
            ("pow2", "40", "-10", "-6", "0"),
            ("pow2", "116", "0", "3", "0"),
            ("pow2", "116", "0", "4", "0"),       # last iter OOB at threshold
            ("pow2", "0", str(I64_MIN), str(i64_max), "0"),
            # mul: 0, 1, 15 (below 16), 16 (at 16), 17, CSE length mismatch (b_short < a)
            ("mul", "0", "0", "0", "64"),
            ("mul", "0", "0", "1", "64"),
            ("mul", "0", "0", "15", "64"),
            ("mul", "0", "0", "16", "64"),
            ("mul", "0", "0", "17", "64"),
            ("mul", "0", "0", "16", "46"),        # exact in-bounds (15*3 = 45 < 46)
            ("mul", "0", "0", "16", "45"),        # CSE OOB on last iter (15*3 = 45 == len(b_short))
            ("mul", "60", "-20", "-4", "64"),     # negative lo, trips=16
            ("mul", "0", str(I64_MIN), str(i64_max), "64"),
            # var: stride 0, negative, positive, huge, across 1/15/16/17 + CSE OOB
            ("var", "10", "0", "0", "64", "20"),
            ("var", "60", "-2", "0", "64", "1"),
            ("var", "60", "-2", "0", "64", "15"),
            ("var", "60", "-2", "0", "64", "16"),
            ("var", "60", "-2", "0", "64", "17"),
            ("var", "0", "3", "0", "46", "16"),
            ("var", "0", "3", "0", "45", "16"),
            ("var", "0", str(i64_max), "0", "64", "1"),
            ("var", "0", str(i64_max), "0", "64", "16"),
            ("var", "0", str(I64_MIN), "0", "64", "1"),
            ("var", "0", str(I64_MIN), "0", "64", "16"),
            # mixed_all_nofp (save_trips=true, leaf no-FP stack balance across all 4 exits!)
            ("mix", "0", "5", "2", "0"),          # empty
            ("mix", "0", "0", "1", "0"),          # slow_direct
            ("mix", "0", "0", "15", "0"),         # slow_direct
            ("mix", "0", "0", "16", "0"),         # fast
            ("mix", "0", "0", "32", "0"),         # slow (b[31*4]=124 ok, a[31*3+1]=94 ok -> fast)
            ("mix", "0", "0", "33", "0"),         # slow (b[32*4]=128 OOB!)
            # mixed_pow2_asc_desc (checked_sh asc & desc, 3 vs 4 vs 16 vs OOB)
            ("mp2", "0", "0", "3", "0"),
            ("mp2", "0", "0", "4", "0"),
            ("mp2", "0", "0", "16", "0"),
            ("mp2", "0", "0", "17", "0"),         # OOB on b[16*8]=128
            # aliased nested loops across short (1, 3, 15) and long (16, 20)
            ("alias", "4", "1", "0", "0"),
            ("alias", "4", "3", "0", "0"),
            ("alias", "4", "15", "0", "0"),
            ("alias", "4", "16", "0", "0"),
            ("alias", "4", "20", "0", "0"),
            # exact first-error order both below (trips=3, 15) and at/above (trips=16, 20) threshold
            ("err", "60", "6", "3", "99"),        # trips=3 (slow_direct), b[6] OOB at i=2
            ("err", "60", "6", "3", "2"),         # trips=3 (slow_direct), div0 before b[6] at i=2
            ("err", "60", "45", "16", "99"),      # trips=16 (guard fail -> slow), b[45] OOB at i=15
            ("err", "60", "45", "16", "15"),      # trips=16 (guard fail -> slow), div0 before b[45] at i=15
            ("err", "45", "60", "16", "15"),      # trips=16 (guard fail -> slow), a[45] OOB before div0 at i=15
        ]
        for args in cases:
            self.assert_all_match(built, args)

    def test_single_copy_coalesced_and_disp8_semantics(self):
        # Covers trap-pure single-copy range guards (>128-node unit and pow2-stride
        # loops), coalesced [min_d, max_d] spans, disp8 folding across vec/vec32/buf/str,
        # >128 non-pow2 stride clean fallback, and trap-order bailouts.
        source = r"""
            fn large_coalesced(
                a: vec, b: vec32, c: buf, out: vec,
                off: i64, lo: i64, hi: i64
            ) -> i64 {
                var s0 = 0; var s1 = 0; var s2 = 0; var s3 = 0;
                for i in lo..hi {
                    let a0 = a[off + i * 4 - 1];
                    let a1 = a[off + i * 4];
                    let a2 = a[off + i * 4 + 1];
                    let a3 = a[off + i * 4 + 2];
                    let b0 = b[off + i];
                    let b1 = b[off + i + 1];
                    let b2 = b[off + i + 2];
                    let c0 = c[off + i * 2];
                    let c1 = c[off + i * 2 + 1];
                    let t0 = (a0 + b0 + c0) ^ 3;
                    let t1 = (a1 + b1 + c1) ^ 5;
                    let t2 = (a2 + b2 + c0) ^ 7;
                    let t3 = (a3 + b0 + c1) ^ 11;
                    out[i * 2] = t0 + t1;
                    out[i * 2 + 1] = t2 + t3;
                    s0 = s0 + t0 * 3 + t1;
                    s1 = s1 + t1 * 5 + t2;
                    s2 = s2 + t2 * 7 + t3;
                    s3 = s3 + t3 * 11 + t0;
                }
                return s0 ^ s1 ^ s2 ^ s3;
            }

            fn disp8_edges(v: vec, v32: vec32, b: buf, s: str, n: i64) -> i64 {
                var acc = 0;
                for i in 17..n {
                    let x = v[i - 17] + v[i - 16] + v[i - 1] + v[i] + v[i + 1] + v[i + 14] + v[i + 15];
                    v[i + 1] = v[i + 1] + 3;
                    v32[i + 1] = v32[i + 1] + 1;
                    let y = v32[i - 17] + v32[i + 15] + b[i - 17] + b[i + 15] + s[i - 17] + s[i + 15];
                    b[i + 1] = (b[i + 1] + 1) & 255;
                    acc = acc + x + y;
                }
                return acc;
            }

            fn bailout_trap_order(a: vec, lo: i64, hi: i64, kind: i64) -> i64 {
                var s = 0;
                for i in lo..hi {
                    if kind == 1 {
                        if i == 2 { break; }
                        s = s + a[i] + a[i + 1] + a[i + 2];
                    } else if kind == 2 {
                        let q = 100 / (1 - i);
                        s = s + q + a[i] + a[i + 1];
                    } else {
                        let x = checked_add(9223372036854775807, i);
                        s = s + x + a[i] + a[i + 1];
                    }
                }
                return s;
            }

            fn main() {
                let mode = arg(1);
                let p1 = parse_int(arg(2));
                let p2 = parse_int(arg(3));
                let p3 = parse_int(arg(4));
                let p4 = parse_int(arg(5));
                if mode == "large" {
                    let a = vec(p4); let b = vec32(64); let c = buf(64); let out = vec(64);
                    for i in 0..p4 { a[i] = i * 3 + 1; }
                    for i in 0..64 { b[i] = i * 5 + 2; c[i] = (i * 7 + 3) & 255; }
                    println(large_coalesced(a, b, c, out, p1, p2, p3));
                    println(out[0] ^ out[1] ^ out[5]);
                } else if mode == "disp" {
                    let v = vec(64); let v32 = vec32(64); let b = buf(64);
                    for i in 0..64 { v[i] = i + 1; v32[i] = i * 2 + 1; b[i] = (i * 3 + 1) & 255; }
                    let s = text(b, len(b));
                    println(disp8_edges(v, v32, b, s, p1));
                } else {
                    let a = vec(4);
                    for i in 0..4 { a[i] = i + 1; }
                    println(bailout_trap_order(a, 0, 10, p1));
                }
            }
        """
        built = self.build_modes(
            source,
            modes=(("default", ()), ("avx2", ("--avx2",)), ("sse2", ("--sse2",)),
                   ("scalar", ("--scalar",)), ("debug", ("--debug",)), ("w2", ("--workers", "2"))),
        )
        self.assertGreaterEqual(int(built["default"][1]["versioned_ranges"]), 2)
        cases = [
            # empty, exact ok (2 + 9*4 + 2 = 40 < 41), exact OOB (40 == 40), k=0 OOB (-1), stride shift wrap OOB
            ("large", "999", "5", "5", "44"),
            ("large", "2", "0", "10", "41"),
            ("large", "2", "0", "10", "40"),
            ("large", "0", "0", "10", "44"),
            ("large", "1", "0", str(1 << 62), "44"),
            # disp8 exact limits
            ("disp", "48", "0", "0", "0"),
            # trap-pure bailouts: break avoids OOB, div0 beats OOB, checked_add overflow beats OOB
            ("bail", "1", "0", "0", "0"),
            ("bail", "2", "0", "0", "0"),
            ("bail", "3", "0", "0", "0"),
        ]
        for args in cases:
            self.assert_all_match(built, args)


if __name__ == "__main__":
    unittest.main()
