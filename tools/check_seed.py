#!/usr/bin/env python3
"""Bootstrap the compiler from GNU C11 on each selected host, using a built tree.

    python3 tools/check_seed.py --all
    python3 tools/check_seed.py --target armv7-linux i686-linux --require-run

Zig builds stage0 even when no runner is available. All generated files,
including Zig caches and Wine prefixes, live in a temporary directory.
"""

import argparse
from contextlib import nullcontext
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

if __name__ == "__main__":
    sys.dont_write_bytecode = True

if __package__:
    from . import check_targets as checks, check_x86
    from .gordon import targets, toolchain
else:
    import check_targets as checks
    import check_x86
    from gordon import targets, toolchain

ROOT = Path(__file__).resolve().parents[1]
HOSTS = [name for name in targets.DIRECT if name != targets.WASI]
# check_targets already selects the baseline models for ARMv7 and i686.
MODELS = {
    "x86_64-linux": check_x86.CPUS["sse2"],
    "aarch64-linux": "cortex-a53",
    "riscv64-linux": "sifive-u54",
    "loongarch64-linux": "la464,lsx=off,lasx=off",
    "powerpc64le-linux": "power8",
    # TCG cannot implement all z10 facilities, even in user mode.
    "s390x-linux": ("z10EC-base,msa=off,dateh2=off,pfpo=off,dfphp=off,dfp=off,"
                    "parseh=off,hfpue=off,hfpm=off,csske=off,asnlxr=off,tods=off"),
}

# Compiling the compiler alone need not exercise the C seed's binary64 folding.
FOLD = """
const ROUNDED: i64 = to_i64(to_f64(9007199254740993));
const ROOT: i64 = f64_bits(sqrt(2.0));
const INFINITY_BITS: i64 = f64_bits(1.0 / sqrt(-0.0));
const NAN_BITS: i64 = f64_bits(0.0 / 0.0);
fn main() {
    assert(ROUNDED == 9007199254740992);
    assert(ROOT == 0x3ff6a09e667f3bcd);
    assert(INFINITY_BITS == 0xfff0000000000000);
    assert(NAN_BITS == 0x7ff8000000000000);
}
"""


def prepare(root, tmp, env):
    modules = sorted((root / "compiler").glob("*.gd"))
    if not modules:
        raise ValueError(f"no compiler sources in {root / 'compiler'}")
    sources = [path.relative_to(root) for path in modules] + [Path("build/runtime.gd")]
    for path in sources:
        (tmp / path).parent.mkdir(exist_ok=True)
        shutil.copyfile(root / path, tmp / path)
    with (tmp / "seed.c").open("wb") as output:
        subprocess.run([sys.executable, "-B", root / "bootstrap/seed.py", *sources],
                       cwd=tmp, env=env, stdout=output, check=True, timeout=180)
    (tmp / "fold.gd").write_text(FOLD, encoding="utf-8")
    (tmp / "support.gd").write_text(checks.SUPPORT, encoding="utf-8")
    (tmp / "main.gd").write_text(checks.MAIN, encoding="utf-8")
    return sources


def check_host(args, target, sources, tmp, env):
    spec = targets.TARGETS[target]
    flag = targets.DIRECT[target].emit
    work = tmp / target
    work.mkdir()
    stage0 = work / ("stage0" + spec.suffix)
    libs = ["-lm"]
    if target.endswith("-windows"):
        libs.append("-lshell32")
    subprocess.run([args.zig, "cc", "-target", spec.triple, *spec.cpu_flags, "-std=gnu11",
                    "-O1", "-ffp-contract=off", "-fno-fast-math", "-I", args.root / "bootstrap",
                    "seed.c", "-o", stage0, *libs], cwd=tmp, env=env, check=True, timeout=300)
    checks.check_format(stage0, target)
    runner, tool = checks.runner_for(args, target)
    if target == "x86_64-linux" and args.qemu_x86_64:
        runner, tool = "qemu-x86_64", args.qemu_x86_64
    if runner is None or (runner and not tool):
        reason = f"no {runner or 'supported runner'}"
        if args.require_run:
            raise ValueError(f"{target}: {reason}")
        print(f"{target}: LINK ONLY (stage0, {reason})", flush=True)
        return

    prefix = checks.runner_prefix(runner, tool, work)
    if runner.startswith("qemu-") and target in MODELS:
        prefix.extend(["-cpu", MODELS[target]])
    native = args.root / "bin" / ("gordonc.exe" if os.name == "nt" else "gordonc")
    output = Path(target) / ("reference" + spec.suffix)
    reference = checks.emit([native], sources, output, tmp, env, flag)
    checks.check_format(tmp / output, target)
    context = checks.wine_environment(tool, work, env) if runner == "wine" else nullcontext(env)
    with context as run_env:
        fold = Path(target) / ("fold" + spec.suffix)
        checks.emit([*prefix, stage0], ["fold.gd"], fold, tmp, run_env, flag)
        checks.check_cases([*prefix, tmp / fold], work, run_env, [((), b"", 0, b"", b"")])
        compiler = stage0
        for stage in ("stage1", "stage2"):
            output = Path(target) / (stage + spec.suffix)
            data = checks.emit([*prefix, compiler], sources, output, tmp, run_env, flag)
            if data != reference:
                raise ValueError(f"{target}: {stage} differs from native compiler output")
            compiler = tmp / output
        app = Path(target) / ("app" + spec.suffix)
        checks.emit([*prefix, compiler], ["support.gd", "main.gd"], app, tmp, run_env, flag)
        checks.check_format(tmp / app, target)
        checks.check_cases([*prefix, tmp / app], work, run_env)
        print(f"{target}: stage1 = stage2 = reference, binary64 folding and {len(checks.CASES)} cases passed "
              f"({runner or 'native'})", flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    cli.add_argument("root", nargs="?", type=Path, default=ROOT, help="built Gordon tree (default: this tree)")
    group = cli.add_mutually_exclusive_group()
    group.add_argument("--target", nargs="+", action="extend", choices=HOSTS, metavar="TARGET",
                       help=f"{', '.join(HOSTS)} (default: {targets.HOST})")
    group.add_argument("--all", action="store_true", help="check all native hosts")
    cli.add_argument("--zig", type=checks.executable, default=toolchain.find_zig(), help="Zig executable override")
    cli.add_argument("--qemu-x86_64", type=checks.executable, metavar="PATH",
                     default=shutil.which("qemu-x86_64") or shutil.which("qemu-x86_64-static"),
                     help="exercise the SSE2 baseline even on an x86-64 host")
    checks.add_runner_options(cli)
    args = cli.parse_args()
    selected = HOSTS if args.all else args.target or [targets.HOST]
    if not args.zig:
        cli.error("cannot find Zig, specify --zig PATH")
    if targets.HOST not in HOSTS and not (args.all or args.target):
        cli.error(f"unknown host {targets.HOST}, specify --target")
    args.root = args.root.resolve()
    try:
        with tempfile.TemporaryDirectory(prefix="gordon-seed-") as directory:
            tmp = Path(directory).resolve()
            env = dict(os.environ, TMPDIR=str(tmp), ZIG_GLOBAL_CACHE_DIR=str(tmp / "zig-global"),
                       ZIG_LOCAL_CACHE_DIR=str(tmp / "zig-local"))
            sources = prepare(args.root, tmp, env)
            for target in dict.fromkeys(selected):
                check_host(args, target, sources, tmp, env)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"check_seed: {exc}") from exc


if __name__ == "__main__":
    main()
