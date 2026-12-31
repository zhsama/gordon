"""Build an extractable Linux runtime with Zig's target headers and no libc."""

from pathlib import Path
import subprocess
import sys
import tempfile


SOURCE = Path(__file__).resolve().parent
# ELF e_machine, e_flags and the compiler's runtime constant prefix.
ARCHES = {
    "aarch64": (183, 0, "A64"),
    "riscv64": (243, 5, "RV64"),
    "loongarch64": (258, 0x43, "LA64"),
    "powerpc64le": (21, 2, "PPC64"),
    "s390x": (22, 0, "S390X"),
    "i686": (3, 0, "X32"),
    "armv7": (40, 0x05000400, "A32"),
    "riscv32": (243, 5, "RV32"),
}
ELF32 = ("i686", "armv7", "riscv32")


def build(zig, arch: str, output) -> None:
    if arch not in ARCHES:
        raise ValueError(f"unsupported direct runtime architecture: {arch}")
    target = ["-target", f"{arch}-linux-musl"]
    options = []
    if arch == "i686":
        target = ["-target", "x86-linux-musl", "-mcpu=pentium4"]
        options = ["-mfpmath=sse", "-fomit-frame-pointer"]
    elif arch == "armv7":
        target = ["-target", "arm-linux-musleabihf", "-mcpu=baseline-neon-d32"]
        options = ["-marm"]
    elif arch == "riscv32":
        target.append("-mcpu=baseline+zifencei")
    elif arch == "loongarch64":
        # Zig's default enables LSX and unaligned accesses. LP64D requires neither.
        target.append("-mcpu=generic_la64+f+d")
    elif arch == "powerpc64le":
        target.append("-mcpu=pwr8")
    elif arch == "s390x":
        target.append("-mcpu=z10")
    with tempfile.TemporaryDirectory() as temp:
        obj = Path(temp) / "direct.o"
        # -nostdlib also hides Zig's Linux headers, so use it only when linking.
        subprocess.run([zig, "cc", *target, *options, "-std=c11", "-Oz", "-ffreestanding", "-fPIC",
                        "-fno-stack-protector", "-fno-unwind-tables",
                        "-fno-asynchronous-unwind-tables", "-fno-jump-tables",
                        "-c", SOURCE / "direct.c", "-o", obj], check=True)
        if arch in ELF32:
            # Link only the live PIC compiler-rt helpers for 64-bit arithmetic.
            subprocess.run([zig, "build-exe", *target, "-O", "ReleaseSmall", "-static",
                            "-fPIC", "-fcompiler-rt", "-fno-strip", "-T", SOURCE / "direct.ld",
                            obj, f"-femit-bin={output}"], check=True)
        else:
            subprocess.run([zig, "cc", *target, "-static", "-nostdlib", "-Wl,--build-id=none",
                            "-T", SOURCE / "direct.ld", obj, "-o", output], check=True)


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit("usage: python3 runtime/direct.py ZIG {" + "|".join(ARCHES) + "} OUTPUT.elf")
    build(*sys.argv[1:])
