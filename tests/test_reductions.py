"""Compare native fast paths with scalar semantics on identical byte inputs."""

from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class NativeCases(unittest.TestCase):
    def builds(self, source, *, versions=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        file = root / "scan.gd"
        file.write_text(source)
        programs = []
        for name, flags in (("native", []), ("scalar", ["--scalar"])):
            path = root / name
            result = subprocess.run([ROOT / "bin/gordan", "build", file, *flags, "--stats", "-o", path],
                                    check=True, text=True, capture_output=True, timeout=5)
            if versions is not None:
                stats = dict(pair.split("=") for pair in result.stderr.split())
                self.assertEqual(int(stats["versioned_ranges"]), 0 if flags else versions)
            programs.append(path)
        return programs


class Reductions(NativeCases):
    def test_wide_sums_widen_before_adding_and_preserve_scalar_tails(self):
        source = """
            fn words(a:vec, low:i64, high:i64) -> i64 {
                var sum=17;
                for i in low..high { sum=sum+a[i]; }
                return sum;
            }
            fn dwords(a:vec32, low:i64, high:i64) -> i64 {
                var sum=-9;
                var i=low;
                while i<=high { sum=a[i]+sum; i=i+1; }
                assert(i==high+1 || i==low);
                return sum;
            }
            fn main() {
                let low=parse_int(arg(1));
                let high=parse_int(arg(2));
                let a=vec(1024);
                let b=vec32(1024);
                for i in 0..1024 {
                    a[i]=i*123456789012345678;
                    b[i]=i*3735928559;
                }
                if argc()>3 { println(dwords(b,low,high-1)); }
                println(words(a,low,high));
                println(dwords(b,low,high-1));
            }
        """
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "words.gd"
            path.write_text(source)
            exe = path.with_suffix("")
            for mode in ([], ["--sse2"], ["--avx2"], ["--scalar"]):
                result = subprocess.run([ROOT / "bin/gordanc", path, *mode, "--stats", "-o", exe],
                                        check=True, text=True, capture_output=True, timeout=5)
                loops = 0 if mode == ["--scalar"] else 2
                self.assertIn(f" vector_loops={loops} ", result.stderr)
                for low, high in ((5, 3), (0, 0), (0, 15), (0, 16), (1, 18), (7, 134),
                                  (3, 131), (2, 131), (5, 1001), (1, 1024)):
                    words = 17 + sum(i * 123456789012345678 for i in range(low, high))
                    dwords = -9 + sum(i * 3735928559 % (1 << 32) for i in range(low, high))
                    output = subprocess.check_output([exe, str(low), str(high)], timeout=3)
                    signed = (words + (1 << 63)) % (1 << 64) - (1 << 63)
                    self.assertEqual(output, f"{signed}\n{dwords}\n".encode())
                for extra in ([], ["dword"]):
                    for low, high in (("-1", "20"), ("0", "1025")):
                        result = subprocess.run([exe, low, high, *extra], capture_output=True, timeout=3)
                        self.assertEqual(result.returncode, 101)
                        self.assertEqual(result.stdout, b"")
                        self.assertIn(b"index out of bounds", result.stderr)

    def test_selected_index_preserves_ties_empty_ranges_and_running_values(self):
        source = """
            fn scan(a:vec32, lo:i64, hi:i64, seed:i64) {
                var best = seed;
                var total = -7;
                for i in lo..hi {
                    if a[i] > a[best] { best = i; }
                    total = a[best] + total;
                }
                println(best);
                println(total);
                println(fold_left(i in lo..hi, j=seed, if a[j] > a[i] { j } else { i }));
            }
            fn main() {
                let a = vec32(5);
                a[0] = -2; a[1] = 1; a[2] = -1; a[3] = 42; a[4] = -1;
                scan(a,parse_int(arg(1)),parse_int(arg(2)),parse_int(arg(3)));
            }
        """
        for program in self.builds(source):
            for lo, hi, seed, expected in ((1, 5, 0, [2, -7 + 4 * 2**32 - 5, 4]),
                                           (1, 4, 4, [4, -7 + 3 * (2**32 - 1), 2]),
                                           (3, 3, -1, [-1, -7, -1]), (4, 1, 5, [5, -7, 5])):
                out = subprocess.check_output([program, str(lo), str(hi), str(seed)], timeout=3)
                self.assertEqual(list(map(int, out.split())), expected)
            for lo, hi, seed in ((-1, 2, 1), (1, 6, 0), (1, 2, 5)):
                run = subprocess.run([program, str(lo), str(hi), str(seed)], capture_output=True, timeout=3)
                self.assertEqual((run.returncode, run.stdout, run.stderr),
                                 (101, b"", b"runtime error: index out of bounds\n"))

    def test_selected_index_observes_reassignment_and_alias_writes(self):
        for program in self.builds("""
            fn scan(a:vec, alias:vec) {
                var best = 0;
                for i in 1..len(a) {
                    if a[i] > a[best] { best = i; }
                    alias[best] = -1;
                }
                println(best);
                best = 0;
                for i in 0..len(a) {
                    if a[i] > a[best] { best = i; }
                    best = best + a[best];
                }
            }
            fn main() { let a=vec(3); a[0]=5; a[1]=2; a[2]=1; scan(a,a); }
        """):
            run = subprocess.run([program], capture_output=True, timeout=3)
            self.assertEqual((run.returncode, run.stdout, run.stderr),
                             (101, b"2\n", b"runtime error: index out of bounds\n"))

    def test_saturated_vector_counters_and_cached_cpu_selection(self):
        programs = self.builds("""
            fn count(s: str, b: i64) -> i64 {
                var n = 0;
                for i in 0..len(s) { if s[i] == b { n = n + 1; } }
                return n;
            }
            fn main() {
                let s = read_stdin();
                println(count(s, 255));
                println(count(s, 0));
                println(count(s, 255));
            }
        """)
        for size in (127, 128, 129, 255 * 128 - 1, 255 * 128, 255 * 128 + 1, 512 * 128 + 47):
            for program in programs:
                result = subprocess.check_output([program], input=b"\xff" * size, timeout=2)
                self.assertEqual(result, f"{size}\n0\n{size}\n".encode())

    def test_affine_byte_fills_preserve_modular_arithmetic_across_blocks(self):
        expressions = [
            ("3 - i * 97 + 9 * (i >> 4)", lambda i, n: 3 - i * 97 + 9 * (i >> 4)),
            ("(i * 37 + (i >> 7) + n) & 255", lambda i, n: i * 37 + (i >> 7) + n),
            ("-((i << 65) - n) + (i >> 127)", lambda i, n: -2 * i + n + (i >> 63)),
            ("i * 0x80000000000000ff", lambda i, n: -i),
            ("(i >> 5) - 9 * (i >> 5)", lambda i, n: -8 * (i >> 5)),
            ("-1", lambda i, n: 255),
            ("(i >> 3) + (i >> 4)", lambda i, n: (i >> 3) + (i >> 4)),
        ]
        body = "\n".join(
            "for i in 0..n { b[i] = " + expr + "; } print(text(b,n));"
            for expr, _ in expressions
        )
        programs = self.builds("fn main(){ let n=parse_int(arg(1)); let b=buf(n); " + body + " }")
        for size in (0, 1, 15, 16, 17, 31, 32, 255, 256, 257, 2049, 65539):
            expected = bytes(fn(i, size) & 255 for _, fn in expressions for i in range(size))
            for program in programs:
                out = subprocess.check_output([program, str(size)], timeout=2)
                self.assertEqual(out, expected)

    def test_fill_never_hoists_a_trap_or_load_across_iterations(self):
        programs = self.builds("""
            fn main() {
                let b = buf(96);
                for i in 0..0 { b[i] = i / 0; }
                for i in 0..len(b) { b[i] = b[0] + 2; }
                assert(b[0] == 2 && b[95] == 4);
                for i in 0..len(b) { b[i] = 1 / (i - 5); }
            }
        """)
        for program in programs:
            run = subprocess.run([program], capture_output=True, timeout=2)
            self.assertEqual(run.returncode, 101)
            self.assertIn(b"division by zero", run.stderr)

    def test_block_boundaries_positions_and_non_byte_needles(self):
        programs = self.builds("""
            fn counts(data: str, lo: i64, hi: i64, key: i64) {
                var hits = 11;
                var pos = -50;
                var i = lo;
                while i <= hi {
                    if data[i] == key {
                        pos = pos + i;
                        hits = hits + 1;
                    }
                    i = i + 1;
                }
                println(hits);
                println(pos);
            }
            fn other(data: str, start: i64, key: i64) {
                var total = 0x7fffffffffffffff;
                var miss = 0;
                var sum = 0;
                for i in start..len(data) { total = total + data[i]; }
                for i in start..len(data) { if data[i] != key { miss = miss + 1; } }
                for i in start..len(data) { if data[i] == key { sum = sum + i; } }
                println(total);
                println(miss);
                println(sum);
            }
            fn main() {
                let data = read_stdin();
                let key = parse_int(arg(1));
                for start in 0..18 {
                    counts(data, start, len(data)-1, key);
                    other(data, start, key);
                }
            }
        """)
        for size in (0, 1, 15, 16, 17, 31, 32, 47, 64, 255, 4096, 16385, 65539):
            data = bytes((i * 23 + i // 7) % 256 for i in range(size))
            for key in (-1, 0, 128, 255, 256):
                with self.subTest(size=size, key=key):
                    lines = []
                    for start in range(18):
                        tail = data[start:]
                        positions = [i for i, x in enumerate(tail, start) if x == key]
                        total = ((1 << 64) - 1 + sum(tail)) % (1 << 64) - (1 << 63)
                        lines.extend([11 + len(positions), sum(positions) - 50, total,
                                      len(tail) - len(positions), sum(positions)])
                    expected = "".join(f"{n}\n" for n in lines).encode()
                    for program in programs:
                        actual = subprocess.check_output([program, str(key)], input=data, timeout=2)
                        self.assertEqual(actual, expected)

    def test_dependencies_between_predicate_and_accumulators(self):
        programs = self.builds("""
            fn main() {
                let data = read_stdin();
                var i = 0;
                var target = 0;
                while i < len(data) {
                    if data[i] == target { target = target + 1; }
                    i = i + 1;
                }
                var diagonal = 0;
                for j in 0..len(data) {
                    if data[j] == j { diagonal = diagonal + 1; }
                }
                println(target);
                println(diagonal);
            }
        """)
        for program in programs:
            self.assertEqual(subprocess.check_output([program], input=bytes(range(256)), timeout=2),
                             b"256\n256\n")

    def test_query_batches_match_independent_counts_with_large_and_negative_keys(self):
        programs = self.builds("""
            fn frequency(key: i64, data: str) -> i64 {
                var n = 0;
                var i = 0;
                while i < len(data) {
                    if key != data[i] { n = n + 1; }
                    i = i + 1;
                }
                return n;
            }
            fn main() {
                let data = read_stdin();
                var sum = 0;
                for j in -5..265 {
                    let count = frequency(j, data);
                    sum = sum + count * j;
                }
                println(sum);
                for k in 0..50 {
                    let count = frequency(k << 62, data);
                    sum = sum + count;
                }
                println(sum);
            }
        """)
        for data in (b"", bytes(range(256)), b"\0" * 10000 + b"\x80\xffAB"):
            def count(key):
                return len(data) - (data.count(key) if 0 <= key <= 255 else 0)
            first = sum(count(j) * j for j in range(-5, 265))
            second = first + sum(count((k << 62) % (1 << 64)) for k in range(50))
            for program in programs:
                out = subprocess.check_output([program], input=data, timeout=3)
                self.assertEqual(out, f"{first}\n{second}\n".encode())

    def test_query_batches_must_observe_alias_writes_and_argument_effects(self):
        programs = self.builds("""
            fn count(data:buf, key:i64) -> i64 {
                var n=0;
                for i in 0..len(data) { if data[i] == key { n=n+1; } }
                return n;
            }
            fn flip(data:buf, i:i64) -> i64 { data[i]=1; return 1; }
            fn main() {
                let data=buf(64);
                let alias=data;
                var total=0;
                for k in 0..64 {
                    alias[k]=1;
                    let hits=count(data, 1);
                    total=total+hits;
                }
                let other=buf(64);
                for j in 0..64 {
                    let hits=count(other, flip(other,j));
                    total=total+hits;
                }
                println(total);
            }
        """)
        for program in programs:
            self.assertEqual(subprocess.check_output([program], timeout=2), b"4160\n")
