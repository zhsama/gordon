"""Resolve frontend outputs, target ABIs and the drivers that link them."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager
import os
import platform
from pathlib import Path
from typing import NamedTuple

from .project import canonical, file_hash, regular_file

ANDROID_API = 21
ANDROID_PAGE_SIZE = 16384


def is_android(target: str) -> bool:
    return target.endswith(("-linux-android", "-linux-androideabi"))

NATIVE = "x86_64-linux"
WASI = "wasm32-wasip1"
RUNTIME = Path(__file__).resolve().parents[2] / "runtime" / "llvm.c"


class Target(NamedTuple):
    triple: str
    abi: str
    aliases: tuple[str, ...] = ()
    cpu_flags: tuple[str, ...] = ()

    @property
    def suffix(self) -> str:
        if "windows" in self.triple:
            return ".exe"
        if self.triple.startswith("wasm"):
            return ".wasm"
        return ""


RV32_FLAGS = ("-mcpu=baseline+zifencei",)
I686_FLAGS = ("-mcpu=pentium4", "-mfpmath=sse")
ARMV7_FLAGS = ("-mcpu=baseline-neon-d32",)
LOONGARCH64_FLAGS = ("-mcpu=generic_la64+f+d",)
POWERPC64LE_FLAGS = ("-mcpu=pwr8",)
S390X_FLAGS = ("-mcpu=z10",)


def _android(triple: str, abi: str, *aliases: str) -> Target:
    # Clang normalizes armv7a-linux-androideabi to armv7a-unknown-linux-android.
    normalized = triple.split("-")[0] + "-unknown-linux-android"
    return Target(f"{triple}{ANDROID_API}", abi, (normalized, f"{normalized}{ANDROID_API}", *aliases))


# Each ABI has an explicit target. Never guess a libc or calling convention
# from an unknown vendor suffix, even when its CPU happens to be supported.
TARGETS = {
    NATIVE: Target("x86_64-linux-musl", "ELF64 x86-64/SSE2"),
    "x86_64-linux-musl": Target("x86_64-linux-musl", "ELF64 SysV AMD64", ("x86_64-unknown-linux-musl",)),
    "aarch64-linux": Target("aarch64-linux-musl", "ELF64 AAPCS64"),
    "riscv64-linux": Target("riscv64-linux-musl", "ELF64 RV64GC LP64D"),
    "loongarch64-linux": Target("loongarch64-linux-musl", "ELF64 LoongArch LP64D", cpu_flags=LOONGARCH64_FLAGS),
    "aarch64-linux-musl": Target("aarch64-linux-musl", "ELF64 AAPCS64 musl", ("aarch64-unknown-linux-musl",)),
    "riscv32-linux": Target("riscv32-linux-musl", "ELF32 RV32GC ILP32D", cpu_flags=RV32_FLAGS),
    "riscv32-linux-musl": Target("riscv32-linux-musl", "ELF32 RV32GC ILP32D musl",
                                 ("riscv32gc-unknown-linux-musl", "riscv32-unknown-linux-musl"),
                                 RV32_FLAGS),
    "riscv64-linux-musl": Target("riscv64-linux-musl", "ELF64 LP64D musl",
                                 ("riscv64gc-unknown-linux-musl", "riscv64-unknown-linux-musl")),
    "loongarch64-linux-musl": Target("loongarch64-linux-musl", "ELF64 LP64D musl",
                                       ("loongarch64-unknown-linux-musl",), LOONGARCH64_FLAGS),
    "powerpc64le-linux": Target("powerpc64le-linux-musl", "ELF64 PowerPC ELFv2", cpu_flags=POWERPC64LE_FLAGS),
    "powerpc64le-linux-musl": Target("powerpc64le-linux-musl", "ELF64 PowerPC ELFv2 musl",
                                      ("powerpc64le-unknown-linux-musl",), POWERPC64LE_FLAGS),
    "s390x-linux": Target("s390x-linux-musl", "ELF64 s390x big-endian", cpu_flags=S390X_FLAGS),
    "s390x-linux-musl": Target("s390x-linux-musl", "ELF64 s390x big-endian musl",
                                 ("s390x-unknown-linux-musl",), S390X_FLAGS),
    "i686-linux": Target("x86-linux-musl", "ELF32 x86/SSE2", cpu_flags=I686_FLAGS),
    "i686-linux-musl": Target("x86-linux-musl", "ELF32 x86/SSE2 musl", ("i686-unknown-linux-musl",), I686_FLAGS),
    "armv7-linux": Target("arm-linux-musleabihf", "ELF32 EABI5 VFPv3-D16", cpu_flags=ARMV7_FLAGS),
    "armv7-linux-musleabihf": Target("arm-linux-musleabihf", "ELF32 VFPv3-D16 musl",
                                     ("armv7-unknown-linux-musleabihf",), ARMV7_FLAGS),
    "x86_64-linux-gnu": Target("x86_64-linux-gnu", "ELF64 SysV glibc", ("x86_64-unknown-linux-gnu",)),
    "aarch64-linux-gnu": Target("aarch64-linux-gnu", "ELF64 AAPCS64 glibc", ("aarch64-unknown-linux-gnu",)),
    "riscv64-linux-gnu": Target("riscv64-linux-gnu", "ELF64 LP64D glibc",
                               ("riscv64gc-unknown-linux-gnu", "riscv64-unknown-linux-gnu")),
    "x86_64-linux-android": _android("x86_64-linux-android", "ELF64 Android x86_64"),
    "aarch64-linux-android": _android("aarch64-linux-android", "ELF64 Android arm64-v8a"),
    "armv7-linux-androideabi": _android("armv7a-linux-androideabi", "ELF32 Android armeabi-v7a softfp",
                                       "armv7a-linux-androideabi", "armv7-unknown-linux-androideabi",
                                       "armv7a-unknown-linux-androideabi", "arm-linux-androideabi",
                                       f"armv7-linux-androideabi{ANDROID_API}"),
    "i686-linux-android": _android("i686-linux-android", "ELF32 Android x86/SSE2"),
    "x86_64-freebsd": Target("x86_64-freebsd", "ELF64 SysV AMD64", ("x86_64-unknown-freebsd",)),
    "aarch64-freebsd": Target("aarch64-freebsd", "ELF64 AAPCS64", ("aarch64-unknown-freebsd",)),
    "x86_64-windows": Target("x86_64-windows-gnu", "PE32+ Win64",
                             ("x86_64-pc-windows-gnu", "x86_64-pc-windows-gnullvm")),
    "aarch64-windows": Target("aarch64-windows-gnu", "PE32+ Windows ARM64",
                              ("aarch64-pc-windows-gnullvm", "aarch64-pc-windows-gnu")),
    "x86_64-macos": Target("x86_64-macos", "Mach-O Darwin x86-64", ("x86_64-apple-darwin",)),
    "aarch64-macos": Target("aarch64-macos", "Mach-O Darwin ARM64", ("aarch64-apple-darwin",)),
    WASI: Target("wasm32-wasi", "Wasm32 WASI preview1", ("wasm32-wasi",)),
}


WASI_RUNNER = """
const { readFileSync } = require("node:fs");
const { WASI } = require("node:wasi");
const [work, file, ...args] = process.argv.slice(1);
const wasi = new WASI({
    version: "preview1", args: [file, ...args], preopens: { ".": work }, returnOnExit: true
});
const wasm = new WebAssembly.Module(readFileSync(file));
process.exitCode = wasi.start(new WebAssembly.Instance(wasm, wasi.getImportObject()));
"""


def wasi_runner(node: str, directory: str = ".") -> list[str]:
    # Resolve "." in the child so workspace tests see their own member root.
    return [node, "--no-warnings", "-e", WASI_RUNNER, "--", directory]


def host_target() -> str:
    machine = platform.machine().lower()
    cpu = {"amd64": "x86_64", "arm64": "aarch64", "ppc64le": "powerpc64le",
           "armv7l": "armv7"}.get(machine, machine)
    system = platform.system().lower()
    return cpu + "-" + ("macos" if system == "darwin" else system)


HOST = host_target()


def aliases_for(target: str, spec: Target) -> tuple[str, ...]:
    # A short Linux target also describes how C and LLVM are linked. Its
    # Zig triple must resolve to the explicit libc target, never to direct ELF.
    if target.endswith("-linux") or spec.triple in TARGETS or spec.triple in spec.aliases:
        return spec.aliases
    return (spec.triple, *spec.aliases)


def canonical_target(name: str) -> str:
    if name in TARGETS:
        return name
    for target, spec in TARGETS.items():
        if name in aliases_for(target, spec):
            return target
    raise ValueError(f"unsupported target {name!r}, see 'gordan targets'")


def parse_target(parser, values: list[str]) -> str:
    if len(values) != 1:
        parser.error("specify --target only once")
    try:
        return canonical_target(values[0])
    except ValueError as exc:
        parser.error(str(exc))


ANDROID_ENV = ("GORDAN_ANDROID_CLANG", "ANDROID_NDK_HOME", "ANDROID_NDK_ROOT")


@contextmanager
def absolute_drivers():
    """Keep explicit tool paths relative to the caller across temporary directory changes."""
    drivers = ("GORDANC", "GORDAN_ZIG", "GORDAN_CC", "GORDAN_CLANG", "GORDAN_Z3", *ANDROID_ENV)
    overrides = {key: os.environ[key] for key in drivers if key in os.environ}
    try:
        for key, value in overrides.items():
            if key == "GORDANC" or os.path.dirname(value) or (key in ANDROID_ENV and value):
                os.environ[key] = str(Path.cwd() / value)
        yield
    finally:
        os.environ.update(overrides)


def host_driver(backend: str) -> str | None:
    import shutil

    if backend in ("c", "asm"):
        return os.environ.get("GORDAN_CC") or (None if os.environ.get("GORDAN_ZIG") else shutil.which("cc"))
    if os.environ.get("GORDAN_CLANG"):
        return os.environ["GORDAN_CLANG"]
    if os.environ.get("GORDAN_ZIG"):
        return None
    return shutil.which("clang") or shutil.which("clang-19")


C_FLAGS = ("-std=c11", "-O2", "-ffp-contract=off", "-fno-fast-math",
           "-fno-strict-aliasing", "-ffunction-sections", "-fdata-sections")


ANDROID_LINK_FLAGS = ("-Wl,--gc-sections", "-Wl,--no-undefined", "-Wl,-z,text",
                      f"-Wl,-z,max-page-size={ANDROID_PAGE_SIZE}", f"-Wl,-z,common-page-size={ANDROID_PAGE_SIZE}")


def android_driver() -> list[str]:
    """Use an explicit, sysroot-aware Clang or the selected NDK's host toolchain."""
    override = os.environ.get("GORDAN_ANDROID_CLANG")
    if override:
        clang = Path(override).absolute()
        if not clang.is_file() or not os.access(clang, os.X_OK):
            raise ValueError(f"GORDAN_ANDROID_CLANG is not executable: {clang}")
        return [str(clang)]

    ndk = os.environ.get("ANDROID_NDK_HOME") or os.environ.get("ANDROID_NDK_ROOT")
    if not ndk:
        raise ValueError("Android builds require an NDK, set ANDROID_NDK_HOME, ANDROID_NDK_ROOT "
                         "or GORDAN_ANDROID_CLANG with an Android sysroot")
    # The macOS prebuilt contains both architectures despite its directory name.
    tag = {NATIVE: "linux-x86_64", "aarch64-linux": "linux-arm64",
           "x86_64-macos": "darwin-x86_64", "aarch64-macos": "darwin-x86_64",
           "x86_64-windows": "windows-x86_64"}.get(HOST)
    if not tag:
        raise ValueError(f"no Android NDK host toolchain for {HOST}, set GORDAN_ANDROID_CLANG")
    tools = Path(ndk).absolute() / "toolchains/llvm/prebuilt" / tag
    clang = tools / "bin" / ("clang.exe" if os.name == "nt" else "clang")
    sysroot = tools / "sysroot"
    if not clang.is_file() or not os.access(clang, os.X_OK) or not sysroot.is_dir():
        raise ValueError(f"expected Android NDK Clang and sysroot under {tools}")
    return [str(clang), f"--sysroot={sysroot}"]


