"""Exercise the exact runtime bytes and offsets consumed by the native compiler."""

import os
from pathlib import Path
import re
import resource
import subprocess
import sys
import tempfile
import unittest

EMBED = Path(__file__).resolve().parents[1] / "runtime" / "embed.py"


def limit_memory():
    resource.setrlimit(resource.RLIMIT_AS, (16 << 20, 16 << 20))


class RuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.root = Path(directory.name)
        subprocess.run([sys.executable, EMBED, "runtime.gd"], cwd=cls.root, check=True)
        source = (cls.root / "runtime.gd").read_text("ascii")
        literal = re.search(r'const RT_IMAGE: str = "([^"]+)";', source)[1]
        (cls.root / "runtime.bin").write_bytes(bytes.fromhex(literal.replace("\\x", "")))
        cls.symbols = "\n".join(
            f".set {name.lower()}, image + {offset}"
            for name, offset in re.findall(r"const (RT_\w+): i64 = (\d+);", source)
        )

    def build(self, body):
        # An unaligned image and an 8-byte-aligned caller stack are both legal.
        source = f"""
        .intel_syntax noprefix
        .bss
        state: .zero 136
        .text
        .global _start
        _start:
            lea r15, [rip + state]
            mov rax, [rsp]
            mov [r15], rax
            lea rax, [rsp + 8]
            mov [r15 + 8], rax
            mov qword ptr [r15 + 128], 123
            push 0
            {body}
            cmp qword ptr [r15 + 128], 123
            jne failed
            xor edi, edi
            call rt_exit
        failed:
            mov edi, 42
            call rt_exit
        .balign 8
        .byte 0xcc
        image: .incbin "runtime.bin"
        {self.symbols}
        """
        subprocess.run(["as", "--64", "-o", "test.o"], cwd=self.root,
                       input=source, text=True, check=True)
        exe = self.root / "test"
        subprocess.run(["ld", "-o", exe, "test.o"], cwd=self.root, check=True)
        return exe

    def run_program(self, exe, *args, status=0, **kwargs):
        result = subprocess.run([exe, *args], cwd=self.root, timeout=10,
                                capture_output=True, **kwargs)
        self.assertEqual(result.returncode, status, result.stderr)
        if status == 101:
            self.assertTrue(result.stderr)
        return result

    def test_numbers_and_streams(self):
        exe = self.build("""
            mov edi, 1
            call rt_arg
            mov rdi, rax
            call rt_parse_int
            mov rbx, rax
            mov rdi, rax
            call rt_str_int
            mov rdi, rax
            mov esi, 1
            mov edx, 1
            call rt_print_str
            mov rdi, rbx
            mov esi, 2
            xor edx, edx
            call rt_print_int
            mov edi, 1
            mov esi, 2
            mov edx, 1
            call rt_print_bool
            xor edi, edi
            mov esi, 1
            xor edx, edx
            call rt_print_bool
        """)
        for value in ("0", "-000", "0037", "-91", str(2**63 - 1), str(-2**63)):
            canonical = str(int(value)).encode()
            result = self.run_program(exe, value)
            self.assertEqual(result.stdout, canonical + b"\nfalse")
            self.assertEqual(result.stderr, canonical + b"true\n")
        for invalid in ("", "-", "+5", " 3", "3\n", "1_2", "１", str(2**63),
                        str(-2**63 - 1), "999999999999999999999999"):
            with self.subTest(invalid=invalid):
                self.run_program(exe, invalid, status=101)

    def test_baseline_byte_scan_without_avx2(self):
        exe = self.build("""
            mov byte ptr [r15+48], 1
            call rt_read_stdin
            mov rbx, rax
            mov rdi, rbx
            mov esi, 3
            mov rdx, [rdi]
            mov ecx, 255
            xor r8d, r8d
            call rt_byte_matches
            mov rdi, rax
            mov esi, 1
            mov edx, 1
            call rt_print_int
            mov rdi, rbx
            mov esi, 3
            mov rdx, [rdi]
            mov ecx, 255
            mov r8d, 1
            call rt_byte_matches
            mov rdi, rax
            mov esi, 1
            mov edx, 1
            call rt_print_int
        """)
        data = b"\xff" * 3 + bytes(range(256)) * 257 + b"\xff" * 15
        result = self.run_program(exe, input=data)
        self.assertEqual(result.stdout, f"257\n{255 * 257}\n".encode())

        # All lanes match, including the last pair before the byte counters
        # must widen. Neither the three-byte prefix nor the scalar tail counts.
        for blocks in (254, 255, 256, 511):
            size = blocks * 16
            result = self.run_program(exe, input=b"\xff" * (3 + size + 15))
            self.assertEqual(result.stdout, f"{size}\n0\n".encode())

    def test_immutable_byte_strings(self):
        exe = self.build("""
            mov edi, 4
            call rt_buf
            mov rbx, rax
            mov dword ptr [rax + 8], 0x42ff0041
            mov rdi, rax
            mov esi, 3
            call rt_text
            mov dword ptr [rbx + 8], 0
            mov rbx, rax
            mov rdi, rbx
            mov rsi, rbx
            call rt_eq
            cmp rax, 1
            jne failed
            mov rdi, rbx
            mov esi, 1
            mov edx, 3
            call rt_slice
            mov rdi, rax
            mov rsi, rbx
            call rt_concat
            mov rbp, rax
            mov rdi, rax
            mov esi, 2
            mov edx, 5
            call rt_slice
            mov rdi, rax
            mov rsi, rbx
            call rt_eq
            cmp rax, 1
            jne failed
            mov rdi, rbp
            xor esi, esi
            mov edx, 3
            call rt_slice
            mov rdi, rax
            mov rsi, rbx
            call rt_eq
            test rax, rax
            jnz failed
            mov rdi, rbp
            mov esi, 1
            mov edx, 1
            call rt_print_str
        """)
        self.assertEqual(self.run_program(exe).stdout, b"\x00\xffA\x00\xff\n")

    def test_checked_lengths_and_indices(self):
        for statement in (
            "mov rdi, -1; call rt_arg", "mov edi, 1; call rt_arg",
            "mov rdi, -1; call rt_alloc", "mov rdi, -1; call rt_buf",
            "mov rdi, 0x7fffffffffffffff; call rt_buf",
            "mov rdi, -1; call rt_vec", "mov rdi, 0x2000000000000000; call rt_vec",
            "mov rdi, 0x0fffffffffffffff; call rt_vec",
            "mov rsi, -1; call rt_text", "mov esi, 9; call rt_text",
            "mov rsi, -1; mov edx, 2; call rt_slice",
            "mov esi, 1; mov edx, 0; call rt_slice",
            "mov esi, 1; mov edx, 9; call rt_slice",
        ):
            with self.subTest(statement=statement):
                exe = self.build("mov edi, 8; call rt_buf; mov rdi, rax; " + statement)
                self.run_program(exe, status=101)

    def test_nested_scopes_reuse_and_release(self):
        exe = self.build("""
            call rt_mark
            mov r12, rax
            mov edi, 4
            call rt_vec
            mov rbx, rax
            mov qword ptr [rbx + 32], 17
            mov r13d, 40
        again:
            call rt_mark
            mov r14, rax
            mov edi, 35
            call rt_buf
            cmp byte ptr [rax + 42], 0
            jne failed
            mov byte ptr [rax + 42], 123
            mov edi, 2097152
            call rt_alloc
            test rax, 15
            jnz failed
            mov rdi, r14
            call rt_reset
            cmp qword ptr [rbx + 32], 17
            jne failed
            dec r13d
            jnz again
            mov rdi, r12
            call rt_reset
            mov edi, 16
            call rt_vec
            cmp qword ptr [rax], 16
            jne failed
            lea rdi, [rax + 8]
            xor eax, eax
            mov ecx, 16
            repe scasq
            jne failed
        """)
        self.run_program(exe, preexec_fn=limit_memory)

    def test_reused_buffers_clear_every_byte_around_short_fill_boundaries(self):
        exe = self.build("""
            mov edi, 1
            call rt_vec
            mov r14, rax
            mov qword ptr [r14 + 8], 42
            call rt_mark
            mov r13, rax
            mov r12d, 1
        again:
            mov rdi, r12
            call rt_buf
            lea rdi, [rax + 8]
            mov rcx, r12
            mov al, 0xa5
            rep stosb
            mov rdi, r13
            call rt_reset
            mov rdi, r12
            call rt_buf
            cmp [rax], r12
            jne failed
            lea rdi, [rax + 8]
            mov rcx, r12
            xor eax, eax
            repe scasb
            jne failed
            cmp qword ptr [r14 + 8], 42
            jne failed
            mov rdi, r13
            call rt_reset
            inc r12
            cmp r12, 320
            jbe again
        """)
        self.run_program(exe)

    def test_empty_marks_leave_room_for_a_large_first_object(self):
        # Under 16 MiB, the large mapping fits with the program and stack
        # but not with another 256 KiB block, even one cached by an inner reset.
        exe = self.build("""
            call rt_mark
            mov r12, rax
            call rt_mark
            mov rdi, rax
            call rt_reset
            mov r13d, 4
        again:
            call rt_mark
            mov r14, rax
            mov edi, (16 << 20) - (320 << 10)
            call rt_buf
            mov rcx, [rax]
            cmp byte ptr [rax + rcx + 7], 0
            jne failed
            mov byte ptr [rax + rcx + 7], 123
            mov rdi, r14
            call rt_reset
            mov edi, 64
            call rt_buf
            mov byte ptr [rax + 71], 1
            mov rdi, r12
            call rt_reset
            dec r13d
            jnz again
            mov rdi, r12
            call rt_reset
        """)
        self.run_program(exe, preexec_fn=limit_memory)

    def test_first_input_can_grow_after_reusing_a_dirty_block(self):
        exe = self.build("""
            call rt_mark
            mov r12, rax
            mov edi, 4096
            call rt_buf
            mov qword ptr [rax + 4096], -1
            mov rdi, r12
            call rt_reset
            call rt_mark
            mov r13, rax
            call rt_read_stdin
            mov rbx, rax
            mov edi, 4096
            call rt_buf
            lea rdi, [rax + 8]
            xor eax, eax
            mov ecx, 512
            repe scasq
            jne failed
            mov rdi, rbx
            mov esi, 1
            xor edx, edx
            call rt_print_str
            mov rdi, r13
            call rt_reset
            mov rdi, r12
            call rt_reset
            mov edi, 4096
            call rt_buf
            cmp qword ptr [rax + 4096], 0
            jne failed
        """)
        capacity = (1 << 18) - 40
        for size in (0, 13, capacity, capacity + 1, (2 << 20) + 37):
            with self.subTest(size=size):
                data = (bytes(range(256)) * (size // 256 + 1))[:size]
                result = self.run_program(exe, input=data, preexec_fn=limit_memory)
                self.assertEqual(result.stdout, data)

    def test_demand_paging_and_oom(self):
        exe = self.build("""
            mov edi, 16777216
            call rt_vec
            cmp qword ptr [rax + 8], 0
            jne failed
            cmp qword ptr [rax + 134217728], 0
            jne failed
            mov qword ptr [rax + 134217728], 9
            mov edi, 1
            call rt_arg
            mov rdi, rax
            call rt_read_file
            mov rdi, rax
            mov esi, 1
            xor edx, edx
            call rt_print_str
        """)
        status = self.run_program(exe, "/proc/self/status").stdout
        rss_kib = int(re.search(rb"VmRSS:\s+(\d+)", status)[1])
        self.assertLess(rss_kib, 16384)
        result = self.run_program(exe, status=101, preexec_fn=limit_memory)
        self.assertIn(b"out of memory", result.stderr)

    def test_stream_growth_and_file_io(self):
        exe = self.build("""
            mov edi, 1
            call rt_arg
            mov rbx, rax
            call rt_mark
            mov rbp, rax
            call rt_read_stdin
            mov rsi, rax
            mov rdi, rbx
            call rt_write_file
            mov rdi, rbp
            call rt_reset
            mov rdi, rbx
            call rt_read_file
            mov rdi, rax
            mov esi, 1
            xor edx, edx
            call rt_print_str
        """)
        path = self.root / "round-trip"
        for size in (2**21 + 37, 262040, 1, 0):
            data = (bytes(range(256)) * (size // 256 + 1))[:size]
            self.assertEqual(self.run_program(exe, path, input=data).stdout, data)
            self.assertEqual(path.read_bytes(), data)
        self.run_program(exe, "/dev/full", input=b"data", status=101)

    def test_eof_at_mapping_boundary(self):
        # A full 8 MiB mapping still fits the limit. Doubling it does not.
        exe = self.build("""
            call rt_read_stdin
            mov rdi, [rax]
            mov esi, 1
            xor edx, edx
            call rt_print_int
        """)
        data = b"a" * ((8 << 20) - 40)
        result = self.run_program(exe, input=data, preexec_fn=limit_memory)
        self.assertEqual(result.stdout, str(len(data)).encode())

    def test_regular_file_fits_without_a_power_of_two_reservation(self):
        # The file fits in the 16 MiB address space. A 16 MiB mapping on top
        # of the live stack, binary and arena would exceed that limit.
        exe = self.build("""
            mov edi, 1
            call rt_arg
            mov rdi, rax
            call rt_read_file
            mov rdi, [rax]
            cmp byte ptr [rax + rdi + 7], 33
            jne failed
            mov esi, 1
            xor edx, edx
            call rt_print_int
        """)
        path = self.root / "large-input"
        size = (12 << 20) + 53
        with path.open("wb") as file:
            file.seek(size - 1)
            file.write(b"!")
        result = self.run_program(exe, path, preexec_fn=limit_memory)
        self.assertEqual(result.stdout, str(size).encode())

    def test_panic_and_contract_diagnostics(self):
        exe = self.build("call rt_read_stdin; mov rdi, rax; call rt_panic")
        result = self.run_program(exe, input=b"a\0b", status=101)
        self.assertEqual(result.stderr, b"panic: a\0b\n")
        for trap in ("assert", "require", "ensure", "invariant", "decreases", "divzero"):
            with self.subTest(trap=trap):
                self.run_program(self.build(f"call rt_{trap}"), status=101)

    def test_replace_executable(self):
        exe = self.build("""
            mov edi, 1
            call rt_arg
            mov rbx, rax
            call rt_read_stdin
            mov rbp, rax
            mov rdi, rbx
            mov rsi, rbp
            call rt_write_exe
            mov rdi, rbx
            mov rsi, rbp
            call rt_write_exe
        """)
        target = self.root / "existing"
        target.write_bytes(b"previous")
        target.chmod(0o644)
        for path in (target, exe):
            self.run_program(exe, path, input=b"new\x00", umask=0o027)
            self.assertEqual(path.read_bytes(), b"new\x00")
            self.assertEqual(path.stat().st_mode & 0o777, 0o750)

    def test_paths_and_failed_output(self):
        exe = self.build("""
            call rt_read_stdin
            mov rdi, rax
            call rt_read_file
        """)
        self.run_program(exe, input=b"test\0truncated", status=101)
        self.run_program(exe, input=b"missing", status=101)
        exe = self.build("mov edi, 7; mov esi, 1; mov edx, 1; call rt_print_int")
        reader, writer = os.pipe()
        os.close(reader)
        with os.fdopen(writer, "wb") as pipe:
            result = subprocess.run([exe], stdout=pipe, stderr=subprocess.PIPE, timeout=10)
        self.assertEqual(result.returncode, 101)
        self.assertIn(b"write failed", result.stderr)

    def test_empty_reset_shares_one_cache_budget_with_nested_resets(self):
        exe = self.build("""
            call rt_mark
            mov r12, rax
            mov edi, 15 << 20
            call rt_buf
            call rt_mark
            mov r13, rax
            mov edi, 15 << 20
            call rt_buf
            mov byte ptr [rax + 8], 77
            mov rdi, r13
            call rt_reset
            mov rdi, r12
            call rt_reset
            mov edi, 15 << 20
            call rt_buf
            cmp byte ptr [rax + 8], 0
            jne failed
            mov edi, 1
            call rt_arg
            mov rdi, rax
            call rt_read_file
            mov rdi, rax
            mov esi, 1
            xor edx, edx
            call rt_print_str
        """)
        status = self.run_program(exe, "/proc/self/status").stdout
        # One cached mapping fits, two 15 MiB mappings would exceed the budget.
        self.assertLess(int(re.search(rb"VmSize:\s+(\d+)", status)[1]), 18 << 10)

    def test_retained_root_replace_and_spare_drain_under_limit(self):
        # Allocate a 4 MiB root block, rewind to 0 (retaining 4 MiB), then allocate
        # 12 MiB so .replace must unmap the full 4 MiB (not just 256 KiB) to fit 16 MiB.
        exe = self.build("""
            call rt_mark
            mov r12, rax
            mov edi, 4 << 20
            call rt_buf
            mov byte ptr [rax + (4 << 20) + 7], 99
            mov rdi, r12
            call rt_reset
            mov edi, (12 << 20)
            call rt_buf
            cmp byte ptr [rax + 8], 0
            jne failed
            mov byte ptr [rax + (12 << 20) + 7], 77
            mov rdi, r12
            call rt_reset
            # Retain a 4 MiB spare above a live root object, then drain spare on OOM retry.
            mov edi, 64
            call rt_buf
            call rt_mark
            mov r13, rax
            mov edi, 4 << 20
            call rt_buf
            mov byte ptr [rax + (4 << 20) + 7], 55
            mov rdi, r13
            call rt_reset
            mov edi, 11 << 20
            call rt_buf
            cmp byte ptr [rax + (11 << 20) + 7], 0
            jne failed
            mov rdi, r13
            call rt_reset
        """)
        self.run_program(exe, preexec_fn=limit_memory)

    def test_uninit_array_checks_and_mod_fill_modes(self):
        for stmt in (
            "mov rdi, -1; call rt_vec_uninit",
            "mov rdi, 0x1000000000000000; call rt_vec_uninit",
            "mov rdi, -1; call rt_vec32_uninit",
            "mov rdi, 0x2000000000000000; call rt_vec32_uninit",
            "mov rdi, -1; call rt_buf_uninit",
        ):
            with self.subTest(stmt=stmt):
                self.run_program(self.build(stmt), status=101)
        # Exercise AVX-512 (flags=0x18/0x14), AVX2 (0x08/0x04), and forced SSE2.
        for sse2_force, flags, width in ((0, 0x18, 8), (0, 0x08, 8), (1, 0x08, 8),
                                         (0, 0x14, 4), (0, 0x04, 4), (1, 0x04, 4)):
            exe = self.build(f"""
                mov byte ptr [r15 + 48], {sse2_force}
                mov edi, 1
                call rt_arg
                mov rdi, rax
                call rt_parse_int
                mov r12, rax
                mov rdi, r12
                call {"rt_vec_uninit" if width == 8 else "rt_vec32_uninit"}
                mov rbx, rax
                mov rdi, rbx
                mov rsi, r12
                mov edx, 37
                mov ecx, 17
                mov r8d, 997
                mov r9d, {flags}
                call rt_mod_fill
                cmp rax, r12
                jne failed
                mov r13, rdx
                xor r14d, r14d
                xor ecx, ecx
            check:
                cmp rcx, r12
                jae done
                {"mov rax, [rbx + rcx * 8 + 8]" if width == 8 else "mov eax, [rbx + rcx * 4 + 8]"}
                add r14, rax
                inc rcx
                jmp check
            done:
                cmp r13, r14
                jne failed
                mov rdi, r13
                mov esi, 1
                mov edx, 1
                call rt_print_int
            """)
            for n in (0, 1, 7, 8, 15, 16, 31, 32, 33, 100, 1025):
                expected = sum((i * 17 + 37) % 997 for i in range(n))
                with self.subTest(sse2=sse2_force, flags=flags, n=n):
                    out = self.run_program(exe, str(n)).stdout
                    self.assertEqual(out, f"{expected}\n".encode())

    def test_spare_drain_for_snapshot_stdin_and_sort(self):
        # Populate [r15 + SPARE] with a large cached slab while keeping live allocations
        # below the 16 MiB RLIMIT_AS ceiling, then force rt_snapshot, rt_read_stdin
        # (.extend mremap), and rt_radix_sort to exceed 16 MiB unless they drain SPARE.
        snap_exe = self.build("""
            mov edi, 4 << 20
            call rt_buf
            mov r13, rax
            mov byte ptr [r13 + 8], 42
            call rt_mark
            mov r12, rax
            mov edi, 10 << 20
            call rt_buf
            mov byte ptr [rax + 8], 99
            mov rdi, r12
            call rt_reset
            mov rdi, r13
            mov esi, 1
            call rt_snapshot
            cmp byte ptr [rax + 8], 42
            jne failed
            mov rdi, rax
            mov esi, 1
            call rt_release_snapshot
        """)
        self.run_program(snap_exe, preexec_fn=limit_memory)

        stdin_exe = self.build("""
            mov edi, 64
            call rt_buf
            call rt_mark
            mov r12, rax
            mov edi, 10 << 20
            call rt_buf
            xor edi, edi
            call rt_reset
            call rt_read_stdin
            cmp qword ptr [rax], 4194304
            jne failed
            cmp byte ptr [rax + 8 + 4194303], 0x5a
            jne failed
        """)
        self.run_program(stdin_exe, input=b"Z" * (4 << 20), preexec_fn=limit_memory)

        sort_exe = self.build("""
            mov edi, 64
            call rt_vec
            mov rbx, rax
            xor ecx, ecx
        fill:
            mov rax, 64
            sub rax, rcx
            mov [rbx + rcx * 8 + 8], rax
            inc rcx
            cmp rcx, 64
            jb fill
            call rt_mark
            mov r12, rax
            mov edi, (15 << 20) + (384 << 10)
            call rt_buf
            mov rdi, r12
            call rt_reset
            mov rdi, rbx
            call rt_radix_sort
            cmp qword ptr [rbx + 8], 1
            jne failed
            cmp qword ptr [rbx + 64 * 8], 64
            jne failed
        """)
        self.run_program(sort_exe, preexec_fn=limit_memory)

    def test_radix_sort_leaves_upper_ymm_clean(self):
        # 65,536 keys with a nonzero base (0x80000000) and a single-element final
        # bucket enter .sort_packed -> .sort_expand on the <4 element tail;
        # upper 128 bits of ymm2 must remain zero on return.
        exe = self.build("""
            call rt_avx2
            jne skip
            mov edi, 65536
            call rt_vec
            mov rbx, rax
            mov r8, 0x80000000
            xor ecx, ecx
        fill:
            lea rax, [r8 + 100]
            mov [rbx + rcx * 8 + 8], rax
            inc rcx
            cmp rcx, 65535
            jb fill
            lea rax, [r8 + 99999999]
            mov [rbx + 8], rax
            lea rax, [r8 + 1]
            mov [rbx + 65535 * 8 + 8], rax
            vzeroupper
            mov rdi, rbx
            call rt_radix_sort
            vextracti128 xmm0, ymm2, 1
            ptest xmm0, xmm0
            jnz failed
            vzeroupper
            mov r8, 0x80000000
            lea rax, [r8 + 1]
            cmp [rbx + 8], rax
            jne failed
            lea rax, [r8 + 99999999]
            cmp [rbx + 65535 * 8 + 8], rax
            jne failed
        skip:
        """)
        self.run_program(exe)


if __name__ == "__main__":
    unittest.main()
