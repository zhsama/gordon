"""Check the standalone Linux ELF emitters, including on hosts without QEMU."""

import os
from pathlib import Path
import socket
import stat
import struct
import subprocess
import tempfile
import unittest

from tools.check_targets import direct_linux
from tools.gordon.binary import check_format


ROOT = Path(__file__).resolve().parents[1]
CC = Path(os.environ.get("GORDONC", ROOT / "bin/gordonc")).resolve()
TARGETS = tuple(direct_linux())


@unittest.skipUnless(CC.is_file(), "build bin/gordonc first")
class DirectELF(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="gordon direct ")))

    def check_image(self, exe, cpu):
        # Also checks class, endianness, machine, ABI, entry point and absence of PT_INTERP.
        check_format(exe, f"{cpu}-linux")
        self.assertTrue(os.access(exe, os.X_OK))
        data = exe.read_bytes()
        order = ">" if cpu == "s390x" else "<"
        self.assertEqual(struct.unpack_from(order + "H", data, 16)[0], 3, "expected ET_DYN")
        small = data[4] == 1
        start, = struct.unpack_from(order + ("I" if small else "Q"), data, 28 if small else 32)
        size, count = struct.unpack_from(order + "HH", data, 42 if small else 54)
        # The same layout must isolate code and writable state on 64 KiB pages.
        page = 1 << 16
        previous_end = 0
        zero_fill = False
        for i in range(count):
            if small:
                kind, offset, addr, _, filesz, memsz, flags, align = struct.unpack_from(
                    order + "8I", data, start + i * size)
            else:
                kind, flags, offset, addr, _, filesz, memsz, align = struct.unpack_from(
                    order + "II6Q", data, start + i * size)
            self.assertNotEqual(kind, 2, "unexpected PT_DYNAMIC")
            self.assertNotEqual(flags & 3, 3, "writable executable segment")
            if kind == 1:  # PT_LOAD
                self.assertGreaterEqual(align, page)
                self.assertEqual(align & (align - 1), 0)
                self.assertEqual(offset % align, addr % align)
                self.assertGreaterEqual(addr, previous_end)
                previous_end = (addr + memsz + page - 1) & -page
                if flags & 2 and memsz > filesz:
                    zero_fill = True
        self.assertTrue(zero_fill, "missing writable zero-fill region")

    def build(self, source, *, min_size=0, ranges=None):
        path = self.work / "program.gd"
        path.write_text(source)
        commands = {}
        for cpu, flag, runner in TARGETS:
            with self.subTest(cpu=cpu):
                exe = self.work / cpu
                result = subprocess.run([CC, flag, path, "--stats", "-o", exe], cwd=self.work,
                                        env={"PATH": ""}, stderr=subprocess.PIPE, text=True,
                                        check=True, timeout=30)
                if ranges is not None:
                    self.assertIn(f"versioned_ranges={ranges}", result.stderr.split())
                self.check_image(exe, cpu)
                self.assertGreater(exe.stat().st_size, min_size)
                if runner:
                    commands[cpu] = [*runner, exe]
        return commands

    def run_program(self, command, *, status=0, **options):
        result = subprocess.run(command, cwd=self.work, capture_output=True, timeout=10, **options)
        self.assertEqual(result.returncode, status, (command, result.stderr))
        return result.stdout, result.stderr

    def compare(self, source, cases, *, min_size=0, ranges=None):
        commands = self.build(source, min_size=min_size, ranges=ranges)
        if not commands:
            return
        native = self.work / "x86"
        subprocess.run([CC, "--scalar", self.work / "program.gd", "-o", native], check=True, timeout=30)
        for value, status in cases:
            ref = self.run_program([native, str(value)], status=status)
            for cpu, command in commands.items():
                with self.subTest(cpu=cpu, value=value):
                    got = self.run_program([*command, str(value)], status=status)
                    self.assertEqual(got, ref)

    def test_range_guards_keep_endpoint_order_and_skipped_accesses(self):
        self.compare("""
            fn bound(i:i64) -> i64 { println(i); return i; }
            fn run(a:vec, b:vec, lo:i64, hi:i64, shift:i64, mode:i64) {
                for i in bound(lo)..bound(hi) {
                    arena {
                        if mode == 3 { break; }
                        if mode == 4 { println(1 / (mode - 4)); }
                        if mode == 5 && i == lo { continue; }
                        if i - lo == 4 && mode == 2 { return; }
                        a[shift + i] = b[shift + i] + 1;
                        println(a[shift + i]);
                    }
                }
            }
            fn main() {
                let mode = parse_int(arg(1));
                let a = vec(4);
                let low = 0x8000000000000000;
                let high = if mode == 2 { ~low } else if mode == 5 { low + 4 } else { low + mode };
                run(a, a, low, high, low, mode);
                run(a, a, low, low + 4, if mode == 0 || mode == 5 { low - 1 } else { low }, mode);
                println(a[2]);
            }
        """, [(-1, 101), (0, 101), (1, 0), (2, 0), (3, 0), (4, 101), (5, 0)], ranges=1)

    def test_stack_boundary_with_hidden_measure_and_odd_length_literal(self):
        # Five argument registers on s390x put the hidden measure or the
        # string in the first stack slot. Both calls also stage expressions.
        self.compare(r"""
            fn collect(n:i64, a:i64, b:i64, c:i64, d:i64) -> i64
                decreases n;
            {
                if n == 0 { return a + b * 3 + c * 5 + d * 7; }
                return collect(n - 1, b + n, c, d, a);
            }
            fn display(a:i64, b:i64, c:i64, d:i64, e:i64, data:str) {
                println(collect(a, b, c, d, e));
                print(data);
                println(len(data));
            }
            fn main() {
                let n = parse_int(arg(1));
                display(n, n * 2, n * 3, n * 5, 0x0123456789abcdef, "a\0\xffbc");
            }
        """, [(0, 0), (1, 0), (23, 0)])

    def test_shift_and_carry_across_last_register_pair_and_hidden_stack_argument(self):
        # RV32 passes four whole words in a0..a7, then the previous measure
        # on the stack. Keep a wide value live during calls in both directions.
        self.compare("""
            fn recur(n:i64, x:i64, count:i64, wide:i64) -> i64
                decreases n;
            {
                if n == 0 { return (wide >> count) ^ (x << count); }
                return recur(n - 1, wide + 0x80000001, count + 1, x - 0x100000001);
            }
            fn relay(a:i64, b:i64, c:i64, d:i64, tail:i64) -> i64 {
                let s = recur(a, b, c, d);
                return (tail + s) ^ recur(a + 1, b, c, tail);
            }
            fn main() {
                let n = parse_int(arg(1));
                let x = 0xffffffff + n;
                println(relay(3, x, n, 0x80000000ffffffff, x << 32));
                println(relay(0, -x, n, x * x, (x >> 32) - 0x100000000));
            }
        """, [(n, 0) for n in (-1, 0, 1, 31, 32, 33, 63, 64, 0x100000020)])

    def test_comparisons_preserve_order_and_short_circuit_exits(self):
        self.compare("""
            var state: i64 = 7;
            fn advance() -> i64 {
                let previous = state;
                state = state + 1;
                return previous;
            }
            fn main() {
                let n = parse_int(arg(1));
                assert(state == advance() && advance() < advance());
                if n == 0 || (n > 0 && advance() <= n) {
                    println(state);
                }
                let ok = n < 0 || (n != 0 && 100 / n >= 0);
                println(if !ok || state >= 11 { advance() } else { state });
                if forall(i in 0..n, i < 2 || 1 / i == 0) &&
                   !exists(i in 0..n, i > 3 && 10 / i == 2) {
                    println(state);
                }
                println(exists(i in 0..n, i == 1));
                assert(n < 0 || n == 0 || (n != 42 && 0x100000000 > n));
            }
        """, [(-1, 0), (0, 0), (1, 0), (5, 0), (12, 0), (42, 101)])

    def test_indexed_store_keeps_address_and_checks_it_before_rhs(self):
        # Division uses a helper on 32-bit targets. Out-of-range even indices
        # must fail the store check before the divisor can trap.
        self.compare("""
            struct Row { data:vec32, bias:i64 }
            fn show(a:i64, b:i64, c:i64, d:i64, e:i64) {
                println(a); println(b); println(c); println(d); println(e);
            }
            fn main() {
                let i = parse_int(arg(1));
                let row = Row(vec32(4), 0x100000003);
                let a = row.data;
                let bytes = buf(4);
                let wide = vec(4);
                wide[i] = row.bias / (i & 1);
                a[i] = wide[i] - (row.bias >> i);
                bytes[i] = a[i] ^ (wide[i] + 17);
                wide[i-1] = (a[i] + bytes[i]) - (wide[i] >> (i + 1));
                show(wide[i-1], i - 2147483648, i + 2147483647, len(bytes), row.bias);
                println(i - -2147483648);
                println(a[i]); println(bytes[i]); println(wide[i]);
            }
        """, [(-2, 101), (0, 101), (1, 0), (3, 0), (4, 101), (1 << 32, 101)])

    def test_register_operands_keep_aliases_and_argument_order(self):
        # The remainder may overwrite either operand. An earlier argument
        # must also survive the quotient scratch register and nested calls.
        self.compare("""
            var state: i64 = 7;
            fn change(n:i64) -> i64 { state = n; return n; }
            fn four(a:i64,b:i64,c:i64,d:i64) -> i64 { return a + b*3 + c*5 + d*7; }
            fn pack(a:i64,b:i64,c:i64,d:i64,e:i64,f:i64,g:i64,h:i64,i:i64) -> i64 {
                return a + 3*b + 5*c + 7*d + 11*e + 13*f + 17*g + 19*h + 23*i;
            }
            fn main() {
                let n = parse_int(arg(1));
                var x = 0x8000000000000000 + state - 7;
                var y = n;
                println(pack(x, state, x >> 63, change(n), state, x << 65, n, x, y));
                println(four(x, y, state, x % y));
                y = x % y;
                println(y);
                x = x % n;
                x = (x << -1) ^ (y >> 64);
                println(x);
                y = change(x) - y;
                println(y);
                println((x < y) == (x - y < 0));
            }
        """, [(n, 101 if n == 0 else 0) for n in (-1, 0, 3, 65, 0x100000001)])

    def test_index_update_reuses_only_stable_reads(self):
        # Narrow elements are zero-extended on load. Re-evaluate effectful
        # indices and read the old element before any call that can change it.
        self.compare("""
            var visits: i64 = 0;
            fn next() -> i64 { visits = visits + 1; return visits - 1; }
            fn replace(a:vec32) -> i64 { a[0] = 17; return 2; }
            fn main() {
                let n = parse_int(arg(1));
                let a = vec32(2);
                let alias = a;
                let b = buf(2);
                let v = vec(2);
                a[0] = 0xffffffff;
                a[1] = 3;
                a[0] = a[0] / alias[1];
                println(a[0]);
                a[0] = a[0] - replace(alias);
                println(a[0]);
                a[next()] = a[next()] + 1;
                println(a[0]); println(visits);
                b[0] = 255;
                b[0] = b[0] >> 7;
                println(b[0]);
                v[0] = -5;
                v[n] = v[n] % (a[n] - 4);
                println(v[n]);
            }
        """, [(-1, 101), (0, 101), (1, 0), (2, 101)])

    def test_negated_float_branches_include_unordered_pairs(self):
        self.compare("""
            fn main() {
                let x = f64_from_bits(parse_int(arg(1)));
                println(if x == x { 1 } else { 2 });
                println(if !(x != x) { 3 } else { 4 });
                if !(x <= 0.0) || x > 0.0 { println(5); }
                if !(x >= 0.0) && !(x < 0.0) { println(6); }
                if x < 0.0 || !(x > 0.0) { println(7); }
                if x >= 0.0 && x <= 0.0 { println(8); }
            }
        """, [(bits, 0) for bits in (0, -(1 << 63), 1, -0x4010000000000000, 0x7ff0000000000001)])

    def test_wide_modifies_does_not_emit_a_branch_for_every_pair(self):
        # Quadrupling the number of writable fields used to make the code
        # images about 16 times larger. Include offsets beyond the small
        # load/store encodings and a scratch area larger than one page.
        previous = {}
        for n in (320, 1280):
            fields = ",".join(f"a{i}:vec" for i in range(n))
            args = ",".join(["v"] * n)
            programs = self.build(f"""
                struct Many {{ {fields} }}
                fn visit(p:Many) modifies p; {{ println(len(p.a0)); }}
                fn main() {{ let v = vec(0); visit(Many({args})); }}
            """)
            for cpu, _, _ in TARGETS:
                size = (self.work / cpu).stat().st_size
                if cpu in previous:
                    self.assertLess(size, 7 * previous[cpu], cpu)
                previous[cpu] = size
                if cpu in programs:
                    self.assertEqual(self.run_program(programs[cpu], status=101),
                                     (b"", b"runtime error: precondition failed\n"))

    def test_far_loop_calls_and_global_addresses(self):
        # Cross the 1 MiB reach of both AArch64 conditional branches and RISC-V JAL.
        body = "if count != 0 { words[1] = words[1] * 0x8001ffff80000801 + count; }\n" * 8193
        self.compare(r"""
            var label: str = "state\0\xff";
            var seed: i64 = 0x7fffffff8000f800;
            var count: i64 = 0;
            var words: vec = vec(2);
            fn report() { print(label); println(count); println(words[1]); }
            fn main() -> i64 {
                report();
                let n = parse_int(arg(1));
                words[1] = seed;
                while count < n {
        """ + body + """
                    count = count + 1;
                }
                report();
                return count;
            }
        """, [(0, 0), (2, 2)], min_size=1 << 20)

    def test_live_locals_beyond_scaled_load_range(self):
        # Keep over 32 KiB live across a call, beyond the targets' load/store offsets.
        slots = range(4120)
        bindings = "\n".join(f"let v{i} = n + {i};" for i in slots)
        fold = "\n".join(f"h = (h ^ v{i}) * 31;" for i in slots)
        self.compare(f"""
            fn main() {{
                let n = parse_int(arg(1));
                {bindings}
                var h = parse_int(arg(1));
                {fold}
                println(h);
            }}
        """, [(-2049, 0)])

    def test_sibling_blocks_share_the_fixed_frame(self):
        # Two live locals fit every bank. Sixteen force spills on every target.
        # Repeating either block should need no more saves or stack space.
        path = self.work / "siblings.gd"
        asm = self.work / "siblings.s"
        for width in (2, 16):
            decls = "".join(f"let x{i} = h + {i};" for i in range(width))
            total = "".join(f"+ x{i} * x{i}" for i in range(width))
            block = f"if h != 0 {{ {decls} h = h {total}; }}\n"
            for target in ("arm64", "arm64-macos", "arm64-windows", "riscv64",
                           "x86_64", "x86_64-macos", "x86_64-windows"):
                with self.subTest(width=width, target=target):
                    frames = []
                    for count in (1, 40):
                        path.write_text("fn main() { var h = argc();\n" + block * count + "println(h); }")
                        subprocess.run([CC, "--emit-" + target, path, "-o", asm], check=True, timeout=30)
                        prefix, marker, _ = asm.read_text().partition("gd_argc")
                        self.assertTrue(marker)
                        frames.append([line for line in prefix.splitlines() if line.startswith(
                            ("pushq ", "subq ", "stp ", "str ", "sub sp,", "addi sp,", "sd "))])
                    self.assertTrue(frames[0])
                    self.assertEqual(*frames)

    def test_nested_spills_survive_siblings_calls_and_snapshots(self):
        # Each block reads its live bindings after a recursive call and an arena reset.
        decls = "".join(f"let v{i} = h + {i};" for i in range(16))
        fold = "".join(f"h = h * 31 + v{i};" for i in range(16))
        block = f"""
            if n > 0 {{
                {decls}
                let x = to_f64(n) + 0.5;
                arena {{
                    let scratch = vec(1);
                    scratch[0] = visit(n);
                    h = h + scratch[0] + f64_bits(x);
                }}
                {fold}
            }}
        """
        self.compare("""
            struct State { a:vec, stamp:i64, b:vecf }
            fn visit(n:i64) -> i64 {
                if n == 0 { return 7; }
                let outer = n * 5;
                return visit(n - 1) + outer;
            }
            fn update(s:State, n:i64) -> i64
                modifies s;
                ensures result == s.a[0] - old(s).a[0];
                ensures old(s).stamp == s.stamp && old(s).b[0] == s.b[0];
                ensures forall(i in 1..len(s.a), old(s).a[i] == s.a[i]);
            {
                var h = n;
        """ + block * 3 + """
                s.a[0] = s.a[0] + h;
                return h;
            }
            fn main() {
                let s = State(vec(3), 42, vecf(1));
                s.a[0] = 9;
                s.b[0] = 0.25;
                println(update(s, parse_int(arg(1))));
                println(s.a[0]);
            }
        """, [(0, 0), (5, 0), (37, 0)])

    def test_arena_reuse_growth_and_size_overflow(self):
        self.compare("""
            fn set_last(a: vec, x: i64)
                modifies a;
                ensures old(a)[len(a)-1] == 0 && a[len(a)-1] == x;
            {
                a[len(a)-1] = x;
            }
            fn main() {
                let n = parse_int(arg(1));
                for i in 1..4 {
                    arena {
                        let a = vec(n);
                        if n > 0 {
                            set_last(a, i);
                            arena {
                                let scratch = buf(524289);
                                scratch[524288] = a[n-1];
                                println(scratch[524288]);
                            }
                            println(a[n-1]);
                        }
                        println(len(a));
                    }
                }
            }
        """, [(0, 0), (513, 0), (-1, 101), (1 << 61, 101)])

    def test_binary_stdin_growth_and_file_truncation(self):
        commands = self.build("""
            fn main() {
                let pad = buf(262048);
                pad[0] = 37;
                let data = read_stdin();
                assert(pad[0] == 37 && len(read_stdin()) == 0);
                write_file(arg(1), data);
                print(read_file(arg(1)));
            }
        """)
        for cpu, command in commands.items():
            path = self.work / f"{cpu} data file"
            for data in (bytes(range(256)) * 2049, b""):
                with self.subTest(cpu=cpu, size=len(data)):
                    self.assertEqual(self.run_program([*command, path], input=data), (data, b""))
                    self.assertEqual(path.read_bytes(), data)

    def test_packet_stdin_does_not_discard_a_record_tail(self):
        # Leave too little of the first 256 KiB arena block to hold one packet.
        commands = self.build("""
            fn main() {
                let pad = buf(262048);
                pad[0] = 42;
                print(read_stdin());
                assert(pad[0] == 42);
            }
        """)
        packet = bytes(range(256)) * 128
        for cpu, command in commands.items():
            sender, receiver = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            with self.subTest(cpu=cpu), sender, receiver:
                sender.settimeout(5)
                self.assertEqual(sender.send(packet), len(packet))
                sender.shutdown(socket.SHUT_WR)
                self.assertEqual(self.run_program(command, stdin=receiver), (packet, b""))

    def test_replace_running_executable_preserves_hard_link(self):
        commands = self.build("""
            fn main() {
                assert(same_file(arg(0), arg(1)));
                write_exe(arg(0), read_stdin());
                assert(!same_file(arg(0), arg(1)));
            }
        """)
        for cpu, command in commands.items():
            with self.subTest(cpu=cpu):
                exe = command[-1]
                original = exe.read_bytes()
                link = self.work / f"{cpu}.old"
                link.hardlink_to(exe)
                data = b"new\0\xff"
                self.run_program([*command, link], input=data, umask=0o027)
                self.assertEqual(exe.read_bytes(), data)
                self.assertEqual(stat.S_IMODE(exe.stat().st_mode), 0o750)
                self.assertEqual(link.read_bytes(), original)
