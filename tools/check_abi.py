#!/usr/bin/env python3
"""Check Gordon calling conventions against an independent Python model.

    python3 tools/check_abi.py
    python3 tools/check_abi.py --backend native c llvm
    python3 tools/check_abi.py --backend c llvm --target aarch64-linux riscv64-linux
    python3 tools/check_abi.py --imports --backend native c llvm --target x86_64-linux aarch64-linux
    python3 tools/check_abi.py --parallel --backend native c llvm --target x86_64-linux aarch64-linux

Each requested backend builds every requested target. Without a runner the
check reports executable format only. All builds and Wine prefixes are temporary.
"""

import argparse
from contextlib import nullcontext
import math
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile

from check_targets import (TARGETS, add_runner_options, check_format, executable,
                           executable_suffix, image_kind, runner_for, runner_prefix, wine_environment)
from gordon.targets import BACKENDS, HOST, WASI, absolute_drivers
from gordon.toolchain import find_zig

ROOT = Path(__file__).resolve().parents[1]
MIN = -(1 << 63)


def i64(n):
    return (n - MIN) % (1 << 64) + MIN


def f64_bits(value):
    return struct.unpack("<q", struct.pack("<d", value))[0]


def weighted(words):
    return sum((2 * i + 1) * word for i, word in enumerate(words))


