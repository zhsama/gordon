#!/usr/bin/env python3
"""Package portable Gordan hosts in build/ after running ./build.py.

Use direct compiler output wherever the host has a standalone encoder.
Other hosts and the Windows launcher need Zig on PATH or GORDAN_ZIG.
The installed CLI needs Python 3.11+ (GORDAN_PYTHON on Windows). Direct builds
need no external driver. Verification optionally uses Z3.
"""

import argparse
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

if __name__ == "__main__":
    if sys.version_info < (3, 11):
        sys.exit("error: Gordan requires Python 3.11+")
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import build
from gordan import __version__, targets
from gordan.binary import check_format

# Resolve one portable ABI per host. In particular, the x86-64 Linux
# package uses the explicit musl target, distinct from the native bootstrap.
HOSTS = tuple("x86_64-linux-musl" if host == targets.NATIVE else host
              for host in targets.DIRECT if host != targets.WASI)



def distribute(hosts):
    required = (build.BIN / "gordan", build.BIN / "gordanc", build.BUILD / "runtime.gd")
    if not all(path.is_file() for path in required):
        raise SystemExit("run ./build.py before packaging portable hosts")
    with tempfile.TemporaryDirectory(dir=build.BUILD) as directory:
        work = Path(directory)
        root = work / "release"
        build.copy_release(root)
        # Compile the same manifest snapshot that goes into every archive.
        modules = [*sorted(p.relative_to(root) for p in (root / "compiler").glob("*.gd")), "build/runtime.gd"]
        seed = (root / "bin/gordanc").rename(work / "seed")
        source = work / "gordanc.c"
        (root / "bin/gordan").unlink()

        for target in hosts:
            suffix = targets.TARGETS[target].suffix
            windows = suffix == ".exe"
            compiler = root / "bin" / ("gordanc" + suffix)
            launcher = root / "bin" / ("gordan" + suffix)
            if target in targets.DIRECT:
                subprocess.run([seed, targets.DIRECT[target].emit, *modules, "-o", compiler], cwd=root, check=True)
                check_format(compiler, target)
            else:
                if not source.exists():
                    subprocess.run([seed, "--emit-c", *modules, "-o", source], cwd=root, check=True)
                targets.build_c(source, compiler, target)
            if windows:
                targets.build_c(root / "bootstrap/windows.c", launcher, target)
            else:
                shutil.copyfile(root / "bootstrap/portable.py", launcher)
            compiler.chmod(0o755)
            launcher.chmod(0o755)

            release = f"gordan-{__version__}-{target}"
            output = work / (release + (".zip" if windows else ".tar.gz"))
            files = (path for path in root.rglob("*") if path.is_file())
            build.write_archive(root, files, output, release)
            checksum = f"{build.fingerprint(output)}  {output.name}\n"
            digest = work / (output.name + ".sha256")
            digest.write_text(checksum, encoding="ascii")
            output.replace(build.BUILD / output.name)
            digest.replace(build.BUILD / digest.name)
            print(checksum, end="", flush=True)
            compiler.unlink()
            launcher.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    select = parser.add_mutually_exclusive_group(required=True)
    select.add_argument("--target", choices=HOSTS, help="package one portable host")
    select.add_argument("--all", action="store_true", help="package all portable hosts")
    args = parser.parse_args()
    distribute(HOSTS if args.all else [args.target])


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"distribute: {exc}")
