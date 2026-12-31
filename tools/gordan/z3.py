"""Pinned Z3 wheels and a standalone load check for staged native libraries."""

from __future__ import annotations

import os
from pathlib import Path
import platform
import re
import sys

VERSION = "4.13.3"
# URL paths, compressed bytes and SHA-256 from https://pypi.org/pypi/z3-solver/4.13.3.0/json.
WHEELS = {
    "x86_64-linux": (
        "/packages/b6/f2/036f6501d3a2835cd4a17fd67364cd56337a5183e20b063d3d8a005f7288/"
        f"z3_solver-{VERSION}.0-py3-none-manylinux_2_17_x86_64.manylinux2014_x86_64.whl",
        28_124_043, "794843e4946ade1561e40a75ffc1163b45d36b493fd6cc269ad1d6a65bddb8e5",
    ),
    "aarch64-linux": (
        "/packages/1c/ff/51b34658ceca98978be0d0e5161bc239015188debc4e3895803a311608fd/"
        f"z3_solver-{VERSION}.0-py3-none-manylinux_2_34_aarch64.whl",
        26_208_542, "ab5057cb1f4680406a232d2c1d968daaf69fae10685baa0887b85ca8e938a5cf",
    ),
    "x86_64-windows": (
        "/packages/26/94/352fc6e18bd23056b57132bbe9d40facd5f70acebe23a6c49bfd89fa2bc0/"
        f"z3_solver-{VERSION}.0-py3-none-win_amd64.whl",
        15_606_445, "d55e4793fa48230af766c7f6f7f033198b2d9df150d89ec65b07fd7b87998897",
    ),
    "x86_64-macos": (
        "/packages/2f/c3/dde2e0ec7bd698bfa3d9b6d6eb5dcc4eb6434a5dc8430c2ac97eb413b1f4/"
        f"z3_solver-{VERSION}.0-py3-none-macosx_13_0_x86_64.whl",
        38_534_677, "7900fbd1917164c938a20bea7845f7b95fcb431d0ade474d408f979196bccb8f",
    ),
    "aarch64-macos": (
        "/packages/5b/3e/fbefba102a95621b2eb9030acbb74338ab6078d2fef587ba3dc2a705bc4b/"
        f"z3_solver-{VERSION}.0-py3-none-macosx_13_0_arm64.whl",
        35_854_175, "cae621cb47ebcf055f6a27285343d5c932f4c282b15c5d2840327e73e15a86a4",
    ),
}

# The wheels omit https://github.com/Z3Prover/z3/blob/z3-4.13.3/LICENSE.txt.
LICENSE = (
    b'Z3\n'
    b'Copyright (c) Microsoft Corporation\n'
    b'All rights reserved. \n'
    b'MIT License\n'
    b'\n'
    b'Permission is hereby granted, free of charge, to any person obtaining a copy of this '
    b'software and associated documentation files (the "Software"), to deal in the Software '
    b'without restriction, including without limitation the rights to use, copy, modify, merge, '
    b'publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons '
    b'to whom the Software is furnished to do so, subject to the following conditions:\n'
    b'\n'
    b'The above copyright notice and this permission notice shall be included in all copies or '
    b'substantial portions of the Software.\n'
    b'\n'
    b'THE SOFTWARE IS PROVIDED *AS IS*, WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, '
    b'INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR '
    b'PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE '
    b'FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR '
    b'OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER '
    b'DEALINGS IN THE SOFTWARE.'
)


def wheel(host: str) -> tuple[str, int, str]:
    # The library runs inside Python, independently of gordanc's target libc.
    if host not in WHEELS or sys.maxsize <= 2**32 or sys.byteorder != "little":
        raise ValueError(f"no compatible Z3 {VERSION} wheel for {host} and this Python")
    if host.endswith("-linux"):
        minor = 17 if host == "x86_64-linux" else 34
        try:
            libc = os.confstr("CS_GNU_LIBC_VERSION")
        except (AttributeError, OSError, ValueError):
            libc = None
        match = re.fullmatch(r"glibc (\d+)\.(\d+)", libc or "")
        if not match or tuple(map(int, match.groups())) < (2, minor):
            raise ValueError(f"Z3 {VERSION} for {host} requires glibc 2.{minor}+")
    if host.endswith("-macos"):
        major = platform.mac_ver()[0].partition(".")[0]
        if not major.isdecimal() or int(major) < 13:
            raise ValueError(f"Z3 {VERSION} for {host} requires macOS 13+")
    return WHEELS[host]


def libraries(host: str) -> tuple[str, ...]:
    if host.endswith("-windows"):
        # Keep the wheel's imported MSVC runtime DLLs beside libz3 for LoadLibraryEx.
        return "libz3.dll", "msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll"
    if host.endswith("-macos"):
        return ("libz3.dylib",)
    return ("libz3.so",)


def installed(root: Path, host: str) -> bool:
    for name in (*libraries(host), "LICENSE.txt"):
        path = root / name
        if path.is_symlink() or not path.is_file():
            return False
    return True


if __name__ == "__main__":
    # Windows locks a loaded DLL. Exit this process before publishing or cleaning up.
    import ctypes as C

    try:
        library = C.CDLL(sys.argv[1])
        version = library.Z3_get_version
        version.restype = None
        version.argtypes = [C.POINTER(C.c_uint)] * 4
        fields = [C.c_uint() for _ in range(4)]
        version(*(C.byref(field) for field in fields))
        print(".".join(str(field.value) for field in fields))
    except (OSError, AttributeError) as exc:
        sys.exit(str(exc))
