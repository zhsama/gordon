#!/usr/bin/env python3
r"""Check a built Gordon tree offline on Linux x86-64, in temporary storage.

By default check all targets buildable with the available tools. Use --targets
to require specific builds. Missing runners mean format checks only. Run only
trusted builds: Node's WASI preopens are not a security sandbox.

    python3 tools/check_targets.py --targets aarch64-linux x86_64-windows \
        --qemu-aarch64 qemu-aarch64 --wine wine --bootstrap
    python3 tools/check_targets.py --backend llvm --target wasm32-wasip1 --bootstrap --verify
"""

import argparse
from contextlib import contextmanager, nullcontext
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

if __package__:
    from .gordon import targets, toolchain
    from .gordon.binary import check_format, image_kind
else:
    from gordon import targets, toolchain
    from gordon.binary import check_format, image_kind


NATIVE = targets.NATIVE
WASI = targets.WASI
TARGETS = targets.TARGETS

SUPPORT = """
use wire::Packet;
use wire::Empty;
use wire::Contents as Data;

struct Pair[T] { first: T, second: T }
enum wire::Packet { wire::Empty, wire::Contents(Pair[str]) }

fn bump(b: buf)
    requires len(b) > 0;
    modifies b;
    ensures b[0] == ((old(b)[0] + 1) & 255);
    ensures forall(i in 1..len(b), b[i] == old(b)[i]);
{
    b[0] = b[0] + 1;
}

fn pack(label: str, s: str) -> Packet
    ensures match result { Empty => { len(s) == 0 }, Data(p) => { p.first == label && len(p.second) == len(s) } };
{
    if len(s) == 0 { return Empty(); }
    let b = buf(len(s));
    for i in 0..len(s) { b[i] = s[i]; }
    bump(b);
    return Data(Pair[str](label, text(b, len(b))));
}

fn render(p: Packet) -> str {
    let Data(pair) = p else { return "empty"; };
    return concat(pair.first, pair.second);
}
"""

MAIN = """
use wire::Contents;
use wire::Empty as Missing;

fn main() -> i64 {
    let mode = arg(1);
    if mode == "io" {
        let path = arg(2);
        let s = read_stdin();
        write_file(path, s);
        assert(same_file(path, concat("./", path)) && read_file(path) == s);
        arena {
            let packet = pack(path, s);
            assert(match packet { Missing => { len(s) == 0 }, Contents(p) => { p.second[0] == ((s[0] + 1) & 255) } });
            assert((packet == Missing()) == (len(s) == 0));
            assert(packet == match packet {
                Contents(v) => { Contents(Pair(v.first, v.second)) }, else => { Missing() }
            });
            println(render(packet));
            eprintln(count_if(i in 0..len(s), s[i] == 0));
        }
        return 0;
    }
    let x = parse_int(arg(2));
    if mode == "math" {
        assert(argc() == 5);
        let y = parse_int(arg(3));
        let v = vec32(2);
        v[0] = x;
        v[1] = y;
        println(x / y);
        println(x % y);
        println(x + y);
        println(x >> y);
        println(v[0] + v[1]);
        let f = vecf(1);
        f[0] = parse_float(arg(4));
        println(f[0]);
        println(f64_bits(f[0] * 0.0));
        return 293;
    }
    if mode == "add" { println(checked_add(x, 1)); }
    if mode == "bump" { bump(buf(x)); }
    if mode == "at" {
        print("index ");
        println(read_stdin()[x]);
    }
    return 0;
}
"""

NAME = "data 雪 🌍"
CASES = [
    (("io", NAME), b"\xff\0\x1a\xfe\r\n", 0, NAME.encode() + b"\0\0\x1a\xfe\r\n\n", b"1\n"),
    (("io", NAME), b"", 0, b"empty\n", b"0\n"),
    (("math", "-9223372036854775808", "-1", "0.1"), b"", 37,
     b"-9223372036854775808\n0\n9223372036854775807\n-1\n4294967295\n0.1\n0\n", b""),
    (("math", "-17", "67", "inf"), b"", 37,
     b"0\n-17\n50\n-3\n4294967346\ninf\n9221120237041090560\n", b""),
    (("math", "12", "0", "1"), b"", 101, b"", b"runtime error: division by zero\n"),
    (("add", "9223372036854775807"), b"", 101, b"", b"runtime error: signed integer overflow\n"),
    (("bump", "0"), b"", 101, b"", b"runtime error: precondition failed\n"),
    (("at", "3"), b"a\0b", 101, b"index ", b"runtime error: index out of bounds\n"),
]


