#!/usr/bin/env python3
"""Call the exported standard library from C. Optionally prove the source once for all targets."""

import argparse
from contextlib import nullcontext
import os
from pathlib import Path
import subprocess
import tempfile

from check_targets import (add_runner_options, check_format, missing_android_config, runner_for,
                           runner_prefix, wine_environment)
from gordan.targets import (ANDROID_LINK_FLAGS, HOST, TARGETS, WASI, absolute_drivers,
                            compiler_driver, is_android)

ROOT = Path(__file__).resolve().parents[1]
PLATFORMS = [name for name in TARGETS if name != WASI]
EXPORTS = ["--function", "vec_sort", "--function", "vec_binary_search"]
EXPECTED = b"-8 1 5 5 12\n2\n"


def export(directory, options):
    subprocess.run([ROOT / "bin/gordan", "export", ROOT / "std", "--locked", *EXPORTS,
                    *options, "-o", directory], check=True, cwd=directory.parent, timeout=600)
    return [(directory / item).read_bytes() for item in ("gordan.c", "gordan.h")]


def consumer(directory, target, driver, local, kind):
    windows = target.endswith("-windows")
    output = directory / ("consumer" + TARGETS[target].suffix)
    if kind == "object":
        args = [directory / "gordan.o", "-lm"]
        if not local and "-musl" in TARGETS[target].triple:
            args.append("-static")
    elif windows:
        args = [directory / "gordan.lib"]
    elif target.endswith("-macos"):
        args = [directory / "gordan.dylib", "-Wl,-rpath,@loader_path"]
    else:
        args = [directory / "gordan.so", "-Wl,-rpath,$ORIGIN"]
    if is_android(target):
        args.extend(("-fPIE", "-pie", *ANDROID_LINK_FLAGS))
    subprocess.run([*driver, "-std=c11", "-I", directory, ROOT / "examples/interop/sort.c", *args,
                    "-o", output], cwd=directory, check=True, timeout=300)
    check_format(output, target)
    return output


def check(args, work):
    expected = export(work / "reference", ["--verify", "--timeout-ms", "30000"] if args.verify else [])
    for target in dict.fromkeys(PLATFORMS if args.all else args.target or [HOST]):
        if args.all and not args.require_run and missing_android_config(target):
            print(f"{target}: SKIPPED (Android NDK not configured)", flush=True)
            continue
        driver, local = compiler_driver(target, "c")
        runner, tool = runner_for(args, target)
        runnable = runner == "" or (runner is not None and bool(tool))
        if not runnable and args.require_run:
            raise ValueError(f"{target}: missing {runner or 'supported runner'}")
        platform = work / target
        platform.mkdir()
        built = []
        for kind in ("object", "shared"):
            if kind == "shared" and not local and "-musl" in TARGETS[target].triple:
                continue
            directory = platform / kind
            if export(directory, ["--kind", kind, "--target", target]) != expected:
                raise ValueError(f"{target} {kind}: C source or header differs from reference")
            output = consumer(directory, target, driver, local, kind)
            if not runnable:
                print(f"{target} {kind}: LINK ONLY", flush=True)
                continue
            built.append((kind, directory, output))
        if not built:
            continue
        env = dict(os.environ)
        context = wine_environment(tool, platform, env) if runner == "wine" and tool else nullcontext(env)
        with context as run_env:
            for kind, directory, output in built:
                command = [*runner_prefix(runner, tool, directory), output]
                proc = subprocess.run(command, env=run_env, cwd=directory, capture_output=True, timeout=60)
                expected_output = EXPECTED.replace(b"\n", b"\r\n") if target.endswith("-windows") else EXPECTED
                if (proc.returncode, proc.stdout, proc.stderr) != (0, expected_output, b""):
                    raise ValueError(f"{target} {kind}: {proc.returncode}, {proc.stdout!r}, {proc.stderr!r}")
                print(f"{target} {kind}: EXECUTED ({runner or 'host'})", flush=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    group = cli.add_mutually_exclusive_group()
    group.add_argument("--target", nargs="+", choices=PLATFORMS, action="extend", metavar="TARGET")
    group.add_argument("--all", action="store_true", help="include all native platforms (requires Zig and, for Android, a configured NDK)")
    cli.add_argument("--verify", action="store_true", help="prove the library before testing (requires Z3)")
    add_runner_options(cli)
    args = cli.parse_args()
    os.environ["GORDANC"] = str(ROOT / "bin/gordanc")
    try:
        with absolute_drivers(), tempfile.TemporaryDirectory(prefix="gordan-exports-") as directory:
            check(args, Path(directory).resolve())
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"check_exports: {exc}") from exc


if __name__ == "__main__":
    main()
