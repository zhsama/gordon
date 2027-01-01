"""Cross-check binary64 operations, static evaluation and native I/O."""

import json
import math
from pathlib import Path
import random
import shutil
import struct
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CC = ROOT / "bin/gordonc"
SIGN = 1 << 63
NAN = 0x7ff8000000000000


def signed(n):
    return (n ^ SIGN) - SIGN


def floating(n):
    return struct.unpack("<d", struct.pack("<Q", n))[0]


def bits(x):
    if math.isnan(x):
        return NAN
    return struct.unpack("<q", struct.pack("<d", x))[0]


def divide(x, y):
    if y != 0:
        return x / y
    if x == 0 or math.isnan(x):
        return math.nan
    return math.copysign(math.inf, x * math.copysign(1.0, y))


def pairs():
    special = [0, SIGN, 1, SIGN+1, (1 << 52)-1, 1 << 52, SIGN | (1 << 52),
               0x3fefffffffffffff, 0x3ff0000000000000, 0x4000000000000000,
               0x7fefffffffffffff, 0xffefffffffffffff, 0x7ff0000000000000,
               0xfff0000000000000, 0x7ff80000abcdef01, 0xfff0000000000071]
    yield from ((a, b) for a in special for b in special)
    r = random.Random(802)
    for _ in range(128):
        yield r.getrandbits(64), r.getrandbits(64)


def expected(a, b):
    x, y = floating(a), floating(b)
    values = [x+y, x-y, x*y, divide(x, y), math.sqrt(x) if x >= 0 else math.nan]
    return [signed(a), signed(a ^ SIGN), *map(bits, values),
            x == y, x != y, x < y, x > y, x <= y, x >= y]


def display(values):
    return "\n".join(map(str, values)).lower().splitlines()


def operations(x, y):
    values = [x, f"-{x}", *(f"{x} {op} {y}" for op in "+-*/"), f"sqrt({x})"]
    return "".join(f"println(f64_bits({v}));" for v in values) + "".join(
        f"println({x} {op} {y});" for op in ("==", "!=", "<", ">", "<=", ">="))