def executable_suffix(target):
    return TARGETS[target].suffix


def qemu_name(cpu):
    return "qemu-" + {"armv7": "arm", "i686": "i386", "powerpc64le": "ppc64le"}.get(cpu, cpu)


def qemu_options(cpu):
    if cpu == "riscv32":
        return ["-cpu", "rv32i,m=on,a=on,f=on,d=on,c=on,zicsr=on,zifencei=on"]
    if cpu == "armv7":
        return ["-cpu", "cortex-a8,neon=off,vfp-d32=off"]
    if cpu == "i686":
        return ["-cpu", "pentium3,+sse2"]
    return []


def direct_linux():
    """Standalone Linux emitters other than the bootstrap path, with optional runners."""
    for target, plan in targets.DIRECT.items():
        if target.endswith("-linux") and target != NATIVE:
            cpu = target.split("-")[0]
            name = qemu_name(cpu)
            tool = shutil.which(name) or shutil.which(name + "-static")
            yield cpu, plan.emit, [tool, *qemu_options(cpu)] if tool else []


def runner_for(args, target):
    override = dict(getattr(args, "target_runners", ())).get(target)
    if override:
        return f"{target} runner", override
    # Android and GNU/Linux on the same CPU have different loaders.
    if targets.is_android(target):
        return None, None
    if target == targets.HOST or (targets.HOST == NATIVE and target.startswith("x86_64-linux-")):
        return "", None
    if target == WASI:
        return "node", args.node
    if target == "x86_64-windows":
        return "wine", args.wine
    if target == "aarch64-windows":
        return "wine", args.wine_arm64
    if "-linux" not in target:
        return None, None
    cpu = target.split("-")[0]
    runner = qemu_name(cpu)
    tool = getattr(args, runner.replace("-", "_"), None)
    if tool and (options := qemu_options(cpu)):
        return runner, [tool, *options]
    if tool and target.endswith("-gnu"):
        if not args.sysroots or not (args.sysroots / target).is_dir():
            return f"sysroot for {target}", None
        return runner, [tool, "-L", (args.sysroots / target).resolve()]
    return runner, tool


def runner_prefix(runner, tool, work):
    if runner == "node":
        # Expose only staged inputs to the guest compiler.
        return targets.wasi_runner(tool, str(work.resolve()))
    if isinstance(tool, list):
        return tool
    return [tool] if tool else []


def check_cases(command, work, env, cases=CASES):
    for args, data, code, stdout, stderr in cases:
        p = subprocess.run([*command, *args], input=data, capture_output=True, cwd=work,
                           env=env, timeout=30)
        if (p.returncode, p.stdout, p.stderr) != (code, stdout, stderr):
            raise ValueError(f"{command[-1]} {args}, stdin={data!r}: got {p.returncode}, {p.stdout!r}, "
                             f"{p.stderr!r}, expected {code}, {stdout!r}, {stderr!r}")


def emit(command, sources, output, work, env, flag="--emit-c"):
    options = [flag] if flag else []
    subprocess.run([*command, *options, *sources, "-o", output], check=True,
                   cwd=work, env=env, timeout=180)
    data = (work / output).read_bytes()
    if not data:
        raise ValueError(f"{output}: empty compiler output")
    return data


def output_plans(write_exe):
    yield from targets.TEXT.values()
    for target, plan in targets.DIRECT.items():
        if write_exe or target == WASI:
            yield plan


def bootstrap_outputs(command, sources, work, env, *, write_exe=True):
    for name, files in sources.items():
        for plan in output_plans(write_exe):
            output = name + plan.extension
            data = emit(command, files, output, work, env, plan.emit)
            # Each compiler sees just the staged sources, never a prior result.
            (work / output).unlink()
            yield output, data


