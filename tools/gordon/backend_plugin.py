"""Run an explicitly selected code generator on a checked compilation unit."""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import tempfile

from .binary import check_format
from .project import file_hash, regular_file
from .targets import output_plan


def emit(plugin: Path, compiler: Path, flags: tuple[str, ...], sources: list[Path],
         dest: Path, target: str | None, backend: str) -> None:
    """Supply both views of the same parse, keeping the actual destination private."""
    plan = output_plan(target, backend)
    kind = plan.emit.removeprefix("--emit-") or "x86_64-elf"
    entry = flags[flags.index("--entry") + 1] if "--entry" in flags else "main"
    original = file_hash(plugin)
    with tempfile.TemporaryDirectory(prefix="gordon-codegen-") as work:
        folder = Path(work).resolve()
        tree = folder / "tree.json"
        base = folder / ("input" + plan.extension)
        output = folder / ("output" + plan.extension)
        mode = [plan.emit] if plan.emit else []
        with tree.open("xb") as stream:
            subprocess.run([compiler, *flags, "--emit-ir", *mode, "-o", base, *sources],
                           stdout=stream, check=True)
        mode_bits = regular_file(base).stat().st_mode & 0o777
        # This process is trusted like the host linker. No shell, package path
        # lookup or implicit activation in verification and replay.
        subprocess.run([plugin, "--gordon-backend-v1", target or "-", kind, entry,
                        tree, base, output], stdin=subprocess.DEVNULL, check=True)
        if file_hash(regular_file(plugin)) != original:
            raise ValueError("backend plugin changed during build, please retry")
        info = regular_file(output).stat()
        if info.st_nlink != 1 or not info.st_size:
            raise ValueError("expected a nonempty, independent backend plugin output")
        if plan.link is None and target is not None:
            check_format(output, target)
        shutil.copyfile(output, dest)
        if plan.link is None and target is not None:
            dest.chmod(mode_bits)