def compiler_driver(target: str, backend: str, *, shared: bool = False) -> tuple[list[str], bool]:
    """Return the driver command and whether it uses the host toolchain."""
    if is_android(target):
        return [*android_driver(), f"--target={TARGETS[target].triple}"], False
    local = host_driver(backend) if target == HOST else None
    if local:
        return [local], True
    spec = TARGETS[target]
    if shared and "-musl" in spec.triple:
        gnu = target.split("-")[0] + "-linux-gnu"
        hint = f" (--target {gnu})" if gnu in TARGETS else ""
        raise ValueError(f"{target} uses static musl, use --kind object or a glibc target{hint} for shared libraries")
    from .toolchain import ZIG_VERSION, find_zig

    zig = find_zig()
    if not zig:
        hint = ""
        if target == HOST:
            override = "GORDAN_CLANG" if backend == "llvm" else "GORDAN_CC"
            hint = f" or use a host compiler via {override}"
        raise ValueError(f"cannot find Zig {ZIG_VERSION}, run 'gordan toolchain install zig', "
                         f"put zig on PATH or set GORDAN_ZIG{hint}")
    return [zig, "cc", "-target", spec.triple, *spec.cpu_flags], False


def _link(source: Path, output: Path, target: str, backend: str, inputs: tuple[Path, ...] = ()) -> None:
    spec = TARGETS[target]
    driver, local = compiler_driver(target, backend)
    flags = [*C_FLAGS, "-s"]
    sources = [source.absolute()]
    if backend == "llvm":
        flags.append("-Wno-override-module")
    elif backend == "asm" and not local:
        # The Zig driver forwards the C runtime flags to its assembler too.
        flags.append("-Wno-unused-command-line-argument")
    # Saved translation units must carry the same link requirements as fresh ones.
    marker = b"; gordan-parallel-v1\n" if backend == "llvm" else b"/* gordan-parallel-v1 */\n"
    with source.open("rb") as stream:
        parallel = stream.read(len(marker)) == marker
    if backend != "c":
        # The assembly adapter already includes both llvm.c and parallel.c.
        runtime = RUNTIME.with_name("schedule.c") if parallel and backend == "asm" else RUNTIME
        sources.append(regular_file(runtime))
        if parallel and backend == "llvm":
            sources.append(regular_file(RUNTIME.with_name("parallel.c")))
    if parallel and target != WASI and not is_android(target) and not target.endswith("-windows"):
        flags.append("-pthread")
    # Preserve archive order and repetitions, ahead of the system libraries.
    sources.extend(regular_file(path) for path in inputs)
    libraries = ["-lm"]
    if is_android(target):
        flags.extend(("-fPIE", "-pie", *ANDROID_LINK_FLAGS))
    elif "-musl" in spec.triple:
        if not local or target != NATIVE:
            flags.append("-static")
        flags.append("-Wl,--gc-sections")
    elif target.endswith(("-linux-gnu", "-freebsd")):
        flags.append("-Wl,--gc-sections")
    elif target.endswith("-windows"):
        libraries.append("-lshell32")
        if local:
            flags.append("-Wl,--no-insert-timestamp")
    elif target.endswith("-macos"):
        flags.append("-Wl,-dead_strip")
    elif target == WASI:
        flags.append("-Wl,-z,stack-size=4194304")

    # The arm64 Mach-O signature includes the output basename. Pin it so
    # replay can reproduce the same bytes under a different destination name.
    import subprocess
    import tempfile
    from .binary import check_format

    with tempfile.TemporaryDirectory(dir=output.parent) as directory:
        binary = Path(directory).absolute() / ("gordan" + spec.suffix)
        subprocess.run([*driver, *flags, *sources, *libraries, "-o", binary], check=True)
        check_format(regular_file(binary), target)
        binary.replace(output)