@contextmanager
def wine_environment(wine, work, env):
    server = (shutil.which(wine.with_name("wineserver64")) or shutil.which(wine.with_name("wineserver"))
              or shutil.which(os.environ.get("WINESERVER", "wineserver")))
    if not server:
        raise ValueError("cannot find wineserver, set WINESERVER to its path")
    prefix = work / "prefix"
    prefix.mkdir(mode=0o700)
    server = Path(server).absolute()
    env = dict(env, HOME=str(work), WINEPREFIX=str(prefix), WINELOADER=str(wine),
               WINESERVER=str(server), WINEDEBUG="-all",
               WINEDLLOVERRIDES="mscoree,mshtml,winemenubuilder.exe=d",
               XDG_CACHE_HOME=str(work), XDG_CONFIG_HOME=str(work), XDG_DATA_HOME=str(work))
    # Some Debian Wine builds crash with a custom TMPDIR, even for wineserver -w.
    env.pop("TMPDIR", None)
    try:
        subprocess.run([server, "-p60"], cwd=work, env=env, check=True, timeout=15)
        # Prefix initialization prints diagnostics and background services inherit
        # its handles. Keep those away from the application's byte-exact pipes.
        with tempfile.TemporaryFile(dir=work) as log:
            init = subprocess.run([wine, "cmd", "/c", "exit", "0"], cwd=work, env=env,
                                  stdin=subprocess.DEVNULL, stdout=log, stderr=log, timeout=90)
            if init.returncode:
                log.seek(0)
                raise ValueError(f"Wine initialization failed ({init.returncode}): {log.read()!r}")
        # Wine falls back to C:\windows if a Z: path to the working directory
        # exceeds MAX_PATH. Map both the staged inputs and binaries near a drive root.
        (prefix / "dosdevices/g:").symlink_to(work.parent)
        yield env
    finally:
        subprocess.run([server, "-k"], cwd=work, env=env, timeout=15)
        subprocess.run([server, "-w"], cwd=work, env=env, check=True, timeout=15)


def compare_image(cli, target, original, data, extension, env):
    """Rebuild from the exact translation unit emitted on the target machine."""
    if extension:
        source = original.with_name(original.stem + extension)
        source.write_bytes(data)
        rebuilt = original.with_name("rebuilt-" + original.name)
        subprocess.run([cli, "link", "--target", target, source, "-o", rebuilt],
                       env=dict(env, GORDONC=str(source.parent / "no-frontend")), check=True, timeout=300)
        data = rebuilt.read_bytes()
    if data != original.read_bytes():
        raise ValueError(f"{target}: rebuilt {original.name} differs from its first generation")


def check_proof(cli, source, target, backend, output, env):
    """Prove the source on the host, then rebuild from the recorded options."""
    trace = output.parent / "proof"
    for command in (
        [cli, "verify", "--backend", backend, "--target", target, source, "-o", output,
         "--erase-contracts", "--allow-io", "--emit-smt", trace],
        [cli, "replay", trace, "--source", source, "--binary", output],
    ):
        result = subprocess.run(command, env=env, capture_output=True, timeout=300)
        if result.returncode:
            raise ValueError(f"{target}: {command[1]} failed: "
                             f"{(result.stdout + result.stderr).decode(errors='replace')}")
    check_format(output, target)
    print("  VERIFIED: source, proof replay and rebuilt binary match", flush=True)


def needs_zig(target, backend):
    return (target != targets.HOST and not targets.is_android(target)
            and targets.output_plan(target, backend).link is not None)


def missing_android_config(target):
    return targets.is_android(target) and not any(os.environ.get(k) for k in targets.ANDROID_ENV)


