"""Exercise standalone Wasm exports through the raw ABI and the shipped JS module."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/gordon"
COMPILER = Path(os.environ.get("GORDONC", ROOT / "bin/gordonc")).resolve()
NODE = shutil.which("node")

EXCHANGE = """
    fn data::exchange(values: vec, x: i64) -> i64
        requires len(values) == 1;
        ghost requires x >= 0;
        modifies values;
        ensures result == old(values)[0] && values[0] == x;
    {
        let before = values[0];
        values[0] = x;
        return before;
    }
    fn positive(x: i64) -> i64 requires x > 0; ghost ensures result == x; { return x; }
    fn unused() { println("not reachable"); }
"""


class WebExports(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="gordon web ")))
        self.source = self.root / "functions.gd"
        self.out = self.root / "pkg"

    def export(self, *names, options=(), status=0):
        args = [CLI, "export", "--kind", "wasm", self.source, "-o", self.out, *options]
        for name in names:
            args.extend(("--function", name))
        env = dict(os.environ, GORDON_ZIG="missing", GORDON_CC="missing")
        result = subprocess.run(args, cwd=self.root, env=env, stdin=subprocess.DEVNULL,
                                text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        if status:
            self.assertFalse(self.out.exists())
            return result.stderr
        return result.stdout

    def caller(self, script):
        # The JS loader must work with the embedded interface alone.
        (self.out / "gordon.json").rename(self.root / "reference.json")
        program = """
            import assert from 'node:assert/strict';
            import {readFileSync} from 'node:fs';
            import {instantiate} from './gordon.mjs';
            const bytes = readFileSync('gordon.wasm');
        """ + script
        result = subprocess.run([NODE, "--input-type=module"], input=program, cwd=self.out,
                                text=True, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_compiler_describes_writes_and_ghost_assumptions_without_toolchain(self):
        self.source.write_text(EXCHANGE)
        subprocess.run([COMPILER, "--emit-wasm-lib", "--header", "gordon.json",
                        "--export", "data::exchange", "--export", "positive",
                        "-o", "gordon.wasm", self.source], cwd=self.root, env={"PATH": ""},
                       check=True, timeout=15)
        interface = json.loads((self.root / "gordon.json").read_bytes())
        self.assertEqual(interface["version"], 1)
        functions = {entry["name"]: entry for entry in interface["functions"]}
        exchange = functions["data::exchange"]
        self.assertEqual(exchange["symbol"], "gordon_data_exchange")
        self.assertEqual(exchange["parameters"], [
            {"name": "values", "type": "vec", "mutable": True},
            {"name": "x", "type": "i64", "mutable": False},
        ])
        self.assertEqual(exchange["result"], "i64")
        self.assertTrue(exchange["staticRequires"])
        self.assertFalse(functions["positive"]["staticRequires"])

    def test_target_host_calls_and_failed_proofs_prevent_publication(self):
        self.source.write_text("""
            fn ok(x: i64) -> i64 ensures result == x; { return x; }
            fn read() -> i64 { return len(read_stdin()); }
            fn indirect() -> i64 { return read(); }
            fn bad(x: i64) -> i64 ghost ensures result > x; { return x; }
        """)
        self.assertIn("--target", self.export("ok", options=("--target", "x86_64-linux"), status=2))
        self.assertIn("read_stdin", self.export("ok", "indirect", status=1))
        self.assertIn("counterexample", self.export("ok", "bad", options=("--verify",), status=1))
        self.assertIn("verified ok", self.export("ok", options=("--verify",)))
        self.assertEqual({p.name for p in self.out.iterdir()}, {"gordon.json", "gordon.mjs", "gordon.wasm"})

    @unittest.skipUnless(NODE, "requires Node.js")
    def test_verified_module_needs_no_imports_and_keeps_runtime_preconditions(self):
        self.source.write_text(EXCHANGE)
        self.export("data::exchange", "positive", options=("--verify",))
        self.caller("""
            const mod = new WebAssembly.Module(bytes);
            assert.deepEqual(WebAssembly.Module.imports(mod), []);
            const sections = WebAssembly.Module.customSections(mod, 'gordon.interface');
            assert.equal(sections.length, 1);
            assert.deepEqual(Buffer.from(sections[0]), readFileSync('../reference.json'));
            const raw = new WebAssembly.Instance(mod).exports;
            assert.deepEqual(Object.keys(raw).sort(), [
                'gd_array', 'gd_error', 'gd_reset', 'gordon_data_exchange', 'gordon_positive', 'memory'
            ]);
            assert.ok(raw.memory instanceof WebAssembly.Memory);
            const a = raw.gd_array(1n, 8n);
            assert.equal(raw.gordon_data_exchange(a, 42n), 0n);
            assert.equal(raw.gordon_data_exchange(a, 13n), 42n);
            assert.equal(raw.gd_error(), 0n);
            assert.equal(raw.gd_reset(0n), undefined);

            const {functions: f} = await instantiate(mod);
            const exchange = f['data::exchange'];
            assert.throws(() => f.positive(1), TypeError);
            assert.throws(() => f.positive(1n << 63n), RangeError);
            assert.throws(() => exchange(new BigUint64Array(1), 1n), TypeError);
            assert.throws(() => exchange(new BigInt64Array(2), 1n), /precondition failed/);
            const values = BigInt64Array.of(9223372036854775807n);
            assert.equal(exchange(values, -9223372036854775808n), 9223372036854775807n);
            assert.equal(values[0], -9223372036854775808n);
        """)

    @unittest.skipUnless(NODE, "requires Node.js")
    def test_aliases_are_copied_independently_and_only_success_commits(self):
        self.source.write_text("""
            fn scratch(a: vec32) -> i64 { a[0] = a[0] + 1; return a[0]; }
            fn update(head: vec32, dst: vec32, src: vec32, x: i64) -> i64
                modifies dst, head;
                ensures head[0] == old(head)[0] + 1;
                ensures dst[len(dst)-1] == ((old(dst)[len(dst)-1] + 1) & 0xffffffff);
            {
                let i = len(dst)-1;
                head[0] = head[0] + 1;
                head[1] = 99;
                dst[0] = dst[0] + 1;
                dst[i] = x;
                return src[i];
            }
        """)
        self.export("update", "scratch")
        self.caller("""
            const {functions: f} = await instantiate(bytes);
            // Both the later arguments and the old(dst) snapshot force memory growth.
            const storage = new Uint32Array(65539);
            storage.set([0xfffffffe, 17], storage.length - 2);
            const head = storage.subarray(0, 2);
            const a = storage.subarray(1, -1);
            assert.equal(f.scratch(a), 1n);
            assert.equal(a[0], 0);
            for (let i = 0; i < 3; ++i) {
                assert.throws(() => f.update(head, a, a, 0n), /postcondition failed/);
                assert.deepEqual([...head], [0, 0]);
                assert.equal(a.at(-1), 0xfffffffe);
            }
            assert.equal(f.update(head, a, a, -1n), 0xfffffffen);
            assert.deepEqual([...head], [1, 1]);
            assert.deepEqual([...storage.slice(-2)], [0xffffffff, 17]);
            assert.equal(f.update(head, a, a, 0x100000000n), 0xffffffffn);
            assert.deepEqual([...head], [2, 2]);
            assert.equal(a.at(-1), 0);
        """)

    @unittest.skipUnless(NODE, "requires Node.js")
    def test_js_strings_raw_bytes_and_float_bits(self):
        self.source.write_text("""
            fn copy(s: str, dst: buf) requires len(s) == len(dst); modifies dst; {
                for i in 0..len(s) { dst[i] = s[i]; }
            }
            fn replace(a: vecf, x: f64, write: bool) -> f64 modifies a; {
                let value = a[0];
                if write { a[0] = x; }
                return value;
            }
            fn negative(x: f64) -> bool { return x < 0.0; }
        """)
        self.export("copy", "replace", "negative")
        self.caller(r"""
            const {functions: f} = await instantiate(bytes);
            const data = new Uint8Array(4);
            assert.equal(f.copy('雪\0', data), undefined);
            assert.deepEqual([...data], [0xe9, 0x9b, 0xaa, 0]);
            const binary = Uint8Array.of(12, 0xff, 0, 1, 2, 34).subarray(1, 5);
            f.copy(binary, data);
            assert.deepEqual(data, binary);
            f.copy('', new Uint8Array());
            const floats = Float64Array.of(-0);
            assert.equal(f.replace(floats, -2.25, false), -0);
            assert.equal(f.replace(floats, -2.25, true), -0);
            assert.equal(f.negative(floats[0]), true);
            assert.equal(f.replace(floats, -0, true), -2.25);
            assert.equal(floats[0], -0);
        """)

    @unittest.skipUnless(NODE, "requires Node.js")
    def test_public_pack_boundary_excludes_hidden_recursion_measure(self):
        functions = []
        for count in (64, 65):
            params = ",".join(f"x{i}:i64" for i in range(count - 1))
            rotated = ",".join(f"x{(i + 1) % (count - 1)}" for i in range(count - 1))
            functions.append(f"""
                fn rotate{count}(n:i64,{params}) -> i64 decreases n; {{
                    if n == 0 {{ return x0*1000 + x{count - 2}; }}
                    return rotate{count}(n-1,{rotated});
                }}
            """)
        self.source.write_text("".join(functions))
        self.export("rotate64", "rotate65")
        self.caller("""
            const {functions: f} = await instantiate(bytes);
            const {functions} = JSON.parse(readFileSync('../reference.json', 'utf8'));
            for (const count of [64, 65]) {
                const name = 'rotate' + count;
                const args = Array.from({length: count - 1}, (_, i) => BigInt(i + 1));
                assert.equal(functions.find(fn => fn.name === name).packed, count > 64);
                assert.throws(() => f[name](-1n, ...args), /function decreases check failed/);
                assert.equal(f[name](0n, ...args), 1000n + BigInt(count - 1));
                assert.equal(f[name](1n, ...args), 2001n);
            }
        """)
