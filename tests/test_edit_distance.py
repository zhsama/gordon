"""Exercise the public all-pairs edit-distance protocol and the three Gordon kernels."""

import argparse
from contextlib import redirect_stdout
import io
from itertools import combinations
from pathlib import Path
import random
from statistics import median
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from bench.levenshtein import measure

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "bench/levenshtein/main.gd"
DURATIONS = (2_000_000, 17, 4_295_000_000, 1_999_999, 560_000)


def generate(n):
    state = 42

    def draw(k):
        nonlocal state
        state = (state * 1103515245 + 12345) & 0x7fffffff
        return (state // 65536) % k

    return [bytes(draw(4) for _ in range(100 + draw(401))) for _ in range(n)]


def distance(a, b):
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        prev = row
        row = [i]
        for j, y in enumerate(b, 1):
            row.append(min(prev[j] + 1, row[-1] + 1, prev[j - 1] + (x != y)))
    return row[-1]


def instrument(source):
    # Record per-pair tables and mask preparation between clock reads. Two full
    # warm-ups reach the threshold, then a gap separates each measured interval.
    ticks = [0, 999_999_999, 1_000_000_000]
    for duration in DURATIONS:
        start = ticks[-1] + 123
        ticks.extend((start, start + duration))
    clock = "".join(f"if tick == {i} {{ return {ns}; }}\n" for i, ns in enumerate(ticks, 1))
    source = source.replace("monotonic_ns()", "test_time()").replace("vec32(", "table_alloc(")
    return source.replace("fn masks_for(", "fn prepare_masks(") + """
        var tick: i64 = 0;
        var tables: i64 = 0;
        var entries: i64 = 0;
        var prepared: i64 = 0;
        fn table_alloc(size: i64) -> vec32 {
            tables = tables + 1;
            entries = entries + size;
            return vec32(size);
        }
        fn masks_for(texts: Texts) -> vec {
            prepared = prepared + 1;
            return prepare_masks(texts);
        }
        fn test_time() -> i64 {
            eprint(tables); eprint(" "); eprint(entries); eprint(" "); eprintln(prepared);
            tables = 0; entries = 0; prepared = 0;
            tick = tick + 1;
    """ + clock + """
            panic("unexpected clock read");
        }
    """


class EditDistance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(prefix="gordon edit distance ")
        cls.addClassCleanup(folder.cleanup)
        cls.root = Path(folder.name)
        cls.exe = cls.compile("timed", instrument(SOURCE.read_text()))

    @classmethod
    def compile(cls, name, source, *flags):
        path = cls.root / f"{name}.gd"
        path.write_text(source)
        exe = cls.root / name
        subprocess.run([ROOT / "bin/gordonc", path, "-o", exe, *flags], check=True, timeout=5)
        return exe

    def test_all_pairs_warmup_timed_allocations_and_medians(self):
        for n, reps in ((2, 1), (3, 2), (5, 4), (7, 5)):
            pairs = list(combinations(generate(n), 2))
            work = sum(len(a) * len(b) for a, b in pairs)
            total = sum(distance(a, b) for a, b in pairs)
            self.assertEqual(measure.oracle(n), (work, total))
            tables = {
                "naive": (len(pairs), sum((len(a) + 1) * (len(b) + 1) for a, b in pairs), 0),
                "tworow": (len(pairs), sum(2 * (len(b) + 1) for _, b in pairs), 0),
                "optimized": (0, 0, 1),
            }
            times = DURATIONS[:reps]
            low = min(times) / 1e6
            middle = round(median(times)) / 1e6
            idle = (0, 0, 0)
            for variant, active in tables.items():
                with self.subTest(n=n, variant=variant):
                    result = subprocess.run([self.exe, variant, str(n), str(reps)], check=True,
                                            capture_output=True, timeout=3)
                    actual = [tuple(map(int, line.split())) for line in result.stderr.splitlines()]
                    self.assertEqual(actual, [idle, active, active] + [idle, active] * reps)
                    self.assertEqual(result.stdout, (
                        f"RESULT lang=gordon variant={variant} n={n} reps={reps} threads=1 "
                        f"work={work} min_ms={low:.6f} median_ms={middle:.6f} checksum={total}\n"
                    ).encode())

    def test_distances_at_word_boundaries_and_extreme_lengths(self):
        source = SOURCE.read_text().replace("fn main()", "fn benchmark_cli()") + """
            fn main() {
                let raw = read_stdin();
                let data = buf(len(raw));
                for p in 0..len(raw) { data[p] = raw[p]; }
                let starts = vec(3);
                starts[1] = parse_int(arg(1));
                starts[2] = len(raw);
                let texts = Texts(data, starts);
                println(run(texts, "naive"));
                println(run(texts, "tworow"));
                println(run(texts, "optimized"));
            }
        """
        programs = [
            self.compile("default", source),
            self.compile("avx2", source, "--avx2"),
            self.compile("sse2", source, "--sse2"),
            self.compile("scalar", source, "--scalar"),
        ]
        rng = random.Random(154)
        cases = [(b"", b""), (b"", b"\x01" * 17), (b"\x02" * 17, b""), (b"\x00", b"\x00"),
                 (b"\x00", b"\x03"), (bytes(500), bytes(100)), (bytes(100), bytes(500)),
                 (bytes(500), b"\x03" * 500), (b"\x01\x02" * 250, b"\x02\x01" * 250),
                 (bytes(range(4)) * 125,) * 2,
                 (bytes(rng.choices(range(4), k=511)), b"\x02"),
                 (b"\x02", bytes(rng.choices(range(4), k=511))),
                 (bytes(rng.choices(range(4), k=512)), bytes(rng.choices(range(4), k=512)))]
        for boundary in range(64, 449, 64):
            for m in (boundary - 1, boundary, boundary + 1):
                cases.append((bytes(rng.choices(range(4), k=m)), bytes(rng.choices(range(4), k=173))))
        for a, b in cases:
            expected = distance(a, b)
            for exe in programs:
                with self.subTest(m=len(a), n=len(b), mode=exe.name):
                    out = subprocess.check_output([exe, str(len(a))], input=a + b, timeout=3)
                    self.assertEqual(list(map(int, out.splitlines())), [expected] * 3)

    def test_all_pairwise_distances_match_dp_across_modes(self):
        source = SOURCE.read_text().replace("fn main()", "fn benchmark_cli()") + """
            fn main() {
                let n = parse_int(arg(1));
                let texts = generate(n);
                let data = texts.symbols;
                for i in 0..n {
                    let a0 = texts.starts[i];
                    let m = texts.starts[i + 1] - a0;
                    for j in i + 1..n {
                        let b0 = texts.starts[j];
                        let l = texts.starts[j + 1] - b0;
                        arena {
                            let pair = buf(m + l);
                            for k in 0..m { pair[k] = data[a0 + k]; }
                            for k in 0..l { pair[m + k] = data[b0 + k]; }
                            let starts = vec(3);
                            starts[1] = m;
                            starts[2] = m + l;
                            println(run(Texts(pair, starts), "optimized"));
                        }
                    }
                }
            }
        """
        programs = [
            self.compile("pw_default", source),
            self.compile("pw_avx2", source, "--avx2"),
            self.compile("pw_sse2", source, "--sse2"),
            self.compile("pw_scalar", source, "--scalar"),
        ]
        expected = [distance(a, b) for a, b in combinations(generate(20), 2)]
        for exe in programs:
            with self.subTest(mode=exe.name):
                out = subprocess.check_output([exe, "20"], timeout=5)
                self.assertEqual(list(map(int, out.splitlines())), expected)

    def test_optimized_accepts_512_and_rejects_513_byte_inputs(self):
        source = SOURCE.read_text().replace("fn main()", "fn benchmark_cli()") + """
            fn main() {
                let raw = read_stdin();
                let data = buf(len(raw));
                for p in 0..len(raw) { data[p] = raw[p]; }
                let starts = vec(3);
                starts[1] = parse_int(arg(1));
                starts[2] = len(raw);
                println(run(Texts(data, starts), "optimized"));
            }
        """
        programs = [
            self.compile("guard_default", source),
            self.compile("guard_avx2", source, "--avx2"),
            self.compile("guard_sse2", source, "--sse2"),
            self.compile("guard_scalar", source, "--scalar"),
        ]
        # 512 bytes (BLOCKS * 64) succeeds in either position and matches exact DP.
        for a, b in ((bytes(512), b"\x03"), (b"\x03", bytes(512))):
            expected = distance(a, b)
            for exe in programs:
                with self.subTest(case="accept_512", m=len(a), n=len(b), mode=exe.name):
                    out = subprocess.check_output([exe, str(len(a))], input=a + b, timeout=3)
                    self.assertEqual(int(out.strip()), expected)
        # 513 bytes exceeds BLOCKS * 64: without a guard in masks_for, a 513-byte first
        # string overflows into string 1's masks and silently miscomputes (e.g. 512 vs 513).
        for a, b in ((bytes(513), b"\x03"), (b"\x03", bytes(513))):
            for exe in programs:
                with self.subTest(case="reject_513", m=len(a), n=len(b), mode=exe.name):
                    res = subprocess.run([exe, str(len(a))], input=a + b, capture_output=True, timeout=3)
                    self.assertNotEqual(res.returncode, 0)
                    self.assertTrue(res.stderr)
                    self.assertEqual(res.stdout, b"")

    def test_invalid_arguments_before_timing(self):
        for args in ((), ("optimized", "2"), ("naive", "2", "1", "extra"), ("bad", "2", "1"),
                     ("tworow", "1", "1"), ("tworow", "-1", "1"), ("optimized", "8589936", "1"),
                     ("naive", "2", "0"), ("naive", "2", "-1"), ("naive", "2x", "2"),
                     ("optimized", "2", "1.5"), ("naive", str(2**63), "1")):
            with self.subTest(args=args):
                result = subprocess.run([self.exe, *args], capture_output=True, timeout=3)
                self.assertNotEqual(result.returncode, 0)
                self.assertTrue(result.stderr)
                self.assertEqual(result.stdout, b"")


class EditDistanceProtocol(unittest.TestCase):
    def test_work_and_checksum_are_both_required_on_a_single_result(self):
        line = (b"RESULT lang=gordon variant=tworow n=2 reps=7 threads=1 work=125918 "
                b"min_ms=1.002 median_ms=2.345 checksum=198\n")

        def parse(raw):
            return measure.parse_result(raw, "gordon-scalar", "tworow", 2, 7, measure.oracle(2))

        self.assertEqual(parse(line), {"stdout": line.decode(), "min_ms": 1.002, "median_ms": 2.345})
        for old, new in ((b"work=125918 ", b""), (b"work=125918", b"work=125917"),
                         (b"work=125918", b"work=125918 work=125918"), (b"checksum=198", b"checksum=197"),
                         (b"threads=1", b"threads=2"), (b"1.002", b"0.000"), (b"\n", b"\n" + line)):
            with self.subTest(replacement=new), self.assertRaises(RuntimeError):
                parse(line.replace(old, new))

    def test_serial_rounds_reject_short_warmup_and_keep_raw_lines(self):
        args = argparse.Namespace(tools=["gordon", "rust"], n=2, reps=7, procs=3)
        order = []
        elapsed = 1_000_000_000

        def timed(cmd):
            tool = Path(cmd[0]).name
            ms = (0.5, 2.5, 1.0)[order.count(tool)] * (2 if tool == "rust" else 1)
            order.append(tool)
            raw = (f"RESULT lang={tool} variant=optimized n=2 reps=7 threads=1 work=125918 "
                   f"min_ms=0.001 median_ms={ms} checksum=198\n").encode()
            return elapsed, subprocess.CompletedProcess(cmd, 0, stdout=raw, stderr=b"")

        with patch.object(measure.run, "timed", side_effect=timed), redirect_stdout(io.StringIO()):
            rows = measure.benchmark(args, "optimized", ROOT, measure.oracle(2))["samples"]
            self.assertEqual(order, ["gordon", "rust", "rust", "gordon", "gordon", "rust"])
            self.assertEqual(rows["rust"]["ratio_to_gordon"], 2)
            self.assertEqual(rows["gordon"]["median_ms"], 1)
            self.assertIn("work=125918", rows["rust"]["processes"][0]["stdout"])
            elapsed -= 1
            order.clear()
            with self.assertRaisesRegex(RuntimeError, "warm-up"):
                measure.benchmark(args, "optimized", ROOT, measure.oracle(2))

    def test_modified_public_source_fails_before_compilation(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            args = argparse.Namespace(tools=["rust"], suite=root)
            (root / "levenshtein").mkdir()
            (root / "levenshtein/SPEC.md").write_text("modified")
            with self.assertRaisesRegex(RuntimeError, "differs from rattle-bench"):
                measure.prepare_sources(args, root / "src")
