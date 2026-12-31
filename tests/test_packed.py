"""Check combined byte accesses against the public, byte-at-a-time semantics."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from tools.check_targets import direct_linux
from tools.gordan.targets import DIRECT, NATIVE


ROOT = Path(__file__).resolve().parents[1]
CC = Path(os.environ.get("GORDANC", ROOT / "bin/gordanc")).resolve()


def field(width, order):
    lanes = list(range(width))
    if order == "big":
        lanes.reverse()
    # Visit alternating addresses first, so the matcher cannot assume source order.
    indices = list(range(0, width, 2)) + list(range(1, width, 2))
    read = " | ".join(f"(u64(src[{i}+at]) << {8 * lanes[i]}u64)" for i in indices)
    write = "".join(f"dst[at+{i}] = i64(x >> {8 * lanes[i]}u64) & 255;\n" for i in indices)
    return f"""
        fn part_{width}_{order}(src:str, dst:buf, at:i64, x:u64) {{
            println({read});
            {write}
            print(text(dst,len(dst)));
        }}
    """


class PackedWords(unittest.TestCase):
    def setUp(self):
        work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = work / "packed.gd"
        self.binary = work / "packed"

    def compile(self, source, *flags):
        self.path.write_text(source)
        result = subprocess.run([CC, self.path, "--stats", *flags, "-o", self.binary],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        stats = dict(item.split("=") for item in result.stderr.split())
        return tuple(int(stats[key]) for key in ("packed_reads", "packed_writes"))

    def check_result(self, data, expected, *args, runner=(), trap=False):
        run = subprocess.run([*runner, self.binary, *map(str, args)], input=data,
                             capture_output=True, timeout=10)
        self.assertEqual((run.returncode, run.stdout, run.stderr),
                         (101 if trap else 0, expected,
                          b"runtime error: index out of bounds\n" if trap else b""))

    def test_endian_fields_at_unaligned_offsets(self):
        fields = [(w, endian) for w in (2, 4, 8) for endian in ("big", "little")]
        defs = "".join(field(*pair) for pair in fields)
        calls = "".join(f"part_{w}_{order}(s, dst, at, 0x81ff0023ab803494u64);"
                        for w, order in fields)
        code = defs + """
            fn main() {
                let s=read_stdin();
                let at=parse_int(arg(1));
                let dst=buf(len(s));
                for i in 0..len(s) { dst[i]=s[i]; }
        """ + calls + "}"
        runners = {cpu + "-linux": run for cpu, _, run in direct_linux()}
        for cpu in ("x86_64", "aarch64"):
            for os_name in ("linux", "macos", "windows"):
                target = cpu + "-" + os_name
                emit = DIRECT[target].emit
                for scalar in (False, True):
                    with self.subTest(target=target, scalar=scalar):
                        flags = [emit] if emit else []
                        if scalar:
                            flags.append("--scalar")
                        self.assertEqual(self.compile(code, *flags), (0, 0) if scalar else (6, 6))
                        if target != NATIVE and not runners.get(target):
                            continue
                        for start in (0, 1, 3, 7, 4093):
                            data = b"@" * start + bytes.fromhex("f0bbaa00881122ff")
                            dst = bytearray(data)
                            expected = bytearray()
                            for width, order in fields:
                                sl = slice(start, start + width)
                                word = int.from_bytes(data[sl], order)
                                expected.extend(f"{word}\n".encode())
                                value = 0x81ff0023ab803494 & ((1 << (8 * width)) - 1)
                                dst[sl] = value.to_bytes(width, order)
                                expected.extend(dst)
                            self.check_result(data, expected, start, runner=runners.get(target, ()))

    def test_check_both_endpoints_including_wrapped_addresses(self):
        code = """
            fn main() {
                let b=buf(4);
                let i=parse_int(arg(1));
                let x=-2147483647;
                print("start");
                if arg(2)=="write" {
                    b[i-1]=x; b[i]=x>>8; b[i+1]=x>>16; b[i+2]=x>>24;
                }
                println(b[i-1] | (b[i]<<8) | ((b[i+1] | (b[i+2]<<8))<<16));
            }
        """
        for flags in ((), ("--scalar",), ("--debug",)):
            self.assertEqual(self.compile(code, *flags),
                             (0, 0) if "--scalar" in flags else (1, int(not flags)))
            for action in ("read", "write"):
                self.check_result(b"", b"start0\n" if action == "read" else b"start2147483649\n",
                                  1, action)
                for i in (-(1 << 63), -2, 0, 2, (1 << 63) - 1):
                    self.check_result(b"", b"start", i, action, trap=True)

    def test_effects_incomplete_fields_and_aliases(self):
        code = """
            var cursor:i64=0;
            fn next()->i64 { cursor=cursor+1; return cursor; }
            fn mix(a:buf, b:buf, i:i64, j:i64, x:i64) {
                a[i]=x; a[i+1]=x>>8; a[i+2]=x>>16;
                a[i+3]=x>>25;
                println(a[i] | (b[i+1]<<8));
                println(a[i] | (a[j+1]<<8));
                println(a[i] | (a[i+1]<<9));
                println(a[i] | (a[i+1]<<64));
                println(a[i] | (a[i+2]<<8));
                println(a[next()] | (a[next()]<<8));
                a[i]=next(); a[i+1]=next()>>8;
                println(a[i]+cursor);
            }
            fn main() {
                let a=buf(4); let b=buf(4);
                b[1]=7;
                mix(a,b,0,1,0x44332211);
                print(text(a,4));
            }
        """
        values = (0x711, 0x3311, 0x4411, 0x33, 0x3311, 0x3322, 7)
        expected = b"".join(f"{v}\n".encode() for v in values) + b"\x03\x00\x33\x22"
        for flags in ((), ("--scalar",)):
            self.assertEqual(self.compile(code, *flags), (0, int(not flags)))
            self.check_result(b"", expected)

    def test_bit_packed_flags_still_use_their_logical_byte_values(self):
        source = """
            fn main() {
                let a=buf(400019);
                var i=1;
                while i<len(a) { a[i]=1; i=i+3; }
                println(a[63] | (a[64]<<8) | (a[65]<<16) | (a[66]<<24));
            }
        """
        for flags in ((), ("--scalar",)):
            self.assertEqual(self.compile(source, *flags), (0, 0))
            self.check_result(b"", b"256\n")


if __name__ == "__main__":
    unittest.main()