def build_c(source: Path, output: Path, target: str, inputs: tuple[Path, ...] = ()) -> None:
    _link(source, output, target, "c", inputs)


def build_llvm(source: Path, output: Path, target: str, inputs: tuple[Path, ...] = ()) -> None:
    _link(source, output, target, "llvm", inputs)


def build_assembly(source: Path, output: Path, target: str, inputs: tuple[Path, ...] = ()) -> None:
    _link(source, output, target, "asm", inputs)


class Backend(NamedTuple):
    emit: str
    extension: str
    link: Callable[[Path, Path, str, tuple[Path, ...]], None] | None
    description: str = ""

    @contextmanager
    def link_input(self, output: Path, target: str, inputs: tuple[Path, ...] = ()):
        """Give fresh and saved translation units the same linker input name."""
        if self.link is None:
            raise ValueError(f"{self.description} does not support linking")
        original = {path: file_hash(regular_file(path)) for path in inputs}
        import tempfile

        with tempfile.TemporaryDirectory(prefix="gordan-") as directory:
            source = Path(directory) / ("main" + self.extension)
            yield source
            self.link(source, output, target, inputs)
            for path, digest in original.items():
                if file_hash(regular_file(path)) != digest:
                    raise ValueError(f"--link input changed during build, please retry: {path}")


