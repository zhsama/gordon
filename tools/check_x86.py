#!/usr/bin/env python3
"""Check a built Gordan tree against native and emulated x86-64 CPUs, offline.

Run ./build.py first. From that tree, run python3 tools/check_x86.py [--qemu PATH].
All outputs go into temporary storage. --out DIR keeps binaries and QEMU traces.
"""
import argparse
import hashlib
import math
import os
from pathlib import Path
from random import Random
from runpy import run_path
import shutil
import struct
import subprocess
import tempfile

CPUS = {
    "native": None,
    "sse2": "qemu64,-sse3,-lahf-lm,-cx16,-abm,-sse4a",
    "avx2": "Haswell-noTSX",
    "avx2-min": "Haswell-noTSX,-bmi2,-popcnt",
}
PROBE = r"""
#include <cpuid.h>
#include <stdio.h>
int main(void) {
    unsigned a,b,c,d,x=0,h=0;
    __cpuid(1,a,b,c,d);
    printf("SSE2=%u SSE3=%u SSSE3=%u SSE41=%u SSE42=%u POPCNT=%u AVX=%u OSXSAVE=%u ",
        (d>>26)&1,c&1,(c>>9)&1,(c>>19)&1,(c>>20)&1,(c>>23)&1,(c>>28)&1,(c>>27)&1);
    if (c & (1u<<27)) __asm__ ("xgetbv" : "=a"(x),"=d"(h) : "c"(0));
    b=0;
    __get_cpuid_count(7,0,&a,&b,&c,&d);
    printf("AVX2=%u BMI1=%u BMI2=%u AVX512F=%u AVX512BW=%u XCR0=%u\n",
        (b>>5)&1,(b>>3)&1,(b>>8)&1,(b>>16)&1,(b>>30)&1,x);
    return 0;
}
"""
SCAN = """
fn main() {
    let s=read_stdin();
    let key=parse_int(arg(1));
    var total=0x7fffffffffffffff;
    var count=0;
    var hits=0;
    var positions=0;
    for i in 0..len(s) { total=total+s[i]; }
    for i in 0..len(s) { if s[i]==key { count=count+1; } }
    for i in 3..len(s) { if s[i]==key { hits=hits+1; positions=positions+i; } }
    println(total); println(count); println(hits); println(positions);
    println(count_if(k in 0..len(s), s[k]==key));
}
"""
SEARCH = """
fn main() {
    let n=parse_int(arg(1));
    let pos=parse_int(arg(2));
    let a=vec(n);
    let b=vec32(n);
    for i in 0..n {
        a[i]=i-100;
        b[i]=4294967295;
    }
    if pos<n { a[pos]=-1000; b[pos]=1; }
    var i=1;
    while i<len(a) {
        if a[i-1]>a[i] { break; }
        i=i+1;
    }
    println(i);
    println(exists(j in 1..n, b[j-1]>b[j]));
    println(forall(j in 1..n, a[j-1]<=a[j]));
}
"""
BYTE_SEARCH = """
fn locate(s:str, n:i64, key:i64)->i64 {
    for i in 0..n {
        if s[i]==key && s[n+i]==0 { return i; }
    }
    return -1;
}
fn main() {
    let s=read_stdin();
    let n=len(s)/2;
    let key=parse_int(arg(1));
    println(locate(s,n,key));
    println(exists(i in 0..n, s[i]==key));
    println(forall(i in 0..n, s[i]==s[n+i]));
    var j=0;
    while j<n {
        if s[j]!=s[n+j] { break; }
        j=j+1;
    }
    println(j);
}
"""
VECTORS = """
fn main() {
    let n=parse_int(arg(1));
    let lo=parse_int(arg(2));
    let hi=parse_int(arg(3));
    let a=vec(n);
    let b=vec32(n);
    for i in 0..n {
        a[i]=i*123456789012345678-11;
        b[i]=i*3735928559-1;
    }
    var x=17;
    var y=-9;
    for i in lo..hi { x=x+a[i]; }
    for i in lo..hi { y=y+b[i]; }
    println(x); println(y);
}
"""
LANES = """
fn main() {
    let input=read_stdin();
    let n=len(input);
    let data=vec32(n);
    let out=buf(n);
    var s=-91;
    for i in 2..n {
        let x=input[i] + i;
        data[i]=x * 0x89abcdef;
        out[i]=(data[i] >> 8) ^ x;
        s=s+data[i];
    }
    var t=0;
    for i in 2..n {
        let squared=data[i] * data[i];
        t=t+((squared >> 33) ^ out[i]);
    }
    println(s); println(t);
    print(text(out,n));
}
"""
MADD = """
fn main() {
    let n = parse_int(arg(1));
    let a = vec32(n + 3);
    for i in 0..len(a) { a[i] = 1 - 17 * i; }
    for i in 0..n { a[i] = a[i] + a[3+i] * 0x87654321; }
    for i in 0..n { a[i+1] = a[i+1] - 7 * a[i]; }
    var sum = 0;
    for i in 0..len(a) { sum = sum + a[i]; }
    println(sum);
}
"""
ROWS = """
fn main() {
    let n = parse_int(arg(1));
    let a = vec32(n);
    let b = vec32(n + 416);
    for i in 0..len(b) { b[i] = 99999999 * i - 1; }
    for k in 2..9 {
        let row = k * 52;
        let factor = b[k];
        for j in 0..n { a[j] = a[j] + factor * b[row + j]; }
    }
    for i in 0..n { println(a[i]); }
    for j in 0..n {
        var dot = 0;
        for k in 1..7 { dot = dot + b[k+1] * b[k*41+j]; }
        a[j] = dot;
    }
    for i in 0..n { println(a[i]); }
}
"""
BATCH = """
fn main() {
    let n = parse_int(arg(1));
    let a = vec32(10*n);
    let b = vec32(36*n);
    for i in 0..len(b) { b[i] = (39979*i & 65535)-32768; }
    for i in 1..10 {
        let base = i*n;
        for k in 1..36 {
            let row = k*n;
            let weight = b[base+k];
            for j in 0..n { a[base+j] = a[base+j]+weight*b[row+j]; }
        }
    }
    for i in 0..len(a) { println(a[i]); }
}
"""
FLOATS = """
fn main() {
    let n = parse_int(arg(1));
    let scale = parse_float(arg(2));
    let a = vecf(n);
    let b = vecf(n);
    for i in 0..n {
        a[i] = to_f64(i-13) / 5.0;
        b[i] = to_f64(i+1) / 3.0;
        if i % 11 == 0 { b[i] = f64_from_bits(0xffff000000000123); }
    }
    for i in 0..n { a[i] = a[i] + scale * b[i]; }
    for i in 0..n { println(f64_bits(a[i])); }
    for i in 1..n { b[i] = -sqrt(a[i] / b[i]); }
    for i in 1..n { println(f64_bits(b[i])); }
    println(scale);
    println(to_i64(-sqrt(4.5 * 2.0)));
}
"""
DIVISORS = [-2**63, -12345678901, -128, -7, -1, 1, 2, 3, 37, 2**32+1, 2**63-1]
ARITH = """
fn main() {
    let x=parse_int(arg(1));
    let y=parse_int(arg(2));
    println(x/y); println(x%y);
    println(x+y); println(x-y); println(x*y); println(-x);
    println(x>>(y&63)); println(x<<y);
""" + "".join(f"    println(x/({d})); println(x%({d}));\n" for d in DIVISORS) + "}\n"


