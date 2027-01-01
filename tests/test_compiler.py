"""Public compiler semantics, diagnostics, ELF and cross-stage acceptance."""

import json
from pathlib import Path
import resource
import struct
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
GORDONC = ROOT / "bin/gordonc"
CLI = ROOT / "bin/gordon"


def memory_limit():
    resource.setrlimit(resource.RLIMIT_AS, (12 << 20, 12 << 20))


class Native(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="gordon native ")
        self.addCleanup(tmp.cleanup)
        self.cwd = Path(tmp.name)
        self.main = self.cwd / "main.gd"
        self.binary = self.cwd / "program"

    def invoke(self, *cmd, status=0, **options):
        run = subprocess.run(cmd, cwd=self.cwd, capture_output=True, timeout=10, **options)
        self.assertEqual(run.returncode, status, (cmd, run.stderr))
        return run

    def compile(self, source):
        self.main.write_text(source, "utf-8")
        self.invoke(CLI, "build", self.main, "-o", self.binary)
        return self.binary

    def test_relocatable_native_executable_is_deterministic_and_freestanding(self):
        source = 'fn main() -> i64 { println(arg(1)); return 23; }'
        program = self.compile(source)
        data = program.read_bytes()
        self.assertEqual(self.invoke(program, "你好", status=23, env={}).stdout, "你好\n".encode())
        second = self.cwd / "copy.gd"
        second.write_text(source + '\n// name and line numbers are not part of the image\n')
        self.invoke(GORDONC, second, "-o", "copy")
        self.assertEqual((self.cwd / "copy").read_bytes(), data)
        self.assertTrue(data.startswith(b"\x7fELF\x02\x01"))
        etype, machine = struct.unpack_from("<HH", data, 16)
        self.assertEqual((etype, machine), (3, 62))
        start, = struct.unpack_from("<Q", data, 32)
        size, count = struct.unpack_from("<HH", data, 54)
        for i in range(count):
            kind, flags = struct.unpack_from("<II", data, start + i * size)
            self.assertNotIn(kind, (2, 3), "no dynamic linker or interpreter")
            self.assertNotEqual(flags & 3, 3, "a segment is both writable and executable")

    def test_monotonic_clock_is_bounded_by_host_readings_and_excluded_from_proofs(self):
        executable = self.compile("""
            fn main() {
                let before = monotonic_ns();
                arena {
                    let now = monotonic_ns();
                    println(before);
                    println(now);
                }
            }
        """)
        start = time.monotonic_ns()
        first, second = map(int, self.invoke(executable).stdout.split())
        end = time.monotonic_ns()
        self.assertLessEqual(start, first)
        self.assertLessEqual(first, second)
        self.assertLessEqual(second, end)
        rejected = self.invoke(CLI, "verify", self.main, "--allow-io", status=1)
        self.assertIn(b"monotonic_ns", rejected.stderr)

    def test_multi_file_forward_calls_recursion_and_entry_selection(self):
        self.main.write_text("""
            fn odd(x: i64) -> bool {
                if x == 0 { return false; }
                return even(x - 1);
            }
            fn main() { println(odd(N)); }
        """)
        other = self.cwd / "library.gd"
        other.write_text("""
            const N: i64 = BASE * 2 + 1;
            fn even(x: i64) -> bool {
                if x == 0 { return true; }
                return odd(x - 1);
            }
            fn check_even() { println(even(N)); }
            const BASE: i64 = 13;
        """)
        for inputs in ((self.main, other), (other, self.main)):
            self.invoke(GORDONC, *inputs, "-o", self.binary)
            self.assertEqual(self.invoke(self.binary).stdout, b"true\n")
            self.invoke(GORDONC, "--entry", "check_even", "-o", self.binary, *inputs)
            self.assertEqual(self.invoke(self.binary).stdout, b"false\n")

    def test_qualified_definitions_bind_by_their_entire_path(self):
        program = self.compile("""
            const a::size: i64 = 7;
            const b::size: i64 = 8;
            enum net::Event { net::Data(i64), net::Closed }
            fn net::event::value(e:net::Event) -> i64 {
                match e {
                    net::Data(x) => { return x; }
                    net::Closed => { return -1; }
                }
            }
            fn main() {
                println(net::event::value(net::Data(a::size+b::size)));
                println(net::event::value(net::Closed()));
            }
        """)
        self.assertEqual(self.invoke(program).stdout, b"15\n-1\n")
        for source in ("fn main() { let a::b = 1; }", "struct S { a::b: i64 }",
                       "fn main() { for a::b in 0..2 {} }", "fn f(a::b: i64) {}",
                       "fn missing::() {}", "fn bad::2nd() {}", "fn a::b() {} fn a::b() {}"):
            self.main.write_text(source)
            self.invoke(GORDONC, "--check", "--lib", self.main, status=1)

    def test_output_aliases_cannot_replace_a_source_and_missing_file_is_named(self):
        source = "fn main() {}"
        self.main.write_text(source)
        link = self.cwd / "link"
        link.symlink_to(self.main)
        self.binary.hardlink_to(self.main)
        for path in (self.main, "./main.gd", link, self.binary):
            error = self.invoke(GORDONC, "-o", path, self.main, status=1)
            self.assertIn(b"overwrite", error.stderr)
            self.assertEqual(self.main.read_text(), source)
        self.assertTrue(link.is_symlink())
        missing = self.invoke(GORDONC, "--check", "missing.gd", status=101)
        self.assertIn(b"missing.gd", missing.stderr)

    def test_unrepresentable_global_mapping_is_a_compile_error(self):
        for kind in ("vec", "buf"):
            limit = ((1 << 63) - 4136) // (8 if kind == "vec" else 1)
            for n, status in ((limit, 0), (limit + 1, 1), ((1 << 63) - 1, 1)):
                self.main.write_text(f"var g: {kind} = {kind}({n}); fn main() {{}}")
                run = self.invoke(GORDONC, "--check", self.main, status=status)
                if status:
                    self.assertIn(b"allocation size", run.stderr)

    def test_constant_lengths_and_short_circuit_match_runtime_evaluation(self):
        program = self.compile(r'''
            const SIZE: i64 = len(NAME);
            const OK: bool = true || 1 / 0 == 0;
            const SKIP: bool = !OK && (1 % 0 == 0);
            var data: buf = buf(len(NAME));
            const NAME: str = "ab\0汉";
            fn main() {
                assert(OK && !SKIP);
                println(SIZE);
                println(len(data));
            }
        ''')
        self.assertEqual(self.invoke(program).stdout, b"6\n6\n")
        for rhs, message in (("false || 1/0 == 0", "constant initializer"),
                             ("true || 1", "expected bool")):
            self.main.write_text(f"const OK: bool = {rhs}; fn main() {{}}")
            run = self.invoke(GORDONC, "--check", self.main, status=1)
            self.assertIn(message, run.stderr.decode())

    def test_forward_constant_chains_follow_only_selected_dependencies(self):
        chain = [f"const N{i}:i64 = N{i+1} + 1;" for i in range(1024)]
        program = """
            var data:buf = buf(if ENABLED { N0 } else { 1 / 0 });
            const ENABLED:bool = ONE == 1 || 1 / 0 == 0;
            const ONE:i64 = 1;
            fn main() { println(len(data)); }
        """
        declarations = [*chain, "const N1024:i64 = 1;"]
        for source in (program + "\n".join(declarations), "\n".join(reversed(declarations)) + program):
            executable = self.compile(source)
            self.assertEqual(self.invoke(executable).stdout, b"1025\n")
        self.main.write_text(program + "\n".join([*chain, "const N1024:i64 = N0;"]))
        result = self.invoke(GORDONC, "--check", self.main, status=1)
        self.assertIn(b"cyclic constant: N0", result.stderr)

    def test_constant_expression_depth_is_local_to_each_declaration(self):
        # Parentheses split the operator chain below the parser's own limit.
        def expression(start):
            return "(" + start + "+1" * 256 + ")" + "+1" * 255

        source = (f"const TOTAL:i64={expression('BASE')};"
                  f"const BASE:i64={expression('0')};"
                  "fn main() { println(TOTAL); }")
        self.assertEqual(self.invoke(self.compile(source)).stdout, b"1022\n")
        self.main.write_text(source.replace(";const BASE", "+1;const BASE"))
        result = self.invoke(GORDONC, "--check", self.main, status=1)
        self.assertIn(b"constant expression too deep", result.stderr)

    def test_loop_comparisons_preserve_checked_operands_on_the_right_edge(self):
        program = self.compile("""
            fn copy(a:vec, b:vec, limit:i64, stop:i64) {
                var i = 0;
                while i + 2 <= limit {
                    let next = i + 2;
                    if stop == a[i] { break; }
                    b[i] = a[i];
                    i = next;
                }
            }
            fn main() {
                let a = vec(5);
                a[0] = -9223372036854775808;
                a[2] = 4711;
                let b = vec(parse_int(arg(1)));
                copy(a, b, 6, 0);
                println(b[0]);
                println(b[2]);
            }
        """)
        self.assertEqual(self.invoke(program, "3").stdout, b"-9223372036854775808\n4711\n")
        failed = self.invoke(program, "2", status=101)
        self.assertIn(b"index out of bounds", failed.stderr)
        self.assertEqual(failed.stdout, b"")

    def test_copying_a_compared_right_operand_still_checks_the_destination(self):
        self.main.write_text("""
            fn copy(a:vec32, b:vec, out:vec, j:i64) {
                var i = 0;
                while i < len(a) {
                    if a[i] < b[i] { break; }
                    out[j] = b[i];
                    i = i + 1;
                }
            }
            fn main() {
                let a = vec32(2);
                let b = vec(2);
                let out = vec(1);
                b[0] = -9123456789;
                b[1] = 17;
                copy(a,b,out,parse_int(arg(1)));
                println(out[0]);
            }
        """)
        for flags in ((), ("--scalar",)):
            self.invoke(GORDONC, *flags, self.main, "-o", self.binary)
            self.assertEqual(self.invoke(self.binary, "0").stdout, b"-9123456789\n")
            for index in ("-1", "1"):
                failed = self.invoke(self.binary, index, status=101)
                self.assertIn(b"index out of bounds", failed.stderr)
                self.assertEqual(failed.stdout, b"")

    def test_indexed_right_operand_keeps_left_value_and_observes_its_writes(self):
        program = self.compile("""
            fn update(a:vec) -> i64 {
                a[0] = 4294967303;
                println("updated");
                return 100;
            }
            fn diff(a:vec, i:i64) -> i64 { return update(a) - a[i]; }
            fn prefix(a:vec32, b:buf) -> i64 {
                var total = 0;
                var j = 0;
                while j < len(a) {
                    if a[j] <= b[j] { break; }
                    let larger = a[j];
                    total = total + larger - b[j];
                    j = j + 1;
                }
                return total;
            }
            fn main() {
                let i = parse_int(arg(1));
                let a = vec(1);
                println(diff(a, i));
                let bytes = buf(2);
                let words = vec32(2);
                bytes[0] = 255;
                words[0] = -1;
                println(prefix(words, bytes));
                let bits = buf(99);
                var j = 1;
                while j < 99 { bits[j] = 1; j = j + 2; }
                j = 65;
                println((j * 2) - bits[j]);
            }
        """)
        self.assertEqual(self.invoke(program, "0").stdout, b"updated\n-4294967203\n4294967040\n129\n")
        for index in ("-1", "1"):
            failed = self.invoke(program, index, status=101)
            self.assertEqual(failed.stdout, b"updated\n")
            self.assertIn(b"index out of bounds", failed.stderr)

    def test_scaled_selection_keeps_ties_and_skips_the_final_neighbor(self):
        self.main.write_text("""
            fn pairs(a:vec32) {
                for i in 0..(len(a)+1)/2 {
                    var p = i*2;
                    if p+1 < len(a) && a[p+1] > a[p] { p = p+1; }
                    println(p);
                    println(a[p]);
                }
            }
            fn pick(b:buf, i:i64) -> i64 {
                var p = i*4+1;
                if b[p] <= b[p+2] { p = p+2; }
                return p;
            }
            fn main() {
                let a = vec32(5);
                a[1] = 0xffffffff;
                a[2] = 7;
                a[3] = 7;
                a[4] = 9;
                pairs(a);
                let b = buf(8);
                b[5] = 255;
                println(pick(b,0));
                println(pick(b,1));
            }
        """)
        for flags in ((), ("--scalar",)):
            self.invoke(GORDONC, *flags, self.main, "-o", self.binary)
            self.assertEqual(self.invoke(self.binary).stdout, b"1\n4294967295\n2\n7\n4\n9\n3\n5\n")

    def test_scaled_selection_preserves_wrapping_indices_and_guard_effects(self):
        self.main.write_text("""
            fn enable(b:vec32, mode:i64) -> bool {
                println(mode);
                b[2] = 1;
                return 1/mode > 0;
            }
            fn pick(a:vec32, b:vec32, i:i64, mode:i64) -> i64 {
                var p = i*2+1;
                if enable(b,mode) && a[p+1] > a[p] { p = p+1; }
                return p;
            }
            fn main() {
                let a = vec32(4);
                println(pick(a,a,parse_int(arg(1)),parse_int(arg(2))));
            }
        """)
        for flags in ((), ("--scalar",)):
            self.invoke(GORDONC, *flags, self.main, "-o", self.binary)
            self.assertEqual(self.invoke(self.binary, str(-(1 << 63)), "1").stdout, b"1\n2\n")
            self.assertEqual(self.invoke(self.binary, "-1", "-1").stdout, b"-1\n-1\n")
            for i, mode, trap in (("-1", "1", b"index out of bounds"), ("1", "1", b"index out of bounds"),
                                  ("-1", "0", b"division by zero")):
                failed = self.invoke(self.binary, i, mode, status=101)
                self.assertEqual(failed.stdout, mode.encode() + b"\n")
                self.assertIn(trap, failed.stderr)

    def test_comparisons_do_not_hide_mutations_or_reuse_skipped_reads(self):
        program = self.compile("""
            fn change(a:vec) -> i64 { a[0] = 41; return 5; }
            fn main() {
                let a = vec(1);
                let alias = a;
                var i = -1;
                while i < 1 {
                    i = i + 1;
                    if i == len(a) || a[i] < 0 { continue; }
                    let before = a[i];
                    if a[i] > change(alias) { break; }
                    let after = a[i];
                    println(after - before);
                }
            }
        """)
        self.assertEqual(self.invoke(program).stdout, b"41\n")

    def test_indexed_updates_keep_trap_order_and_calls_through_aliases(self):
        program = self.compile("""
            var visits: i64 = 0;
            fn index() -> i64 { visits = visits + 1; return visits - 1; }
            fn change(a: vec) -> i64 { println("called"); a[0] = 70; return 3; }
            fn update(a: vec, i: i64) -> bool {
                let alias = a;
                a[i] = a[i] + alias[1];
                a[i] = a[i] + change(alias);
                println(a[i]);
                a[i] = change(alias) + a[i];
                println(a[i]);
                a[index()] = a[index()] - 1;
                println(a[0]);
                println(visits);
                return true;
            }
            fn main() {
                let a = vec(2);
                a[0] = 7;
                a[1] = -4;
                let i = parse_int(arg(1));
                assert(i == -2 || update(a, i));
            }
        """)
        self.assertEqual(self.invoke(program, "0").stdout, b"called\n6\ncalled\n73\n-5\n2\n")
        self.assertEqual(self.invoke(program, "-2").stdout, b"")
        for index in ("-1", "2", "9223372036854775807"):
            failed = self.invoke(program, index, status=101)
            self.assertEqual(failed.stdout, b"")
            self.assertIn(b"index out of bounds", failed.stderr)

    def test_read_after_update_observes_narrowing_and_changed_indices(self):
        self.main.write_text("""
            fn move(ids:vec32) -> i64 { ids[0] = 1; return 3; }
            fn sample(a:buf, ids:vec32, i:i64) {
                a[ids[i]] = 257 + a[ids[i]];
                let byte = a[ids[i]];
                var total = 5;
                ids[a[i]] = ids[a[i]] - 1;
                total = total + ids[a[i]];
                println(total);
                println(byte);
                ids[i] = 0;
                a[ids[i]] = a[ids[i]] + move(ids);
                let moved = a[ids[i]];
                println(moved);
                println(a[i]);
            }
            fn indirect(a:vec, alias:vec, delta:i64) {
                a[alias[0]] = a[alias[0]] + delta;
                let value = a[alias[0]];
                println(value);
            }
            fn main() {
                let bytes = buf(2);
                bytes[0] = 255;
                bytes[1] = 77;
                sample(bytes, vec32(1), 0);
                let a = vec(2);
                a[1] = -99;
                indirect(a, a, parse_int(arg(1)));
            }
        """)
        prefix = b"4294967300\n0\n77\n3\n"
        for flags in ((), ("--scalar",)):
            self.invoke(GORDONC, *flags, self.main, "-o", self.binary)
            self.assertEqual(self.invoke(self.binary, "1").stdout, prefix + b"-99\n")
            for delta in ("-1", "2"):
                failed = self.invoke(self.binary, delta, status=101)
                self.assertEqual(failed.stdout, prefix)
                self.assertIn(b"index out of bounds", failed.stderr)

    def test_correct_target_for_side_effecting_index_assignment(self):
        program = self.compile("""
            var target: vec = vec(1);
            fn replace() -> i64 {
                target = vec(1);
                target[0] = 9;
                return 7;
            }
            fn main() {
                let old = target;
                target[0] = replace();
                assert(old[0] == 7);
                assert(target[0] == 9);
            }
        """)
        self.invoke(program)

    def test_inline_arguments_capture_aliases_and_trap_even_if_unused(self):
        self.main.write_text("""
            fn bump(a:vec) -> i64 { print("!"); a[0] = a[0]+1; return a[0]; }
            fn delta(x:i64, y:i64) -> i64 { return x+x-y; }
            fn first(x:i64, unused:i64) -> i64 { return x; }
            fn main() {
                let i = parse_int(arg(1));
                let a = vec(1);
                let alias = a;
                a[0] = 5;
                println(delta(delta(bump(a), alias[0]), 2));
                println(delta(alias[0], bump(a)));
                println(first(30/i, a[i-1]));
            }
        """)
        for flags in ((), ("--scalar",)):
            result = self.invoke(GORDONC, *flags, "--stats", self.main, "-o", self.binary)
            stats = dict(item.split(b"=") for item in result.stderr.split())
            self.assertEqual(int(stats[b"inlined"]) > 0, not flags)
            self.assertEqual(self.invoke(self.binary, "1").stdout, b"!10\n!5\n30\n")
            for i, trap in (("0", b"division by zero"), ("2", b"index out of bounds")):
                failed = self.invoke(self.binary, i, status=101)
                self.assertEqual(failed.stdout, b"!10\n!5\n")
                self.assertIn(trap, failed.stderr)

    def test_inline_intermediates_preserve_traps_and_argument_order(self):
        self.main.write_text("""
            fn reads(a: vec, i: i64) -> i64 {
                let first = a[i];
                let second = a[i + 1];
                return first * 3 + second;
            }
            fn check(x: i64, i: i64) -> bool {
                let unused = 10 / (i - 1);
                return x % 2 != 0;
            }
            fn main() {
                let a = vec(3);
                a[0] = 5; a[1] = 2;
                let i = parse_int(arg(1));
                let n = reads(a, i);
                if check(n + 2, i) { println(n); }
            }
        """)
        for flags in ((), ("--scalar",)):
            result = self.invoke(GORDONC, *flags, "--stats", self.main, "-o", self.binary)
            stats = dict(item.split(b"=") for item in result.stderr.split())
            self.assertEqual(int(stats[b"inlined"]), 0 if flags else 2)
            self.assertEqual(self.invoke(self.binary, "0").stdout, b"17\n")
            self.assertIn(b"division by zero", self.invoke(self.binary, "1", status=101).stderr)
            self.assertIn(b"index out of bounds", self.invoke(self.binary, "2", status=101).stderr)

    def test_leaf_predicate_short_circuits_on_both_branch_edges(self):
        self.main.write_text("""
            fn starts(s:str) -> bool { return len(s) > 0 && s[0] == 'x'; }
            fn main() {
                let a = arg(1);
                if starts(a) && !starts(arg(2)) { print("L"); }
                if !starts(a) || starts(arg(2)) { print("R"); }
                println(starts(a));
            }
        """)
        cases = [("", "x", b"Rfalse\n"), ("x", "", b"Ltrue\n"),
                 ("x", "x", b"Rtrue\n"), ("y", "", b"Rfalse\n")]
        for flags in ((), ("--scalar",)):
            result = self.invoke(GORDONC, *flags, "--stats", self.main, "-o", self.binary)
            stats = dict(item.split(b"=") for item in result.stderr.split())
            self.assertEqual(int(stats[b"inlined"]) > 0, not flags)
            for a, b, output in cases:
                self.assertEqual(self.invoke(self.binary, a, b).stdout, output)

    def test_stack_arguments_preserve_order_and_recursive_caller_state(self):
        program = self.compile("""
            var serial: i64 = 0;
            fn next() -> i64 { serial = serial + 1; return serial; }
            fn join(a:i64,b:i64,c:i64,d:i64,e:i64,f:i64,g:i64,h:i64,j:i64) -> i64 {
                return a*100000000 + b*10000000 + c*1000000 + d*100000
                     + e*10000 + f*1000 + g*100 + h*10 + j;
            }
            fn rotate(n:i64,a:i64,b:i64,c:i64,d:i64,e:i64,f:i64,g:i64,h:i64,j:i64) -> i64 {
                if n == 0 { return 0; }
                let tail = rotate(n-1,b,c,d,e,f,g,h,j,a);
                return tail + join(a,b,c,d,e,f,g,h,j);
            }
            fn main() {
                println(join(next(),next(),next(),next(),next(),next(),next(),next(),next()));
                println(rotate(90,1,2,3,4,5,6,7,8,9));
            }
        """)
        self.assertEqual(self.invoke(program).stdout, b"123456789\n49999999950\n")

    def test_tail_rebinding_preserves_stack_arguments_and_immediate_widths(self):
        values = [19, 9, -7, -128, 127, 128, -129, -(1 << 31), (1 << 31) - 1,
                  1 << 31, -(1 << 31) - 1, (1 << 32) - 1, -(1 << 63), (1 << 63) - 1]
        names = [f"p{i}" for i in range(len(values))]
        arguments = ["serial", "change()", "serial", *map(str, values[3:])]
        program = self.compile(f"""
            var serial: i64 = 19;
            fn change() -> i64 {{ serial = -7; return 9; }}
            fn rotate(n: i64, label: str, flag: bool, {", ".join(p + ":i64" for p in names)})
                -> i64 decreases n;
            {{
                if n > 0 {{
                    return rotate(n - 1, label, !flag, {", ".join(names[1:] + names[:1])});
                }}
                assert(flag && label == "ready");
                {" ".join(f"println({p});" for p in names)}
                return 0;
            }}
            fn main() {{ rotate(10003, "ready", false, {", ".join(arguments)}); }}
        """)
        at = 10003 % len(values)
        self.assertEqual(list(map(int, self.invoke(program).stdout.splitlines())),
                         values[at:] + values[:at])

    def test_nested_ranges_continue_to_the_next_contract_header(self):
        program = self.compile("""
            fn check(n: i64) -> i64 {
                var total = 0;
                let a = vec(5);
                for i in 9223372036854775803..9223372036854775807
                    invariant i >= 9223372036854775803;
                    decreases 9223372036854775807 - i;
                {
                    if i == 9223372036854775804 { continue; }
                    for j in 0..n {
                        if j == 2 { continue; }
                        if j == 5 { break; }
                        a[j] = a[j] + (i - 9223372036854775802) * (j + 1);
                        total = total + a[j];
                    }
                }
                return total;
            }
            fn main() { println(check(5)); println(check(8)); }
        """)
        self.assertEqual(self.invoke(program).stdout, b"156\n156\n")

    def test_compared_value_and_enclosing_bindings_survive_nested_calls(self):
        program = self.compile("""
            fn mix(a:i64,b:i64,c:i64,d:i64,e:i64,f:i64,g:i64,h:i64) -> i64 {
                return (a+b) * (c+d) + (e+f) * (g+h);
            }
            fn main() {
                let data = vec(5);
                for i in 0..5 { data[i] = i * 11; }
                var acc = 1;
                for i in 0..5 {
                    if data[i] == 0 { continue; }
                    let item = data[i];
                    let x = acc + i;
                    let y = x + i;
                    let z = y + i;
                    let w = z + i;
                    let v = w + i;
                    arena {
                        let tmp = vec(2);
                        tmp[0] = mix(x,y,z,w,v,i,acc,item);
                        acc = acc + tmp[0] - mix(x,y,z,w,v,i,acc,item);
                    }
                    assert(item > 0);
                    println(item + x + y + z + w + v + acc);
                }
            }
        """)
        self.assertEqual(self.invoke(program).stdout, b"32\n58\n84\n110\n")

    def test_nominal_struct_with_nested_references_and_many_fields(self):
        program = self.compile("""
            struct Outer { inner: Pair, state: vec, a:i64,b:i64,c:i64,d:i64,e:i64, }
            struct Pair { left: i64, right: str }
            fn make(x: i64) -> Outer {
                return Outer(Pair(x, "a\\0b"), vec(2), x, x+1, x+2, x+3, x+4);
            }
            fn main() {
                let obj = make(40);
                obj.state[1] = obj.inner.left + 2;
                println(obj.state[1]);
                println(obj.e);
                print(obj.inner.right);
            }
        """)
        self.assertEqual(self.invoke(program).stdout, b"42\n44\na\0b")

    def test_scoped_memory_is_reclaimed_on_nested_jumps_and_return(self):
        program = self.compile("""
            fn scoped(k: i64) -> i64 {
                arena {
                    let v = vec(100000);
                    v[5] = k;
                    arena { return v[5]; }
                }
            }
            fn main() {
                var i = 0;
                let stable = vec(1);
                while i < 128 {
                    arena {
                        let other = buf(524288);
                        assert(other[0] == 0);
                        other[0] = 9;
                        i = i + 1;
                        var j = 0;
                        while j < 2 {
                            arena {
                                let tmp = buf(524288);
                                assert(tmp[1] == 0);
                                tmp[1] = 1;
                                j = j + 1;
                                if j == 1 { continue; }
                                break;
                            }
                        }
                        assert(other[0] == 9);
                        stable[0] = stable[0] + scoped(i);
                        if i < 128 { continue; }
                    }
                }
                println(stable[0]);
            }
        """)
        self.assertEqual(self.invoke(program, preexec_fn=memory_limit).stdout, b"8256\n")

    def test_small_arena_zeroes_reused_memory(self):
        program = self.compile("""
            fn main() {
                var i = 0;
                while i < 10 {
                    arena {
                        let b = buf(17);
                        let v = vec(1);
                        assert(b[16] == 0 && v[0] == 0);
                        b[16] = 255;
                        v[0] = -1;
                    }
                    i = i + 1;
                }
            }
        """)
        self.invoke(program)

    def test_arena_escape_is_rejected_across_indirect_recursive_calls(self):
        cases = [
            'fn main() { var s = ""; arena { s = "abc"; } }',
            'fn main() { var x = vec(2); arena { arena { x = vec(1); } } }',
            'struct V { v: vec } fn main() { var x = V(vec(2)); arena { x = V(vec(1)); } }',
            'fn leak() -> str { arena { return str_int(7); } }',
            """
            var keeper: vec = vec(0);
            fn publish(x: vec) { keeper = x; }
            fn first(v: vec, n: i64) { if n > 0 { second(v,n-1); } }
            fn second(v: vec, n: i64) { first(v,n); publish(v); }
            fn main() { arena { first(vec(1), 2); } }
            """,
        ]
        for code in cases:
            with self.subTest(code=code):
                self.main.write_text(code)
                diag = self.invoke(GORDONC, "--check", "--lib", self.main, status=1)
                self.assertIn(b"escape", diag.stderr)

    def test_contracts_on_early_exits_continue_and_loop_entry(self):
        tests = [
            ("precondition", "fn f(x:i64) requires x > 0; {} fn main(){ f(0); }"),
            ("postcondition", """fn f(x:i64) -> i64 ensures result > x; {
                 if x > 0 { return x; } return 2;
               } fn main(){ f(1); }"""),
            ("invariant", "fn main(){ while false invariant false; {} }"),
            ("invariant", """fn main(){ var i=0; while i<1 invariant i==0; {
                  i=i+1; continue;
               }}"""),
            ("decreases", "fn main(){ var i=1; while i>0 decreases i; {continue;} }"),
            ("decreases", "fn main(){ while true decreases -1; {break;} }"),
            ("assertion", "fn main(){ assert(false); }"),
            ("bounds", "fn main(){ let v=vec(1); v[-1]=2; }"),
            ("bounds", 'fn main(){ println("abc"[3]); }'),
            ("division by zero", "fn main(){ println(5 % 0); }"),
        ]
        for message, code in tests:
            with self.subTest(code=code):
                program = self.compile(code)
                err = self.invoke(program, status=101)
                self.assertIn(message, err.stderr.decode())

    def test_diagnostics_byte_column_and_output_preservation(self):
        self.binary.write_bytes(b"previous build")
        self.main.write_bytes('fn main() {\r\n  println("雪"); let x: bool = 4;\r\n}'.encode())
        output = self.invoke(CLI, "build", "main.gd", "-o", self.binary, status=1)
        prefix = '  println("雪"); let x: bool = '.encode()
        self.assertIn(f"main.gd:2:{1 + len(prefix)}: error: expected bool, got i64",
                      output.stderr.decode())
        self.assertEqual(self.binary.read_bytes(), b"previous build")

    def test_reject_invalid_programs_during_check(self):
        cases = [
            ("fn a(x: i64) -> i64 { if x > 0 { return x; } }", "not all paths"),
            ("fn a() { var x = println(1); }", "void"),
            ("fn a() { let x=2; x=3; }", "immutable"),
            ("fn a() { var x=1; var x=2; }", "duplicate"),
            ("fn a() { if true { let x=1; } println(x); }", "unknown variable"),
            ("fn a() { while 1 {} }", "expected bool"),
            ("fn a() { break; }", "enclosing loop"),
            ("fn a() { println(0x123456789abcdef01); }", "64 bits"),
            ("fn a() { println(9223372036854775808); }", "i64 range"),
            ("fn a() { println(2__1); }", "integer literal"),
            ("fn a() { println('\\xQF'); }", "escape"),
            ("fn a() { println('雪'); }", "one byte"),
            ('fn a() { "text"[1] = 2; }', "assignment"),
            ("fn a(x: unknown) {}", "unknown type"),
            ("fn a() { println(1,2); }", "arguments"),
            ("struct P { x:i64 } struct Q { x:i64 } fn a(x:P) { let y: Q=x; }", "expected Q"),
            ("struct S { x:i64 } fn a(){ let s=S(1); s.x=1; }", "assignment"),
            ("const X:i64=Y; const Y:i64=X;", "cyclic constant"),
            ("fn a() ensures result; {}", "no result"),
            ("fn unused[T](x:T) { result(x); }", "unknown function: result"),
            ("fn a(x:vec,y:vec) modifies x,y,x; {}", "duplicate modifies parameter"),
            ("fn a(x:buf,y:i64) modifies x,y; {}", "modifies requires"),
            ("fn a(x:buf,y:buf) modifies x; modifies y; {}", "duplicate modifies clause"),
            ("fn a() requires read_stdin() == \"\"; {}", "inside a contract"),
            ("fn a() { let s = " + "(" * 600 + "1" + ")" * 600 + "; }", "nesting limit"),
        ]
        for source, fragment in cases:
            with self.subTest(source=source[:50]):
                self.main.write_text(source)
                result = self.invoke(CLI, "check", self.main, "--lib", status=1)
                self.assertIn(fragment, result.stderr.decode())

    def test_expression_depth_counts_the_terminal_leaf(self):
        # Split the chain so neither half reaches the parser's per-chain limit.
        prefix = "(x" + "+1" * 400 + ")"
        for count, status in ((367, 0), (368, 1)):
            expr = prefix + "+1" * count
            self.main.write_text(f"fn main() {{ let x=0; let y={expr}; }}")
            result = self.invoke(GORDONC, "--check", self.main, status=status)
            if status:
                self.assertIn(b"expression too deep", result.stderr)

    def test_effect_ir_preserves_order_and_single_parameter_compatibility(self):
        self.main.write_text("""
            fn one(x:buf) modifies x; {}
            fn pair(x:vec, y:buf) ensures len(old(y)) == len(y); modifies y,x; {}
            fn main() {}
        """)
        data = json.loads(self.invoke(GORDONC, "--dump-ir", self.main).stdout)
        rules = {fn["name"]: fn.get("modifies") for fn in data["functions"]}
        self.assertEqual(rules, {"one": "x", "pair": ["y", "x"], "main": None})

    def test_type_argument_diagnostics_use_the_current_file_and_scope(self):
        lib = self.cwd / "lib.gd"
        lib.write_text("struct Box[A] { value:A }\n"
                       "fn keep[A](x:A)->A { return x; }\n"
                       "fn good[T](x:Box[Box[T]]) { keep[T](x.value.value); keep[Box[T]](x.value); }\n")
        for source in ("fn bad[U](x:Box[T]) {}",
                       "fn bad[U](x:Box[Box[T]]) {}",
                       "fn bad[U](x:U) { keep[T](x); }",
                       "fn bad[U](x:U) { keep[Box[T]](x); }",
                       "fn bad(x:Box[Box[T]]) {}",
                       "fn bad(x:i64) { keep[Box[T]](x); }"):
            with self.subTest(source=source):
                self.main.write_text("\n" + source)
                error = self.invoke(GORDONC, "--check", "--lib", "lib.gd", "main.gd", status=1)
                self.assertIn(f"main.gd:2:{source.index('T') + 1}: error: unknown type: T",
                              error.stderr.decode())

    def test_ir_positions_across_files_and_generic_instantiation(self):
        lib = self.cwd / "lib.gd"
        lib.write_text("fn keep[T](x:T) -> T {\n" + " " * 255 + "return x;\n}")
        self.main.write_text("\n" * 131071 + "fn main() { println(keep[i64](42)); }")
        run = self.invoke(GORDONC, "--dump-ir", "lib.gd", "main.gd")
        data = json.loads(run.stdout)
        funcs = {f["name"]: f for f in data["functions"]}
        main = funcs["main"]
        self.assertEqual((main["file"], main["line"], main["column"]), ("main.gd", 131072, 4))
        instance = funcs["keep[i64]"]
        self.assertEqual((instance["file"], instance["line"], instance["column"]), ("lib.gd", 1, 4))
        ret, = instance["body"]
        self.assertEqual((ret["line"], ret["column"], ret["value"]["column"]), (2, 256, 263))

    def test_large_ir_and_executable_share_signed_literals_and_bytes(self):
        count = 32768
        payload = "\\xFF" * count
        self.main.write_text(f"""
            fn main() {{
                println(-9223372036854775808);
                println(9223372036854775807);
                print("{payload}");
            }}
        """)
        run = self.invoke(GORDONC, "--emit-ir", self.main, "-o", self.binary)
        dump = self.invoke(GORDONC, "--dump-ir", "--stats", self.main)
        self.assertEqual(dump.stdout, run.stdout)
        self.assertIn(f" bytes={len(dump.stdout)}\n".encode(), dump.stderr)
        body = json.loads(run.stdout)["functions"][0]["body"]
        args = [stmt["value"]["args"][0]["value"] for stmt in body]
        self.assertEqual(args, [-(1 << 63), (1 << 63) - 1, "\xff" * count])
        expected = b"-9223372036854775808\n9223372036854775807\n" + b"\xff" * count
        self.assertEqual(self.invoke(self.binary).stdout, expected)

    def test_ir_preserves_byte_literals_and_control_flow(self):
        self.main.write_text("""
            fn bytes(n:i64) -> str requires n>=0; {
                var x=0;
                while x<n invariant x>=0; decreases n-x; { x=x+1; }
                return "雪\\x00\\xFF";
            }
        """)
        output = self.invoke(GORDONC, "--dump-ir", "--lib", self.main).stdout
        fn, = json.loads(output)["functions"]
        _, loop, ret = fn["body"]
        self.assertEqual(ret["value"]["value"].encode("latin1"), "雪".encode() + b"\0\xff")
        self.assertEqual(loop["decreases"]["op"], "-")
        self.assertEqual(loop["invariants"][0]["type"], "bool")
        self.assertEqual(fn["requires"][0]["type"], "bool")

    def test_exhaustive_match_handles_recursive_variants_and_evaluates_once(self):
        program = self.compile("""
            enum Chain { End, Next(i64, Chain), Label(str) }
            var calls: i64 = 0;
            fn build() -> Chain {
                calls = calls + 1;
                return Next(4, Next(5, Label("done")));
            }
            fn sum(xs: Chain) -> i64 {
                match xs {
                    Next(v, rest) => { return v + sum(rest); }
                    End() => { return 0; }
                    Label(name) => { println(name); return 0; }
                }
            }
            fn main() {
                match build() {
                    Label(s) => { panic(s); },
                    Next(value, tail) => { println(value + sum(tail)); },
                    End => { panic("unexpected"); },
                }
                assert(calls == 1);
            }
        """)
        self.assertEqual(self.invoke(program).stdout, b"done\n9\n")

    def test_invalid_patterns_and_range_bindings(self):
        cases = [
            ("match X(1) { Y => {} }", "missing X"),
            ("match Y() { X(n) => {} Y => {} Y => {} }", "duplicate match"),
            ("match Y() { X => {} Y => {} }", "number of bindings"),
            ("match Y() { X(n) => {} Other => {} }", "unexpected variant"),
            ("match X(3) { X(n) => { n=2; } Y => {} }", "immutable"),
            ("match X(3) { X(n) => {} Y => { println(n); } }", "unknown variable"),
            ("let v = X(false);", "expected i64"),
            ("let v = X(3).X;", "expects a struct"),
            ("for i in 0..3 { i=1; }", "immutable"),
            ("for i in true..0 {}", "expected i64"),
            ("for i in 0..3 {} println(i);", "unknown variable"),
        ]
        for body, message in cases:
            with self.subTest(body=body):
                self.main.write_text("enum A { X(i64), Y } enum B { Other } fn main() {" + body + "}")
                error = self.invoke(GORDONC, "--check", self.main, status=1)
                self.assertIn(message, error.stderr.decode())

    def test_range_bounds_run_once_in_order_and_do_not_overflow(self):
        program = self.compile("""
            var order: i64 = 0;
            fn log(x: i64) -> i64 { order = order * 10 + x; return x; }
            fn main() {
                var sum = 0;
                for i in log(1)..log(7) {
                    if i == 2 { continue; }
                    if i == 6 { break; }
                    sum = sum + i;
                }
                assert(sum == 13 && order == 17);
                for i in 10..-2 { panic("descending"); }
                for i in 0..0 { panic("empty"); }
                for i in 9223372036854775806..9223372036854775807 {
                    println(i);
                }
                for i in -9223372036854775808..9223372036854775807 {
                    println(i);
                    break;
                }
            }
        """)
        self.assertEqual(self.invoke(program).stdout, b"9223372036854775806\n-9223372036854775808\n")

    def test_native_compiler_can_rebuild_without_external_commands(self):
        sources = sorted((ROOT / "compiler").glob("*.gd")) + [ROOT / "build/runtime.gd"]
        first, second = self.cwd / "one", self.cwd / "two"
        for compiler, output in ((GORDONC, first), (first, second)):
            self.invoke(compiler, "-o", output, *sources, env={"PATH": "/nonexistent"})
        self.assertEqual(first.read_bytes(), second.read_bytes())
        self.invoke(second, ROOT / "examples/proofs/verified.gd", "-o", self.binary, env={})
        self.invoke(self.binary, env={})

    def test_wide_signatures_deep_scopes_and_dense_call_tables(self):
        # Cross the 16-parameter index threshold with shared names,
        # visible 64-binding doubling, call_site growth and value_node growth.
        p15 = ", ".join(f"a{i}: i64" for i in range(15))
        p20 = ", ".join(f"a{i}: i64" for i in range(20))
        reverse = ", ".join(f"a{i}: CellOf[T]" for i in reversed(range(20)))
        wrapped = ", ".join(f"CellOf({i})" for i in range(20))
        s20 = " + ".join(f"a{i}" for i in range(20))
        args20 = ", ".join(str(i + 1) for i in range(20))
        nested_open = "".join(f"if true {{ let v{i} = {i}; " for i in range(72))
        nested_sum = " + ".join(f"v{i}" for i in range(72))
        nested_close = "}" * 72
        calls = "".join(f"total = total + bump({i % 7});\n" for i in range(320))
        boxes = "".join(f"let b{i} = Cell({i}); total = total + b{i}.x;\n" for i in range(280))
        program = self.compile(f"""
            struct Cell {{ x: i64 }}
            struct Wide {{ {p20} }}
            struct CellOf[T] {{ x: T }}
            struct Reverse[T] {{ {reverse} }}
            fn f15({p15}) -> i64 {{ return a0 + a14; }}
            fn f20a({p20}) -> i64 {{ return {s20}; }}
            fn f20b({p20}) -> i64 {{ return a0 + a19; }}
            fn bump(n: i64) -> i64 {{ return n + 1; }}
            fn deep() -> i64 {{
                var out = 0;
                {nested_open} out = {nested_sum}; {nested_close}
                return out;
            }}
            fn main() {{
                let w = Wide({args20});
                let r = Reverse({wrapped});
                assert(r.a0.x == 19 && r.a19.x == 0 && r.a12.x == 7);
                var total = f15({", ".join(str(i) for i in range(15))}) + f20a({args20}) + f20b({args20});
                total = total + w.a0 + w.a19 + deep();
                {calls}
                {boxes}
                println(total);
            }}
        """)
        expected = (
            14 + sum(range(1, 21)) + 21 + 21 + sum(range(72))
            + sum((i % 7) + 1 for i in range(320)) + sum(range(280))
        )
        self.assertEqual(self.invoke(program).stdout, f"{expected}\n".encode())
        for bad_n, dup in ((15, 0), (16, 14), (17, 0), (17, 15), (18, 16)):
            with self.subTest(bad_n=bad_n, dup=dup):
                names = [f"x{i}" for i in range(bad_n)]
                names[-1] = f"x{dup}"
                sig = ", ".join(f"{name}: i64" for name in names)
                self.main.write_text(f"fn bad({sig}) {{}} fn main() {{}}")
                err = self.invoke(GORDONC, "--check", self.main, status=1).stderr.decode()
                self.assertIn("duplicate name", err)