# Register the emitter and linker together. Native instruction selection is
# specific to an ISA and ABI, while a portable IR can serve multiple targets.
TEXT = {
    "c": Backend("--emit-c", ".c", build_c, "standalone C11 source file"),
    "llvm": Backend("--emit-llvm", ".ll", build_llvm, "LLVM IR"),
    "arm64": Backend("--emit-arm64", ".s", build_assembly, "AArch64 ELF assembly"),
    "riscv64": Backend("--emit-riscv64", ".riscv64.s", build_assembly, "RV64GC Linux assembly"),
    "x86_64": Backend("--emit-x86_64", ".x86_64.s", build_assembly, "x86-64 ELF assembly"),
    "x86_64-macos": Backend("--emit-x86_64-macos", ".x86_64-macos.s", build_assembly, "x86-64 macOS assembly"),
    "x86_64-windows": Backend("--emit-x86_64-windows", ".x86_64-windows.s", build_assembly, "x86-64 Windows assembly"),
    "arm64-macos": Backend("--emit-arm64-macos", ".arm64-macos.s", build_assembly, "AArch64 macOS assembly"),
    "arm64-windows": Backend("--emit-arm64-windows", ".arm64-windows.s", build_assembly, "AArch64 Windows assembly"),
}
# Headers describe imports and cannot be relinked like a translation unit.
EMISSIONS = {
    **TEXT,
    "extern-header": Backend("--emit-extern-header", ".h", None, "C header for extern functions"),
}
DIRECT = {
    NATIVE: Backend("", ".elf", None, "x86-64 ELF"),
    "aarch64-linux": Backend("--emit-arm64-elf", ".arm64.elf", None, "AArch64 ELF"),
    "riscv32-linux": Backend("--emit-riscv32-elf", ".riscv32.elf", None, "RV32GC ELF"),
    "riscv64-linux": Backend("--emit-riscv64-elf", ".riscv64.elf", None, "RV64GC ELF"),
    "loongarch64-linux": Backend("--emit-loongarch64-elf", ".loongarch64.elf", None, "LoongArch64 ELF"),
    "powerpc64le-linux": Backend("--emit-powerpc64le-elf", ".powerpc64le.elf", None, "PowerPC64LE ELF"),
    "s390x-linux": Backend("--emit-s390x-elf", ".s390x.elf", None, "s390x ELF"),
    "i686-linux": Backend("--emit-i686-elf", ".i686.elf", None, "i686 ELF"),
    "armv7-linux": Backend("--emit-armv7-elf", ".armv7.elf", None, "ARMv7 ELF"),
    "x86_64-windows": Backend("--emit-x86_64-pe", ".x86_64.exe", None, "x86-64 PE32+"),
    "aarch64-windows": Backend("--emit-arm64-pe", ".arm64.exe", None, "AArch64 PE32+"),
    "x86_64-macos": Backend("--emit-x86_64-macho", ".x86_64.macho", None, "x86-64 Mach-O"),
    "aarch64-macos": Backend("--emit-arm64-macho", ".arm64.macho", None, "AArch64 Mach-O"),
    WASI: Backend("--emit-wasm", ".wasm", None, "WASI Preview 1 Wasm"),
}
ASSEMBLY = {
    "x86_64-linux-android": TEXT["x86_64"],
    "aarch64-linux-android": TEXT["arm64"],
    "x86_64-freebsd": TEXT["x86_64"],
    "aarch64-freebsd": TEXT["arm64"],
    "x86_64-macos": TEXT["x86_64-macos"],
    "x86_64-windows": TEXT["x86_64-windows"],
    "aarch64-macos": TEXT["arm64-macos"],
    "aarch64-windows": TEXT["arm64-windows"],
    "x86_64-linux-musl": TEXT["x86_64"], "x86_64-linux-gnu": TEXT["x86_64"],
    "aarch64-linux-musl": TEXT["arm64"], "aarch64-linux-gnu": TEXT["arm64"],
    "riscv64-linux-musl": TEXT["riscv64"], "riscv64-linux-gnu": TEXT["riscv64"],
}
# A short Linux name shares the emitter, but keeps its own host driver and ABI.
ASSEMBLY.update({target: ASSEMBLY[target + "-musl"] for target in DIRECT if target + "-musl" in ASSEMBLY})
BACKENDS = {
    "native": ASSEMBLY | DIRECT,
    "llvm": dict.fromkeys(TARGETS, TEXT["llvm"]),
    "c": dict.fromkeys(TARGETS, TEXT["c"]),
}