def i64(x):
    return (x + 2**63) % 2**64 - 2**63


def quotient(x, y):
    q = abs(x) // abs(y)
    if (x < 0) != (y < 0):
        q = -q
    return i64(q), x - q*y


def lines(*numbers):
    return "".join(f"{n}\n" for n in numbers).encode()


def cases(root, tmp):
    rng = Random(581726)
    scans = []
    for n in (0, 1, 15, 16, 17, 31, 32, 33, 63, 64, 65, 127, 128, 129, 255, 256,
              257, 32639, 32640, 32641, 65583, 1048589):
        for key, data in [(255, b"\xff"*n), (128, rng.randbytes(n))]:
            hits = [j for j in range(3, n) if data[j] == key]
            scans.append(((key,), data, lines(i64(2**63-1+sum(data)), data.count(key),
                                               len(hits), sum(hits), data.count(key)), b""))
    yield "scan", SCAN, {"vector_loops": 4}, scans
    oracle = run_path(str(root / "bench/oracle.py"))
    for name, bench, sizes, optimizations in (
        ("periodic", "scan", (0, 1, 15, 16, 17, 1003, 32767, 32768, 32769, 2097155),
         {"periodic": 1, "histograms": 1}),
        ("sieve", "sieve", (0, 1, 2, 63, 64, 65, 255, 256, 257, 4099, 131089, 393221, 1000003),
         {"flags": 1, "strided": 1}),
    ):
        source = (root / "bench" / bench / "main.gd").read_text()
        yield name, source, optimizations, [((n,), b"", oracle[bench](n).encode(), b"") for n in sizes]
    searches = []
    for n in (0, 1, 16, 17, 32, 33, 63, 64, 65, 513):
        for pos in sorted({1, 15, 16, 17, 32, max(1, n-1), max(1, n)}):
            result = lines(pos if pos < n else max(1, n), str(pos < n).lower(), str(pos >= n).lower())
            searches.append(((n, pos), b"", result, b""))
    yield "search", SEARCH, {"vector_loops": 3}, searches
    pairs = []
    for n in (16, 127, 128, 143, 144, 145, 191, 272, 513):
        for pos in (31, 63, 79, 143, n-1, n):
            a, b = bytearray(n), bytearray(n)
            if n > 17:
                a[17] = b[17] = 200
            if pos < n:
                a[pos] = 200
            for key in (200, 456):
                first = pos if pos < n and key == 200 else -1
                expected = lines(first, str(key in a if key < 256 else False).lower(),
                                 str(a == b).lower(), min(pos, n))
                pairs.append(((key,), a+b, expected, b""))
    yield "byte-search", BYTE_SEARCH, {"vector_loops": 4}, pairs
    vectors = []
    for n in (0, 1, 15, 16, 17, 31, 32, 127, 128, 129, 1025, 65539):
        for lo in (0, 3):
            a = i64(17 + sum(i*123456789012345678-11 for i in range(lo, n)))
            b = -9 + sum((i*3735928559-1) % 2**32 for i in range(lo, n))
            vectors.append(((n, lo, n), b"", lines(a, b), b""))
    for lo, hi in [(-1, 128), (0, 1026)]:
        vectors.append(((1025, lo, hi), b"", b"", b"runtime error: index out of bounds\n"))
    yield "vectors", VECTORS, {"vector_loops": 2}, vectors
    lanes = []
    for n in (0, 1, 2, 17, 18, 19, 25, 33, 34, 35, 65, 128, 257, 4099):
        raw = rng.randbytes(n)
        out = bytearray(n)
        s, t = -91, 0
        for i in range(2, n):
            x = raw[i] + i
            word = x * 0x89abcdef & 0xffffffff
            out[i] = ((word >> 8) ^ x) & 255
            s += word
            t += (i64(word * word) >> 33) ^ out[i]
        lanes.append(((), raw, lines(i64(s), i64(t)) + out, b""))
    yield "lanes", LANES, {"lane_loops": 2, "dword_loops": 1}, lanes
    products = []
    for n in (0, 1, 15, 16, 17, 31, 32, 63, 64, 65, 1027):
        a = [(1 - 17*i) % 2**32 for i in range(n+3)]
        for i in range(n):
            a[i] = (a[i] + 0x87654321 * a[i+3]) % 2**32
        for i in range(n):
            a[i+1] = (a[i+1] - 7 * a[i]) % 2**32
        products.append(((n,), b"", lines(sum(a)), b""))
    yield "madd", MADD, {"madd_loops": 2}, products
    rows = []
    for n in (0, 1, 31, 32, 33, 63, 64, 65, 128, 192, 255, 256, 321):
        b = [(99999999*i - 1) % 2**32 for i in range(n+416)]
        values = [sum(b[k]*b[k*52+j] for k in range(2, 9)) % 2**32 for j in range(n)]
        values.extend(sum(b[k+1]*b[k*41+j] for k in range(1, 7)) % 2**32 for j in range(n))
        rows.append(((n,), b"", lines(*values) if n else b"", b""))
    yield "rows", ROWS, {"row_loops": 2}, rows
    batches = []
    for n in (47, 64, 83, 129):
        b = [(39979*i & 65535)-32768 for i in range(36*n)]
        cells = [0]*n + [sum(b[i*n+k]*b[k*n+j] for k in range(1, 36)) % 2**32
                         for i in range(1, 10) for j in range(n)]
        batches.append(((n,), b"", lines(*cells), b""))
    yield "batch", BATCH, {"row_loops": 2}, batches
    floats = []
    for n, spelling in [(0, "-0.0"), (7, "5e-324"), (8, "1e200"), (9, "-1.75"),
                        (16, "1.2"), (31, "inf"), (33, "nan"), (129, "0.1")]:
        scale = float(spelling)
        data, roots = [], []
        for i in range(n):
            den = (i+1)/3.0 if i%11 else math.nan
            x = (i-13)/5.0 + scale * den
            if i:
                v = x/den
                word = struct.unpack("<q", struct.pack("<d", math.sqrt(v)))[0] if v >= 0 else 0x7ff8000000000000
                roots.append(word ^ -(1 << 63))
            data.append(0x7ff8000000000000 if math.isnan(x) else struct.unpack("<q", struct.pack("<d", x))[0])
        floats.append(((n, spelling), b"", lines(*data, *roots, repr(scale), -3), b""))
    yield "floats", FLOATS, {"madd_loops": 1, "float_loops": 1}, floats
    arithmetic = []
    values = [-2**63, -2**63+1, -65, -1, 0, 1, 65, 2**63-1]
    pairs = [(x, y) for x in values for y in DIVISORS]
    pairs.extend((i64(rng.getrandbits(64)), i64(rng.getrandbits(64))) for _ in range(24))
    for x, y in pairs:
        expected = [*quotient(x, y), i64(x+y), i64(x-y), i64(x*y), i64(-x),
                    x >> (y&63), i64(x << (y&63))]
        for d in DIVISORS:
            expected.extend(quotient(x, d))
        arithmetic.append(((x, y), b"", lines(*expected), b""))
    arithmetic.append(((1, 0), b"", b"", b"runtime error: division by zero\n"))
    yield "arith", ARITH, {}, arithmetic
    wc = (root / "bench/streams/main.gd").read_text()
    file_cases, pipe_cases = [], []
    for i, data in enumerate([b"", b"\0\xff", b"\t\v\f\r a\n", b"a "*128,
                              b"X"*65535+b"\r\nY", b"Z"*65536+b"A\n",
                              b" x"*65536, rng.randbytes(3*65536+17),
                              (b"x"*65535+b"\n")*16+b" a"]):
        result = f"{data.count(10)} {len(data.split())} {len(data)}\n".encode()
        file = tmp / f"data {i}"
        file.write_bytes(data)
        file_cases.append(((file,), b"", result, b""))
        pipe_cases.append(((), data, result, b""))
    modules = [*sorted((root / "std/src").glob("*.gd")), root / "examples/wordcount/src/main.gd"]
    example = "\n".join(p.read_text() for p in modules)
    yield "wordcount", example, {"streams": 1, "masks": 1}, file_cases + pipe_cases
    yield "file", wc, {"streams": 1, "masks": 1}, file_cases
    yield "pipe", wc.replace("read_file(arg(1))", "read_stdin()"), {"streams": 1, "masks": 1}, pipe_cases


