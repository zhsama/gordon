"""Verify collection clients using only the contracts exported by the library."""

from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bin/gordan"
SOURCES = [ROOT / "std/src" / name for name in ("lib.gd", "bytes.gd", "collections.gd")]


@unittest.skipUnless(CLI.is_file() and (ROOT / "bin/gordanc").is_file(), "build native Gordan first")
class CollectionContracts(unittest.TestCase):
    def verify_and_run(self, code):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "main.gd"
            source.write_text(code)
            binary = source.with_suffix("")
            result = subprocess.run(
                [CLI, "verify", *SOURCES, source, "--total", "--erase-contracts", "-o", binary],
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            subprocess.run([binary], check=True, timeout=3)

    def test_queue_fifo_and_wraparound(self):
        self.verify_and_run("""
            fn main() {
                let q = int_queue(2);
                assert(int_queue_push(q, I64_MIN));
                assert(int_queue_push(q, I64_MAX));
                assert(!int_queue_push(q, 17));
                assert(int_queue_pop_or(q, 0) == I64_MIN);
                assert(int_queue_push(q, 0));
                assert(int_queue_pop_or(q, 0) == I64_MAX);
                assert(int_queue_pop_or(q, -1) == 0);
                assert(int_queue_pop_or(q, 42) == 42);
                assert(int_queue_size(q) == 0);
            }
        """)

    def test_push_then_pop_on_arbitrary_queue(self):
        self.verify_and_run("""
            fn exercise(q: IntQueue, value: i64, fallback: i64)
                requires len(q.state) == 2;
                requires 0 <= q.state[1] && q.state[1] <= len(q.values);
                requires 0 <= q.state[0] && (len(q.values) == 0 || q.state[0] < len(q.values));
                modifies q;
                ghost ensures old(q).state[1] != len(q.values)
                    || forall(k in 0..len(q.values), q.values[k] == old(q).values[k]);
            {
                let n = int_queue_size(q);
                let capacity = int_queue_capacity(q);
                var first = fallback;
                if n > 0 {
                    first = q.values[q.state[0]];
                } else if capacity > 0 {
                    first = value;
                }
                let pushed = int_queue_push(q, value);
                assert(pushed == (n < capacity));
                if pushed {
                    assert(int_queue_size(q) == n + 1);
                } else {
                    assert(int_queue_size(q) == n);
                }
                let size = int_queue_size(q);
                assert(int_queue_pop_or(q, fallback) == first);
                assert(int_queue_size(q) == size - 1 || (size == 0 && int_queue_size(q) == 0));
            }
            fn main() {
                let q = int_queue(0);
                exercise(q, 7, 42);
            }
        """)

    def test_insert_lookup_and_overwrite_across_collisions(self):
        self.verify_and_run("""
            fn empty_lookups(capacity: i64, key: i64, fallback: i64)
                requires 0 <= capacity && capacity <= (INT_COLLECTION_VEC_LIMIT - 1) / 2;
            {
                let m = int_map(capacity);
                assert(!int_map_contains(m, key));
                assert(int_map_get_or(m, key, fallback) == fallback);
                assert(!int_map_remove(m, key));
                assert(int_map_size(m) == 0);
            }
            fn insert(capacity: i64, key: i64, value: i64)
                requires 0 <= capacity && capacity <= (INT_COLLECTION_VEC_LIMIT - 1) / 2;
            {
                let m = int_map(capacity);
                let ok = int_map_put(m, key, value);
                assert(ok == (capacity > 0));
                if ok {
                    assert(int_map_size(m) == 1);
                    assert(exists(i in 0..len(m.keys),
                        m.occupied[i] != 0 && m.keys[i] == key && m.values[i] == value));
                } else {
                    assert(int_map_size(m) == 0);
                }
            }
            fn replace(m: IntMap, key: i64, value: i64, next: i64, fallback: i64)
                requires len(m.keys) > 0 && len(m.occupied) == len(m.keys);
                requires len(m.values) == len(m.keys) && len(m.count) == 1;
                requires m.count[0] >= 0 && m.count[0] <= len(m.keys) / 2;
                modifies m;
                ensures m.count[0] >= 0 && m.count[0] <= len(m.keys) / 2;
            {
                let hits = int_map_contains(m, key);
                let before = int_map_size(m);
                let ok = int_map_put(m, key, value);
                if hits {
                    assert(ok && int_map_size(m) == before);
                }
                if ok {
                    assert(int_map_contains(m, key));
                    assert(int_map_get_or(m, key, fallback) == value);
                    let size = int_map_size(m);
                    assert(int_map_put(m, key, next));
                    assert(int_map_size(m) == size);
                    assert(int_map_get_or(m, key, fallback) == next);
                }
            }
            fn main() {
                let m = int_map(1);
                replace(m, -1, I64_MIN, 9, 0);
                replace(m, -1, I64_MAX, 0, 9);
                empty_lookups(3, -1, I64_MAX);
                insert(0, 0, 0);
                insert(2, I64_MIN, -1);
            }
        """)

    def test_other_keys_survive_insert_and_overwrite(self):
        self.verify_and_run("""
            fn insert_two(capacity: i64, a: i64, b: i64, x: i64, y: i64, fallback: i64)
                requires 2 <= capacity && capacity <= (INT_COLLECTION_VEC_LIMIT - 1) / 2;
                requires a != b;
            {
                let m = int_map(capacity);
                let alias = m;
                assert(int_map_put(m, a, x));
                assert(int_map_size(m) == 1);
                assert(int_map_put(alias, b, y));
                assert(int_map_size(m) == 2);
                assert(int_map_contains(m, a));
                assert(int_map_get_or(m, a, fallback) == x);
                assert(int_map_get_or(m, b, fallback) == y);
            }
            fn preserve(m: IntMap, a: i64, b: i64, y: i64, fallback: i64)
                requires len(m.keys) > 0 && len(m.occupied) == len(m.keys);
                requires len(m.values) == len(m.keys) && len(m.count) == 1;
                requires m.count[0] >= 0 && m.count[0] <= len(m.keys) / 2;
                requires a != b;
                modifies m;
            {
                if int_map_contains(m, a) {
                    let x = int_map_get_or(m, a, fallback);
                    int_map_put(m, b, y);
                    assert(int_map_contains(m, a));
                    assert(int_map_get_or(m, a, fallback) == x);
                }
            }
            fn main() {
                // Both keys hash to the final slot. The second probe wraps to zero.
                insert_two(4, -6, 8, I64_MIN, I64_MAX, 0);
                let m = int_map(1);
                assert(int_map_put(m, 0, 1));
                preserve(m, 0, -6, 2, 3);
            }
        """)