def select_backend(target: str | None, backend: str = "auto", *, linked: bool = False) -> str:
    if target is None:
        if linked:
            raise ValueError("--link requires an executable build")
        if backend == "auto":
            return "c"
        if backend not in EMISSIONS:
            raise ValueError(f"backend {backend!r} has no textual output")
        return backend
    if target not in TARGETS:
        raise ValueError(f"unsupported target {target!r}, see 'gordan targets'")
    if linked:
        if backend == "auto":
            return "llvm"
        if backend == "native" and target not in ASSEMBLY:
            raise ValueError(f"{target} has no assembly backend for --backend native --link, use llvm or c")
    if backend == "auto":
        if target in DIRECT:
            return "native"
        if target == HOST and os.environ.get("GORDAN_CC") and not os.environ.get("GORDAN_CLANG"):
            return "c"
        return "llvm"
    if backend not in BACKENDS or target not in BACKENDS[backend]:
        raise ValueError(f"unsupported backend {backend!r} for {target}, see 'gordan targets'")
    return backend


def add_backend(parser) -> None:
    parser.add_argument("--backend", action="append", choices=("auto", *BACKENDS),
                        help="select code generation (default: auto, prefers direct native output "
                             "for supported ELF, PE32+, Mach-O and Wasm targets)")