def run(args, data=b"", error=b""):
    p = subprocess.run(list(map(str, args)), input=data, capture_output=True, timeout=30,
                       env=dict(os.environ, PATH="/nonexistent"))
    if p.returncode != (101 if error else 0) or (error and p.stderr != error):
        raise RuntimeError(f"{p.args} returned {p.returncode}: {p.stderr!r}")
    return p


def stats(raw):
    return {k: int(v) for k, v in (field.split("=") for field in raw.decode().split())}


def check_cpu(label, prefix, probe):
    raw = run([*prefix, probe]).stdout
    print(label, raw.decode().strip(), flush=True)
    bits = stats(raw)
    if label == "native":
        return
    expected = {"SSE2": 1, "AVX512F": 0, "AVX512BW": 0}
    if label == "sse2":
        expected.update({k: 0 for k in "SSE3 SSSE3 SSE41 SSE42 POPCNT AVX AVX2 BMI1 BMI2 OSXSAVE".split()})
    else:
        expected.update(AVX=1, AVX2=1, OSXSAVE=1, BMI2=int(label == "avx2"), POPCNT=int(label == "avx2"))
        if bits["XCR0"] & 0xe6 != 6:
            raise RuntimeError(f"{label} unexpected XCR0")
    if not expected.items() <= bits.items():
        raise RuntimeError(f"{label} unexpected CPUID, expected {expected}")


