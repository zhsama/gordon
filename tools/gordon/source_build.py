"""Host-specific steps for building the compiler from the GNU C seed."""

import filecmp
import os
from pathlib import Path
import shutil
import subprocess
import sys

from .binary import check_format
from .targets import DIRECT, HOST, NATIVE, TARGETS, WASI, compiler_driver


def seed_driver() -> tuple[list[str], bool]:
    """Honor an explicit build compiler, then the CLI's offline host driver rules."""
    if HOST not in DIRECT or HOST == WASI:
        raise ValueError(f"no source bootstrap for {HOST}")
    if "CC" in os.environ:
        driver, local = [os.environ["CC"]], True
    else:
        driver, local = compiler_driver(HOST, "c")
    executable = shutil.which(driver[0])
    if not executable:
        raise ValueError(f"cannot find seed C compiler {driver[0]!r}")
    # Compiler subprocesses may run from a different working directory.
    driver[0] = os.path.abspath(executable)
    if local and HOST == "i686-linux":
        driver += ["-msse2", "-mfpmath=sse"]
    return driver, local


def live_x86() -> bool:
    return HOST == NATIVE and all(shutil.which(name) for name in ("as", "ld", "objcopy", "nm", "readelf"))


def _launcher(root: Path, driver: list[str], local: bool, output: Path) -> None:
    source = root / "bootstrap"
    if HOST == NATIVE:
        flags = ["-std=c11", "-Wall", "-Wextra", "-Os", "-ffreestanding", "-fno-stack-protector"]
        link = ["-s", "-nostdlib", "-static"]
        if local:
            subprocess.run([*driver, *flags, *link, "-Wl,-z,noseparate-code",
                            source / "launcher.c", "-o", output], check=True)
        else:
            # Zig omits its bundled Linux headers when compiling with -nostdlib.
            obj = output.with_suffix(".o")
            subprocess.run([*driver, *flags, "-c", source / "launcher.c", "-o", obj], check=True)
            subprocess.run([*driver, *link, obj, "-o", output], check=True)
    elif HOST.endswith("-windows"):
        flags = ["-Wl,--no-insert-timestamp"] if local else []
        subprocess.run([*driver, "-std=c11", "-Os", "-s", *flags, source / "windows.c",
                        "-o", output], check=True)
    else:
        shutil.copyfile(source / "portable.py", output)
        output.chmod(0o755)


def build_from_seed(root: Path, modules, *, frozen_x86: bool) -> tuple[Path, Path]:
    driver, local = seed_driver()
    build = root / "build"
    suffix = TARGETS[HOST].suffix
    runtime = Path("build/runtime.gd")
    mode = [] if not frozen_x86 and live_x86() else ["--frozen-x86"]
    subprocess.run([sys.executable, "runtime/embed.py", runtime, *mode], cwd=root, check=True)

    # Relative paths keep the Windows command line below CreateProcessW's limit.
    sources = [*sorted(path.relative_to(root) for path in modules), runtime]
    c = build / "seed.c"
    stages = [build / f"stage{n}{suffix}" for n in range(4)]
    with c.open("wb") as stream:
        subprocess.run([sys.executable, "bootstrap/seed.py", *sources], cwd=root, stdout=stream, check=True)
    libraries = ["-lm"]
    if HOST.endswith("-windows"):
        libraries.append("-lshell32")
    subprocess.run([*driver, "-std=gnu11", "-O1", "-ffp-contract=off", "-fno-fast-math",
                    "-I", root / "bootstrap", c, "-o", stages[0], *libraries], check=True)
    flag = DIRECT[HOST].emit
    for i in (1, 2, 3):
        subprocess.run([stages[i - 1], *([flag] if flag else []), *sources, "-o", stages[i]],
                       cwd=root, check=True)
        check_format(stages[i], HOST)
        if i >= 2 and not filecmp.cmp(stages[1], stages[i], shallow=False):
            raise ValueError(f"bootstrap mismatch: stage1 differs from stage{i}")
    launcher = build / ("gordon" + suffix)
    _launcher(root, driver, local, launcher)
    return stages[3], launcher
