"""Check the private flag representation against independent byte-array semantics."""

from pathlib import Path
import random
import resource
import subprocess
import tempfile
import unittest

COMPILER = Path(__file__).resolve().parents[1] / "bin/gordonc"


def memory_limit():
    resource.setrlimit(resource.RLIMIT_AS, (8 << 20, 8 << 20))


class PrivateFlags(unittest.TestCase):
    def builds(self, source, arrays=1):
        tmp = tempfile.TemporaryDirectory(prefix="gordon flags ")
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        file = folder / "flags.gd"
        file.write_text(source)
        for mode in ("native", "sse2", "scalar"):
            path = folder / mode
            flags = [] if mode == "native" else [f"--{mode}"]
            built = subprocess.run([COMPILER, file, "--stats", *flags, "-o", path],
                                   text=True, capture_output=True, check=True, timeout=10)
            stats = dict(part.split("=") for part in built.stderr.split())
            self.assertEqual(int(stats["flags"]), 0 if mode == "scalar" else arrays)
            yield path

    def test_uneven_first_and_last_words_and_repeated_marks(self):
        cases = []
        for length in (0, 1, 31, 63, 64, 65, 127, 128, 129, 191, 192, 193, 255, 256, 257, 319, 320, 321, 511, 512, 513, 4099):
            for step in (1, 2, 3, 5, 9, 16, 17, 31, 32, 33, 63, 64, 65, 257):
                cases.append((length, length % 68, length, step, (step * 7) % 65, step % 4))
        # Cross the long-fill threshold and end inside a repeated mask.
        # Leave a suffix untouched by the first fill to catch extra marks.
        for step in (1, 3, 15, 16, 17, 31, 32, 33, 63, 64, 65, 127, 128, 129):
            start = (step * 13 + 5) % 97
            end = start + 131072 + step * 5
            cases.append((end + 257, start, end, step, 0, step % 2))
        rng = random.Random(5341)
        for _ in range(220):
            n = rng.randrange(101, 2100)
            cases.append((n, rng.randrange(n), rng.randrange(n + 1), rng.randrange(1, 114),
                          rng.randrange(n), rng.randrange(-1, 3)))
        rows = []
        calls = []
        for n, start, end, step, first, needle in cases:
            data = bytearray(n)
            i = start
            while i < end:
                data[i] = 1
                i += step
            data[1::7] = b"\1" * len(data[1::7])
            data[63:64] = b"\1" * len(data[63:64])
            hits = [j for j in range(first, n) if data[j] == needle]
            rows.extend([str(i), str(sum(data[first:])), str(len(hits)), str(sum(hits)),
                         str(sum(v != needle for v in data[first:])), str(sum(data))])
            calls.append(f"test({n},{start},{end},{step},{first},{needle});")
        code = """
            fn test(n:i64,start:i64,end:i64,step:i64,first:i64,needle:i64) {
                let a=buf(n);
                var i=start;
                while i<end { a[i]=1; i=i+step; }
                println(i);
                i=1;
                while i<len(a) { a[i]=1; i=i+7; }
                if n>63 { a[63]=1; }
                var total=0;
                for j in first..len(a) { total=total+a[j]; }
                println(total);
                var hits=0;
                var sum=0;
                for j in first..len(a) { if a[j]==needle { hits=hits+1; sum=sum+j; } }
                println(hits); println(sum);
                var miss=0;
                for j in first..len(a) { if a[j]!=needle { miss=miss+1; } }
                println(miss);
                var count=0;
                for j in 0..n { let flag=a[j]; if flag==1 { count=count+1; } }
                assert(forall(j in 0..n, a[j] != 2));
                println(count);
            }
            fn main(){ CALLS }
        """.replace("CALLS", "\n".join(calls))
        for exe in self.builds(code):
            output = subprocess.check_output([exe], timeout=10, text=True)
            self.assertEqual(output.splitlines(), rows)

    def test_only_previously_unobserved_flag_buffers_can_change_representation(self):
        template = """
            fn first(a:buf)->i64 {return a[1];}
            struct View {data:buf}
            fn main(){
                let a=buf(513);
                var i=0;
                while i<513 {a[i]=1; i=i+2;}
                OBSERVE
            }
        """
        for observe, answer in (
            ("let x=a; x[1]=7; println(a[1]);", b"7\n"),
            ("let view=View(a); println(view.data[2]);", b"1\n"),
            ("println(first(a));", b"0\n"),
            ("a[1]=argc(); println(a[1]);", b"1\n"),
            ("a[1]=23; println(a[1]);", b"23\n"),
            ("a[0]=0; println(a[0]);", b"0\n"),
            ("print(text(a,513));", b"\1\0" * 256 + b"\1"),
            ("assert(a[2]==1);" * 260 + "println(a[512]);", b"1\n"),
        ):
            with self.subTest(suffix=observe[-30:]):
                for exe in self.builds(template.replace("OBSERVE", observe), 0):
                    self.assertEqual(subprocess.check_output([exe], timeout=5), answer)

    def test_long_marking_runs_observe_pending_writes_before_reads_and_reductions(self):
        # A low read is independent of the long suffix. High reads, even
        # inside a quantified expression, must see every earlier write.
        source = """
            fn main() {
                let n=parse_int(arg(1));
                for pass in 0..3 {
                    arena {
                        let a=buf(n);
                        let b=buf(n);
                        assert(a[n-1]==0 && b[n-1]==0);
                        var i=pass;
                        while i<n { a[i]=1; i=i+5; }
                        println(i);
                        assert(a[pass]==1 && b[pass]==0);
                        i=3;
                        while i<n { b[i]=1; i=i+165; }
                        a[n-1]=1;
                        println(a[262144+pass+1]);
                        assert(forall(j in n-257..n, b[j]==1 || (j-3)%165!=0));
                        println(b[3+165*1800]);
                        i=262149;
                        while i<n {a[i]=1; i=i+9;}
                        i=11;
                        while i<n-17 {a[i]=1; i=i+216;}
                        var hits=0;
                        var sum=0;
                        for k in 63..n {
                            if a[k]==1 {hits=hits+1; sum=sum+k;}
                        }
                        println(hits); println(sum);
                    }
                }
            }
        """
        n = 918_091
        expected = []
        for start in range(3):
            a = bytearray(n)
            for first, stop, step in ((start, n, 5), (262149, n, 9), (11, n - 17, 216)):
                a[first:stop:step] = b"\1" * len(range(first, stop, step))
            a[-1] = 1
            expected.extend([start + len(range(start, n, 5)) * 5, 1, 1, sum(a[63:]),
                             sum(i for i in range(63, n) if a[i])])
        for exe in self.builds(source, arrays=2):
            rows = subprocess.check_output([exe, str(n)], timeout=5)
            self.assertEqual(list(map(int, rows.split())), expected)

    def test_queue_capacity_sparse_gaps_and_exact_exit_cursor(self):
        source = """
            fn main() {
                let a=buf(2048003);
                var checksum=0;
                for j in 0..617 {
                    var i=j*13 + (j%2)*1572864;
                    let hi=400000 + j*17 + (j%2)*1572864;
                    let step=611+(j*1777)%4096;
                    while i<=hi {a[i]=1; i=i+step;}
                    checksum=checksum+i;
                }
                println(checksum);
                var total=0;
                for i in 0..len(a) {total=total+a[i];}
                println(total);
                for i in 450000..1572864 {assert(a[i]==0);}
            }
        """
        marks = bytearray(2048003)
        checksum = 0
        for j in range(617):
            lo = j * 13 + (j % 2) * 1572864
            hi = 400000 + j * 17 + (j % 2) * 1572864
            step = 611 + (j * 1777) % 4096
            count = len(range(lo, hi + 1, step))
            marks[lo:hi+1:step] = b"\1" * count
            checksum += lo + count * step
        for exe in self.builds(source):
            result = subprocess.check_output([exe], timeout=5)
            self.assertEqual(result, f"{checksum}\n{sum(marks)}\n".encode())

    def test_overlapping_progressions_preserve_all_marks_and_both_cursors(self):
        cases = []
        expected = []
        n = 580_011
        # Containment, coverage of alternating marks (both phases), neither
        # phase covered and starts or ends outside the covering interval.
        for first, second, offset, extra in (
            (1, 171, 7, 0), (2, 151, 0, 0), (2, 151, 1, 0), (6, 21, 0, 0),
            (6, 21, 3, 0), (6, 21, 5, 0), (6, 18, 12, 0), (6, 18, 1, 0),
            (6, 21, -3, 0), (6, 21, 3, 27), (7, 53, 0, 0), (512, 768, 256, 0),
        ):
            start, end = 262_151, n - 27
            marks = bytearray(n)
            for low, high, stride in ((start, end, first), (start + offset, end + extra, second)):
                count = len(range(low, high, stride))
                marks[low:high:stride] = b"\1" * count
                expected.append(low + count * stride)
            expected.extend([sum(marks), sum(j for j, b in enumerate(marks) if b)])
            cases.append(f"sample({n},{start},{end},{first},{start+offset},{end+extra},{second});")
        source = """
            fn sample(n:i64,lo:i64,hi:i64,step:i64,lo2:i64,hi2:i64,step2:i64) {
                let a=buf(n);
                var i=lo;
                while i<hi {a[i]=1; i=i+step;}
                println(i);
                i=lo2;
                while i<hi2 {a[i]=1; i=i+step2;}
                println(i);
                var count=0;
                var positions=0;
                for j in 0..n {
                    if a[j]==1 {count=count+1; positions=positions+j;}
                }
                println(count); println(positions);
            }
            fn main(){ CALLS }
        """.replace("CALLS", "\n".join(cases))
        for exe in self.builds(source):
            rows = subprocess.check_output([exe], timeout=5)
            self.assertEqual(list(map(int, rows.split())), expected)

    def test_reuse_bounds_and_original_traps(self):
        code = """
            fn main() {
                let n=parse_int(arg(1));
                let start=parse_int(arg(2));
                let step=parse_int(arg(3));
                let end=parse_int(arg(4));
                for pass in 0..3 {
                    arena {
                        let a=buf(n);
                        assert(forall(j in 0..n, a[j]==0));
                        var i=start;
                        while i<=end {a[i]=1; i=i+step;}
                        println(i);
                        if start<=end { assert(a[start]==1); }
                        if start>=0 && start<end { assert(exists(j in 0..n, a[j]==1)); }
                    }
                }
            }
        """
        for exe in self.builds(code):
            for args, reason in (
                ((64, 1, -1, 17), b"bounds"), ((64, 0, 1, 64), b"bounds"),
                ((1, -1, 2, 0), b"bounds"), ((33, 1, 2**63-1, 21), b"bounds"),
                ((-1, 1, 1, 0), b"invalid allocation size"),
                ((2**63-4135, 1, 1, 0), b"invalid allocation size"),
            ):
                result = subprocess.run([exe, *map(str, args)], timeout=5, capture_output=True)
                self.assertEqual(result.returncode, 101, args)
                self.assertIn(reason, result.stderr)
            self.assertEqual(subprocess.check_output([exe, "1601", "7", "6", "1599"],
                                                     timeout=5), b"1603\n"*3)

    def test_limited_memory_and_nonzero_start_of_index_sum(self):
        code = """
            fn main(){
                let a=buf(24000000);
                var i=0;
                while i<len(a) { a[i]=1; i=i+3; }
                var total=0;
                var count=0;
                for j in 7..len(a) {
                    if a[j]==1 { total=total+j; count=count+1; }
                }
                println(total); println(count);
            }
        """
        expected = f"{3*7999999*8000000//2 - 9}\n7999997\n".encode()
        exe = next(self.builds(code))
        self.assertEqual(subprocess.check_output([exe], timeout=5, preexec_fn=memory_limit), expected)