def verify(root, qemu, tmp, trace):
    probe = tmp / "cpuid"
    subprocess.run(["cc", "-O2", "-march=x86-64", "-x", "c", "-", "-o", probe],
                   input=PROBE.encode(), check=True)
    inputs = [*sorted((root / "compiler").glob("*.gd")), root / "build/runtime.gd"]
    native = (root / "bin/gordanc").read_bytes()
    print("gordanc", hashlib.sha256(native).hexdigest(), flush=True)
    programs = list(cases(root, tmp))
    for label, cpu in CPUS.items():
        prefix = [qemu, "-cpu", cpu] if cpu else []
        check_cpu(label, prefix, probe)
        work = tmp / label
        work.mkdir()
        compiler = root / "build/stage0"
        for stage in (1, 2, 3):
            rebuilt = work / f"stage{stage}"
            run([*prefix, compiler, *inputs, "-o", rebuilt])
            if rebuilt.read_bytes() != native:
                raise RuntimeError(f"{label} stage{stage} differs from native gordanc")
            compiler = rebuilt
        print("  stage1 = stage2 = stage3 = native", flush=True)
        total = 0
        for name, source, minimum, tests in programs:
            src = tmp / f"{name}.gd"
            src.write_text(source)
            program = work / name
            flags = stats(run([*prefix, compiler, src, "--stats", "-o", program]).stderr)
            if any(flags[k] < v for k, v in minimum.items()):
                raise RuntimeError(f"{name} missing optimization: {flags}")
            if cpu and program.read_bytes() != (tmp / "native" / name).read_bytes():
                raise RuntimeError(f"{label} {name} executable differs from native")
            last_success = max(j for j, test in enumerate(tests) if not test[3])
            for index, (args, data, expected, error) in enumerate(tests):
                log = []
                if cpu and trace and index == last_success:
                    log = ["-d", "in_asm", "-D", work / f"{name}.trace"]
                p = run([*prefix, *log, program, *args], data, error)
                if p.stdout != expected or p.stderr != error:
                    raise RuntimeError(f"{label}/{name} {args}, stdin={len(data)} bytes: "
                                       f"{p.stdout!r}, {p.stderr!r}; expected {expected!r}, {error!r}")
            print(f"  {name}: {len(tests)} passed", flush=True)
            total += len(tests)
        print(f"  {label}: {total} passed", flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", nargs="?", type=Path, default=Path.cwd())
    cli.add_argument("--qemu", default=shutil.which("qemu-x86_64") or shutil.which("qemu-x86_64-static"))
    cli.add_argument("--out", type=Path, help="New directory for retained binaries and traces")
    args = cli.parse_args()
    if not args.qemu:
        cli.error("specify an existing qemu-x86_64 with --qemu")
    qemu = Path(args.qemu).resolve()
    print(subprocess.check_output([qemu, "--version"], text=True).splitlines()[0], flush=True)
    if args.out:
        args.out.mkdir()
        verify(args.root.resolve(), qemu, args.out.resolve(), True)
    else:
        with tempfile.TemporaryDirectory(prefix="gordan-x86-") as tmp:
            verify(args.root.resolve(), qemu, Path(tmp), False)