def expected(depth, words, data):
    # Unwind the rotations iteratively, independently of the Gordon call tree.
    result = 0
    for level in range(depth, -1, -1):
        offset = level % len(words)
        frame = words[offset:] + words[:offset]
        result = i64((result ^ weighted(frame[:12])) * 257 + weighted(frame[12:]))

    # Reads of the global cursor interleave with calls that advance it.
    a, b, c, d, e, raw = words[:6]
    order = i64(weighted([1, a, 2, weighted([b, 3, c, 4]), 4, d, 5, e, 6]))
    label = data + str(depth).encode() if depth else b"empty"
    value, = struct.unpack("<d", struct.pack("<q", raw))
    scaled = value * ((result & 255) + 1)
    bits = 0x7ff8000000000000 if math.isnan(scaled) else f64_bits(scaled)
    # Gordon passes the unsigned seed after all register arguments. The
    # low eight bytes of the concatenation are exactly the surviving bits.
    mask = (1 << 64) - 1
    stamped = ((~result & mask).to_bytes(8, "big") + data)[-8:]
    stamp = int.from_bytes(stamped, "big") if depth else mask
    fields = [raw if depth else MIN, result if depth else 0, result,
              result & 0xffffffff, result & 255, bits, raw, stamp // 7]
    pattern = f"{stamp ^ mask:064b}"
    shift = result % 64
    turned = pattern[shift:] + pattern[:shift]
    back = -depth % 64
    fields.extend([int(turned, 2), i64(int(turned[back:] + turned[:back], 2)),
                   int(pattern[::-1], 2), int.from_bytes((stamp ^ mask).to_bytes(8, "little"), "big"),
                   pattern.count("1"), 64 - len(pattern.lstrip("0")), 64 - len(pattern.rstrip("0"))])
    out = f"{result}\n{order}\n".encode() + label + b"\n"
    return result & 255, out + b"".join(f"{n}\n".encode() for n in fields), b"7\n"


def cases():
    boundary = [MIN, -MIN - 1, -17, 0x100000001, -1, 8, 1 << 32,
                -(1 << 32), 0xffffffff, 11, -12, 13, 14, -15, 16]
    for depth, raw, data in (
        (0, 1, b""),
        (1, MIN, b"negative zero"),
        (7, -0x4004000000000000, b"\xff\0\x1a\r\n"),
        (16, 0x7ff0000000000123, b"NaN payload"),
        (37, 0x7fefffffffffffff, b"overflow"),
    ):
        # Exercise every data argument with a value wider than 32 bits.
        words = [*boundary[:5], raw, *boundary[5:]]
        yield (depth, *words), data, expected(depth, words, data)
        boundary = boundary[3:] + boundary[:3]
    # A failing final argument must trap before the callee checks its measure.
    yield (-1, *range(16)), b"", (101, b"", b"runtime error: function decreases check failed\n")
    yield (-1, *range(15), "bad"), b"", (101, b"", b"runtime error: invalid integer\n")


def import_cases():
    # Foreign double returns are subject to C ABI transport. Exercise a quiet
    # NaN payload here since some targets quiet signaling NaNs on return.
    for raw in (MIN, 1, -17, 0x7ff80000000abcef, 0x7fefffffffffffff):
        output = f"{raw}\n50.25\n{MIN}\n{raw}\n4294967295\n255\n{raw}\n15\n".encode()
        yield (raw,), b"\x00\xffa\r\n", (0, output, b"")


def parallel_expected(n, lo, hi, mode, seed, scale):
    if mode != "guard" and lo < hi and (lo < 0 or hi > n):
        return 101, b"", b"runtime error: index out of bounds\n"

    def kept(key, step, shift, bias, factor):
        return i64(((key * 31 + lo) ^ step) + hi + shift + bias + f64_bits(factor))

    def update(i, x, word, byte, sample, key, step, shift, bias, factor):
        x = i64((x + i * step) ^ key)
        word = (word + (x >> shift) + bias) & 0xffffffff
        byte = (byte + (word >> 13) + (x >> 37)) & 255
        return x, word, byte, sample + (word + byte) * factor

    before = seed, seed + 17, 7, n, scale
    first = kept(*before)
    after = first, -seed, 19, -n, -scale
    second = kept(*after)
    fields = [first, second]
    digest = first ^ second
    total, parity, product = first, second, seed
    # Follow a single element through both calls and the intervening recurrence.
    # Include untouched prefix and suffix elements in the digest.
    for i in range(n):
        x = word = byte = 0
        sample = 0.0
        if lo <= i < hi:
            x, word, byte, sample = update(i, x, word, byte, sample, *before)
        if 0 < i < n - 1:
            x = i64((x ^ first) * 33**5 + sum((byte + j) * 33**(4 - j) for j in range(5)))
        if lo <= i < hi:
            x, word, byte, sample = update(i, x, word, byte, sample, *after)
        bits = f64_bits(sample)
        if i == n // 2:
            fields.extend((x, word, byte, bits))
        total += x
        parity ^= word << (i % 64)
        product = i64(product * (byte | 1))
        digest = (digest ^ x) * 257 + word
        digest = i64((digest ^ bits) * 65599 + byte)
    fields.extend((i64(total), i64(parity), product, digest))
    return digest & 255, b"".join(f"{value}\n".encode() for value in fields), b""


def parallel_cases():
    # Four uneven chunks, a range below both thresholds, and the same
    # invalid endpoints with and without a conditional access.
    for args in (
        (65551, 7, 65546, "raw", -0x10000000f, -1.75),
        (31, 3, 29, "raw", MIN, 0.25),
        (1031, -3, 1031, "guard", 0x123456789abcdef, 2.5),
        (1031, -3, 1031, "raw", 0x123456789abcdef, 2.5),
        (65539, 1, 65540, "guard", -17, 0.5),
        (65539, 1, 65540, "raw", -17, 0.5),
    ):
        yield args, b"", parallel_expected(*args)


def check_program(path, prefix, tests, env):
    for argv, data, want in tests:
        p = subprocess.run([*prefix, path, *map(str, argv)], input=data, capture_output=True,
                           cwd=path.parent, env=env, timeout=30)
        got = p.returncode, p.stdout, p.stderr
        if got != want:
            raise ValueError(f"{path.stem}/{path.parent.name} {argv}, stdin={data!r}: "
                             f"got {got!r}, expected {want!r}")


def verify(args, tmp):
    root = args.root.resolve()
    env = dict(os.environ, GORDONC=str(root / "bin/gordonc"), TMPDIR=str(tmp),
               ZIG_GLOBAL_CACHE_DIR=str(tmp / "zig-global"), ZIG_LOCAL_CACHE_DIR=str(tmp / "zig-local"))
    if args.zig:
        env["GORDON_ZIG"] = str(args.zig)
    imports = getattr(args, "imports", False)
    parallel = getattr(args, "parallel", False)
    if imports:
        source = ROOT / "tests/extern.gd"
        header = tmp / "gordon_extern.h"
        subprocess.run([root / "bin/gordon", "build", "--emit-extern-header", source, "-o", header],
                       check=True, cwd=tmp, env=env, timeout=30)
        extra = ["--link", shutil.copy(source.with_suffix(".c"), tmp)]
        tests = list(import_cases())
    elif parallel:
        source = ROOT / "tests/abi_parallel.gd"
        extra = ["--workers", "4", "--stats"]
        tests = list(parallel_cases())
    else:
        source = ROOT / "tests/abi.gd"
        extra = []
        tests = list(cases())
    backends = args.backend or (["c", "llvm"] if imports else ["native"])
    for target in dict.fromkeys(args.target or [HOST]):
        kind, _ = image_kind(target)
        runner, tool = runner_for(args, target)
        work = tmp / target
        work.mkdir()
        binaries = []
        for backend in dict.fromkeys(backends):
            path = work / (backend + executable_suffix(target))
            build = subprocess.run([root / "bin/gordon", "build", "--backend", backend, "--target", target,
                                    source, *extra, "-o", path], cwd=work, env=env, timeout=300,
                                   stderr=subprocess.PIPE if parallel else None, text=True, errors="replace")
            if build.returncode and build.stderr:
                raise ValueError(f"{backend}/{target}: build failed ({build.returncode}): {build.stderr}")
            build.check_returncode()
            detail = ""
            if parallel:
                stats = dict(item.split("=", 1) for item in build.stderr.split() if "=" in item)
                loops = stats.get("parallel_loops", "")
                reductions = stats.get("parallel_reductions", "")
                if not loops.isdecimal() or not reductions.isdecimal() or int(loops) < int(reductions):
                    raise ValueError(f"{backend}/{target}: invalid parallel statistics: {build.stderr}")
                if (target != WASI or backend != "native") and not 3 <= int(reductions) < int(loops):
                    raise ValueError(f"{backend}/{target}: missing parallel map or reduction: {build.stderr}")
                detail = f", parallel_loops={loops}, parallel_reductions={reductions}"
            check_format(path, target)
            binaries.append(path)
            print(f"{backend}/{target}: built {kind}{detail}", flush=True)
        if runner is None or (runner and not tool):
            if args.require_run:
                raise ValueError(f"{target}: missing {runner or 'supported runner'}")
            print(f"  FORMAT ONLY (no {runner or 'supported runner'})", flush=True)
            continue
        prefix = runner_prefix(runner, tool, work)
        context = wine_environment(tool, work, env) if runner == "wine" else nullcontext(env)
        with context as run_env:
            for path in binaries:
                check_program(path, prefix, tests, run_env)
                print(f"  {path.stem}/{target}: {len(tests)} passed ({runner or 'host'})", flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    cli.add_argument("root", nargs="?", type=Path, default=ROOT, help="built Gordon tree (default: this tree)")
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--imports", action="store_true", help="exercise C imports and the generated header")
    mode.add_argument("--parallel", action="store_true", help="exercise worker captures and joins with --workers 4")
    cli.add_argument("--backend", nargs="+", action="extend", choices=BACKENDS,
                     help="backends to test (default: native, or c and llvm for --imports)")
    cli.add_argument("--target", nargs="+", action="extend", choices=TARGETS, metavar="TARGET",
                     help=f"{', '.join(TARGETS)} (default: {HOST})")
    cli.add_argument("--zig", type=executable, default=find_zig(), help="Zig executable override")
    add_runner_options(cli)
    args = cli.parse_args()
    if not args.target and HOST not in TARGETS:
        cli.error(f"unknown host {HOST}, specify --target")
    try:
        with absolute_drivers(), tempfile.TemporaryDirectory(prefix="gordon-abi-") as tmp:
            verify(args, Path(tmp).resolve())
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise SystemExit(f"check_abi: {error}") from error


if __name__ == "__main__":
    main()
