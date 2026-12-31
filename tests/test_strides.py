"""Compare loop exit cursors, array contents and first traps for fixed-stride stores."""

from pathlib import Path
import subprocess
import tempfile
import unittest

COMPILER = Path(__file__).resolve().parents[1] / "bin/gordanc"


class StridedFill(unittest.TestCase):
    def programs(self, code, optimized, *, copies=0):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        src = Path(tmp.name) / "fill.gd"
        src.write_text(code)
        for flags in ([], ["--scalar"]):
            exe = src.with_suffix("")
            built = subprocess.run([COMPILER, src, "--stats", *flags, "-o", exe],
                                   check=True, text=True, capture_output=True, timeout=5)
            metrics = dict(x.split("=") for x in built.stderr.split())
            self.assertEqual(int(metrics["strided"]), 0 if flags else optimized)
            self.assertEqual(int(metrics["copies"]), 0 if flags else copies)
            yield exe

    def test_copies_preserve_aliased_ranges_and_validate_both_lengths(self):
        source = """
            fn copy(dst:TYPE, src:TYPE, low:i64, high:i64) {
                var i=low;
                while i<high { dst[i]=src[i]; i=i+1; }
                println(i);
            }
            fn main(){
                let dst=TYPE(parse_int(arg(1)));
                let src=TYPE(parse_int(arg(2)));
                let low=parse_int(arg(3));
                let high=parse_int(arg(4));
                for i in 0..len(src) {src[i]=i*-7712345678-1;}
                copy(dst,src,low,high);
                copy(dst,dst,low,high);
                for i in 0..len(dst) {println(dst[i]);}
            }
        """
        for kind, mask in (("buf", 255), ("vec32", (1 << 32) - 1), ("vec", -1)):
            for exe in self.programs(source.replace("TYPE", kind), 0, copies=1):
                for lo, hi in ((1, 139), (17, 32), (155, 139), (4, 4)):
                    expected = [max(lo, hi)] * 2 + [
                        ((i * -7712345678 - 1) & mask) if lo <= i < hi else 0 for i in range(139)]
                    result = subprocess.check_output([exe, "139", "160", str(lo), str(hi)], timeout=3)
                    self.assertEqual(list(map(int, result.split())), expected)
                for args in (("4", "6", "0", "6"), ("6", "4", "0", "6"), ("8", "8", "-1", "0")):
                    result = subprocess.run([exe, *args], timeout=3, capture_output=True)
                    self.assertEqual(result.returncode, 101)
                    self.assertEqual(result.stdout, b"")
                    self.assertIn(b"index out of bounds", result.stderr)

    def test_only_equal_width_copies_with_matching_indices_are_bulk_transfers(self):
        source = """
            fn main(){
                let s="abcdef";
                let b=buf(len(s));
                for i in 0..len(s) { b[i]=s[i]; }
                println(text(b,len(b)));
                for i in 1..len(b) { b[i]=b[i-1]; }
                println(text(b,len(b)));
                let v=vec(len(b));
                for i in 0..len(v) { v[i]=b[i]; }
                println(v[5]);
            }
        """
        for exe in self.programs(source, 0, copies=1):
            self.assertEqual(subprocess.check_output([exe], timeout=3), b"abcdef\naaaaaa\n97\n")

    def test_strided_bytes_and_words_with_partial_last_batch(self):
        src = """
            fn fill(n:i64, start:i64, step:i64, value:i64) {
                let a=buf(n);
                let v=vec(n);
                var i=start;
                var j=start;
                let high=n-1;
                while i<len(a) { a[i]=value; i=i+step; }
                while j<=high { v[j]=value; j=j+step; }
                println(i); println(j);
                print(text(a,n));
                for p in 0..n { println(v[p]); }
            }
            fn main() {
                for n in 0..72 {
                    for step in 1..11 {
                        fill(n,n%4,step,-3000000019+step);
                    }
                }
                fill(8,2,9223372036854775805,7);
            }
        """
        expected = bytearray()
        inputs = [(n, n % 4, step, -3000000019 + step)
                  for n in range(72) for step in range(1, 11)]
        inputs.append((8, 2, 2**63-3, 7))
        for n, start, step, value in inputs:
            arr = [0] * n
            i = start
            while i < n:
                arr[i] = value
                i += step
            expected.extend(f"{i}\n{i}\n".encode())
            expected.extend(b & 255 for b in arr)
            expected.extend("".join(f"{b}\n" for b in arr).encode())
        for exe in self.programs(src, 2):
            self.assertEqual(subprocess.check_output([exe], timeout=5), expected)

    def test_failed_guards_keep_scalar_traps_and_skipped_loops(self):
        src = """
            fn main(){
                let a=buf(32);
                let limit=parse_int(arg(2));
                let step=parse_int(arg(3));
                var i=parse_int(arg(1));
                while i<=limit { a[i]=3; i=i+step; }
                println(i);
            }
        """
        for exe in self.programs(src, 1):
            for start, end, step in ((-1, 11, 1), (4, 32, 4), (3, 10, -1),
                                     (1, 30, 2**63-1), (0, 2**63-1, 1)):
                run = subprocess.run([exe, str(start), str(end), str(step)], capture_output=True,
                                     timeout=2)
                self.assertEqual(run.returncode, 101)
                self.assertIn(b"bounds", run.stderr)
            self.assertEqual(subprocess.check_output([exe, "15", "12", "0"], timeout=2), b"15\n")
            self.assertEqual(subprocess.check_output([exe, "0", "100", "200"], timeout=2), b"200\n")

    def test_loop_carried_data_dependencies_and_contracts(self):
        code = """
            fn main(){
                let a=vec(65);
                var i=1;
                while i<65 { a[i]=7; i=i+i; }
                println(i);
                i=0;
                while i<65 { a[i]=i; i=i+2; }
                println(a[32]); println(a[1]);
                i=0;
                while i<65 invariant i<17; { a[i]=9; i=i+2; }
            }
        """
        for exe in self.programs(code, 0):
            run = subprocess.run([exe], capture_output=True, timeout=2)
            self.assertEqual(run.stdout, b"128\n32\n7\n")
            self.assertEqual(run.returncode, 101)
            self.assertIn(b"invariant", run.stderr)
