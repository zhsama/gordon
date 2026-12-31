"""Straight-line scalar recurrences must keep their exact order and failures."""

from pathlib import Path
import subprocess
import tempfile
import unittest

COMPILER = Path(__file__).resolve().parents[1] / "bin/gordanc"


def signed(n):
    return (n + (1 << 63)) % (1 << 64) - (1 << 63)


class Reroll(unittest.TestCase):
    def compare(self, code, expected, *, active=True, trap=None):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "program.gd"
            path.write_text(code, encoding="utf-8")
            for args in ([], ["--scalar"]):
                out = path.with_suffix("")
                result = subprocess.run([COMPILER, path, "-o", out, "--stats", *args],
                                        check=True, text=True, capture_output=True, timeout=5)
                stats = dict(v.split("=") for v in result.stderr.split())
                self.assertEqual(int(stats["rerolled"]) > 0, active and not args)
                run = subprocess.run([out], capture_output=True, text=True, timeout=3)
                self.assertEqual(run.returncode, 101 if trap else 0, run.stderr)
                self.assertEqual(run.stdout, expected)
                if trap:
                    self.assertIn(trap, run.stderr)

    def test_wrapping_strides_shifts_and_subtraction(self):
        body = ["var x = 91;"]
        answers = []
        x = 91
        for start, stride in [(53, -3), (2**63 - 7, 1), (1, 1 << 40), (0, 0), (-33, -(1 << 63))]:
            for i in range(23):
                step = signed(start + stride * i)
                body.append(f"x = {step} - (x ^ (x >> 4));")
                x = signed(step - (x ^ (x >> 4)))
            body.append("println(x);")
            answers.append(f"{x}\n")
        self.compare("fn main() {" + "\n".join(body) + "}", "".join(answers))

    def test_distinct_leaf_arguments_restored_for_later_calls(self):
        functions = []
        body = ["var x = 9;"]
        x = 9
        for i in range(40):
            shift = -31 + i * 5
            param = f"item_{i}"
            functions.append(f"fn step_{i}({param}:i64) -> i64 {{ return ({param} << {shift}) + 3; }}")
            body.append(f"x = step_{i}(x);")
            x = signed((x << (shift & 63)) + 3)
        body.append("println(x); println(step_0(1));")
        self.compare("\n".join(functions) + "\nfn main() {" + "\n".join(body) + "}",
                     f"{x}\n{(1 << 33) + 3}\n")

    def test_repeated_operations_preserve_contracts_writes_and_arithmetic_traps(self):
        steps = " ".join(f"x = x / {k};" for k in range(15, -5, -1))
        self.compare("fn main() { var x=900; println(x); " + steps + "println(x); }",
                     "900\n", trap="division by zero")
        calls = "x = f(x);" * 24
        self.compare("fn f(a:i64) -> i64 requires a<9; { return a+1; }"
                     "fn main() { var x=0; " + calls + "println(x); }", "",
                     active=False, trap="precondition failed")
        self.compare("var state:i64=0; fn f(x: i64)->i64 {state=state+1;return x+state;}"
                     "fn main() { var x=0; " + calls + "println(x); }",
                     "300\n", active=False)

    def test_second_changing_value_or_different_dependency_blocks_recovery(self):
        steps = " ".join(f"x = x * {k} + {k + 1};" for k in range(1, 16))
        expected = 1
        for k in range(1, 16):
            expected = expected * k + k + 1
        self.compare(f"fn main() {{ var x=1; {steps} println(x); }}", f"{expected}\n", active=False)
        steps = "x = x+a; x=x+b;" * 12
        self.compare("fn run(a:i64,b:i64){var x=0;" + steps +
                     "println(x);} fn main(){run(1,3);}", "48\n", active=False)

    def test_masked_states_keep_signed_input_and_independent_shifted_uses(self):
        body, expected = [], []
        for i, (width, count, factor) in enumerate(((9, 65, 19), (32, -45, -53),
                                                    (49, 12, 2**55 + 3), (63, 62, -1))):
            mask = (1 << width) - 1
            body.append(f"""
                fn run{i}(x0:i64, n:i64) {{
                    var x=x0;
                    var j=0;
                    while j<n {{
                        x=(((x >> {count}) + (x ^ j)) * {factor} - j) & {mask};
                        j=j+1;
                    }}
                    println(x);
                }}
            """)
            for n in (0, 1, 2, 27):
                x = -(1 << 63) + 41
                for j in range(n):
                    x = (((x >> (count & 63)) + (x ^ j)) * factor - j) & mask
                expected.append(f"{x}\n")
        calls = "".join(f"run{i}(-9223372036854775767,{n});"
                        for i in range(4) for n in (0, 1, 2, 27))
        self.compare("".join(body) + "fn main() {" + calls + "}", "".join(expected), active=False)

    def test_masked_state_preserves_traps_and_calling_guards(self):
        self.compare("""
            fn main(){
                var i=0;
                var x=-9;
                println(x);
                while i<6 {
                    x=(((x >> 2) + x/(3-i)) * 37) & 1023;
                    i=i+1;
                }
            }
        """, "-9\n", active=False, trap="division by zero")
        self.compare("""
            fn test(i:i64)->bool { println(i); return i<2; }
            fn main(){
                var x=-7;
                var i=0;
                while test(i) { x=((x >> 3)*7 + i) & 255; i=i+1; }
                println(x);
            }
        """, "0\n1\n2\n218\n", active=False)