class Binary64(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="float tests ")
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "main.gd"
        self.exe = self.path.with_suffix("")

    def compile(self, source, *flags, success=True, cc=CC):
        self.path.write_text(source)
        p = subprocess.run([cc, self.path, *flags, "-o", self.exe],
                           capture_output=True, text=True, timeout=10)
        self.assertEqual(p.returncode, 0 if success else 1, p.stderr)
        return p

    def run_values(self, *args, runner=()):
        return subprocess.check_output([*runner, self.exe, *map(str, args)], text=True, timeout=5).splitlines()

    def test_rounding_special_values_and_unordered_comparisons(self):
        code = [f"fn check(x:f64,y:f64) {{ {operations('x','y')} }} fn main() {{"]
        want = []
        for a, b in pairs():
            x = f"f64_from_bits(0x{a:x})"
            y = f"f64_from_bits(0x{b:x})"
            code += [f"check({x},{y});", operations(x, y)]
            want.extend(display(expected(a, b)) * 2)
        code.append("}")
        for flags in ((), ("--scalar",)):
            self.compile("\n".join(code), *flags)
            got = self.run_values()
            self.assertEqual(len(got), len(want))
            for i, value in enumerate(want):
                self.assertEqual(got[i], value, (flags, i // 26, i % 26))

    def test_intermediate_nan_observers_and_doubling(self):
        source = """
            fn bits_of(x:f64)->i64 { return f64_bits(x); }
            fn main() {
                let x=f64_from_bits(parse_int(arg(1)));
                var y=x;
                var z=0.0;
                for i in 0..3 {
                    z=sqrt(z-1.0);
                    y=y*2.0;
                }
                let a=vecf(1);
                a[0]=-(z*2.0);
                println(f64_bits(y));
                println(f64_bits(2.0*x));
                println(bits_of(z));
                println(f64_bits(a[0]));
                println(f64_bits(-x));
                println(z<=x);
            }
        """
        for flags in ((), ("--scalar",)):
            self.compile(source, *flags)
            for value in (0, SIGN, 1, SIGN+1, 0x7fefffffffffffff, 0xfff000000000002a):
                x = floating(value)
                self.assertEqual(self.run_values(signed(value)), display([
                    bits(x*8), bits(x*2), NAN, signed(NAN | SIGN), signed(value ^ SIGN), False]))

    def test_independent_lanes_preserve_bits_and_rounding_before_each_store(self):
        source = """
            fn transform(a:vecf, b:vecf, c:vecf, d:vecf, e:vecf, z:vecf) {
                for i in 1..len(a) {
                    let x=a[i];
                    let y=b[i];
                    let v=x*y - 1.0;
                    a[i] = -x;
                    b[i] = -v;
                    c[i] = sqrt(v);
                    d[i] = -(x / y);
                    e[i] = x + y;
                    z[i] = -a[i];
                }
            }
            fn main(){
                let n=1+(argc()-1)/2;
                let a=vecf(n); let b=vecf(n); let c=vecf(n);
                let d=vecf(n); let e=vecf(n);
                for i in 1..n {
                    a[i]=f64_from_bits(parse_int(arg(i*2-1)));
                    b[i]=f64_from_bits(parse_int(arg(i*2)));
                }
                transform(a,b,c,d,e,a);
                for i in 1..n {
                    println(f64_bits(a[i])); println(f64_bits(b[i]));
                    println(f64_bits(c[i])); println(f64_bits(d[i]));
                    println(f64_bits(e[i]));
                }
            }
        """
        # The first pair rounds to 1 on multiplication. Contraction with
        # the following subtraction would incorrectly produce -2**-54.
        args, want = [], []
        for a, b in [(bits(1+2**-27), bits(1-2**-27)), *pairs()]:
            args.extend([signed(a), signed(b)])
            x, y = floating(a), floating(b)
            v = x*y - 1.0
            want.extend([signed(a), bits(v) ^ -SIGN, bits(math.sqrt(v)) if v >= 0 else NAN,
                         bits(divide(x, y)) ^ -SIGN, bits(x+y)])
        for flags in ((), ("--avx2",), ("--sse2",), ("--scalar",)):
            proc = self.compile(source, "--stats", *flags)
            stats = dict(field.split("=") for field in proc.stderr.split())
            self.assertEqual(int(stats["float_loops"]), int(flags in ((), ("--avx2",))))
            self.assertEqual(self.run_values(*args), display(want), flags)
        for target in ("--emit-arm64-pe", "--emit-arm64-macho", "--emit-arm64-elf"):
            self.assertIn("float_loops=1", self.compile(source, "--stats", target).stderr)
        qemu = shutil.which("qemu-aarch64") or shutil.which("qemu-aarch64-static")
        if qemu:
            self.assertEqual(self.run_values(*args, runner=[qemu, "-cpu", "cortex-a53"]), display(want))

    def test_ordered_sum_and_shifted_reads_keep_scalar_dependencies(self):
        source = """
            fn main(){
                let a=vecf(100);
                a[0]=1.0;
                var sum=0.0;
                for i in 1..len(a) { a[i]=a[i-1]+1.0; }
                for i in 0..len(a) { sum=sum+(a[i]/10.0); }
                println(f64_bits(sum));
            }
        """
        proc = self.compile(source, "--stats")
        self.assertIn("float_loops=0", proc.stderr)
        total = 0.0
        for i in range(1, 101):
            total += i/10.0
        self.assertEqual(self.run_values(), [str(bits(total))])

    def test_weighted_rows_keep_order_with_aliases_and_wide_integer_conversions(self):
        source = """
            fn weight(i:i64,j:i64)->f64 {
                let d=i-j;
                let v=d*0x4000000000000001;
                return to_f64(v+(j>>1));
            }
            fn rows(a:vecf, b:vecf, m:i64, n:i64) {
                for i in 1..m {
                    var s=-0.0;
                    for j in 0..n { s=s+weight(i,j)*a[j]; }
                    b[i]=s;
                }
            }
            fn main(){
                let a=vecf(23);
                let b=vecf(23);
                for i in 0..23 { a[i]=to_f64(i-4)/11.0; }
                let m=parse_int(arg(1));
                let n=parse_int(arg(2));
                rows(a,b,m,n);
                rows(a,a,m,n);
                for i in 0..23 { println(f64_bits(a[i])); println(f64_bits(b[i])); }
            }
        """
        samples = [(21, n) for n in (0, 1, 7, 8, 11, 16, 23)] + [(7, 23), (9, 15)]
        for flags in (("--scalar",), (), ("--avx2",), ("--sse2",)):
            self.compile(source, *flags)
            outputs = [self.run_values(m, n) for m, n in samples]
            if flags == ("--scalar",):
                reference = outputs
            self.assertEqual(outputs, reference, flags)
            for m, n in ((21, 24), (24, 11)):
                r = subprocess.run([self.exe, str(m), str(n)], capture_output=True)
                self.assertEqual(r.returncode, 101)
                self.assertIn(b"index out of bounds", r.stderr)

    def test_bounded_recurrence_never_reactivates_failed_lanes(self):
        # The sign alternates so a failed lane would become true again if
        # only the final comparison were observed. Exercise both the initial
        # test and the test after the last allowed iteration.
        source = """
            fn main() {
                let n=parse_int(arg(1));
                var r=0;
                for i in 1..n {
                    var x=to_f64(i)-8.0;
                    var j=0;
                    while j<4 && x<=4.0 {
                        x=0.0-x;
                        j=j+1;
                    }
                    r=r*3;
                    if x<=4.0 { r=r+i; } else { r=r-1; }
                }
                println(r);
            }
        """
        for flags in ((), ("--avx2",), ("--sse2",), ("--scalar",)):
            self.compile(source, *flags)
            for n in (0, 1, 8, 9, 10, 17, 21, 33, 35):
                want = 0
                for i in range(1, n):
                    want = want * 3 + (i if 4 <= i <= 12 else -1)
                self.assertEqual(self.run_values(n), [str(want)], (flags, n))

    def test_recurrence_packing_preserves_partial_bytes_and_traps(self):
        source = """
            fn main(){
                let n=parse_int(arg(1));
                let last=parse_int(arg(2));
                let out=buf(parse_int(arg(3)));
                var count=parse_int(arg(4));
                var acc=5;
                var pos=1;
                for i in 1..n {
                    var x=to_f64(i)-28.25;
                    var t=0;
                    while t<3 && x<21.0 {
                        x=0.0-x+to_f64(i)*0.125;
                        t=t+1;
                    }
                    acc=acc<<1;
                    if x<21.0 { acc=acc|1; }
                    count=count+1;
                    if count==8 {
                        out[pos]=acc; pos=pos+1; acc=0; count=0;
                    } else if i==last-1 {
                        out[pos]=acc; pos=pos+1; acc=0; count=0;
                    }
                }
                println(pos); println(count); println(acc);
                for i in 0..len(out) { println(out[i]); }
            }
        """
        samples = [(n, n, 12, 0) for n in (32, 33, 34, 65, 68)]
        samples += [(69, 15, 12, 0), (69, 69, 12, 3), (69, -SIGN, 12, 0)]
        for flags in (("--scalar",), (), ("--avx2",), ("--sse2",)):
            self.compile(source, *flags)
            outputs = [self.run_values(*sample) for sample in samples]
            if flags == ("--scalar",):
                reference = outputs
            self.assertEqual(outputs, reference, flags)
            p = subprocess.run([self.exe, "65", "65", "4", "0"], capture_output=True)
            self.assertEqual(p.returncode, 101)
            self.assertIn(b"index out of bounds", p.stderr)

    def test_fixed_pair_sweep_preserves_per_element_order_and_writeback(self):
        source = """
            fn main() {
                let x=vecf(SIZE);
                let y=vecf(SIZE);
                let v=vecf(SIZE);
                let seed=f64_from_bits(parse_int(arg(1)));
                let n=parse_int(arg(2));
                for i in 0..SIZE {
                    x[i]=to_f64(i)*0.125;
                    v[i]=seed;
                    y[i]=to_f64(i-1)/3.0;
                }
                var step=1;
                while step<n {
                    for i in 0..SIZE {
                        let xi=x[i];
                        for j in i+1..SIZE {
                            let d=xi-x[j];
                            let q=d/sqrt(d*d+1.0);
                            UPDATES
                        }
                    }
                    for i in 0..SIZE {
                        x[i]=x[i]+v[i]*0.125;
                    }
                    step=step+1;
                }
                println(step);
                for i in 0..SIZE { println(f64_bits(v[i])); println(f64_bits(x[i])); }
            }
        """
        for size, updates in (
            (4, "v[j]=v[j]-y[i]*q; v[i]=v[i]+y[j]*q;"),
            (6, "v[j]=v[j]+q; v[i]=v[i]-d;"),
            (5, "v[j]=v[j]-d*(y[i]*q); v[i]=v[i]+d*(y[j]*q);"),
            (6, "v[j]=v[j]+d*(y[i]*q); v[i]=v[i]-d*(y[j]*q);"),
        ):
            program = source.replace("SIZE", str(size)).replace("UPDATES", updates)
            for flags in (("--scalar",), (), ("--avx2",), ("--sse2",)):
                self.compile(program, *flags)
                outputs = [self.run_values(signed(x), steps) for steps in (0, 2, 19)
                           for x in (0, SIGN, 1, 0xfff000000000002a, 0x7ff0000000000000)]
                if flags == ("--scalar",):
                    reference = outputs
                self.assertEqual(outputs, reference, (size, flags))

    def test_casts_and_short_circuit(self):
        text = """
        fn main() {
            let x = f64_from_bits(parse_int(arg(1)));
            let i = parse_int(arg(2));
            println(f64_bits(to_f64(i)));
            println(true || to_i64(1.0 / 0.0) == 0);
            println(to_i64(x));
        }
        """
        self.compile(text)
        for a in (-(1 << 63), -(1 << 53)-1, 0, (1 << 53)+3, (1 << 63)-1):
            for x in (-float(1 << 63), math.nextafter(float(1 << 63), 0.0), -1.9, -0.0, 0.2, 5e-324):
                self.assertEqual(self.run_values(bits(x), a), display([bits(float(a)), True, int(x)]))
        for x in (math.nan, math.inf, -math.inf, float(1 << 63), math.nextafter(-float(1 << 63), -math.inf)):
            p = subprocess.run([self.exe, str(bits(x)), "0"], capture_output=True, timeout=4)
            self.assertEqual(p.returncode, 101)
            self.assertIn(b"f64 cannot be represented as i64", p.stderr)
        self.compile("fn main(){ println(to_i64(0.0/0.0)); }")
        self.assertEqual(subprocess.run([self.exe], capture_output=True).returncode, 101)

    def test_decimal_literals_round_trip_through_private_runtime(self):
        s = """
        const A:f64 = sqrt(2.25) + to_f64(2);
        const T:bool = 0.0/0.0 != 0.0/0.0;
        var z:f64 = -0.0;
        fn decimal_bits() -> i64 { return 7; }
        fn float_text() -> str { return "ok"; }
        fn main() {
            let x = parse_float(arg(1));
            println(str_float(x));
            println(f64_bits(x) < 0);
            eprint(-0.0);
            eprintln(1e+2);
            print(A);
            println(T);
            println(f64_bits(z));
            println(1_2.5_0e-0_1);
            println(123456789012345678901234567890.0);
            println(5e-324);
            println(1e-4000);
            println(1.7976931348623157e308);
            println(decimal_bits());
            println(float_text());
            for k in 1..4 { print(k); }
        }
        """
        p = self.compile(s, "--emit-ir")
        ir = json.loads(p.stdout)
        self.assertEqual([f["name"] for f in ir["functions"]], ["decimal_bits", "float_text", "main"])
        self.assertEqual(ir["globals"][0]["value"]["bits"], bits(3.5))
        for arg, value in (("+1_2.5e-2", "0.125"), ("-0.00e99999", "-0.0"),
                           ("-inf", "-inf"), ("nan", "nan"), ("1.25", "1.25"),
                           ("+nan", "nan"), ("-nan", "nan"), ("-1e3", "-1000.0"), ("1.0", "1.0")):
            r = subprocess.run([self.exe, arg], text=True, capture_output=True, timeout=5, check=True)
            self.assertEqual(r.stderr, "-0.0100.0\n")
            self.assertEqual(r.stdout.splitlines(), [
                value, str(arg.startswith("-")).lower(), "3.5true", str(-SIGN), "1.25",
                repr(float("123456789012345678901234567890")),
                "5e-324", "0.0", "1.7976931348623157e+308", "7", "ok", "123"])
        for arg in ("", ".", "2_", "3_e1", "1.2.3", "-+1", " 42", "1e9999", "+ina", "-nax", "1e-"):
            r = subprocess.run([self.exe, arg], capture_output=True, timeout=5)
            self.assertEqual(r.returncode, 101, arg)
            self.assertIn(b"invalid floating-point", r.stderr)

    def test_scopes_generic_calls_and_conditional_updates(self):
        s = """
        struct Pair[T] { x:T, y:T }
        enum Option[T] { None, Some(T) }
        fn unwrap[T](o:Option[T], fallback:T)->T {
            match o { None => {return fallback;} Some(x) => {return x;} }
        }
        fn calc(a:f64, b:f64, c:f64, d:f64, e:f64, f:f64, g:f64)->f64
            requires g > 0.0;
            ensures result >= 0.0;
        {
            var x=a;
            arena {
                let p = Pair[f64](c,d);
                x = unwrap[f64](Some[f64](p.x + p.y), 0.0);
            }
            if a < b { x = x + b; }
            for j in 0..6 { x = x + e; }
            x = x - f;
            if g >= 1.0 { x = x / g; }
            return x;
        }
        fn main(){ println(calc(1.0,2.0,3.0,4.0,5.0,6.0,2.0)); }
        """
        for flags in ((), ("--scalar",)):
            self.compile(s, *flags)
            self.assertEqual(self.run_values(), ["16.5"])

    def test_invalid_literals_and_type_errors(self):
        for expr in ("1.0e", "1.0e-", "0e+_1", "1.0_", "1_0.0x", "1.0__1", "1e999", "1e+4e3",
                     "1.7976931348623159e308", "1 + 1.0", "sqrt(4)", "3.0%1.0", "f64_bits(true)",
                     "1.0 >> 1.0", "~1.0", "1.0&1.0", "true == 1.0", "vec(2.0)", "to_f64(1.0)"):
            with self.subTest(expr=expr):
                p = self.compile(f"fn main(){{ let x = {expr}; }}", "--check", success=False)
                self.assertIn("main.gd:1:", p.stderr)

    def test_vector_updates_rounded_separately_and_preserving_bit_patterns(self):
        program = """
        var data:vecf = vecf(193);
        fn weighted(a:vecf,b:vecf,d:i64,s:i64,n:i64,f:f64) {
            for j in 0..n { a[j+d] = a[j+d] + f * b[s+j]; }
            for j in 0..n { a[d+j] = a[d+j] - b[s+j] * 0.25; }
            for j in 0..n { a[j] = a[j] + b[j]; }
        }
        fn main(){
            let other = vecf(len(data));
            assert(f64_bits(other[9]) == 0);
            let d=parse_int(arg(1));
            let s=parse_int(arg(2));
            let n=parse_int(arg(3));
            let f=f64_from_bits(parse_int(arg(4)));
            for i in 0..len(data) {
                data[i] = to_f64(i-9)/13.0;
                other[i] = to_f64(5-i)*0.125;
                if i%11==0 { data[i] = -0.0; }
                if i%13==0 { other[i] = f64_from_bits(0xfff0000000000012); }
            }
            if arg(5) == "1" {
                weighted(data,data,d,s,n,f);
            } else {
                weighted(data,other,d,s,n,f);
            }
            let copy = vecf(len(data));
            for j in 0..len(data) { copy[j]=data[j]; }
            for i in 0..len(copy) { println(f64_bits(copy[i])); }
        }
        """
        cases = [(n, 1, 3, 0.1, False) for n in (0, 1, 7, 8, 9, 15, 16, 31, 133, 190)]
        cases.extend((70, d, s, f, alias) for d, s in ((0, 0), (0, 3), (1, 0), (74, 2))
                     for f in (math.nan, math.inf, -0.0, 1.0/3.0, 5e-324) for alias in (False, True))
        for mode in ((), ("--scalar",), ("--sse2",), ("--avx2",)):
            p = self.compile(program, *mode, "--stats")
            self.assertIn("madd_loops=0" if "--scalar" in mode else "madd_loops=3", p.stderr)
            for n, d, s, f, shared in cases:
                a = [(i-9)/13.0 if i%11 else -0.0 for i in range(193)]
                b = a if shared else [(5-i)*0.125 if i%13 else math.nan for i in range(193)]
                for j in range(n):
                    a[j+d] = a[j+d] + f * b[s+j]
                for j in range(n):
                    a[j+d] = a[j+d] - b[s+j] * 0.25
                for j in range(n):
                    a[j] = a[j] + b[j]
                got = list(map(int, self.run_values(d, s, n, bits(f), int(shared))))
                self.assertEqual(got, list(map(bits, a)), (mode, n, d, s, f, shared))
            for d, s in ((-1, 1), (2, -3), (0, 4), (4, 0)):
                r = subprocess.run([self.exe, str(d), str(s), "190", "0", "0"], capture_output=True)
                self.assertEqual(r.returncode, 101)
                self.assertIn(b"index out of bounds", r.stderr)

    def test_vecf_old_snapshot_and_scalar_accumulation_order(self):
        source = """
        fn update(a:vecf)
            requires len(a)==4;
            modifies a;
            ensures forall(i in 0..4, f64_bits(a[i]) == (f64_bits(old(a)[i]) ^ 0x8000000000000000));
        {
            for i in 0..4 { a[i] = -a[i]; }
        }
        fn main(){
            let a=vecf(4);
            a[0]=1e18;
            a[1]=1.0;
            a[2]=-1e18;
            a[3]=2.0;
            var sum = 0.0;
            for j in 0..len(a) { sum = sum + a[j]; }
            println(sum);
            for i in 0..3 { sum = sum + 0.1; }
            println(sum);
            a[3]=f64_from_bits(0x7ff0000000000007);
            update(a);
            println(f64_bits(a[3]));
            update(a);
            println(f64_bits(a[3]));
        }
        """
        for flags in ((), ("--scalar",)):
            self.compile(source, *flags)
            self.assertEqual(self.run_values(), display([
                2.0, 2.0+0.1+0.1+0.1, signed(0xfff0000000000007), 0x7ff0000000000007]))
        for stmt in ("let v:vec=vecf(3);", "let v=vecf(1); v[0]=1;", "let v=vec(1); v[0]=1.0;",
                     "let v=vecf(1.0);", "var x=vecf(2); arena { x=vecf(3); }"):
            self.compile(f"fn main(){{{stmt}}}", "--check", success=False)
