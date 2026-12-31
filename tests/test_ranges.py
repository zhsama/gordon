"""Exercise checked fallbacks, shifted bases and inter-iteration dependencies."""

import subprocess

if __package__:
    from .test_reductions import NativeCases
else:
    from test_reductions import NativeCases


class RangeGuards(NativeCases):
    def test_checked_range_and_fast_copy_preserve_the_same_live_temporaries(self):
        # A short vector selects the checked copy, but short-circuiting keeps
        # every actual read in bounds. Both calls must sum the same words.
        declarations = "".join(f"let t{k}=i+{k};" for k in range(13))
        total = "+".join(f"t{k}" for k in range(13))
        programs = self.builds(f"""
            fn chain(a:vec, end:i64) -> i64 {{
                var s=0;
                var ok=true;
                for i in 0..end {{
                    {declarations}
                    ok = ok && (i >= len(a) || a[i] == 0);
                    s = s + {total};
                }}
                assert(ok);
                return s;
            }}
            fn main() {{
                println(chain(vec(3), 8));
                println(chain(vec(8), 8));
            }}
        """, versions=1)
        expected = str(sum(i + k for i in range(8) for k in range(13)))
        for program in programs:
            output = subprocess.check_output([program], text=True, timeout=2)
            self.assertEqual(output.splitlines(), [expected, expected])

    def test_shifted_bases_preserve_aliases_and_wrap_the_first_offset(self):
        programs = self.builds("""
            fn run(src:vec32, dst:vec32, lo:i64, end:i64, offset:i64) {
                for i in lo..end {
                    let value = src[offset+i];
                    var next = value+7;
                    if value < 9 { next = value+3; }
                    dst[offset+i+1] = next;
                }
            }
            fn main() {
                let a = vec32(5);
                a[0] = -1;
                run(a, a, parse_int(arg(1)), parse_int(arg(2)), parse_int(arg(3)));
                for i in 0..len(a) { println(a[i]); }
            }
        """, versions=1)
        low = -(1 << 63)
        for program in programs:
            for lo, offset in ((low, low), (-3, 3), (0, 0), (7, -7)):
                args = [program, str(lo), str(lo+4), str(offset)]
                self.assertEqual(subprocess.check_output(args, timeout=2),
                                 b"4294967295\n6\n9\n16\n23\n")
            result = subprocess.run([program, "7", "12", "-7"], capture_output=True, timeout=2)
            self.assertEqual((result.returncode, result.stdout, result.stderr),
                             (101, b"", b"runtime error: index out of bounds\n"))

    def test_previous_element_respects_narrow_stores_live_aliases_and_empty_ranges(self):
        programs = self.builds("""
            fn decode(a:buf, deltas:buf) {
                for i in 1..len(a) { a[i] = deltas[i] + a[i-1]; }
            }
            fn shift(a:vec32, start:i64, n:i64) {
                for i in 1..n { a[start+i] = a[start+i-1] * 65539; }
            }
            fn bump(a:vec32, i:i64) -> i64 { a[i] = a[i]+1; return 8; }
            fn main() {
                let empty = buf(0);
                decode(empty,empty);
                let b = buf(4);
                b[0]=250; b[1]=10; b[2]=255; b[3]=2;
                decode(b,b);
                print(text(b,4));
                let a = vec32(6);
                a[1] = -1;
                shift(a, -3, 1);
                shift(a, 1, 5);
                for i in 1..6 { println(a[i]); }
                for i in 1..len(a) { a[i] = bump(a, i-1) + a[i-1]; }
                println(a[5]);
            }
        """)
        words = [(-65539**i) % 2**32 for i in range(5)]
        expected = bytes([250, 4, 3, 5]) + "".join(f"{x}\n" for x in [*words, 45]).encode()
        for program in programs:
            self.assertEqual(subprocess.check_output([program], timeout=2), expected)

    def test_previous_element_preserves_a_live_shifted_source(self):
        programs = self.builds("""
            fn merge(a:vec32, b:vec32) {
                for i in 1..len(a) {
                    a[i] = a[i-1] + (if i <= len(b) { b[i-1] } else { 7 });
                }
            }
            fn main() {
                let a = vec32(5);
                let b = vec32(2);
                a[0] = 3;
                b[0] = 100;
                b[1] = 200;
                merge(a, a);
                println(a[4]);
                merge(a, b);
                println(a[4]);
            }
        """, versions=1)
        for program in programs:
            self.assertEqual(subprocess.check_output([program], timeout=2), b"48\n317\n")

    def test_previous_element_checks_the_store_before_a_trapping_term(self):
        programs = self.builds("""
            fn run(a:vec, end:i64, stop:i64) {
                for i in 1..end { a[i] = a[i-1] + 7/(i-stop); }
            }
            fn main() { run(vec(3), parse_int(arg(1)), parse_int(arg(2))); }
        """, versions=1)
        for program in programs:
            for end, stop, reason in ((3, 2, "division by zero"), (4, 2, "division by zero"),
                                      (4, 3, "index out of bounds")):
                result = subprocess.run([program, str(end), str(stop)], capture_output=True, timeout=2)
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (101, b"", f"runtime error: {reason}\n".encode()))

    def test_range_guards_preserve_wrapping_offsets_and_check_stores_before_the_rhs(self):
        programs = self.builds("""
            fn low(n:i64) -> i64 { print("L"); return n; }
            fn high(n:i64) -> i64 { print("H"); return n; }
            fn rhs(i:i64) -> i64 { print("R"); return i; }
            fn visit(a:vec, start:i64, lo:i64, hi:i64) {
                for i in low(lo)..high(hi) {
                    a[start+i-1] = rhs(i);
                    println(a[start+i-1]);
                }
            }
            fn main() {
                visit(vec(3), parse_int(arg(1)), parse_int(arg(2)), parse_int(arg(3)));
            }
        """, versions=1)
        low, high = -(1 << 63), (1 << 63) - 1
        for start, lo, hi, writes, failed in (
            (1, 0, 3, 3, False), (3, -2, 1, 3, False), (low + 1, low, low + 3, 3, False),
            (3 - high, high - 2, high, 2, False), (0, high, low, 0, False), (0, 0, 0, 0, False),
            (0, 0, 2, 0, True), (low + 2, low, high, 2, True), (1, 0, 4, 3, True),
        ):
            output = "LH" + "".join(f"R{i}\n" for i in range(lo, lo + writes))
            for exe in programs:
                result = subprocess.run([exe, str(start), str(lo), str(hi)], timeout=3,
                                        text=True, capture_output=True)
                self.assertEqual(result.stdout, output)
                self.assertEqual(result.returncode, 101 if failed else 0)
                self.assertEqual(result.stderr, "runtime error: index out of bounds\n" if failed else "")

    def test_nested_guards_keep_alias_dependencies_and_early_exits(self):
        programs = self.builds("""
            fn fill(a:vec32, b:vec32, hi:i64, mode:i64) -> i64 {
                var base = 0;
                for row in 0..2 {
                    for i in 1..hi {
                        arena {
                            if i==3 { continue; }
                            if i==4 {
                                if mode==1 { return 77; }
                                if mode==2 { println(1/(i-4)); }
                                break;
                            }
                            a[base+i] = b[base+i-1] + 1;
                            print(a[base+i]);
                        }
                    }
                    base = base + 3;
                }
                return 8;
            }
            fn main() {
                let a = vec32(6);
                println(fill(a, a, parse_int(arg(1)), parse_int(arg(2))));
            }
        """, versions=1)
        for exe in programs:
            for hi in ("3", "4", "9"):
                self.assertEqual(subprocess.check_output([exe, hi, "0"], timeout=3), b"12128\n")
            for hi in ("5", "9"):
                self.assertEqual(subprocess.check_output([exe, hi, "1"], timeout=3), b"1277\n")
                trap = subprocess.run([exe, hi, "2"], capture_output=True, timeout=3)
                self.assertEqual((trap.returncode, trap.stdout), (101, b"12"))
                self.assertIn(b"division by zero", trap.stderr)

    def test_range_guards_do_not_cover_mutable_or_body_local_operands(self):
        programs = self.builds("""
            var global:i64 = 0;
            fn change() { global = 10; }
            fn visit(s:str, mode:i64) {
                var offset = 0;
                var a = s;
                for i in 0..3 {
                    print(s[i]);
                    let inner = i*2;
                    if mode==0 { println(a[i]); }
                    if mode==1 { println(s[offset+i]); }
                    if mode==2 { println(s[global+i]); }
                    if mode==3 { println(s[inner+i]); }
                    if mode==4 { println(s[i+i+i]); }
                    if i!=0 { continue; } else { a = ""; offset = 4; change(); }
                }
            }
            fn main() { visit("abc", parse_int(arg(1))); }
        """, versions=1)
        for exe in programs:
            for mode in range(5):
                result = subprocess.run([exe, str(mode)], capture_output=True, timeout=3)
                self.assertEqual((result.returncode, result.stdout), (101, b"9797\n98"))
                self.assertIn(b"index out of bounds", result.stderr)

    def test_window_offsets_use_both_immutable_range_margins(self):
        programs = self.builds("""
            fn window(s:str) -> i64 {
                var total = 0;
                for i in 1..len(s)-1 {
                    total = total + s[i-1] + 2*s[i] + s[1+i];
                }
                return total;
            }
            fn main() {
                let s = read_stdin();
                println(window(s));
                let n = len(s);
                let v = vec32(n);
                for i in 2..n-2 { v[i+2]=i; println(v[i-2]); }
            }
        """, versions=0)
        for size in (0, 1, 2, 3, 4, 9, 127):
            data = bytes(i * 167 % 256 for i in range(size))
            total = sum(data[i-1] + 2*data[i] + data[i+1] for i in range(1, size-1))
            expected = [total, *(i-4 if i >= 6 else 0 for i in range(2, size-2))]
            for program in programs:
                got = subprocess.check_output([program], input=data, timeout=2)
                self.assertEqual(list(map(int, got.split())), expected)

    def test_range_checks_survive_a_mutable_bound_or_reassigned_buffer(self):
        for source in (
            "let a=buf(1); a[0]=255; let t=vec(255); println(t[a[0]]);",
            "let a=vec32(1); a[0]=-1; let t=vec(255); println(t[a[0]>>24]);",
            "let t=buf(64); let x=len(arg(0)); t[trailing_zeros(x-x)]=1;",
            "let t=vec(256); let x=len(arg(0)); println(t[(x-x-1)>>56]);",
            "let t=vec(256); let x=u64(len(arg(0))); println(t[i64((x-x-1u64)>>64u64)]);",
            "let t=vec(256); let x=len(arg(0)); println(t[(-1 & (x-x-1))%256]);",
            "var n=2; let v=vec(n); n=3; for i in 0..n { v[i]=7; }",
            "var b=buf(3); for i in 0..len(b) { b=buf(1); b[i]=9; }",
            "let v=vec(1); for i in -1..len(v) { v[i]=1; }",
            "let a=buf(3); let b=buf(2); for i in 0..len(a) { b[i]=2; }",
            "let a=buf(3); for i in 0..len(a) { a[i+1]=0; }",
            "let a=vec(5); for i in 1..len(a)-1 { a[i-2]=0; }",
            "let a=vec(5); for i in 1..len(a)-1 { a[2+i]=0; }",
            "let a=vec(5); for i in 1..len(a)-1 { a[i-0x8000000000000000]=0; }",
            "let a=vec(5); for i in 1..len(a)-(-1) { a[i]=0; }",
            "let a=buf(1); let b=buf(3); for i in 0..len(b)-1 { a[i+1]=0; }",
        ):
            for program in self.builds("fn main() { " + source + " }"):
                result = subprocess.run([program], capture_output=True, timeout=2)
                self.assertEqual(result.returncode, 101)
                self.assertIn(b"index out of bounds", result.stderr)

    def test_invalid_bounds_and_contracts_keep_their_failure_point(self):
        snippets = [
            ("var i=-1; while i<100 { sum=sum+data[i]; i=i+1; }", "bounds"),
            ("for i in 0..128 { sum=sum+data[i]; }", "bounds"),
            ("var i=0; while i<=9223372036854775807 { sum=sum+data[i]; i=i+1; }", "bounds"),
            ("var i=0; while i<len(data) invariant i<5; { sum=sum+data[i]; i=i+1; }", "invariant"),
        ]
        for body, reason in snippets:
            source = "fn main() { let data=buf(64); var sum=0; " + body + " println(sum); }"
            for program in self.builds(source):
                result = subprocess.run([program], capture_output=True, timeout=2)
                self.assertEqual(result.returncode, 101)
                self.assertIn(reason, result.stderr.decode())
