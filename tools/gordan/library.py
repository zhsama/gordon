"""Build a C ABI object or shared library in a private export directory."""

from pathlib import Path
import subprocess

from .binary import check_android_library, is_android
from .project import regular_file
from .targets import ANDROID_LINK_FLAGS, C_FLAGS, WASI, compiler_driver


def build_library(source: Path, directory: Path, target: str, kind: str) -> Path:
    """Return the main artifact. Windows DLLs also produce gordan.lib."""
    if target == WASI:
        raise ValueError("WASI Preview 1 lacks setjmp/longjmp required by Gordan exports")
    if kind not in ("object", "shared"):
        raise ValueError(f"unsupported library kind {kind!r}")

    shared = kind == "shared"
    driver, local = compiler_driver(target, "c", shared=shared)
    windows = target.endswith("-windows")
    flags = list(C_FLAGS)
    if not windows:
        flags.append("-fPIC")
    if not shared:
        output = directory / "gordan.o"
        flags.extend(("-c", "-g0"))
    else:
        flags.append("-s")
        if windows:
            output = directory / "gordan.dll"
            # Pass the path separately so commas in the directory survive driver parsing.
            flags.extend(("-shared", "-DGORDAN_SHARED", "-Xlinker", "--out-implib",
                          "-Xlinker", str(output.absolute().with_suffix(".lib"))))
            if local:
                flags.append("-Wl,--no-insert-timestamp")
        elif target.endswith("-macos"):
            output = directory / "gordan.dylib"
            flags.extend(("-dynamiclib", "-Wl,-install_name,@rpath/gordan.dylib"))
        else:
            output = directory / "gordan.so"
            flags.extend(("-shared", "-Wl,-soname,gordan.so"))
            if is_android(target):
                flags.extend(ANDROID_LINK_FLAGS)

    libraries = ["-lm"] if shared else []
    subprocess.run([*driver, *flags, source.absolute(), *libraries, "-o", output.absolute()], check=True)
    if shared and windows:
        regular_file(output.with_suffix(".lib"))
    regular_file(output)
    if is_android(target):
        check_android_library(output, target, kind)
    return output
