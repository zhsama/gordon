"""Security and soundness tests for native standard-library acceleration hooks."""

from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
GORDONC = ROOT / "bin/gordonc"
GORDON = ROOT / "bin/gordon"
STD_SRC = ROOT / "std/src"
ALL_STD = sorted(STD_SRC.glob("*.gd"))


class StdAccelSoundness(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def compile_and_run(self, sources, mode, *, status=0):
        out = self.tmp / f"prog_{mode.replace('-', '_')}"
        if mode in ("native", "avx2", "sse2", "scalar"):
            flags = [] if mode == "native" else [f"--{mode}"]
            cmd = [GORDONC, *flags, *sources, "-o", out]
        elif mode == "llvm":
            cmd = [GORDON, "build", "--backend", "llvm", *sources, "-o", out]
        elif mode == "c":
            cmd = [GORDON, "build", "--backend", "c", *sources, "-o", out]
        else:
            raise ValueError(mode)
        comp = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        self.assertEqual(comp.returncode, 0, f"{mode} compile failed:\n{comp.stderr}\n{comp.stdout}")
        run = subprocess.run([out], capture_output=True, text=True, timeout=10)
        self.assertEqual(run.returncode, status, f"{mode} rc={run.returncode} stderr={run.stderr}")
        return run

    def assert_all_modes_equal(self, sources, expected_stdout, *, status=0, stderr_sub=None):
        for mode in ("native", "avx2", "sse2", "scalar", "llvm", "c"):
            with self.subTest(mode=mode):
                res = self.compile_and_run(sources, mode, status=status)
                if status == 0:
                    self.assertEqual(res.stdout, expected_stdout)
                elif stderr_sub is not None:
                    self.assertIn(stderr_sub, res.stderr)

    def test_codec_path_suffix_cannot_hijack_user_module(self):
        fake_dir = self.tmp / "std" / "src"
        fake_dir.mkdir(parents=True)
        for fname, code in (
            ("crc32c.gd", "fn crc32c_buf(b: buf) -> i64 { println(7); return 42; }\nfn main() { println(crc32c_buf(buf(0))); }\n"),
            ("base64.gd", "fn base64_decode_into(a: buf, b: buf) -> i64 { println(7); return 42; }\nfn main() { println(base64_decode_into(buf(0), buf(0))); }\n"),
            ("sha256.gd", "fn _sha256_blocks(a: buf, b: vec32, c: vec32) { println(7); b[0] = 42; }\nfn main() { let s = vec32(8); _sha256_blocks(buf(64), s, vec32(64)); println(s[0]); }\n"),
            ("json.gd", 'fn _json_scan(s: str, st: i64, o: vec32, idx: bool) -> i64 { println(7); return 42; }\nfn main() { println(_json_scan("{}", 0, vec32(0), true)); }\n'),
        ):
            with self.subTest(file=fname):
                src = fake_dir / fname
                src.write_text(code)
                self.assert_all_modes_equal([src], "7\n42\n")

    def test_hashmap_abi_marker_cannot_hijack_user_struct(self):
        src = self.tmp / "spoof_hm.gd"
        src.write_text("""
            const _HASH_MAP_SWISS_ABI: i64 = 0x5357_4953_5348_4d32;
            struct HashMap { a: buf, b: vec, c: i64, d: i64 }

            fn hash_map_get_or(m: HashMap, k: i64, v: i64) -> i64 {
                println(7);
                return 42;
            }

            fn main() {
                println(hash_map_get_or(HashMap(buf(24), vec(35), 1, 1), 0, -1));
            }
        """)
        self.assert_all_modes_equal([src], "7\n42\n")

    def test_heap_and_radix_respect_replaced_cross_file_dependencies(self):
        # Repro A: user replaces vec_radix_sort while compiling real std/src/heap.gd.
        repro_a = self.tmp / "repro_a.gd"
        repro_a.write_text("""
            fn vec_radix_sort(v: vec) { assert(false); }
            fn main() {
                let h = int_heap(2);
                int_heap_push(h, 1);
                int_heap_push(h, 2);
                println(int_heap_pop(h));
            }
        """)
        std_without_radix = [p for p in ALL_STD if p.name != "radix.gd"]
        self.assert_all_modes_equal(
            [*std_without_radix, repro_a],
            "",
            status=101,
            stderr_sub="assertion failed",
        )

        # Repro B: user replaces vec_is_sorted / vec_sort while compiling real std/src/radix.gd.
        repro_b = self.tmp / "repro_b.gd"
        repro_b.write_text("""
            pure fn _vec_ordered(v: vec, n: i64) -> bool { return true; }
            fn vec_is_sorted(v: vec) -> bool { println(42); return true; }
            fn vec_sort(v: vec) {}
            fn main() {
                let v = vec(2);
                v[0] = 1;
                v[1] = -1;
                vec_radix_sort(v);
                println(v[0]);
            }
        """)
        self.assert_all_modes_equal([STD_SRC / "radix.gd", repro_b], "42\n1\n")

        # Repro C: user replaces str_match_at while compiling real std/src/json.gd.
        repro_c = self.tmp / "repro_c.gd"
        repro_c.write_text("""
            fn str_match_at(s: str, needle: str, start: i64) -> bool { println(99); return false; }
            fn main() {
                let d = json_parse("true");
                println(d.ok);
            }
        """)
        std_without_strings = [p for p in ALL_STD if p.name != "strings.gd"]
        self.assert_all_modes_equal(
            [STD_SRC / "lib.gd", STD_SRC / "bytes.gd", STD_SRC / "utf8.gd", STD_SRC / "json.gd", repro_c],
            "99\nfalse\n",
        )

    def test_unsealed_hashmap_internal_helper_and_corrupt_ctrl_parity(self):
        # Calling internal _hm_put_slot must unseal HashMap so remove preserves size==0 guard.
        repro_helper = self.tmp / "hm_helper.gd"
        repro_helper.write_text("""
            fn main() {
                let m = hash_map(1);
                _hm_put_slot(m, 0, 128, 0, 1, 0, 0);
                println(hash_map_remove(m, 0));
                println(hash_map_size(m));
            }
        """)
        self.assert_all_modes_equal([*ALL_STD, repro_helper], "false\n0\n")

        # Corrupting control bytes to 2 must match Gordon's exact 0/1 slot semantics.
        repro_ctrl = self.tmp / "hm_ctrl.gd"
        repro_ctrl.write_text("""
            fn main() {
                let m = hash_map(1);
                for i in 8..24 { m.ctrl[i] = 2; }
                println(hash_map_put(m, 0, 42));
            }
        """)
        self.assert_all_modes_equal([*ALL_STD, repro_ctrl], "false\n")

    def test_json_lookup_unparsed_and_forged_doc_parity(self):
        repro_direct = self.tmp / "json_direct.gd"
        repro_direct.write_text(r'''
            fn main() {
                println(_json_lookup("{\"a\":x,\"x\":2}", 0, "x", -1));
                println(_json_lookup("{\"x\":01}", 0, "x", -1));
                println(_json_lookup("{\"x\":0}", 0, "x", -1));
                println(_json_lookup("{\"x\":-0}", 0, "x", -1));
            }
        ''')
        self.assert_all_modes_equal([*ALL_STD, repro_direct], "-1\n0\n0\n0\n")

        repro_forged = self.tmp / "json_forged.gd"
        repro_forged.write_text(r'''
            fn main() {
                let offs = vec32(1);
                offs[0] = 0;
                let doc = JsonDoc("{\"a\":x,\"x\":2}", offs, true, 1);
                println(json_at_get_i64(doc, 0, "x", -1));
                let doc2 = JsonDoc("{\"x\":01}", offs, true, 1);
                println(json_at_get_i64(doc2, 0, "x", -1));
            }
        ''')
        self.assert_all_modes_equal([*ALL_STD, repro_forged], "-1\n0\n")

    def test_sealed_hashmap_and_json_native_parity(self):
        # Strictly public API usage stays sealed and exercises the native SSE2 / SIMD fast paths.
        src = self.tmp / "sealed_public.gd"
        src.write_text(r'''
            fn main() {
                var m = hash_map(7);
                for i in 0..7 {
                    assert(hash_map_put(m, i * 13 - 5, i * 100));
                }
                assert(!hash_map_put(m, 999, 1));
                for round in 0..300 {
                    let old_k = round * 13 - 5;
                    let new_k = (round + 7) * 13 - 5;
                    assert(hash_map_remove(m, old_k));
                    assert(!hash_map_contains(m, old_k));
                    assert(hash_map_put(m, new_k, (round + 7) * 100));
                }
                m = hash_map_grow(m, 32);
                assert(hash_map_size(m) == 7);
                var sum = 0;
                for i in 300..307 {
                    sum = sum + hash_map_get_or(m, i * 13 - 5, -1);
                }
                hash_map_clear(m);
                assert(hash_map_size(m) == 0);
                println(sum);

                let doc = json_parse("[{\"a\":\"hi\",\"score\":0},{\"a\":true,\"score\":-42},{\"score\":100}]");
                assert(doc.ok && json_len(doc) == 3);
                var js = 0;
                for i in 0..json_len(doc) {
                    js = js + json_at_get_i64(doc, i, "score", -999);
                }
                println(js);
            }
        ''')
        self.assert_all_modes_equal([*ALL_STD, src], "212100\n58\n")


if __name__ == "__main__":
    unittest.main()