def parse_backend(parser, values: list[str] | None, target: str, *, linked: bool = False) -> str:
    if not values and not linked:
        return "auto"
    if values and len(values) != 1:
        parser.error("specify --backend only once")
    backend = values[0] if values else "auto"
    try:
        selected = select_backend(target, backend, linked=linked)
    except ValueError as exc:
        parser.error(str(exc))
    return selected if linked else backend


def add_workers(parser) -> None:
    parser.add_argument("--workers", action="append", metavar="N",
                        help="use up to N threads for independent loops (1..64, default: 1, WASI runs serially)")


def parse_workers(parser, raw: list[str]) -> int:
    if len(raw) != 1:
        parser.error("specify --workers only once")
    digits = raw[0].lstrip("0")
    if not (digits.isascii() and digits.isdecimal() and len(digits) <= 2 and int(digits) <= 64):
        parser.error("--workers expects an ASCII decimal integer in 1..64")
    return int(digits)


def add_link(parser) -> None:
    parser.add_argument("--link", action="append", metavar="PATH", default=[],
                        help="link a local .c, .o, .obj, .a or .lib file in order (repeatable)")


def parse_links(parser, values: list[str]) -> tuple[Path, ...]:
    # Resolve once, after -C and before workspace selection changes directories.
    inputs = []
    for value in values:
        if (value.startswith(("-", "@", "//", "\\\\")) or "://" in value
                or os.path.splitext(value)[1] not in {".c", ".o", ".obj", ".a", ".lib"}):
            parser.error(f"--link expects a local .c, .o, .obj, .a or .lib file: {value!r}")
        inputs.append(canonical(regular_file(Path(value))))
    return tuple(inputs)


def list_targets() -> None:
    for name, spec in TARGETS.items():
        supported = ",".join(b for b, backend in BACKENDS.items() if name in backend)
        aliases = aliases_for(name, spec)
        extra = f"  ({', '.join(aliases)})" if aliases else ""
        default = " (host)" if name == HOST else ""
        print(f"{name:22} {spec.abi:22} {supported:15} auto={select_backend(name)}{default}{extra}")


def artifact_name(name: str, target: str | None, backend: str = "auto", *, linked: bool = False) -> str:
    selected = select_backend(target, backend, linked=linked)
    if target is None:
        return name + EMISSIONS[selected].extension
    if target != HOST:
        name += "." + target
    # An externally assembled image must not replace a cached direct executable.
    if selected != select_backend(target) or (linked and selected == "native"):
        name += "." + ("c-bin" if selected == "c" else selected)
    return name + TARGETS[target].suffix


def output_plan(target: str | None, backend: str, *, linked: bool = False) -> Backend:
    selected = select_backend(target, backend, linked=linked)
    if linked and selected == "native":
        return ASSEMBLY[target]
    return EMISSIONS[selected] if target is None else BACKENDS[selected][target]


@contextmanager
def target_output(path: Path, target: str | None, backend: str = "auto", inputs: tuple[Path, ...] = ()):
    """Link only once the frontend and any requested proof have succeeded."""
    plan = output_plan(target, backend, linked=bool(inputs))
    mode = [plan.emit] if plan.emit else []
    if target is None or plan.link is None:
        yield mode, path
        return
    with plan.link_input(path, target, inputs) as source:
        yield mode, source
