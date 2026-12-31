"""Compare native ELF behavior against Python models, independent of the bootstrap."""

import itertools
import os
from pathlib import Path
import random
import resource
import subprocess
import sys
import tempfile
import unittest

from tools.check_targets import direct_linux


ROOT = Path(__file__).resolve().parents[1]
COMPILER = Path(os.environ.get("GORDANC", ROOT / "bin/gordanc")).resolve()
MIN = -(1 << 63)
MAX = (1 << 63) - 1


def i64(x):
    return (x - MIN) % (1 << 64) + MIN


def binary_results(x, y):
    results = {
        "+": x + y, "-": x - y, "*": x * y,
        "&": x & y, "|": x | y, "^": x ^ y,
        "<<": x << (y % 64), ">>": x >> (y % 64),
        "<": x < y, ">": x > y, "<=": x <= y, ">=": x >= y,
        "==": x == y, "!=": x != y,
    }
    if y:
        # Keep the mathematical quotient until after computing the remainder.
        q = abs(x) // abs(y)
        if (x < 0) != (y < 0):
            q = -q
        results["/"] = q
        results["%"] = x - q * y
    return results


@unittest.skipUnless(COMPILER.is_file(), "build bin/gordanc for native code generation tests")
class DifferentialTests(unittest.TestCase):
    def output(self, source):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "test.gd"
            exe = path.with_suffix("")
            path.write_text(source, encoding="utf-8")
            for command in ([COMPILER, "-o", exe, path], [exe]):
                result = subprocess.run(command, cwd=directory, timeout=10,
                                        text=True, capture_output=True)
                self.assertEqual(result.returncode, 0, f"{command[0]}: {result.stderr}")
                self.assertEqual(result.stderr, "")
            for cpu, flag, runner in direct_linux():
                if runner:
                    with self.subTest(cpu=cpu):
                        subprocess.run([COMPILER, flag, "-o", exe, path], check=True, timeout=10)
                        other = subprocess.run([*runner, exe], cwd=directory, timeout=15,
                                               text=True, capture_output=True)
                        self.assertEqual((other.returncode, other.stderr), (0, ""))
                        self.assertEqual(other.stdout, result.stdout)
            return result.stdout.splitlines()

    def test_signed_arithmetic(self):
        pairs = [
            (MIN, -1), (MIN, 1), (MIN, MIN), (MAX, 1), (MAX, MAX), (-1, 0),
            (-7, 3), (7, -3), (-7, -3), (-5, -65), (-3, 63), (-3, 64),
            (-3, 127), (3, 128), (MAX, -129), (-257, -128),
            (MIN + 1, -(1 << 31)), (MAX - 1, (1 << 31) - 1), (0, 1 << 31),
            (-0x123456789abcdef, 0xffffffff), (MIN + 7, (1 << 40) + 65),
        ]
        body = ["var x = 0; var y = 0;"]
        checks = []
        for x, y in pairs:
            body.append(f"x = {x}; y = {y};")
            expressions = {"-x": -x, "~x": ~x}
            for op, value in binary_results(x, y).items():
                # Compare dynamic operands, immediate RHS and full constant folding.
                for a, b in (("x", "y"), ("x", str(y)), (str(x), str(y))):
                    expressions[f"{a} {op} {b}"] = value
            for expr, value in expressions.items():
                body.append(f"println({expr});")
                expected = str(value).lower() if isinstance(value, bool) else str(i64(value))
                checks.append((f"{expr} with x={x}, y={y}", expected))
            # The second assignment must read the updated x even if it changes the comparison.
            body.append("if x < y { x = x * 2 + 129; y = x + y; } println(y);")
            result = i64(2 * x + 129 + y) if x < y else y
            checks.append((f"conditional update with x={x}, y={y}", str(result)))

        lines = self.output("fn main() {\n" + "\n".join(body) + "\n}")
        self.assertEqual(len(lines), len(checks))
        for line, (expr, expected) in zip(lines, checks):
            self.assertEqual(line, expected, expr)

    def test_masked_shifts_keep_the_requested_bits_and_evaluate_once(self):
        body, expected = [], []
        for count in [MIN, MAX, -129, -64, *range(-1, 66)]:
            width = 64 - (count & 63)
            for mask in ((1 << width) - 1, (1 << width) - 2, 0, -1):
                body.append(f"println((next_word() >> {count}) & {i64(mask)});")
                x = MIN + len(body)
                expected.append(str(i64((x >> (count & 63)) & mask)))
        code = """
            var x:i64 = -9223372036854775808;
            fn next_word() -> i64 { x = x + 1; return x; }
            fn main() { """ + "".join(body) + "println(x); }"
        self.assertEqual(self.output(code), expected + [str(MIN + len(body))])

    def test_constant_divisors_near_powers_of_two_and_exact_multiples(self):
        rng = random.Random(701)
        divisors = {MIN, MAX, *(rng.randrange(MIN, MAX) for _ in range(50))}
        for power in range(63):
            for delta in (-1, 0, 1):
                d = (1 << power) + delta
                if d:
                    divisors.update((d, -d))
        functions, calls, expected = [], [], []
        for i, d in enumerate(sorted(divisors)):
            functions.append(f"fn check{i}(x:i64) {{ println(x/{d}); println(x%{d}); }}")
            multiple = MAX // abs(d) * abs(d)
            for x in (MIN, MIN + 1, -multiple, -multiple + 1, -1, 0, 1,
                      multiple - 1, multiple, MAX, rng.randrange(MIN, MAX)):
                calls.append(f"check{i}({x});")
                result = binary_results(x, d)
                expected.extend((str(i64(result["/"])), str(i64(result["%"]))))
        self.assertEqual(self.output("".join(functions) + "fn main(){" + "".join(calls) + "}"),
                         expected)

    def test_call_order_and_indexed_assignment(self):
        lines = self.output("""
            var n: i64 = 0;
            var data: vec = vec(4);
            fn step() -> i64 { n = n + 1; return n; }
            fn show(a: i64, b: i64, c: i64, d: i64, e: i64, f: i64) {
                println(a); println(b); println(c); println(d); println(e); println(f);
            }
            fn target() -> vec { step(); return data; }
            fn index() -> i64 { data = vec(4); return step(); }
            fn value() -> i64 { data[2] = -1; return step(); }
            fn main() {
                println(n - step());
                println(step() - n);
                println(step() - step());
                println(n == step());
                show(n, step(), n, step() * 10 + step(), n, step());
                n = 0;
                let old = data;
                target()[index()] = value();
                println(old[2]); println(data[2]); println(n);
            }
        """)
        self.assertEqual(lines, ["-1", "0", "-1", "false", "5", "6", "6", "78", "8", "9",
                                 "3", "-1", "3"])

    def test_indexed_updates_preserve_width_and_aliased_operands(self):
        functions, calls, expected = [], [], []
        for kind, mask in (("buf", 255), ("vec32", 0xffffffff), ("vec", -1)):
            slot = "a[indices[i]]"
            body = [f"{slot} = {MAX};", "a[2] = 71;"]
            value = MAX & mask
            for op, term, reverse in (("+", 1, False), ("-", -129, False), ("|", 0x100000003, True),
                                      ("^", "x", False), ("&", -128, True), ("+", "alias[1]", False),
                                      ("-", 128, True)):
                other = {"x": MIN + 93, "alias[1]": value}.get(term, term)
                a, b = (other, value) if reverse else (value, other)
                value = i64(binary_results(a, b)[op] & mask)
                lhs, rhs = (term, slot) if reverse else (slot, term)
                body.append(f"{slot} = {lhs} {op} {rhs}; println(a[1]);")
                expected.append(str(value))
            body.append("println(a[2]);")
            expected.append("71")
            functions.append(f"""
                fn update_{kind}(a:{kind}, alias:{kind}, indices:buf, i:i64, x:i64) {{
                    {" ".join(body)}
                }}
            """)
            calls.append(f"let t_{kind}={kind}(3); update_{kind}(t_{kind},t_{kind},indices,0,{MIN+93});")
        source = "".join(functions) + "fn main(){let indices=buf(1); indices[0]=1;" + "".join(calls) + "}"
        self.assertEqual(self.output(source), expected)

    def test_permuted_arguments_and_nested_calls_keep_all_live_values(self):
        # Exercise all sources for the fifth and sixth argument registers
        # with eight locals live, plus the fully stack-passed convention.
        calls = []
        expected = []
        for a, b in itertools.permutations(range(1, 9), 2):
            calls.append(f"println(pack(bump(), counter, v3, v4, v{a}, v{b}));")
            n = len(calls)
            expected.append(str(n * 110000 + 3400 + a * 10 + b))
        lines = self.output("""
            var counter: i64 = 0;
            fn bump() -> i64 { counter = counter+1; return counter; }
            fn pack(a:i64,b:i64,c:i64,d:i64,e:i64,f:i64) -> i64 {
                return a*100000+b*10000+c*1000+d*100+e*10+f;
            }
            fn all(v1:i64,v2:i64,v3:i64,v4:i64,v5:i64,v6:i64,v7:i64,v8:i64) {
                CALLS
                assert(v1+v2+v3+v4+v5+v6+v7+v8==36);
            }
            fn same(a:str, b:str) -> bool {
                return a == b && len(a)==3 && b[0]==97;
            }
            fn main() {
                all(1,2,3,4,5,6,7,8);
                assert(same("abc", concat("a","bc")));
                assert(!same("def", "def"));
            }
        """.replace("CALLS", "\n".join(calls)))
        self.assertEqual(lines, expected)

    def test_register_arguments_survive_a_crowded_callee_prologue(self):
        # The first parameters can be assigned the incoming fifth and sixth
        # registers. Distinct values expose an overwrite before those are read.
        lines = self.output("""
            fn six(a:i64,b:i64,c:i64,d:i64,e:i64,f:i64) {
                let x = 71;
                let y = 82;
                println(a); println(b); println(c); println(d);
                println(e); println(f); println(x); println(y);
            }
            fn five(a:i64,b:i64,c:i64,d:i64,e:i64) {
                let x = 69;
                let y = 73;
                six(a,b,c,d,e,x);
                println(y);
            }
            fn main() { five(11,22,33,44,55); }
        """)
        self.assertEqual(list(map(int, lines)), [11, 22, 33, 44, 55, 69, 71, 82, 73])

    def test_short_circuit_in_values_and_branches(self):
        expr = "mark(1, a) && (!mark(2, b) || mark(3, c)) || mark(4, a == c)"
        calls = []
        expected = []
        trace = []

        def mark(digit, value):
            trace.append(str(digit))
            return value

        for a, b, c in itertools.product((False, True), repeat=3):
            trace.clear()
            hit = mark(1, a) and (not mark(2, b) or mark(3, c)) or mark(4, a == c)
            digits = "".join(trace)
            expected.extend([str(hit).lower(), digits, digits if hit else "-" + digits])
            calls.append(f"probe({a}, {b}, {c});".lower())

        lines = self.output(f"""
            var trace: i64 = 0;
            fn mark(digit: i64, value: bool) -> bool {{
                trace = trace * 10 + digit;
                return value;
            }}
            fn probe(a: bool, b: bool, c: bool) {{
                trace = 0;
                println({expr});
                println(trace);
                trace = 0;
                if !({expr}) {{ println(-trace); }} else {{ println(trace); }}
            }}
            fn main() {{ {" ".join(calls)} }}
        """)
        self.assertEqual(lines, expected)

    def test_integer_operands_keep_order_and_the_old_destination(self):
        lines = self.output("""
            var step: i64 = 1;
            fn tick() -> i64 { step = step + 1; return step * 10; }
            fn run(y: i64) {
                var x = -9;
                println((tick() + step) + y);
                println(tick() - (step * y));
                x = (x << y) ^ (~x + y);
                println(x);
                x = x - (tick() ^ x);
                println(x);
                println((tick() - step) - y);
                var z = y;
                if x != z { z = x; x = z + y; }
                println(x);
            }
            fn main() { run(67); }
        """)
        x = (-9 << 3) ^ (~(-9) + 67)
        self.assertEqual(lines, list(map(str, [20 + 2 + 67, 30 - 3 * 67, x,
                                              x - (40 ^ x), 50 - 5 - 67,
                                              x - (40 ^ x) + 67])))

    def test_loop_temporaries_survive_recovered_assignments_and_calls(self):
        declarations = "".join(f"let t{k} = i * {k} + x;" for k in range(12))
        total = "+".join(f"t{k}" for k in range(12))
        expected = []
        calls = []
        functions = []
        for j, body in enumerate(["x = x * 3;", "x = bump(x);", "x = x * 3;" * 9]):
            functions.append(f"""
                fn run{j}() {{
                    var x = 7;
                    for i in 0..11 {{
                        {declarations}
                        {body}
                        x = x ^ ({total});
                    }}
                    println(x);
                }}
            """)
            calls.append(f"run{j}();")
            x = 7
            for i in range(11):
                total_value = i64(sum(i * k + x for k in range(12)))
                x = i64(x * 3 ** (9 if j == 2 else 1)) ^ total_value
            expected.append(str(x))
        code = "fn bump(x:i64)->i64 { let y=x*3; return y; }" + "".join(functions)
        self.assertEqual(self.output(code + "fn main() {" + "".join(calls) + "}"), expected)

    def test_postconditions_keep_results_across_calls_and_quantifiers(self):
        # With six inputs a return value can share a dead body local in R8
        # or R9. Extra binders and stack arguments can exhaust the whole bank.
        lines = self.output("""
            pure fn total(a:i64,b:i64,c:i64,d:i64,e:i64,f:i64) -> i64 {
                return a+b+c+d+e+f;
            }
            fn six(a:i64,b:i64,c:i64,d:i64,e:i64,f:i64) -> i64
                ensures total(f,e,d,c,b,a) == result;
                ensures forall(i in 0..3, result+i == a+b+c+d+e+f+i);
            {
                let sum = a+b+c+d+e;
                if f == 0 { return sum; }
                return sum + f;
            }
            fn eight(a:i64,b:i64,c:i64,d:i64,e:i64,f:i64,g:i64,h:i64) -> i64
                ensures total(d,e,f,a,b,c) + g - h == result;
            {
                return six(a,b,c,d,e,f) + g - h;
            }
            fn main() {
                println(six(1,2,3,4,5,6));
                println(eight(9223372036854775807,2,3,4,5,0,7,8));
            }
        """)
        self.assertEqual(lines, ["21", str(i64(MAX + 13))])

    def test_live_values_across_recursive_calls(self):
        def mix(*xs):
            return i64(sum(x * 37 ** i for i, x in enumerate(reversed(xs))))

        def fold(n, a, b, c, d, e):
            seed = mix(a, b, c, d, e, n)
            if not n:
                return seed
            child = fold(n - 1, b, c, d, e, seed)
            return mix(child, a, b, c, d, e) ^ mix(n, a + b, b - c, c * d, d ^ e, e << n)

        lines = self.output("""
            fn mix(a: i64, b: i64, c: i64, d: i64, e: i64, f: i64) -> i64 {
                return ((((a * 37 + b) * 37 + c) * 37 + d) * 37 + e) * 37 + f;
            }
            fn fold(n: i64, a: i64, b: i64, c: i64, d: i64, e: i64) -> i64 {
                if n == 0 { return mix(a, b, c, d, e, n); }
                let p = a + b; let q = b - c; let r = c * d; let s = d ^ e; let t = e << n;
                let child = fold(n - 1, b, c, d, e, mix(a, b, c, d, e, n));
                return mix(child, a, b, c, d, e) ^ mix(n, p, q, r, s, t);
            }
            fn main() {
                var i = 0;
                while i < 12 { println(fold(i, -3, 5, 7, 11, -13)); i = i + 1; }
            }
        """)
        self.assertEqual(lines, [str(fold(i, -3, 5, 7, 11, -13)) for i in range(12)])

    def test_sibling_loops_preserve_outer_values_and_multilimb_carries(self):
        def model(n, seed, shift):
            a = [(seed + j) & 255 for j in range(n)]
            b = [(seed - j) & 0xffffffff for j in range(n)]
            x = seed
            for r in range(3):
                carry = r & 1
                for j in range(n):
                    carry, a[j] = divmod(a[j] + (x & 255) + carry, 256)
                for j in range(n):
                    carry, b[j] = divmod(b[j] + (x & 0xffffffff) + carry, 1 << 32)
                for j in range(n):
                    pair = (b[j] << 8) | a[j]
                    if j & 1:
                        x = i64(x + (pair << (shift & 63)))
                    else:
                        x = i64((x >> (shift & 63)) ^ pair)
                    x = i64(x + carry + r)
            return i64(x ^ seed)

        cases = [(0, MIN, 63), (1, MAX, -1), (17, -1, 65), (34, MIN + 1, 32)]
        calls = "".join(f"println(run({n}, {seed}, {shift}));" for n, seed, shift in cases)
        lines = self.output("""
            fn run(n:i64, seed:i64, shift:i64) -> i64 {
                let a = buf(n);
                let b = vec32(n);
                for j in 0..n { a[j] = seed + j; b[j] = seed - j; }
                var x = seed;
                for r in 0..3 {
                    var carry = r & 1;
                    for j in 0..n {
                        let sum = a[j] + (x & 255) + carry;
                        a[j] = sum;
                        carry = sum >> 8;
                    }
                    for j in 0..n {
                        let sum = b[j] + (x & 0xffffffff) + carry;
                        b[j] = sum;
                        carry = sum >> 32;
                    }
                    for j in 0..n {
                        let pair = (b[j] << 8) | a[j];
                        if (j & 1) != 0 {
                            let value = pair << shift;
                            x = x + value;
                        } else {
                            let value = x >> shift;
                            x = value ^ pair;
                        }
                        x = x + carry + r;
                    }
                }
                return x ^ seed;
            }
            fn main() { """ + calls + " }")
        self.assertEqual(lines, [str(model(*case)) for case in cases])

    def test_memory_and_nested_loop_exits(self):
        def walk(n, stop, words, octets):
            total = 0
            for i in range(1, n + 1):
                if i % 4 == 0:
                    continue
                if i == 13:
                    break
                for j in range(1, len(words) + 1):
                    if j == 4 + i % 3:
                        break
                    if (i + j) % 5 == 0:
                        continue
                    k = (3 * i + j) % len(words)
                    words[k] = i64((words[k] << 17) + i * 193 - j * 257)
                    octets[k] = words[k] & 255
                    total = i64(total + (words[k] ^ octets[k]))
                    if i == stop and j == 2:
                        return total
            return total

        calls = []
        expected = []
        for n, stop in [(0, 0), (6, 5), (9, 0), (20, 0)]:
            words, octets = [0] * 7, bytearray(7)
            expected.append(walk(n, stop, words, octets))
            expected.extend(itertools.chain.from_iterable(zip(words, octets)))
            calls.append(f"probe({n}, {stop});")

        lines = self.output("""
            fn walk(n: i64, stop: i64, words: vec, octets: buf) -> i64 {
                var total = 0;
                var i = 0;
                while i < n decreases n - i; {
                    i = i + 1;
                    if i % 4 == 0 { continue; }
                    if i == 13 { break; }
                    var j = 0;
                    while j < len(words) {
                        j = j + 1;
                        arena {
                            if j == 4 + i % 3 { break; }
                            if (i + j) % 5 == 0 { continue; }
                            let k = (3 * i + j) % len(words);
                            words[k] = (words[k] << 17) + i * 193 - j * 257;
                            let word = words[k];
                            octets[k] = word;
                            total = total + (words[k] ^ octets[k]);
                            if i == stop && j == 2 { return total; }
                        }
                    }
                }
                return total;
            }
            fn probe(n: i64, stop: i64) {
                let words = vec(7); let octets = buf(7);
                println(walk(n, stop, words, octets));
                var k = 0;
                while k < len(words) {
                    println(words[k]); println(octets[k]); k = k + 1;
                }
            }
            fn main() { """ + " ".join(calls) + " }")
        self.assertEqual(lines, list(map(str, expected)))

    def test_compacted_frames_preserve_contracts_matches_and_stacked_parameters(self):
        source = """
            struct Pack { bytes: buf, vals: vec, stamp: i64 }
            struct Pair { x: i64, y: i64 }
            enum Choice[T] { None, One(T), Two(T, i64, i64) }
            enum Tag { Empty, Leaf(i64), Branch(i64, i64, i64, i64), Arr(vec, i64) }

            fn side(x: i64) -> i64 {
                return (x * 1103515245 + 12345) ^ (x >> 3);
            }

            // Stacked parameters, old(record), old(buf), decreases, ensures, local values,
            // sibling blocks, and a spilled result when all registers stay live in ensures.
            fn contract_stack(
                n: i64, p: Pack, b: buf, k3: i64, k4: i64, k5: i64, k6: i64,
                k7: i64, k8: i64, k9: i64, k10: i64, bad: bool
            ) -> i64
                requires n >= 0 && len(p.bytes) >= 4 && len(p.vals) >= 4 && len(b) >= 4;
                modifies p, b;
                decreases n;
                ensures p.stamp == old(p).stamp && p.bytes[0] == ((old(p).bytes[0] + n) & 255);
                ensures b[0] == ((old(b)[0] + n) & 255);
                ensures forall(i in 0..4, p.vals[i] == old(p).vals[i] + n * (i + 1));
                ensures result == k3 + k4 + k5 + k6 + k7 + k8 + k9 + k10 + n;
            {
                let local_arr = vec(4);
                let local_pair = Pair(k3 + k7, k4 + k8);
                local_arr[0] = local_pair.x;
                local_arr[1] = local_pair.y;
                var acc = local_arr[0] + local_arr[1];
                if n == 0 {
                    let base = k3 + k4 + k5 + k6 + k7 + k8 + k9 + k10;
                    return if bad { base + 1 } else { base };
                }
                if (n & 1) == 0 {
                    let t0 = k3 ^ k9; let t1 = t0 + k10; let t2 = t1 ^ acc; let t3 = t2 + k5;
                    acc = acc + (t3 & 7);
                } else {
                    let u0 = k6 ^ k8; let u1 = u0 + k4; let u2 = u1 ^ acc; let u3 = u2 + k7;
                    acc = acc - (u3 & 7);
                }
                p.bytes[0] = p.bytes[0] + 1;
                b[0] = b[0] + 1;
                for i in 0..4 { p.vals[i] = p.vals[i] + (i + 1); }
                let sub = contract_stack(n - 1, p, b, k3, k4, k5, k6, k7, k8, k9, k10, false);
                return if bad { sub + 2 } else { sub + 1 };
            }

            // old(record) inside a loop invariant with an arena before and local array after.
            fn invariant_old_record(p: Pack, n: i64) -> i64
                requires n >= 0 && len(p.vals) >= 2 && len(p.bytes) >= 2;
                modifies p;
                ensures p.vals[0] == old(p).vals[0] + n;
            {
                var acc = 0;
                arena { let s = vec(4); s[0] = n; acc = acc + s[0]; }
                var i = 0;
                while i < n
                    invariant i >= 0 && i <= n && p.vals[0] == old(p).vals[0] + i;
                    decreases n - i;
                {
                    if (i & 1) == 0 {
                        let a0 = i + 1; let a1 = a0 * 3; let a2 = a1 ^ acc;
                        acc = acc + (a2 & 15);
                    } else {
                        let b0 = i + 2; let b1 = b0 * 5; let b2 = b1 ^ acc;
                        acc = acc ^ (b2 & 15);
                    }
                    p.vals[0] = p.vals[0] + 1;
                    i = i + 1;
                }
                let tail = vec(4);
                tail[0] = acc;
                return tail[0] + p.vals[0];
            }

            fn match_and_ensures(c: Choice[i64], a0: i64, a1: i64, a2: i64, a3: i64, a4: i64, a5: i64, a6: i64) -> i64
                ensures match c {
                    None => { result == a0 + a1 + a2 + a3 + a4 + a5 + a6 },
                    One(x) => { result == x + a0 + a1 + a2 + a3 + a4 + a5 + a6 },
                    Two(x, y, z) => { result == x + y + z + a0 + a1 + a2 + a3 + a4 + a5 + a6 },
                };
            {
                let copy = match c {
                    None => { None() },
                    One(x) => { One(x) },
                    Two(x, y, z) => { Two(x, y, z) },
                };
                let delta = match copy {
                    None => { 0 },
                    One(x) => { x },
                    Two(x, y, z) => { x + y + z },
                };
                return delta + a0 + a1 + a2 + a3 + a4 + a5 + a6;
            }

            fn match_arms_and_scaled(t: Tag, a: vec, s: str) -> i64 {
                var total = 0;
                match t {
                    Empty => { total = side(len(s)); }
                    Leaf(v) => { total = v + side(v) + count_if(i in 0..len(s), s[i] == 'a'); }
                    Branch(x, _, y, z) => { total = x + y + z + side(x + y) + side(y + z); }
                    Arr(v, bias) => {
                        for i in 0..len(v) { v[i] = i + bias; }
                        for i in 0..len(v) { total = total + v[i]; }
                        total = total + bias;
                    }
                }
                var k = 0;
                while k < 12 {
                    let i = k % ((len(a) - 2) / 2);
                    var p = i * 2 + 1;
                    if a[p] < a[p + 1] { p = p + 1; }
                    total = total + a[p];
                    k = k + 1;
                }
                return total;
            }

            fn main() {
                let bad = argc() > 1 && arg(1) == "fail";
                let p = Pack(buf(4), vec(4), 99);
                let b = buf(4);
                println(contract_stack(4, p, b, 1, 2, 3, 4, 5, 6, 7, 8, bad));
                println(invariant_old_record(p, 5));
                println(match_and_ensures(None[i64](), 1, 2, 3, 4, 5, 6, 7));
                println(match_and_ensures(One[i64](10), 1, 2, 3, 4, 5, 6, 7));
                println(match_and_ensures(Two[i64](3, 4, 5), 1, 2, 3, 4, 5, 6, 7));
                let arr = vec(32);
                for i in 0..32 { arr[i] = (i * 37 + 11) % 53; }
                println(match_arms_and_scaled(Empty(), arr, "abracadabra"));
                println(match_arms_and_scaled(Leaf(9), arr, "abracadabra"));
                println(match_arms_and_scaled(Branch(2, 4, 6, 8), arr, "abracadabra"));
                println(match_arms_and_scaled(Arr(vec(16), 3), arr, "abracadabra"));
            }
        """
        lines = self.output(source)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "test.gd"
            path.write_text(source, encoding="utf-8")
            scalar = Path(directory) / "scalar"
            native = Path(directory) / "native"
            subprocess.run([COMPILER, "--scalar", "-o", scalar, path], check=True, timeout=10)
            subprocess.run([COMPILER, "-o", native, path], check=True, timeout=10)
            ref = subprocess.run([scalar], capture_output=True, text=True, timeout=10)
            self.assertEqual((ref.returncode, ref.stderr), (0, ""))
            self.assertEqual(lines, ref.stdout.splitlines())
            fail = subprocess.run([native, "fail"], capture_output=True, text=True, timeout=10)
            self.assertEqual(fail.returncode, 101)
            self.assertIn("postcondition failed", fail.stderr)

    @unittest.skipUnless(sys.platform == "linux", "RLIMIT_STACK check targets native Linux x86-64")
    def test_compacted_recursive_frames_survive_tight_stack(self):
        siblings = "\n".join(
            f"if (n & 31) == {b} {{ let a = x + {b}; let b1 = a ^ (n * 3); let c = b1 + {b + 1}; x = x + c + a; }}"
            for b in range(32)
        )
        variants = ", ".join(f"V{i}(i64, i64, i64)" for i in range(16))
        makers = "\n".join(f"if (k & 15) == {i} {{ return V{i}(k, k + 1, k + 2); }}" for i in range(15))
        arms = "\n".join(f"V{i}(a, b, c) => {{ let t = a * 3 + b * 5 + c * 7 + {i}; r = r ^ (t + a - b + c); }}" for i in range(16))
        temps = "\n".join(
            f"let t{i} = (t{i - 1} * 31 + {'seed' if i == 1 else f't{i - 2}'} + {i}) ^ (t{i - 1} >> 3);"
            for i in range(1, 36)
        )
        source = f"""
            enum Msg {{ {variants} }}
            fn make_msg(k: i64) -> Msg {{ {makers}\n return V15(k, k + 1, k + 2); }}
            fn rec_siblings(n: i64, acc: i64) -> i64 {{
                if n <= 0 {{ return acc; }}
                var x = acc;
                {siblings}
                return rec_siblings(n - 1, x) + 1;
            }}
            fn rec_match(n: i64, acc: i64) -> i64 {{
                if n <= 0 {{ return acc; }}
                let m = make_msg(n);
                var r = acc;
                match m {{ {arms} }}
                return rec_match(n - 1, r) + 1;
            }}
            fn rec_temps(n: i64, seed: i64) -> i64 {{
                if n <= 0 {{ return seed; }}
                let t0 = seed ^ n;
                {temps}
                return rec_temps(n - 1, t35) ^ 1;
            }}
            fn main() {{
                let n = parse_int(arg(1));
                println(rec_siblings(n, 7));
                println(rec_match(n, 1));
                println(rec_temps(n, 42));
            }}
        """
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "tight.gd"
            path.write_text(source, encoding="utf-8")
            native = Path(directory) / "native"
            scalar = Path(directory) / "scalar"
            subprocess.run([COMPILER, "-o", native, path], check=True, timeout=10)
            subprocess.run([COMPILER, "--scalar", "-o", scalar, path], check=True, timeout=10)
            expected = subprocess.run([scalar, "800"], capture_output=True, text=True, timeout=10)
            self.assertEqual((expected.returncode, expected.stderr), (0, ""))

            def limit_stack():
                resource.setrlimit(resource.RLIMIT_STACK, (160 * 1024, 160 * 1024))

            tight = subprocess.run([native, "800"], preexec_fn=limit_stack,
                                   capture_output=True, text=True, timeout=10)
            self.assertEqual((tight.returncode, tight.stderr), (0, ""))
            self.assertEqual(tight.stdout, expected.stdout)

    def test_expression_match_liveness_and_overflow_traps(self):
        # Prior operands, compacted spill slots, array pointers, inline leaves,
        # scaled_selection cursors, nested matches, quantifiers, while conditions
        # and structural equality inside match arms must not be clobbered.
        source = """
            struct Pair { a: i64, b: i64 }
            enum M { One(i64), Two(i64, i64) }
            fn touch(x: i64) -> i64 { return x ^ 12345; }
            fn add2(p: i64, q: i64) -> i64 { return p + q; }
            fn binop_case(m: M, k0: i64, k1: i64, k2: i64, k3: i64, k4: i64) -> i64 {
                let v = k0 * 10 + 7;
                let r = v + match m {
                    One(x) => { x * 3 + 1 },
                    Two(y, z) => { y * 5 + z * 7 },
                };
                let a = k1 + 1; let b = k2 + 2; let c = k3 + 3; let d = k4 + 4;
                return r + a + b + c + d;
            }
            fn index_case(m: M, k0: i64, k1: i64, k2: i64, k3: i64, k4: i64) -> i64 {
                let arr = vec(4);
                arr[2] = 333;
                let r = arr[match m { One(x) => { x & 3 }, Two(y, z) => { (y + z) & 3 } }];
                let a = k0 + 1; let b = k1 + 2; let c = k2 + 3; let d = k3 + 4; let e = k4 + 5;
                return r + a + b + c + d + e;
            }
            fn scaled_case(m: M, a: vec32, n: i64) -> i64 {
                var acc = 0; var j = 0;
                while j < n {
                    let i = (j + 1) & 3;
                    acc = acc + i + i + i + i + i + i + i + i;
                    var p = i * 2 + 1;
                    if (match m { One(x) => { x + x + x + x + x + x + x + x > 0 }, Two(y, z) => { y + z > 0 } }) && a[p] < a[p + 1] {
                        p = p + 1;
                    }
                    acc = acc + p + a[p];
                    j = j + 1;
                }
                return acc;
            }
            fn spill_case(m: M, p0: i64, p1: i64, p2: i64, p3: i64, p4: i64, p5: i64, p6: i64, p7: i64) -> i64 {
                var hot = 0; var i = 0;
                while i < 10 { hot = hot + p0 + p1 + p2 + p3 + p4 + p5 + p6 + p7; i = i + 1; }
                let v = touch(p0) + 1000;
                let r = v + match m { One(x) => { x + 1 }, Two(y, z) => { y + z } };
                return hot + r + p0 + p1 + p2 + p3 + p4 + p5 + p6 + p7;
            }
            fn inline_case(m: M, k0: i64, k1: i64, k2: i64, k3: i64, k4: i64) -> i64 {
                let v = k0 * 1000 + 7;
                let r = add2(v, match m { One(x) => { x * 3 + 1 }, Two(y, z) => { y * 5 + z } });
                let a = k1 + 1; let b = k2 + 2; let c = k3 + 3; let d = k4 + 4;
                return r + a + b + c + d;
            }
            fn nested_quant_and_eq(m1: M, m2: M, k0: i64, k1: i64, k2: i64, k3: i64) -> i64 {
                let v = k0 * 17 + 3;
                let a = vec(4);
                for i in 0..4 { a[i] = i + 1; }
                let nested = v + match m1 {
                    One(x) => { x + match m2 { One(y) => { y * 2 }, Two(p, q) => { p + q } } },
                    Two(x, y) => { x * 3 + y },
                };
                let qv = k1 * 13 + 5;
                let qr = qv + fold_left(i in 0..4, s = 0, s + a[i] + match m2 { One(y) => { y }, Two(p, q) => { p + q } });
                var acc = 0;
                var w = 0;
                let wk = k2 * 11 + 2;
                while w < 2 && (wk + match m1 { One(x) => { x }, Two(x, y) => { x + y } }) > 0 {
                    acc = acc + wk + w;
                    w = w + 1;
                }
                match m1 {
                    One(x) => {
                        let p1 = Pair(x, k3);
                        let p2 = Pair(x, k3);
                        if p1 == p2 { acc = acc + x * 7; }
                    }
                    Two(x, y) => { acc = acc + x + y; }
                }
                return nested + qr + acc + k3;
            }
            fn overflow_case(m: M, k0: i64, k1: i64, k2: i64, k3: i64, k4: i64) -> i64 {
                let v = k0 + 9223372036854775800;
                let r = checked_add(v, match m { One(x) => { x }, Two(y, z) => { y + z } });
                let a = k1 + 1; let b = k2 + 2; let c = k3 + 3; let d = k4 + 4;
                return r + a + b + c + d;
            }
            fn main() {
                if argc() > 1 {
                    println(overflow_case(One(10), 0, 2, 3, 4, 5));
                    return;
                }
                let a = vec32(16);
                for j in 0..16 { a[j] = j * 7 + 1; }
                println(binop_case(One(100), 1, 2, 3, 4, 5));
                println(index_case(One(2), 1, 2, 3, 4, 5));
                println(scaled_case(One(5000000), a, 4));
                println(spill_case(One(7), 1, 2, 3, 4, 5, 6, 7, 8));
                println(inline_case(One(10), 1, 2, 3, 4, 5));
                println(nested_quant_and_eq(One(9), Two(4, 5), 2, 3, 4, 5));
            }
        """
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ematch.gd"
            path.write_text(source, encoding="utf-8")
            scalar = Path(directory) / "scalar"
            native = Path(directory) / "native"
            subprocess.run([COMPILER, "--scalar", "-o", scalar, path], check=True, timeout=10)
            subprocess.run([COMPILER, "-o", native, path], check=True, timeout=10)
            ref = subprocess.run([scalar], capture_output=True, text=True, timeout=10)
            got = subprocess.run([native], capture_output=True, text=True, timeout=10)
            self.assertEqual((ref.returncode, ref.stderr), (0, ""))
            self.assertEqual((got.returncode, got.stdout, got.stderr),
                             (ref.returncode, ref.stdout, ref.stderr))
            trap = subprocess.run([native, "trap"], capture_output=True, text=True, timeout=10)
            self.assertEqual(trap.returncode, 101)
            self.assertIn("overflow", trap.stderr)


    def test_regalloc_ematch_scopes_volatile_arms_and_fallback_frames(self):
        # Covers paths orthogonal to test_expression_match_liveness_and_overflow_traps:
        # scan_pos==0 S_RETURN nested E_MATCH, S_SET/index-store/S_MATCH-subject/K_IF
        # with E_MATCH, while invariant+decreases+ghost invariant E_MATCH, call-free
        # S_MATCH volatile pattern fields with packed_flags/stack-struct, 6-arg R8/R9
        # pass_args with E_MATCH, 7-param fast-path E_MATCH, and stacked old(record)
        # compact_frame fallback.
        source = """
            struct Flat { b: buf, v: vec, k: i64 }
            struct Pair { x: i64, y: i64 }
            enum E { None, One(i64), Two(i64, i64) }

            pure fn pfn(x: i64) -> i64 { return (x * 17 + 3) ^ 9; }
            fn take6(a: i64, b: i64, c: i64, d: i64, e: i64, f: i64) -> i64 {
                return a + b * 3 + c * 5 + d * 7 + e * 11 + f * 13;
            }

            fn ret_zero_pos(m1: E, m2: E, k0: i64, k1: i64, k2: i64, k3: i64, k4: i64) -> i64 {
                return match m1 {
                    None => { k0 + k1 + k2 + k3 + k4 },
                    One(a) => { a + match m2 { None => { 1 }, One(x) => { x * 3 }, Two(y, z) => { y + z } } + k0 + k1 + k2 + k3 + k4 },
                    Two(b, c) => { b + c + k0 + k1 + k2 + k3 + k4 },
                };
            }

            fn stmt_and_while_rules(m1: E, m2: E, arr: vec, n: i64, k0: i64, k1: i64, k2: i64, k3: i64, k4: i64) -> i64
                requires n >= 0 && len(arr) >= 8;
            {
                let v = k0 * 10 + 7;
                let idx = k0 & 7;
                arr[idx] = match m1 { None => { 1 }, One(x) => { x * 5 }, Two(x, y) => { x + y } };
                var acc = v;
                acc = acc + match m2 { None => { 2 }, One(x) => { x * 3 }, Two(x, y) => { x - y } };
                let cy = k1 * 7 + 3;
                let cn = k2 * 11 + 5;
                acc = acc + (if v < match m1 { None => { 0 }, One(x) => { x * 2 }, Two(x, y) => { x + y } } { cy } else { cn });
                match (if (v + match m1 { None => { 0 }, One(x) => { x }, Two(x, y) => { x + y } }) > 0 { m2 } else { m1 }) {
                    None => { acc = acc + 1; }
                    One(x) => { acc = acc + x + k3; }
                    Two(x, y) => { acc = acc + x * 2 + y + k4; }
                }
                var i = 0;
                while i < n
                    invariant i >= 0 && (v + match m1 { None => { 0 }, One(x) => { x - x }, Two(x, y) => { y - y } }) == v;
                    ghost invariant match m2 { None => { i >= 0 }, One(gx) => { gx == gx }, Two(ga, gb) => { ga + gb == ga + gb } };
                    decreases (n - i) + match m2 { None => { 0 }, One(dx) => { dx - dx }, Two(da, db) => { da - da } };
                {
                    acc = acc + arr[idx] + i;
                    i = i + 1;
                }
                return acc + take6(
                    match m1 { None => { 1 }, One(x) => { x }, Two(x, y) => { x + y } },
                    k0, k1, k2, k3,
                    match m2 { None => { 2 }, One(x) => { x * 2 }, Two(x, y) => { x + y } }
                );
            }

            fn smatch_volatile_flags(e: E, k0: i64, k1: i64, k2: i64, k3: i64, k4: i64, k5: i64) -> i64 {
                let flags = buf(64);
                var st = 2;
                while st < 8 {
                    var j = st * st;
                    while j < 64 { flags[j] = 1; j = j + st; }
                    st = st + 1;
                }
                var hot = 0; var r = 0;
                while r < 6 { hot = hot + k0 + k1 + k2 + k3 + k4 + k5; r = r + 1; }
                var out = 0;
                match e {
                    None => { out = k0; }
                    One(a) => {
                        let tmp = vec(4);
                        tmp[0] = a + k0;
                        tmp[1] = flags[a & 63] + flags[(a + 13) & 63];
                        let pr = Pair(tmp[0], tmp[1]);
                        out = pr.x + pr.y + a * 3;
                    }
                    Two(a, b) => {
                        let pr = Pair(a + flags[a & 63], b + flags[b & 63]);
                        out = pr.x + pr.y + a * 2 + b * 3;
                    }
                }
                return hot + out + k0 + k1 + k2 + k3 + k4 + k5;
            }

            fn stacked7_fast(p0: i64, p1: i64, p2: i64, p3: i64, p4: i64, p5: i64, e: E) -> i64 {
                return p0 + p4 + match e { None => { 1 }, One(x) => { x * 3 }, Two(a, b) => { a + b } };
            }

            fn stacked8_old_rec_fallback(
                r: Flat, n: i64, p2: i64, p3: i64, p4: i64, p5: i64, p6: i64, p7: i64
            ) -> i64
                requires n >= 0 && len(r.b) >= 2 && len(r.v) >= 2;
                modifies r;
                decreases n;
                ensures r.v[0] == old(r).v[0] + n && r.k == old(r).k;
                ensures result == r.v[0] + p2 + p3 + p4 + p5 + p6 + p7 + pfn(n);
            {
                if n == 0 { return r.v[0] + p2 + p3 + p4 + p5 + p6 + p7 + pfn(0); }
                r.v[0] = r.v[0] + 1;
                let _ = stacked8_old_rec_fallback(r, n - 1, p2, p3, p4, p5, p6, p7);
                return r.v[0] + p2 + p3 + p4 + p5 + p6 + p7 + pfn(n);
            }

            fn divzero_case(m: E, k0: i64, k1: i64, k2: i64, k3: i64, k4: i64) -> i64 {
                let v = k0 + 100;
                let r = v / match m { None => { 0 }, One(x) => { x }, Two(y, z) => { y - z } };
                let a = k1 + 1; let b = k2 + 2; let c = k3 + 3; let d = k4 + 4;
                return r + a + b + c + d;
            }

            fn main() {
                if argc() > 1 {
                    println(divzero_case(Two(5, 5), 1, 2, 3, 4, 5));
                    return;
                }
                let arr = vec(8);
                let fl = Flat(buf(4), vec(4), 99);
                println(ret_zero_pos(One(1000), Two(10, 20), 1, 2, 3, 4, 5));
                println(stmt_and_while_rules(One(17), Two(9, 4), arr, 4, 1, 2, 3, 4, 5));
                println(smatch_volatile_flags(One(19), 1, 2, 3, 4, 5, 6));
                println(smatch_volatile_flags(Two(19, 29), 1, 2, 3, 4, 5, 6));
                println(stacked7_fast(10, 20, 30, 40, 50, 60, Two(7, 9)));
                println(stacked8_old_rec_fallback(fl, 4, 1, 2, 3, 4, 5, 6));
            }
        """
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "recheck.gd"
            path.write_text(source, encoding="utf-8")
            scalar = Path(directory) / "scalar"
            native = Path(directory) / "native"
            debug = Path(directory) / "debug"
            subprocess.run([COMPILER, "--scalar", "-o", scalar, path], check=True, timeout=10)
            subprocess.run([COMPILER, "-o", native, path], check=True, timeout=10)
            subprocess.run([COMPILER, "--debug", "-o", debug, path], check=True, timeout=10)
            ref = subprocess.run([scalar], capture_output=True, text=True, timeout=10)
            self.assertEqual((ref.returncode, ref.stderr), (0, ""))
            for binary in (native, debug):
                got = subprocess.run([binary], capture_output=True, text=True, timeout=10)
                self.assertEqual((got.returncode, got.stdout, got.stderr),
                                 (ref.returncode, ref.stdout, ref.stderr))
            trap = subprocess.run([native, "trap"], capture_output=True, text=True, timeout=10)
            self.assertEqual(trap.returncode, 101)

if __name__ == "__main__":
    unittest.main()
