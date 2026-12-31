"""Compare native signed and unsigned overflow decisions with unbounded Python arithmetic."""

from pathlib import Path
import subprocess
import tempfile
import unittest


CC = Path(__file__).resolve().parents[1] / "bin/gordanc"
MIN = -(1 << 63)
MAX = (1 << 63) - 1


class CheckedMath(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name) / "main.gd"
        self.program = self.source.with_suffix("")

    def compile(self, source, flags):
        self.source.write_text(source)
        subprocess.run([CC, self.source, *flags, "-o", self.program], check=True, timeout=10)

    def test_signed_boundaries(self):
        pairs = [
            (MIN, MIN), (MAX, MAX), (MIN, MAX), (0, MIN), (MIN, -1), (-1, MIN),
            (MAX - 127, 127), (MAX - 127, 128), (MIN + 127, 127), (MIN + 127, 128),
            (MIN // 2, 2), (MIN // 2 - 1, 2), (MIN // 2, -2), (MAX // 2, -2),
            (3037000499, 3037000499), (3037000500, 3037000500), (1 << 32, 1 << 32),
            (1 << 32, -(1 << 31)), (-(1 << 32), 1 << 31), (-13, -7),
        ]
        self.check_pairs(pairs, MIN, "")

    def test_unsigned_boundaries(self):
        top, mask = 1 << 63, (1 << 64) - 1
        pairs = [
            (0, 0), (mask, 0), (0, mask), (mask, mask), (1, mask), (mask, 1),
            (top - 1, 1), (top, top), (top, top - 1), (top - 1, top),
            (top, 2), (top - 1, 2), (2, top), (1 << 32, 1 << 32),
            (mask - 127, 127), (mask - 127, 128), (127, 128),
            (mask // 3, 3), (mask // 3 + 1, 3), (mask // 10, 10), (mask // 10 + 1, 10),
        ]
        self.check_pairs(pairs, 0, "u64")

    def check_pairs(self, pairs, lower, suffix):
        body = [f"var x = 0{suffix}; var y = 0{suffix};"]
        checks = []
        for x, y in pairs:
            lhs, rhs = f"{x}{suffix}", f"{y}{suffix}"
            body.append(f"x = {lhs}; y = {rhs};")
            for name, op, value in (("add", "+", x + y), ("sub", "-", x - y), ("mul", "*", x * y)):
                fits = lower <= value < lower + (1 << 64)
                wrapped = (value - lower) % (1 << 64) + lower
                # Exercise two runtime operands, a literal RHS and constant folding.
                for a, b in (("x", "y"), ("x", rhs), (lhs, rhs)):
                    guard = f"{name}_fits({a}, {b})"
                    body.append(f"if {guard} {{ println(checked_{name}({a}, {b})); }}"
                                f' else {{ print("wrapped "); println({a} {op} {b}); }}')
                    expected = str(value) if fits else f"wrapped {wrapped}"
                    checks.append((f"{guard} with x={x}, y={y}", expected))

        for flags in ((), ("--scalar",)):
            with self.subTest(flags=flags):
                self.compile("fn main() {\n" + "\n".join(body) + "\n}", flags)
                output = subprocess.check_output([self.program], text=True, timeout=5).splitlines()
                self.assertEqual(len(output), len(checks))
                for line, (case, expected) in zip(output, checks):
                    self.assertEqual(line, expected, case)

    def test_typed_context_and_left_to_right_evaluation(self):
        source = """
            var next:u64 = 5u64;
            fn fetch()->u64 { next = next + 1u64; return next; }
            fn one[T]()->T { return 1u64; }
            const limit:u64 = checked_mul(0xffff_ffffu64, 0x1_0000_0001u64);
            const ok:bool = sub_fits(0u64, 1u64);
            fn main() {
                let n:u64=checked_add(one(),one());
                assert(n==2u64 && checked_sub(3u64,one())==2u64);
                assert(mul_fits(one(),limit) && !ok);
                assert(checked_sub(fetch(), next) == 0u64);
                assert(checked_add(next,fetch()) == 13u64);
                assert(checked_mul(next,fetch()) == 56u64);
                assert(!sub_fits(next,fetch()));
                assert(next==9u64);
            }
        """
        for flags in ((), ("--scalar",)):
            self.compile(source, flags)
            subprocess.run([self.program], check=True, timeout=5)

    def test_discarded_result_traps_only_on_the_selected_path(self):
        source = """
            fn main() {
                let op = arg(1);
                let x = parse_int(arg(2));
                if op == "add" { checked_add(x, 128); }
                else if op == "sub" { checked_sub(x, 128); }
                else if op == "mul" { checked_mul(x, 2); }
                else { checked_mul(-1, -9223372036854775808); }
                println("done");
            }
        """
        for flags in ((), ("--scalar",)):
            self.compile(source, flags)
            trap = (101, b"", b"runtime error: signed integer overflow\n")
            ok = (0, b"done\n", b"")
            for op, x, expected in (
                ("add", MAX - 127, trap), ("sub", MIN + 127, trap), ("literal", 0, trap),
                ("mul", MAX // 2 + 1, trap), ("mul", MAX // 2, ok),
            ):
                with self.subTest(flags=flags, op=op, x=x):
                    run = subprocess.run([self.program, op, str(x)], capture_output=True, timeout=5)
                    self.assertEqual((run.returncode, run.stdout, run.stderr), expected)
