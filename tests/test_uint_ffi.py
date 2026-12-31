"""Keep all 64 bits across C imports, exported C functions and the Wasm JS host."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from gordon.targets import host_driver
from gordon.toolchain import find_zig


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/gordon"
NODE = shutil.which("node")

# The spans push the last u64 past the integer argument registers on all
# three architectures with a native assembly backend for C imports.
IMPORTS = """
    extern "C" fn probe(head: u64, s: str, n: i64, f: f64, b: buf, v: vec, tail: u64) -> u64;
    fn main() {
        let bytes = buf(1);
        let result_bits = probe(0x8000000000000001u64, "ab", -7, 0.5, bytes, vec(2), 0xffffffffffffffffu64);
        assert(result_bits == 0xfffffffffffffffeu64);
        assert(bytes[0] == 42);
    }
"""
PROBE = """
    #include "imports.h"
    uint64_t probe(uint64_t head, const char *s, int64_t size, int64_t n, double f,
                   uint8_t *b, int64_t nb, int64_t *v, int64_t nv, uint64_t tail) {
        if (head != UINT64_C(0x8000000000000001) || size != 2 || s[1] != 'b' ||
            n != -7 || f != 0.5 || nb != 1 || nv != 2 || v[1] || tail != UINT64_MAX) return 0;
        b[0] = 42;
        return tail - 1;
    }
"""
LIBRARY = """
    fn flip(x: u64, mask: i64) -> u64 requires mask <= 0; {
        return x ^ u64(mask);
    }
"""
CALLER = """
    #include "gordon.h"
    // Zig cc can predefine NDEBUG for optimized builds.
    #undef NDEBUG
    #include <assert.h>
    int main(void) {
        const char *(*flip)(uint64_t, int64_t, uint64_t *) = gordon_flip;
        uint64_t out = 17;
        assert(flip(UINT64_MAX, 1, &out) && out == 17);
        assert(flip(0, 0, NULL));
        assert(!flip(0, -1, &out) && out == UINT64_MAX);
        assert(!flip(UINT64_MAX, INT64_MIN, &out) && out == INT64_MAX);
        assert(!flip(UINT64_C(0x8000000000000001), 0, &out) && out == UINT64_C(0x8000000000000001));
        return 0;
    }
"""


class UintInterop(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="gordon uint ")))
        self.source = self.root / "main.gd"

    def invoke(self, *args, script=None):
        env = dict(os.environ)
        env.setdefault("GORDON_CC", "cc")
        result = subprocess.run(args, cwd=self.root, env=env, input=script, text=True,
                                capture_output=True, timeout=180)
        self.assertEqual(result.returncode, 0, (args, result.stdout, result.stderr))

    def test_import_register_and_stack_words(self):
        self.source.write_text(IMPORTS)
        (self.root / "host.c").write_text(PROBE)
        self.invoke(CLI, "build", "--emit-extern-header", self.source, "-o", "imports.h")
        for backend in ("c", "native", "llvm"):
            if backend == "llvm" and not (host_driver("llvm") or find_zig()):
                continue
            with self.subTest(backend=backend):
                self.invoke(CLI, "build", "--backend", backend, self.source, "--link", "host.c", "-o", backend)
                self.invoke(self.root / backend)

    def test_export_signature_and_result_commit(self):
        self.source.write_text(LIBRARY)
        self.invoke(CLI, "export", "--kind", "object", self.source, "--function", "flip", "-o", "lib")
        (self.root / "caller.c").write_text(CALLER)
        self.invoke("cc", "-std=c11", "-Werror", "-Ilib", "caller.c", "lib/gordon.o", "-lm", "-o", "caller")
        self.invoke(self.root / "caller")

    @unittest.skipUnless(NODE, "requires Node.js")
    def test_wasm_bigint_range_and_packed_words(self):
        params = ", ".join(f"x{i}: u64" for i in range(65))
        self.source.write_text(LIBRARY + f"fn packed({params}) -> u64 {{ return x0 ^ x64; }}")
        self.invoke(CLI, "export", "--kind", "wasm", self.source, "--function", "flip",
                    "--function", "packed", "-o", "web")
        self.invoke(NODE, "--input-type=module", script="""
            import assert from 'node:assert/strict';
            import { readFileSync } from 'node:fs';
            import { instantiate } from './web/gordon.mjs';
            const { functions: f } = await instantiate(readFileSync('web/gordon.wasm'));
            const high = 1n << 63n, max = (1n << 64n) - 1n;
            for (const n of [0n, (1n << 53n) + 1n, high, max]) {
                assert.equal(f.flip(n, 0n), n);
                assert.equal(f.flip(n, -1n), max - n);
            }
            assert.throws(() => f.flip(42, 0n), TypeError);
            assert.throws(() => f.flip(-1n, 0n), RangeError);
            assert.throws(() => f.flip(max + 1n, 0n), RangeError);
            assert.throws(() => f.flip(0n, high), RangeError);
            const args = Array(65).fill(0n);
            args[0] = 1n;
            args[64] = high;
            assert.equal(f.packed(...args), high + 1n);
            args[64] = -1n;
            assert.throws(() => f.packed(...args), RangeError);
        """)
