"""Compare fixed-width builtins with independent Python word operations."""

from pathlib import Path
import random
import subprocess
import tempfile
import unittest


CC = Path(__file__).resolve().parents[1] / "bin/gordonc"
MASK = (1 << 64) - 1


def signed(n):
    return n - (1 << 64) if n >= 1 << 63 else n


def reference(x, k):
    bits = f"{x:064b}"
    left, right = k % 64, -k % 64
    return (
        bits.count("1"), 64 - len(bits.lstrip("0")), 64 - len(bits.rstrip("0")),
        int.from_bytes(x.to_bytes(8, "little"), "big"), int(bits[::-1], 2),
        int(bits[left:] + bits[:left], 2), int(bits[right:] + bits[:right], 2),
    )


class BitOperations(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = root / "word.gd"
        self.binary = root / "word"

    def compile(self, text, *flags, error=False):
        self.source.write_text(text)
        run = subprocess.run([CC, self.source, *flags, "-o", self.binary],
                             capture_output=True, timeout=10, text=True)
        self.assertEqual(run.returncode, int(error), run.stderr)
        return run.stderr

    def test_runtime_words_both_signednesses(self):
        rng = random.Random(912)
        cases = [(1 << i, i) for i in range(64)]
        cases += [(x, k & MASK) for x in [0, MASK, 0x123456789abcdef0]
                  for k in [0, 1, 31, 32, 63, 64, 65, -1, -64, -(1 << 63)]]
        cases += [(rng.getrandbits(64), rng.getrandbits(64)) for _ in range(90)]
        code = """
            fn show[T](x:T, k:T) {
                println(count_ones(x));
                println(leading_zeros(x));
                println(trailing_zeros(x));
                println(swap_bytes(x));
                println(reverse_bits(x));
                println(rotl(x,k));
                println(rotr(x,k));
            }
            fn main() {
        """
        expected = []
        for x, k in cases:
            code += f"show({hex(x)}, {hex(k)}); show({x}u64, {k}u64);\n"
            words = reference(x, k)
            expected.extend(signed(n) for n in words)
            expected.extend(words)
        for flags in ((), ("--scalar",)):
            with self.subTest(flags=flags):
                self.compile(code + "}", *flags)
                out = subprocess.check_output([self.binary], timeout=10)
                self.assertEqual(list(map(int, out.splitlines())), expected)

    def test_constant_folding_and_contextual_type_inference(self):
        source = """
            const WORD: u64 = 0x1080_4020_0804_0201u64;
            const BACK: u64 = reverse_bits(WORD);
            const N: i64 = count_ones(BACK) + leading_zeros(0u64) + trailing_zeros(0);
            const HIGH: i64 = rotr(1, -65);
            const LOW: u64 = rotl(0x8000000000000000u64, 65u64);
            const NETWORK: u64 = swap_bytes(WORD);
            pure fn one[T]() -> T { return 1u64; }
            pure fn two[T](a:T,b:T)->T { return a+b; }
            fn main() {
                assert(BACK == 0x8040201004020108u64);
                assert(N == 136 && HIGH == 2 && LOW == 1u64);
                assert(NETWORK == 0x0102040820408010u64);
                let times:u64 = rotl(one(), one());
                assert(times == 2u64);
                assert(two(reverse_bits(one()), swap_bytes(1u64)) == 0x8100000000000000u64);
                assert(rotl(1, 64) == 1 && rotr(-2, -1) == -3);
                assert(rotl(1, -9223372036854775808) == 1);
                assert(forall(i in 0..64, leading_zeros(1 << i) == 63 - i));
            }
        """
        for flags in ((), ("--scalar",)):
            self.compile(source, *flags)
            subprocess.run([self.binary], check=True, timeout=5)

    def test_left_to_right_effects_and_traps(self):
        source = """
            var index:i64 = 0;
            fn next() -> i64 { index = index + 1; return index; }
            fn main() {
                assert(rotl(next(), next()) == 4);
                assert(rotr(8, next()) == 1);
                assert(count_ones(next()) == 1);
                assert(swap_bytes(reverse_bits(next())) == 160);
                assert(rotl(next(), 64) == 6);
                assert(rotr(next(), -1) == 14);
                assert(index == 7);
                assert(true || rotl(0, 1 / 0) == 0);
                println(index);
                println(rotr(0, 1 / 0));
            }
        """
        for flags in ((), ("--scalar",)):
            self.compile(source, *flags)
            run = subprocess.run([self.binary], timeout=5, capture_output=True)
            self.assertEqual((run.stdout, run.returncode), (b"7\n", 101), run.stderr)
            self.assertIn(b"division by zero", run.stderr)

    def test_reject_invalid_words_and_arities_before_lowering(self):
        for expr in ["count_ones(1.0)", "leading_zeros(true)", 'trailing_zeros("0")',
                     "swap_bytes(buf(1))", "reverse_bits(false)", "rotr(0, 0u64)",
                     "rotl(0u64, 0)", "1u64 + count_ones(0u64)", "swap_bytes(1) + 1u64"]:
            with self.subTest(expr=expr):
                err = self.compile(f"fn main() {{ let x = {expr}; }}", error=True)
                self.assertIn("expected ", err)
        for expr in ["count_ones()", "reverse_bits(1,2)", "rotr()", "rotl(1)",
                     "rotr(1,2,3)", "f(swap_bytes(),f(1,2))"]:
            with self.subTest(expr=expr):
                err = self.compile(f"fn f[T](x:T,y:T)->T{{return x;}} fn main(){{let x={expr};}}", error=True)
                self.assertIn("wrong number of arguments", err)


if __name__ == "__main__":
    unittest.main()