def verify(args, tmp):
    root = args.root.resolve()
    cli = root / "bin/gordon"
    native = root / "bin/gordonc"
    env = dict(os.environ, GORDONC=str(native), TMPDIR=str(tmp),
               ZIG_GLOBAL_CACHE_DIR=str(tmp / "zig-global"), ZIG_LOCAL_CACHE_DIR=str(tmp / "zig-local"))
    backend = getattr(args, "backend", "auto")
    selected = args.targets or (targets.BACKENDS["native"] if backend == "native" else TARGETS)
    if args.zig and any(not targets.is_android(t) and targets.output_plan(t, backend).link for t in selected):
        env["GORDON_ZIG"] = str(args.zig)
        version = subprocess.check_output([args.zig, "version"], cwd=tmp, env=env, text=True, timeout=15)
        print(f"Zig {version.strip()}", flush=True)
    listing = subprocess.check_output([cli, "targets"], cwd=tmp, env=env, text=True, timeout=15)
    listed = {line.split()[0] for line in listing.splitlines() if line.strip()}
    missing = set(selected) - listed
    if missing:
        raise ValueError(f"gordon targets did not list {sorted(missing)}")

    inputs = tmp / "inputs"
    inputs.mkdir()
    (inputs / "support.gd").write_text(SUPPORT, encoding="utf-8")
    (inputs / "main.gd").write_text(MAIN, encoding="utf-8")
    sources = {"app": ["support.gd", "main.gd"]}
    if args.bootstrap:
        # Use the same short, relative paths on every host, including Wine.
        modules = sorted((root / "compiler").glob("*.gd"))
        if not modules:
            raise ValueError(f"no compiler sources in {root / 'compiler'}")
        sources["gordonc"] = [p.relative_to(root) for p in modules] + [Path("build/runtime.gd")]
        for path in sources["gordonc"]:
            (inputs / path).parent.mkdir(exist_ok=True)
            shutil.copyfile(root / path, inputs / path)
        reference = dict(bootstrap_outputs([native], sources, inputs, env))

    for target in dict.fromkeys(selected):
        if not args.targets and not args.require_run and missing_android_config(target):
            print(f"{target}: SKIPPED (Android NDK not configured)", flush=True)
            continue
        if needs_zig(target, backend) and not args.zig:
            if args.require_run:
                raise ValueError(f"{target}: missing Zig for required cross build")
            print(f"{target}: SKIPPED (Zig unavailable)", flush=True)
            continue
        kind, _ = image_kind(target)
        runner, tool = runner_for(args, target)
        work = tmp / target
        work.mkdir()
        suffix = executable_suffix(target)
        binaries = {}
        for name, files in sources.items():
            path = work / (name + suffix)
            subprocess.run([cli, "build", "--target", target, "--backend", backend, *files, "-o", path],
                           check=True, cwd=inputs, env=env, timeout=300)
            check_format(path, target)
            binaries[name] = path
        print(f"{target}: built {', '.join(binaries)} ({kind}, backend={backend})", flush=True)
        if args.verify:
            color = work / ("color" + suffix)
            check_proof(cli, root / "examples/proofs/color.gd", target, backend, color, env)
        if runner is None or (runner and not tool):
            reason = f"no {runner}" if runner else "no supported runner"
            if args.require_run:
                raise ValueError(f"{target}: {reason}")
            print(f"  FORMAT ONLY ({reason}, not executed)", flush=True)
            continue

        context = wine_environment(tool, work, env) if runner == "wine" else nullcontext(env)
        with context as run_env:
            prefix = runner_prefix(runner, tool, work)
            check_cases([*prefix, binaries["app"]], work, run_env)
            print(f"  EXECUTED ({runner or 'native'}): {len(CASES)} cases passed", flush=True)
            if args.verify:
                check_cases([*prefix, color], work, run_env, [((), b"", 0, b"0\n128\n255\n", b"")])
                print("  EXECUTED: verified program produced the expected channel values", flush=True)
            if args.bootstrap:
                command = [*runner_prefix(runner, tool, inputs), binaries["gordonc"]]
                plan = targets.output_plan(target, backend)
                expected = {name + plan.extension: binary for name, binary in binaries.items()}
                for output, data in bootstrap_outputs(command, sources, inputs, run_env, write_exe=target != WASI):
                    if data != reference[output]:
                        raise ValueError(f"{target}: {output} differs from native compiler output")
                    if output in expected:
                        compare_image(cli, target, expected.pop(output), data,
                                      plan.extension if plan.link else None, env)
                if expected:
                    raise ValueError(f"{target}: missing inputs for binary comparison: {sorted(expected)}")
                print("  FIXED POINT: application and compiler reproduce their target binaries", flush=True)
                formats = ", ".join(emitter.description for emitter in output_plans(target != WASI))
                print(f"  BOOTSTRAP: application and compiler match native ({formats})", flush=True)
                if target == WASI:
                    print("  ELF, PE and Mach-O skipped (WASI Preview 1 lacks write_exe)", flush=True)


