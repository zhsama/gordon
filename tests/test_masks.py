"""Check cross-lane state, guard conditions and scalar fallbacks for byte masks."""

from pathlib import Path
import random
import subprocess
import tempfile
import unittest

COMPILER = Path(__file__).resolve().parents[1] / "bin/gordanc"


class ByteMasks(unittest.TestCase):
    def builds(self, source, masks=1):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        src = Path(folder.name) / "classify.gd"
        src.write_text(source)
        programs = []
        for mode in ([], ["--avx2"], ["--sse2"], ["--scalar"]):
            path = src.with_suffix("." + (mode[0][2:] if mode else "native"))
            built = subprocess.run([COMPILER, src, "--stats", *mode, "-o", path],
                                   capture_output=True, check=True, text=True, timeout=5)
            stats = dict(part.split("=") for part in built.stderr.split())
            self.assertEqual(int(stats["masks"]), 0 if "--scalar" in mode else masks)
            programs.append(path)
        return programs

    def test_transitions_reductions_wrapping_and_last_lane(self):
        programs = self.builds("""
            fn classify(data:str, lo:i64, hi:i64, initial:bool) {
                var previous=initial;
                var edges=0;
                var starts=0;
                var rare=9223372036854775807;
                for i in lo..hi {
                    let b=data[i];
                    if b == 255 || b == 0 { rare=rare+1; }
                    let high=b>126 && b<251;
                    if !previous && high { starts=starts+1; }
                    if !previous && high { edges=edges+1; }
                    if previous && !high { edges=edges+1; }
                    previous=high;
                }
                println(starts); println(edges); println(rare); println(previous);
            }
            fn main(){
                let data=read_stdin();
                for start in 0..18 {
                    classify(data,start,len(data),true);
                    classify(data,start,len(data),false);
                }
            }
        """)
        for size in (0, 1, 15, 16, 17, 31, 32, 33, 64, 127, 128, 129, 159, 160, 255, 256,
                     257, 319, 320, 321, 8193):
            data = random.Random(515 + size).randbytes(size)
            if size == 256:
                data = bytes(range(256))
            rows = []
            for start in range(18):
                tail = data[start:]
                for initial in (True, False):
                    flags = [initial] + [126 < b < 251 for b in tail]
                    starts = sum(b and not a for a, b in zip(flags, flags[1:]))
                    edges = sum(a != b for a, b in zip(flags, flags[1:]))
                    rare = tail.count(0) + tail.count(255)
                    wrapped = (rare - 1) % (1 << 64) - (1 << 63)
                    rows.append(f"{starts}\n{edges}\n{wrapped}\n{str(flags[-1]).lower()}\n")
            for exe in programs:
                out = subprocess.check_output([exe], input=data, timeout=3)
                self.assertEqual(out, "".join(rows).encode())

    def test_dense_unaligned_batches_preserve_wrap_and_boundary_transitions(self):
        programs = self.builds("""
            fn main() {
                let data = read_stdin();
                for lo in 0..33 {
                    var dense = 9223372036854775807;
                    var edges = 0;
                    var prev = true;
                    for i in lo..len(data) {
                        let b = data[i];
                        if b == 254 { dense = dense + 1; }
                        let next = b == 0 || (b >= 4 && b < 7);
                        if prev && !next { edges = edges + 1; }
                        if !prev && next { edges = edges + 1; }
                        prev = next;
                    }
                    println(dense); println(edges); println(prev);
                }
            }
        """)
        # Long runs overflow an unflushed byte accumulator. Change state on
        # both sides of batch boundaries and finish with an incomplete vector.
        raw = b"\xfe" * 8192 + b"\0" * 4095 + b"\x07\x04\x05" + b"\xfe" * 8189 + b"\x06"
        rows = []
        for start in range(33):
            part = raw[start:]
            flags = [True] + [b in (0, 4, 5, 6) for b in part]
            edges = sum(a != b for a, b in zip(flags, flags[1:]))
            dense = part.count(254) - 1 - (1 << 63)
            rows.append(f"{dense}\n{edges}\n{str(flags[-1]).lower()}\n")
        for exe in programs:
            self.assertEqual(subprocess.check_output([exe], input=raw, timeout=3),
                             "".join(rows).encode())

    def test_unaligned_sums_with_reversed_and_empty_ranges(self):
        programs = self.builds("""
            fn main() {
                let data=read_stdin();
                for low in 0..33 {
                    var total=-1;
                    var matches=0;
                    for i in low..len(data) {
                        total=data[i]+total;
                        if data[i]<243 && data[i]>11 { matches=matches+1; }
                        if data[i]>=42 && data[i]<42 { matches=matches+1; }
                    }
                    println(total); println(matches);
                }
            }
        """)
        data = bytes(range(256))*33 + b"\x0b\x0c\xf2\xf3"
        rows = []
        for low in range(33):
            tail = data[low:]
            rows.extend((sum(tail)-1, sum(11 < b < 243 for b in tail)))
        for exe in programs:
            out = subprocess.check_output([exe], input=data, timeout=5)
            self.assertEqual(list(map(int, out.split())), rows)

    def test_unsigned_comparisons_over_partial_and_disjoint_intervals(self):
        programs = self.builds("""
            fn main() {
                let data=buf(256);
                for i in 0..256 { data[i]=i; }
                for first in 0..18 {
                    var matches=0;
                    for j in first..248 {
                        if data[j] >= 127 && (data[j] <= 200 || data[j] != 237) {
                            matches=matches+1;
                        }
                        if data[j] < 16 { matches=matches+1; }
                    }
                    println(matches);
                }
            }
        """)
        expected = "".join(f"{120 + max(0,16-start)}\n" for start in range(18))
        for exe in programs:
            self.assertEqual(subprocess.check_output([exe], text=True, timeout=3), expected)

    def test_later_counters_and_constants_cannot_clobber_deep_temporaries(self):
        for tail in ("", "if b == 9 { total=total+1; }"):
            programs = self.builds("""
                fn main() {
                    let data=read_stdin();
                    var total=0;
                    for i in 0..len(data) {
                        let b=data[i];
                        if b==2 || (b==3 || (b==4 || (b==5 || (b==6 || b==0)))) {
                            total=total+1;
                        }
            """ + tail + """
                    }
                    println(total);
                }
            """, masks=0)
            for exe in programs:
                out = subprocess.check_output([exe], input=bytes(32) + bytes([9])*16, timeout=3)
                self.assertEqual(out, b"48\n" if tail else b"32\n")

    def test_out_of_bounds_subranges_take_the_original_trap(self):
        programs = self.builds("""
            fn main() {
                let s=read_stdin();
                var count=0;
                for i in parse_int(arg(1))..parse_int(arg(2)) {
                    let b=s[i];
                    if b != 0 { count=count+1; }
                }
                println(count);
            }
        """)
        for exe in programs:
            for args in (("-1", "73"), ("2", "74"), ("0", "9223372036854775807")):
                result = subprocess.run([exe, *args], input=b"x"*73, capture_output=True, timeout=3)
                self.assertEqual(result.returncode, 101)
                self.assertIn(b"bounds", result.stderr)
            self.assertEqual(subprocess.check_output([exe, "-1", "-2"], input=b""), b"0\n")

    def test_leaf_predicates_can_classify_current_byte_in_any_lane(self):
        programs = self.builds("""
            fn space(x:i64)->bool { return x==32 || (x>=9 && x<=13); }
            fn unprintable(b:i64)->bool { return !(b>=32 && b<127); }
            fn main() {
                let data = read_stdin();
                var total = 0;
                var starts = 0;
                var previous = true;
                for i in 0..len(data) {
                    let b = data[i];
                    let next = space(b);
                    if !next && unprintable(data[i]) { total=total+1; }
                    if previous && !next { starts=starts+1; }
                    previous=next;
                }
                println(total); println(starts);
            }
        """)
        data = (bytes(range(256)) + b"\t" + b"x"*31 + b" ") * 512 + b"\x80"
        expected = sum(not (32 <= b < 127 or 9 <= b <= 13) for b in data)
        for exe in programs:
            self.assertEqual(subprocess.check_output([exe], input=data, timeout=3),
                             f"{expected}\n{len(data.split())}\n".encode())

    def test_predicate_calls_cannot_drop_contracts_traps_or_argument_effects(self):
        cases = [
            ("fn f(b:i64)->bool requires b!=5; { return b==0; }", "f(data[i])", 101),
            ("fn f(b:i64)->bool { return b==100/(5-b); }", "f(data[i])", 101),
            ("fn f(b:i64)->bool { return b==0; }", "f(get(data,i))", 0),
            ("fn f(b:i64)->bool { return b==0; }", "f(i)", 0),
            ("fn f(b:i64)->bool { return b==0; }", "f(data[i+1])", 101),
        ]
        for leaf, predicate, status in cases:
            with self.subTest(predicate=predicate, leaf=leaf):
                programs = self.builds(leaf + """
                    var calls:i64=0;
                    fn get(data:str,i:i64)->i64 { calls=calls+1; return data[i]; }
                    fn main() {
                        let data=read_stdin();
                        var hits=0;
                        for i in 0..len(data) {
                            if CONDITION { hits=hits+1; }
                        }
                        println(hits); println(calls);
                    }
                """.replace("CONDITION", predicate), masks=0)
                for exe in programs:
                    result = subprocess.run([exe], input=bytes(range(256)) * 2,
                                            capture_output=True, timeout=3)
                    self.assertEqual(result.returncode, status, result.stderr)
                    if not status:
                        self.assertEqual(result.stdout, b"1\n0\n" if predicate == "f(i)"
                                         else b"2\n512\n")

    def test_byte_sets_with_collisions_and_partial_groups(self):
        cases = (
            ("b==0 || (b<47 && b>40)", {0, *range(41, 47)}),
            ("b==21 || b==5", {5, 21}),
            ("b==128 || b==255", {128, 255}),
            ("(b>=4 && b<=29) || b==90", {*range(4, 30), 90}),
            ("b==3 || b==3 || (b>=100 && b<=105)", {3, *range(100, 106)}),
        )
        for expr, members in cases:
            programs = self.builds("""
                fn member(b:i64)->bool { return CONDITION; }
                fn main(){
                    let data=read_stdin();
                    var previous=true;
                    var starts=0;
                    var ends=0;
                    for i in 0..len(data) {
                        let next=member(data[i]);
                        if !previous && next { starts=starts+1; }
                        if previous && !next { ends=ends+1; }
                        previous=next;
                    }
                    println(starts); println(ends); println(previous);
                }
            """.replace("CONDITION", expr))
            for extra in range(0, 256, 64):
                data = bytes(range(256)) * 2 + bytes(range(extra)) + b"\xff\x00\x05"
                flags = [True] + [b in members for b in data]
                starts = sum(b and not a for a, b in zip(flags, flags[1:]))
                ends = sum(a and not b for a, b in zip(flags, flags[1:]))
                expected = f"{starts}\n{ends}\n{str(flags[-1]).lower()}\n".encode()
                for exe in programs:
                    with self.subTest(expr=expr, extra=extra, exe=exe.name):
                        out = subprocess.check_output([exe], input=data, timeout=3)
                        self.assertEqual(out, expected)

    def test_unrelated_state_writes_calls_and_multiple_data_sources(self):
        programs = self.builds("""
            var changes:i64=0;
            fn touch(b:i64)->bool { changes=changes+1; return b==0; }
            fn main(){
                let a=buf(64);
                let b=buf(64);
                var count=0;
                for i in 0..len(a) {
                    let c=a[i];
                    if c == 0 && touch(c) { count=count+1; }
                }
                for i in 0..len(b) {
                    let c=b[i];
                    if c==0 && a[i]==0 { count=count+1; }
                    b[i]=1;
                }
                var state=true;
                for i in 0..len(a) {
                    let c=a[i];
                    let next=state && c==0;
                    if next { count=count+1; }
                    state=next;
                }
                println(count); println(changes);
            }
        """, masks=0)
        for exe in programs:
            self.assertEqual(subprocess.check_output([exe], timeout=3), b"192\n64\n")
