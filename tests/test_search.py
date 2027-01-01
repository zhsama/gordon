"""Early returns, paired byte and word scans and traps at the first observable index."""

import operator
import os
from pathlib import Path
import random
import subprocess
import tempfile
import unittest

from tools.check_targets import direct_linux


ROOT = Path(__file__).resolve().parents[1]
CC = Path(os.environ.get("GORDONC", ROOT / "bin/gordonc")).resolve()


class Search(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)

    def programs(self, source, *, library=False, word=False):
        file = self.base / "main.gd"
        file.write_text(source)
        sources = [*sorted((ROOT / "std/src").glob("*.gd")), file] if library else [file]
        builds = [("native", [], []), ("avx2", ["--avx2"], []), ("sse2", ["--sse2"], []),
                  ("scalar", ["--scalar"], [])]
        builds.extend((cpu, [flag], runner or None) for cpu, flag, runner in direct_linux()
                      if cpu in {"aarch64", "i686"})
        builds.extend((target, ["--emit-" + target], None)
                      for target in ("arm64-macho", "arm64-pe", "x86_64-pe", "x86_64-macho"))
        for target, flags, runner in builds:
            binary = self.base / target
            run = subprocess.run([CC, *flags, *sources, "--stats", "-o", binary],
                                 capture_output=True, text=True, timeout=10)
            self.assertEqual(run.returncode, 0, run.stderr)
            if not library and target != "scalar" and not (word and target == "sse2"):
                self.assertRegex(run.stderr, r"\bvector_loops=[1-9]\d* ", target)
            if runner is not None:
                yield [*runner, binary]

    def test_first_difference_at_independent_offsets_and_quantifiers(self):
        source = """
            fn first(a:str, b:str, p:i64, q:i64, n:i64) -> i64 {
                for i in 0..n {
                    if a[p+i] != b[i+q] { return i; }
                }
                return n;
            }
            fn main() {
                let a=read_stdin();
                let n=len(a)/2;
                println(first(a,a,0,n,n));
                println(forall(j in 0..n,a[j]==a[j+n]));
                println(exists(j in 0..n,a[n+j]!=a[j]));
            }
        """
        for binary in self.programs(source):
            for n in [0, 1, 15, 16, 17, 31, 32, 33, 63, 64, 65, 143, 144, 145, 209, 273, 513]:
                data = bytes((13*i + 173) % 256 for i in range(n))
                positions = [0, 1, 15, 16, 17, 32, 63, 79, 80, 127, 143, 144, n-1, n]
                for i in sorted({x for x in positions if 0 <= x <= n}):
                    copy = bytearray(data)
                    if i < n:
                        copy[i] ^= 255
                    output = subprocess.check_output(binary, input=data+copy, timeout=3)
                    expected = f"{i}\n{i == n}\n{i != n}\n".lower().encode()
                    self.assertEqual(output, expected, (n, i))

    def test_resume_at_each_candidate_and_keep_effect_order(self):
        source = """
            var seen:i64=0;
            fn accept(i:i64) -> bool {
                seen=seen+1;
                print(i);
                print(" ");
                return seen==3;
            }
            fn search(data:buf,last:i64,key:i64) -> i64 {
                for i in 1..len(data)-last {
                    if 255 == data[i] && data[last+i] == key && accept(i) { return i; }
                }
                return -1;
            }
            fn main() {
                let data=buf(257);
                data[1]=255; data[9]=255;
                data[17]=255; data[18]=1;
                data[62]=255; data[63]=1;
                data[63+1]=255; data[65]=1;
                data[127]=255; data[128]=1;
                println(search(data,1,1));
                println(search(data,1,257));
                for i in 0..len(data) {
                    if data[i]==1 && accept(i) { break; }
                }
            }
        """
        for binary in self.programs(source):
            output = subprocess.check_output(binary, timeout=3)
            self.assertEqual(output, b"17 62 64 64\n-1\n18 63 65 128 ")

    def test_high_mask_bit_and_resume_after_rejected_pair(self):
        source = """
            fn accept(i:i64)->bool { println(i); return i>80; }
            fn find(s:str, k:i64)->i64 {
                for i in 1..len(s)-1 {
                    if s[i]==k && s[i+1]==255 && accept(i) { return i; }
                }
                return -1;
            }
            fn main(){
                let s=read_stdin();
                println(find(s,128));
                println(exists(j in 0..len(s), s[j]==42));
                println(forall(j in 0..len(s), s[j]!=42));
            }
        """
        # Candidate 80 is lane 63 after the initial 16-byte prefix. The
        # next candidate follows it, but only the second should be accepted.
        for binary in self.programs(source):
            for n in (144, 145, 146, 147, 209, 272, 4095):
                data = bytearray(n)
                data[63] = 42
                data[48] = data[79] = 128
                data[80:84] = b"\x80\xff\x80\xff"
                output = subprocess.check_output(binary, input=data, timeout=3)
                self.assertEqual(output, b"80\n82\n82\ntrue\nfalse\n", (binary, n))

            # The second block starts at 81 and ends at 144. A subsequent
            # hit must not displace the first, even in an overlapping tail.
            for n in (146, 147, 211, 274, 339):
                for pos in sorted({81, 144, n-2}):
                    data = bytearray(n)
                    data[pos:pos+2] = b"\x80\xff"
                    if pos + 65 < n:
                        data[pos+64:pos+66] = b"\x80\xff"
                    output = subprocess.check_output(binary, input=data, timeout=3)
                    self.assertEqual(output, f"{pos}\n{pos}\nfalse\ntrue\n".encode(), (binary, n, pos))

    def test_speculative_loads_cannot_introduce_or_hide_a_trap(self):
        source = """
            fn find(s:str, lo:i64, hi:i64, k:i64, delta:i64)->i64 {
                for i in lo..hi {
                    if s[i]==k && s[delta+i]==120 { return i; }
                }
                return -1;
            }
            fn main(){
                let s=read_stdin();
                println(find(s,parse_int(arg(1)),parse_int(arg(2)),parse_int(arg(3)),parse_int(arg(4))));
            }
        """
        for binary in self.programs(source):
            for lo, hi, k, delta, result in [
                    (0, 67, 120, 0, 0), (0, 67, 0, 0, None), (-1, 40, -1, 1, None),
                    (0, 65, 121, 99, -1), (0, 65, 120, 99, None), (-3, -4, 0, -2, -1),
                    (1, 65, 120, -1, 1), (0, 65, 120, (1 << 63)-1, None),
                    (0, 65, -1, -(1 << 63), -1), (0, 65, 376, 0, -1)]:
                run = subprocess.run([*binary, *map(str, (lo, hi, k, delta))],
                                     capture_output=True, timeout=3, input=b"x"*65)
                if result is None:
                    self.assertEqual(run.returncode, 101)
                    self.assertIn(b"bounds", run.stderr)
                else:
                    self.assertEqual((run.returncode, run.stdout), (0, f"{result}\n".encode()))

            # The last candidate alone would read past the second stream.
            # Its first comparison decides whether that bounds check runs.
            for n in (17, 145, 273):
                for last, status in ((b"y", 0), (b"x", 101)):
                    run = subprocess.run([*binary, "0", str(n), "120", "1"],
                                         input=b"y"*(n-1)+last, capture_output=True, timeout=3)
                    self.assertEqual(run.returncode, status)
                    if status:
                        self.assertIn(b"bounds", run.stderr)
                    else:
                        self.assertEqual(run.stdout, b"-1\n")

    def test_shorter_second_stream_rechecks_aliased_candidates_before_the_tail(self):
        source = """
            fn accept(a:buf,i:i64)->bool {
                println(i);
                if i==144 {
                    a[273]=0;
                    a[417]=251;
                    a[434]=249;
                    return false;
                }
                return true;
            }
            fn find(a:buf,b:buf,gap:i64)->i64 {
                for i in 1..len(a) {
                    if a[i]==251 && b[i+gap]==249 && accept(a,i) { return i; }
                }
                return -1;
            }
            fn scan(a:buf,b:buf,gap:i64,lo:i64)->i64 {
                var i=lo;
                while i<len(a) {
                    if a[i]==251 && b[i+gap]==249 { break; }
                    i=i+1;
                }
                return i;
            }
            fn main(){
                let a=buf(435);
                a[144]=251; a[161]=249;
                a[273]=251; a[290]=249;
                println(find(a,a,17));
                println(scan(a,a,17,145));
                println(scan(a,a,17,418));
                a[419]=251;
                println(scan(a,a,17,145));
                println(scan(a,a,17,418));
            }
        """
        for binary in self.programs(source):
            run = subprocess.run(binary, capture_output=True, timeout=3)
            self.assertEqual(run.stdout, b"144\n417\n417\n417\n435\n417\n")
            self.assertEqual(run.returncode, 101)
            self.assertIn(b"bounds", run.stderr)

    def test_signed_and_unsigned_word_searches_and_quantifiers(self):
        comparisons = {"<": operator.lt, ">": operator.gt, "<=": operator.le, ">=": operator.ge,
                       "==": operator.eq, "!=": operator.ne}
        statements = ""
        for index, op in enumerate(comparisons):
            cursor = f"i{index}"
            statements += f"""
                var {cursor}=1;
                while {cursor}<len(a) {{
                    if a[{cursor}-1] {op} b[{cursor}+1] {{ break; }}
                    {cursor}={cursor}+1;
                }}
                println({cursor});
                println(exists(j in 1..len(a), a[j-1] {op} b[j+1]));
                println(forall(j in 1..len(a), a[j-1] {op} b[j+1]));
            """
        for kind, mask in [("vec", None), ("vec32", 0xffffffff), ("vec", 0xffffffff)]:
            convert = " & 0xffffffff" if kind == "vec" and mask else ""
            source = f"""
                fn main() {{
                    let n=parse_int(arg(1));
                    let pos=parse_int(arg(2));
                    let x=parse_int(arg(3));
                    let y=parse_int(arg(4));
                    let z=parse_int(arg(5));
                    let a={kind}(n);
                    let b={kind}(n+1);
                    for i in 1..n {{
                        a[i-1]=x{convert};
                        b[i+1]=y{convert};
                    }}
                    if pos<n {{ b[pos+1]=z{convert}; }}
                    {statements}
                }}
            """
            low, high = -(1 << 63), (1 << 63)-1
            for binary in self.programs(source, word=True):
                for n in (0, 1, 15, 16, 17, 18, 31, 32, 33, 65):
                    for pos, x, y, z in [(3, low, high, low), (8, high, low, high),
                                         (15, -1, -1, 0), (16, 0, 0, -1), (17, 0, -1, 1),
                                         (n-1 if n > 1 else 1, 0x80000000, 0x7fffffff, -1),
                                         (n+1, 0x80000000, 0x80000000, 1)]:
                        args = list(map(str, (n, pos, x, y, z)))
                        if mask:
                            x, y, z = x & mask, y & mask, z & mask
                        expected = []
                        for compare in comparisons.values():
                            hits = [compare(x, z if i == pos else y) for i in range(1, n)]
                            first = hits.index(True)+1 if any(hits) else max(1, n)
                            expected.extend([str(first), str(any(hits)).lower(), str(all(hits)).lower()])
                        output = subprocess.check_output([*binary, *args], text=True, timeout=3)
                        self.assertEqual(output.splitlines(), expected, (kind, mask, args))

    def test_word_search_rechecks_aliases_and_respects_the_first_trap(self):
        source = """
            fn visit(a:vec, i:i64) -> bool {
                println(i);
                if i==5 { a[39]=-1; }
                return i==40;
            }
            fn find(a:vec,b:vec,lo:i64,n:i64) -> i64 {
                var i=lo;
                while i<n {
                    if a[i-1]<b[i+1] && visit(a,i) { return i; }
                    i=i+1;
                }
                return -1;
            }
            fn main() {
                let a=vec(80);
                let b=vec(parse_int(arg(1)));
                a[4]=-1;
                println(find(a,b,parse_int(arg(2)),parse_int(arg(3))));
            }
        """
        for binary in self.programs(source, word=True):
            for size, lo, end, output, status in [
                    (81, 1, 80, b"5\n40\n40\n", 0), (42, 1, 80, b"5\n40\n40\n", 0),
                    (41, 1, 80, b"5\n", 101), (81, 0, 80, b"", 101),
                    (81, 1, 1, b"-1\n", 0), (81, 6, 80, b"-1\n", 0)]:
                run = subprocess.run([*binary, *map(str, (size, lo, end))], capture_output=True, timeout=3)
                self.assertEqual((run.returncode, run.stdout), (status, output))
                if status:
                    self.assertIn(b"bounds", run.stderr)

    def test_while_byte_scan_leaves_exact_cursor(self):
        source = """
            fn main() {
                let s=read_stdin();
                let n=len(s)/2;
                var i=0;
                while i<n {
                    if s[i]!=s[n+i] { break; }
                    i=i+1;
                }
                println(i);
            }
        """
        for binary in self.programs(source):
            for n in (0, 15, 16, 17, 32, 33, 513):
                for pos in (0, 15, 16, 17, n-1, n):
                    data = bytearray(2*n)
                    if 0 <= pos < n:
                        data[n+pos] = 255
                    result = subprocess.check_output(binary, input=data, timeout=3)
                    self.assertEqual(int(result), pos if 0 <= pos < n else n)

    def test_standard_library_agrees_with_byte_search(self):
        source = """
            fn main() {
                let input=read_stdin();
                let n=parse_int(arg(1));
                let s=slice(input,0,n);
                let needle=slice(input,n,len(input));
                for i in 0..n+1 { println(str_find(s,needle,i)); }
            }
        """
        rng = random.Random(13)
        pairs = [(b"", b""), (b"a"*82, b"a"*17+b"b"), (b"ab"*45, b"abc"),
                 (b"abc"*255+b"abd", b"abc"*34+b"abd"), (bytes(range(256)), b"\xff"),
                 (b"aabaa" + b"_"*80, b"abaa"),
                 (b"abba" + b"_"*80 + b"abcbabca", b"abca"),
                 (b"ab"*80 + b"cb", b"ab"*8 + b"cb"),
                 (b"x"*513, b"x"*513), (b"abc", b"abcd")]
        # The candidate and the text share both endpoints and a long prefix.
        # A mismatch in the repeated alphabet can still distinguish phases.
        for offset in (63, 64, 65, 127):
            pattern = bytearray(b"ab" * 80)
            pattern[offset] = pattern[offset ^ 1]
            needle = bytes(pattern)
            for tail in (63, 64, 65):
                pairs.append((b"ab" * 80 + b"b" * tail, needle))
            pairs.append((b"ab" * 130 + needle, needle))
            pairs.append((b"ab" * 80 + needle + b"ab" * 82 + needle, needle))
        for n in (15, 16, 17, 31, 32, 33, 63, 64, 65, 173):
            data = bytes(rng.choice((0, 1, 255, 64)) for _ in range(n))
            pairs.extend((data, data[n//3:n//3+m]) for m in (0, 1, 2, 5, 19))
        # Adaptive reprobe, repeated endpoints, non-candidate starts, UTF-8 /
        # arbitrary bytes, mid-decoys, multi-phase regimes, and degenerate runs.
        pairs.extend([
            (b"z" + b"ab" * 160 + b"xb", b"ab" * 10 + b"xb"),
            (b" " * 140 + b" " * 16 + b"x    " + b" " * 90, b" " * 16 + b"x    "),
            (b"abxa" * 90 + b"abbbbbbbbbba", b"abbbbbbbbbba"),
            (b"a" * 35 + b"b" * 35 + b"a" * 120 + b"x" + b"a" * 120, b"a" * 20 + b"x" + b"a" * 20),
            (b"z" + (b"a" + b"c" * 31) * 12 + b"a" + b"c" * 30 + b"ba", b"a" + b"c" * 30 + b"ba"),
            ((b"a" * 40 + b"b") * 6 + b"a" * 70, b"a" * 70),
            ((b"a" * 40 + b"b") * 6 + b"a" * 69, b"a" * 70),
            (b"ab" * 90 + b"ac" * 90 + b"ad" * 10 + b"x", b"ac" * 9 + b"ad"),
            ((b"a" * 32 + b"b" + b"a" * 8) * 3 + b"a" * 32 + b"c" + b"a" * 32 + b"x" + b"a" * 8,
             b"a" * 32 + b"x" + b"a" * 8),
            ((b"b" + b"a" * 31 + b"c" + b"a" * 8) * 3 + b"b" + b"a" * 31 + b"x" + b"a" * 8,
             b"b" + b"a" * 31 + b"x" + b"a" * 8),
            ((b"a" * 31 + b"b" + b"c" + b"a" * 8) * 3 + b"a" * 31 + b"b" + b"x" + b"a" * 8,
             b"a" * 31 + b"b" + b"x" + b"a" * 8),
            ((b"aaaaaaaaaab" * 4 + b"aaaaaaaaaac") * 4 + b"aaaaaaaaaab" * 5, b"aaaaaaaaaab" * 5),
            # Short-repeat mismatch-prefix skip boundaries (mis=2 below threshold,
            # mis=3 skip vs needle[0]/needle[mis-1]/interior byte rejection).
            (b"abza" * 24 + b"abxa", b"abxa"),
            (b"abcza" * 24 + b"abcxa" + b"abcza" * 6 + b"abcxa", b"abcxa"),
            (b"abcaa" * 24 + b"abcxa", b"abcxa"),
            (b"abcca" * 24 + b"abcxa", b"abcxa"),
            (b"abcba" * 24 + b"abcxa", b"abcxa"),
            ("猫\x00\xff世界🌍".encode("utf-8") + b"\x80\xbf\xc0\xfe\xff" + "猫🌍".encode("utf-8"),
             "世界🌍".encode("utf-8") + b"\x80\xbf"),
            (bytes(range(256)), b"\x7f\x80"),
            (bytes(range(256)), b"\x00\x01\x02"),
            (bytes(range(256)), b"\xfd\xfe\xff"),
        ])
        for binary in self.programs(source, library=True):
            for data, pattern in pairs:
                output = subprocess.check_output([*binary, str(len(data))], input=data+pattern, timeout=5)
                expected = [data.find(pattern, i) for i in range(len(data)+1)]
                self.assertEqual(list(map(int, output.splitlines())), expected)

    def test_periodic_candidates_with_the_same_probe_frequency(self):
        source = """
            fn main() {
                let s = read_stdin();
                let cut = parse_int(arg(1));
                let needle = slice(s, cut, len(s));
                println(str_find(slice(s, 0, cut), needle, 0));
                println(str_find(s, needle, 1));
            }
        """
        # Both phases have equally frequent pairs. Only one has a long
        # matching prefix. Rescanning it at every hit would read 500 GiB.
        data = b"abac" * (1 << 19)
        needle = b"abac" * ((1 << 18) - 1) + b"acac"
        for binary in self.programs(source, library=True):
            out = subprocess.check_output([*binary, str(len(data))], input=data+needle, timeout=10)
            self.assertEqual(out.splitlines(), [b"-1", str(len(data)).encode()])

    def test_wide_block_boundaries_and_proven_byte_keys(self):
        # Cover every 16/32/64/128/256-byte lane boundary, aligned quad-block
        # hit resolution, same-base constant/register biases, and proven vs
        # out-of-range keys across single, paired, and buffer comparisons.
        source = """
            fn find_single(s:str, lo:i64, hi:i64, key:i64) -> i64 {
                for i in lo..hi {
                    if s[i] == key { return i; }
                }
                return -1;
            }
            fn find_not(s:str, lo:i64, hi:i64, key:i64) -> i64 {
                for i in lo..hi {
                    if s[i] != key { return i; }
                }
                return -1;
            }
            fn find_pair_proven(s:str, pat:str, lo:i64, hi:i64, gap:i64) -> i64 {
                let first = pat[0];
                let second = pat[1];
                for i in lo..hi {
                    if s[i] == first && s[i + gap] == second { return i; }
                }
                return -1;
            }
            fn find_pair_const(s:str, lo:i64, hi:i64, key:i64) -> i64 {
                for i in lo..hi {
                    if s[i] == key && s[i + 1] == 249 { return i; }
                }
                return -1;
            }
            fn find_diff(a:str, b:str, lo:i64, hi:i64) -> i64 {
                for i in lo..hi {
                    if a[i] != b[i] { return i; }
                }
                return -1;
            }
            fn main() {
                let raw = read_stdin();
                var p = 0;
                while p < len(raw) {
                    let n = raw[p] * 256 + raw[p + 1];
                    let lo = raw[p + 2];
                    let gap = raw[p + 3];
                    let key_mode = raw[p + 4];
                    let key = if key_mode == 0 { 251 } else if key_mode == 1 { 256 } else { -1 };
                    p = p + 5;
                    let s = slice(raw, p, p + n);
                    let b = slice(raw, p + n, p + 2 * n);
                    let pat = slice(raw, p + 2 * n, p + 2 * n + 2);
                    p = p + 2 * n + 2;
                    println(find_single(s, lo, n, key));
                    println(find_not(s, lo, n, 97));
                    println(find_pair_proven(s, pat, lo, n - gap, gap));
                    println(find_pair_const(s, lo, n - 1, key));
                    println(find_diff(s, b, lo, n));
                    println(exists(i in lo..n, s[i] == key));
                    println(forall(i in lo..n, s[i] == b[i]));
                    println(exists(i in lo..n, s[i] != b[i]));
                }
            }
        """
        payload = bytearray()
        want = []
        pat = b"\xfb\xf9"
        for n in (16, 17, 31, 32, 33, 47, 48, 63, 64, 65, 127, 128, 129,
                  159, 160, 255, 256, 257, 319, 320, 385, 513):
            for lo in (0, 1, 7):
                if lo >= n:
                    continue
                gap = 1 if n < 20 else 7
                positions = sorted({
                    lo, lo + 15, lo + 16, lo + 31, lo + 32, lo + 63, lo + 64,
                    lo + 95, lo + 127, lo + 128, lo + 191, lo + 192, lo + 255,
                    lo + 256, lo + 319, n - gap - 1, n - 1, n
                })
                for pos in positions:
                    if pos < lo or pos > n:
                        continue
                    s = bytearray(b"a" * n)
                    b = bytearray(b"a" * n)
                    if pos < n:
                        s[pos] = 251
                        if pos + gap < n:
                            s[pos + gap] = 249
                        if pos + 1 < n and gap != 1:
                            s[pos + 1] = 249
                    modes = (0, 1, 2) if pos == lo else (0,)
                    for mode in modes:
                        key = (251, 256, -1)[mode]
                        payload.extend([n >> 8, n & 255, lo, gap, mode])
                        payload.extend(s)
                        payload.extend(b)
                        payload.extend(pat)
                        e_single = next((i for i in range(lo, n) if s[i] == key), -1)
                        e_not = next((i for i in range(lo, n) if s[i] != 97), -1)
                        e_pair = next((i for i in range(lo, n - gap) if s[i] == 251 and s[i + gap] == 249), -1)
                        e_const = next((i for i in range(lo, n - 1) if s[i] == key and s[i + 1] == 249), -1)
                        e_diff = next((i for i in range(lo, n) if s[i] != b[i]), -1)
                        want.extend([
                            str(e_single), str(e_not), str(e_pair), str(e_const), str(e_diff),
                            str(e_single != -1).lower(),
                            str(e_diff == -1).lower(),
                            str(e_diff != -1).lower(),
                        ])
        expected = ("\n".join(want) + "\n").encode()
        for binary in self.programs(source):
            out = subprocess.check_output(binary, input=bytes(payload), timeout=10)
            self.assertEqual(out, expected, binary)

    def test_bounded_spans_wraparound_and_quantifier_exits(self):
        # Cover compile-time span upper bounds across every SIMD tier
        # (12, 16, 24, 32, 48, 64, 100, 128, 200, 320), negative-start and
        # i64-wraparound endpoints, while loops with reassigned cursors,
        # shorter-buffer truncation, and direct quantifier hits.
        source = """
            fn s12(s:str, lo:i64, k:i64) -> i64 {
                for i in lo..lo + 12 { if s[i] == k { return i; } }
                return -1;
            }
            fn s16(s:str, lo:i64, k:i64) -> i64 {
                for i in lo..lo + 16 { if s[i] == k { return i; } }
                return -1;
            }
            fn s24(s:str, lo:i64, k:i64) -> i64 {
                for i in lo..lo + 24 { if s[i] == k { return i; } }
                return -1;
            }
            fn s32(s:str, lo:i64, k:i64) -> i64 {
                for i in lo..lo + 32 { if s[i] == k { return i; } }
                return -1;
            }
            fn s64(s:str, lo:i64, k:i64) -> i64 {
                for i in lo..lo + 64 { if s[i] == k { return i; } }
                return -1;
            }
            fn s100(s:str, lo:i64, k:i64) -> i64 {
                for i in lo..lo + 100 { if s[i] == k { return i; } }
                return -1;
            }
            fn s128(s:str, lo:i64, k:i64) -> i64 {
                for i in lo..lo + 128 { if s[i] == k { return i; } }
                return -1;
            }
            fn s200(s:str, lo:i64, k:i64) -> i64 {
                for i in lo..lo + 200 { if s[i] == k { return i; } }
                return -1;
            }
            fn s320(s:str, lo:i64, k:i64) -> i64 {
                for i in lo..lo + 320 { if s[i] == k { return i; } }
                return -1;
            }
            fn cmp16(a:str, b:str, lo:i64) -> i64 {
                for i in lo..lo + 16 { if a[i] != b[i] { return i; } }
                return -1;
            }
            fn cmp24(a:str, b:str, lo:i64) -> i64 {
                for i in lo..lo + 24 { if a[i] != b[i] { return i; } }
                return -1;
            }
            fn cmp40(a:str, b:str, lo:i64) -> i64 {
                for i in lo..lo + 40 { if a[i] != b[i] { return i; } }
                return -1;
            }
            fn cmp80(a:str, b:str, lo:i64) -> i64 {
                for i in lo..lo + 80 { if a[i] != b[i] { return i; } }
                return -1;
            }
            fn pair64_trunc(s:str, lo:i64, gap:i64, k:i64) -> i64 {
                for i in lo..lo + 64 {
                    if s[i] == k && s[i + gap] == 249 { return i; }
                }
                return -1;
            }
            fn neg_start_bias(s:str, lo:i64, k:i64) -> i64 {
                for i in lo..lo + 64 {
                    if s[i + 16] == k { return i; }
                }
                return -1;
            }
            fn while_reassigned(s:str, lo:i64, hi:i64, k:i64) -> i64 {
                var i = lo;
                i = 0;
                while i < hi {
                    if s[i] == k { return i; }
                    i = i + 1;
                }
                return -1;
            }
            fn q64(s:str, lo:i64, k:i64) -> bool {
                return exists(i in lo..lo + 64, s[i] == k);
            }
            fn q_all_64(s:str, lo:i64, k:i64) -> bool {
                return forall(i in lo..lo + 64, s[i] == k);
            }
            fn q_unbounded(s:str, lo:i64, hi:i64, k:i64) -> bool {
                return exists(i in lo..hi, s[i] == k);
            }
            fn wrap_empty(s:str, lo:i64, k:i64) -> i64 {
                for i in lo..lo + 64 { if s[i] == k { return i; } }
                return -1;
            }
            fn wrap_quant(s:str, lo:i64, k:i64) -> bool {
                return exists(i in lo..lo + 64, s[i] == k);
            }
            fn wrap_rev(s:str, lo:i64, k:i64) -> i64 {
                for i in lo + 64..lo {
                    if s[i] == k { return i; }
                }
                return -1;
            }
            fn main() {
                let raw = read_stdin();
                var p = 0;
                while p < len(raw) {
                    let lo = raw[p];
                    let pos = raw[p + 1] * 256 + raw[p + 2];
                    p = p + 3;
                    let s = slice(raw, p, p + 360);
                    let b = slice(raw, p + 360, p + 720);
                    p = p + 720;
                    println(s12(s, lo, 251));
                    println(s16(s, lo, 251));
                    println(s24(s, lo, 251));
                    println(s32(s, lo, 251));
                    println(s64(s, lo, 251));
                    println(s100(s, lo, 251));
                    println(s128(s, lo, 251));
                    println(s200(s, lo, 251));
                    println(s320(s, lo, 251));
                    println(cmp16(s, b, lo));
                    println(cmp24(s, b, lo));
                    println(cmp40(s, b, lo));
                    println(cmp80(s, b, lo));
                    println(pair64_trunc(slice(s, 0, lo + 64), lo, 7, 251));
                    println(neg_start_bias(s, -10, 251));
                    println(while_reassigned(s, 300, 340, 251));
                    println(q64(s, lo, 251));
                    println(q_all_64(s, lo, 97));
                    println(q_unbounded(s, lo, 360, 251));
                    let near_max = 9223372036854775798;
                    println(wrap_empty(s, near_max, 251));
                    println(wrap_quant(s, near_max, 251));
                    println(wrap_rev(s, 200, 251));
                    if pos == 999 {
                        println(s64(s, 0, 256));
                    }
                    if pos == 998 {
                        println(wrap_rev(s, near_max, 251));
                    }
                }
            }
        """
        payload = bytearray()
        want = []
        for lo in (0, 3, 17):
            positions = sorted({
                lo, lo + 11, lo + 12, lo + 15, lo + 16, lo + 23, lo + 24,
                lo + 31, lo + 32, lo + 39, lo + 40, lo + 47, lo + 54,
                lo + 56, lo + 63, lo + 64, lo + 79, lo + 99, lo + 127,
                lo + 128, lo + 199, lo + 255, lo + 319, 359, 999,
            })
            for pos in positions:
                s = bytearray(b"a" * 360)
                b = bytearray(b"a" * 360)
                if pos < 360:
                    s[pos] = 251
                    if pos + 7 < 360:
                        s[pos + 7] = 249
                # Avoid trapping on s[i+7] when pos is in [lo+57, lo+64) inside pair64_trunc.
                trunc_s = s[:lo + 64]
                if lo + 57 <= pos < lo + 64:
                    s[pos] = 97
                    trunc_s[pos] = 97
                payload.extend([lo, pos >> 8, pos & 255])
                payload.extend(s)
                payload.extend(b)
                for span in (12, 16, 24, 32, 64, 100, 128, 200, 320):
                    hit = next((i for i in range(lo, lo + span) if s[i] == 251), -1)
                    want.append(str(hit))
                for span in (16, 24, 40, 80):
                    hit = next((i for i in range(lo, lo + span) if s[i] != b[i]), -1)
                    want.append(str(hit))
                p_hit = next((i for i in range(lo, lo + 64)
                              if trunc_s[i] == 251 and i + 7 < len(trunc_s) and trunc_s[i + 7] == 249), -1)
                want.append(str(p_hit))
                n_hit = next((i for i in range(-10, 54) if s[i + 16] == 251), -1)
                want.append(str(n_hit))
                w_hit = next((i for i in range(0, 340) if s[i] == 251), -1)
                want.append(str(w_hit))
                want.append(str(any(s[i] == 251 for i in range(lo, lo + 64))).lower())
                want.append(str(all(s[i] == 97 for i in range(lo, lo + 64))).lower())
                want.append(str(any(s[i] == 251 for i in range(lo, 360))).lower())
                want.extend(["-1", "false", "-1"])
                if pos == 999:
                    want.append("-1")
        expected = ("\n".join(want) + "\n").encode()
        wrap_trap = bytes([0, 998 >> 8, 998 & 255]) + b"a" * 720
        for binary in self.programs(source):
            out = subprocess.check_output(binary, input=bytes(payload), timeout=10)
            self.assertEqual(out, expected, binary)
            trap_run = subprocess.run(binary, input=wrap_trap, capture_output=True, timeout=3)
            self.assertEqual(trap_run.returncode, 101, binary)
            self.assertIn(b"bounds", trap_run.stderr, binary)