def executable(name):
    path = shutil.which(name)
    if not path:
        raise argparse.ArgumentTypeError(f"cannot find executable {name!r}")
    return Path(path).absolute()


def target_runner(argument):
    target, sep, path = argument.partition("=")
    if target not in TARGETS or not sep or not path:
        raise argparse.ArgumentTypeError("expected TARGET=PATH with a target listed by 'gordon targets'")
    return target, executable(path)


def add_runner_options(cli):
    cli.add_argument("--runner", type=target_runner, dest="target_runners", default=[], action="append",
                     metavar="TARGET=PATH", help="run this target under a wrapper (one per target)")
    cli.add_argument("--require-run", action="store_true", help="fail if any selected program cannot be run")
    cli.add_argument("--sysroots", type=Path, help="directory containing <cpu>-linux-gnu/ QEMU sysroots")
    for cpu in ("aarch64", "riscv32", "riscv64", "arm", "i386", "loongarch64", "ppc64le", "s390x"):
        qemu = f"qemu-{cpu}"
        cli.add_argument(f"--{qemu}", type=executable, metavar="PATH",
                         default=shutil.which(qemu) or shutil.which(qemu + "-static"))
    wine_default = (shutil.which(os.environ["GORDON_WINE"]) if os.environ.get("GORDON_WINE")
                    else shutil.which("wine64") or shutil.which("wine"))
    wine_arm64_default = (shutil.which(os.environ["GORDON_WINE_ARM64"]) if os.environ.get("GORDON_WINE_ARM64")
                          else None)
    cli.add_argument("--wine", type=executable, default=wine_default,
                     help="Wine executable, run with a fresh temporary prefix (default: GORDON_WINE or wine64/wine)")
    cli.add_argument("--wine-arm64", type=executable, default=wine_arm64_default,
                     help="ARM64 Wine loader with a matching wineserver in its directory (default: GORDON_WINE_ARM64)")
    cli.add_argument("--node", type=executable, default=shutil.which("node"),
                     help="Node.js with WASI Preview 1 support (default: node on PATH)")


def main():
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    cli.add_argument("root", type=Path, nargs="?", default=Path(__file__).resolve().parents[1],
                     help="built Gordon tree (default: this tree)")
    cli.add_argument("--targets", "--target", choices=TARGETS, nargs="+", action="extend",
                     metavar="TARGET", help=", ".join(TARGETS))
    targets.add_backend(cli)
    cli.add_argument("--bootstrap", action="store_true",
                     help="compare every emitted form (except ELF, PE and Mach-O on WASI) and rebuild both target binaries")
    cli.add_argument("--verify", action="store_true",
                     help="prove color.gd, replay the proof, check the binary and run it when supported")
    cli.add_argument("--zig", type=executable, default=toolchain.find_zig(),
                     help=f"Zig {toolchain.ZIG_VERSION} executable (default: GORDON_ZIG, managed install or PATH)")
    add_runner_options(cli)
    args = cli.parse_args()
    args.backend = targets.parse_backend(cli, args.backend, NATIVE)
    if args.backend == "native":
        supported = targets.BACKENDS["native"]
        if args.targets and not set(args.targets).issubset(supported):
            cli.error(f"--backend native supports only {', '.join(supported)}")
    if args.targets and not args.zig and any(needs_zig(t, args.backend) for t in args.targets):
        cli.error(f"requested cross builds need Zig {toolchain.ZIG_VERSION}, specify --zig PATH")
    try:
        with targets.absolute_drivers(), tempfile.TemporaryDirectory(prefix="gordon-targets-") as tmp:
            verify(args, Path(tmp).resolve())
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise SystemExit(f"check_targets: {error}") from error


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    main()
