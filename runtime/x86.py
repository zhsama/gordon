"""Rebuild or verify the Linux x86-64 runtime snapshot with GNU binutils."""

import argparse
from bisect import bisect_right
from dataclasses import dataclass
import hashlib
from itertools import pairwise
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile


HERE = Path(__file__).resolve().parent
SNAPSHOT = HERE / "x86.json"
ASSEMBLY = ("runtime.s", "arena.s", "snapshots.s", "strings.s", "io.s", "streams.s",
            "scan.s", "crypto.s", "base64.s", "json_simd.s", "strides.s",
            "partition.s", "array_loops.s", "madd.s", "rows.s", "flag_queue.s",
            "flags.s", "parallel.s", "sort.s", "heap.s", "hashmap.s")
SOURCES = (*ASSEMBLY, "x86.py")


def source_digest() -> str:
    digest = hashlib.sha256()
    for name in SOURCES:
        digest.update(name.encode("ascii") + b"\0")
        digest.update(hashlib.sha256((HERE / name).read_bytes()).digest())
    return digest.hexdigest()


def image_size(image: bytes) -> int:
    if not 0 < len(image) < 65536:
        raise ValueError("runtime image must be nonempty and smaller than 64 KiB")
    return len(image)


def rel32_target(image: bytes, site: int) -> int:
    # Every inter-section transfer or RIP-relative LEA ends with its rel32.
    if not 0 <= site <= len(image) - 4:
        raise ValueError(f"relocation outside the runtime image at {site}")
    displacement, = struct.unpack_from("<i", image, site)
    target = site + 4 + displacement
    if not 0 <= target < len(image):
        raise ValueError(f"reference outside the runtime image at {site}")
    return target


def relocations(image: bytes, listing: str) -> bytes:
    image_size(image)
    links = bytearray()
    for line in listing.splitlines():
        fields = line.split()
        if len(fields) < 3 or not fields[2].startswith("R_"):
            continue
        if fields[2] not in {"R_X86_64_PC32", "R_X86_64_PLT32"}:
            raise ValueError(f"runtime uses unsupported relocation: {line}")
        site = int(fields[0], 16)
        links.extend(struct.pack("<HH", site, rel32_target(image, site)))
    if not links:
        raise ValueError("missing runtime relocations")
    return bytes(links)


@dataclass(frozen=True)
class Runtime:
    image: bytes
    parts: list[int]
    symbols: dict[str, int]
    edges: bytes

    def __post_init__(self):
        size = image_size(self.image)
        if (not self.parts or self.parts[0] != 0 or self.parts[-1] != size
                or any(type(p) is not int for p in self.parts)
                or any(a >= b for a, b in pairwise(self.parts))):
            raise ValueError("invalid runtime section boundaries")
        if (self.symbols.get("rt_alloc") != 0
                or any(not re.fullmatch(r"rt_[a-z0-9_]+", name)
                       or type(pc) is not int or not 0 <= pc < size
                       for name, pc in self.symbols.items())):
            raise ValueError("missing or invalid runtime entry points")
        if not self.edges or len(self.edges) % 4:
            raise ValueError("invalid runtime relocation table")
        end = 0
        for site, target in struct.iter_unpack("<HH", self.edges):
            if (site < end or rel32_target(self.image, site) != target
                    or site + 4 > self.parts[bisect_right(self.parts, site)]):
                raise ValueError(f"invalid runtime relocation at {site}")
            end = site + 4

    def constants(self, literal) -> list[str]:
        # JSON keys are sorted by name. Emit constants in nm -n address order.
        entries = sorted((pc, name) for name, pc in self.symbols.items())
        lines = [f"const {name.upper()}: i64 = {pc};" for pc, name in entries]
        lines.append(literal("RT_PARTS", struct.pack(f"<{len(self.parts)}H", *self.parts)))
        lines.append(literal("RT_EDGES", self.edges))
        return lines


def build() -> Runtime:
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        obj, elf, blob = work / "runtime.o", work / "runtime.elf", work / "runtime.bin"
        deps = work / "runtime.d"
        # Resolve includes in the runtime directory, independent of the caller's cwd.
        subprocess.run(["as", "--64", "--MD", deps, "-o", obj, "runtime.s"], cwd=HERE, check=True)
        inputs = deps.read_text(encoding="utf-8").rpartition(":")[2].replace("\\\n", " ").split()
        if set(inputs) != set(ASSEMBLY):
            raise ValueError("runtime assembly dependencies differ from ASSEMBLY in runtime/x86.py")
        subprocess.run(["ld", "-m", "elf_x86_64", "--build-id=none", "--emit-relocs", "-Ttext=0",
                        "-e", "rt_alloc", "-o", elf, obj], check=True)
        subprocess.run(["objcopy", "-O", "binary", "-j", ".text", elf, blob], check=True)
        env = dict(os.environ, LC_ALL="C")
        names = subprocess.check_output(["nm", "-n", "--defined-only", elf], env=env, encoding="ascii")
        listing = subprocess.check_output(["readelf", "-rW", elf], env=env, encoding="ascii")
        image = blob.read_bytes()

    parts, symbols = [], {}
    for line in names.splitlines():
        address, kind, name = line.split()
        if name.startswith("__part_"):
            parts.append(int(address, 16))
        if name.startswith("rt_"):
            if kind != "T" or name in symbols:
                raise ValueError(f"invalid runtime symbol: {name}")
            symbols[name] = int(address, 16)
    return Runtime(image, [*parts, len(image)], symbols, relocations(image, listing))


def payload_digest(data: dict) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode("ascii")).hexdigest()


def frozen() -> Runtime:
    data = json.loads(SNAPSHOT.read_text(encoding="ascii"))
    if data.pop("source_sha256", None) != source_digest():
        raise ValueError("stale x86-64 runtime, run python3 runtime/x86.py --update")
    digest = data.pop("payload_sha256", None)
    if digest != payload_digest(data):
        raise ValueError("corrupt x86-64 runtime, check runtime/x86.json")
    return Runtime(bytes.fromhex("".join(data["image"])), data["parts"], data["symbols"],
                   bytes.fromhex("".join(data["edges"])))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true", help="compare against the checked-in runtime")
    action.add_argument("--update", action="store_true", help="replace the runtime snapshot")
    args = parser.parse_args()
    source_sha256 = source_digest()
    runtime = build()
    data = {"parts": runtime.parts, "symbols": runtime.symbols}
    for name, raw in (("image", runtime.image), ("edges", runtime.edges)):
        data[name] = [raw[i:i + 32].hex() for i in range(0, len(raw), 32)]
    data["payload_sha256"] = payload_digest(data)
    data["source_sha256"] = source_sha256
    encoded = (json.dumps(data, indent=2, sort_keys=True) + "\n").encode("ascii")
    if args.update:
        SNAPSHOT.write_bytes(encoded)
    elif encoded != SNAPSHOT.read_bytes():
        sys.exit("the rebuilt x86-64 runtime differs from x86.json")
    print(hashlib.sha256(encoded).hexdigest(), " x86.json")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"x86.py: {error}")
