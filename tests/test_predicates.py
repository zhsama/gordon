"""Compare optimized conditions and their scalar form with an independent model."""

from itertools import product
from pathlib import Path
import random
import subprocess
import tempfile
import unittest

COMPILER = Path(__file__).resolve().parents[1] / "bin/gordanc"


def report(expr):
    # Exercise a value, conditional updates and both directions of a branch.
    return f"""
        var count = 3;
        if {expr} {{ count = count + 7; count = count + 1; }}
        print({expr});
        print(count);
        if !({expr}) {{ print("N"); }} else {{ print("Y"); }}
        println({expr});
    """


def answer(value):
    return "true11Ytrue\n" if value else "false3Nfalse\n"


class Predicates(unittest.TestCase):
    def compare(self, source, expected):
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder) / "predicates.gd"
            binary = src.with_suffix("")
            src.write_text(source)
            for flags in ([], ["--scalar"]):
                with self.subTest(flags=flags):
                    subprocess.run([COMPILER, src, "-o", binary, *flags], check=True, timeout=10)
                    result = subprocess.run([binary], check=True, capture_output=True,
                                            text=True, timeout=10)
                    self.assertEqual(result.stdout, expected)
                    self.assertEqual(result.stderr, "")

    def test_boolean_truth_tables_including_inverted_operands(self):
        src, main, results = [], [], []
        for i, (left, right, op) in enumerate(product(("", "!"), ("", "!"), ("&&", "||"))):
            src.append(f"fn f{i}(x:bool, y:bool){{" + report(f"{left}x {op} {right}y") + "}")
            for x, y in product((False, True), repeat=2):
                main.append(f"f{i}({x}, {y});".lower())
                a, b = x != bool(left), y != bool(right)
                results.append(answer((a and b) if op == "&&" else (a or b)))
        self.compare("".join(src) + "fn main() {" + "".join(main) + "}", "".join(results))

    def test_integer_membership_guards_wraparound_and_mask_boundaries(self):
        rng = random.Random(6167)
        groups = [[(32, 32), (9, 13)], [(63, 63), (0, 0)], [(100, 163), (99, 99)],
                  [(0, 0), (-63, -63), (-22, -11)], [(0, 0), (64, 64)], [(7, 70), (7, 7)],
                  [(-2147483647, -2147483646), (-2147483584, -2147483584)],
                  [(2**63 - 2, 2**63 - 1), (-2**63, -2**63)]]
        for _ in range(32):
            base = rng.randint(-200, 200)
            points = rng.sample(range(base, base + 64), 6)
            groups.append([(x, x + rng.randint(0, 5)) for x in points])
        src, main, results = [], [], []
        for i, intervals in enumerate(groups):
            expr = " || ".join(f"x == {lo}" if lo == hi else f"(x >= {lo} && x <= {hi})"
                               for lo, hi in intervals)
            src.append(f"fn f{i}(x:i64){{" + report(expr) + "}")
            probes = {-2**63, 0, -1, 2**63 - 1}
            for pair in intervals:
                probes.update(x + d for x in pair for d in (-64, -1, 0, 1, 64)
                              if -2**63 <= x + d < 2**63)
            for x in sorted(probes):
                main.append(f"f{i}({x});")
                results.append(answer(any(lo <= x <= hi for lo, hi in intervals)))
        self.compare("".join(src) + "fn main() {" + "".join(main) + "}", "".join(results))

    def test_short_circuit_skips_traps_and_skipped_calls(self):
        self.compare("""
            var seen:i64=0;
            fn tick() -> bool { seen=seen+1; return true; }
            fn f(x:i64,y:i64){
                println(x == 0 || y == 8);
                println(x == 0 || 7/x == 0);
                println(x == 0 || tick());
                println(x != 0 && tick());
                println(seen);
            }
            fn main() { f(0,7); f(8,0); f(7,8); }
        """, "true\ntrue\ntrue\nfalse\n0\nfalse\ntrue\ntrue\ntrue\n2\ntrue\nfalse\ntrue\ntrue\n4\n")
