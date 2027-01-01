.intel_syntax noprefix
.text

# Linux x86-64 system calls.
.equ SYS_read, 0
.equ SYS_write, 1
.equ SYS_open, 2
.equ SYS_close, 3
.equ SYS_stat, 4
.equ SYS_fstat, 5
.equ SYS_mmap, 9
.equ SYS_munmap, 11
.equ SYS_rt_sigprocmask, 14
.equ SYS_mremap, 25
.equ SYS_getpid, 39
.equ SYS_exit, 60
.equ SYS_exit_group, 231
.equ SYS_rename, 82
.equ SYS_unlink, 87
.equ SYS_clock_gettime, 228
.equ CLOCK_MONOTONIC, 1
.equ EINTR, 4
.equ EEXIST, 17

.global rt_alloc, rt_mark, rt_reset, rt_vec, rt_vec32, rt_buf
.global rt_arg, rt_text, rt_slice, rt_concat, rt_eq, rt_str_int, rt_parse_int
.global rt_print_str, rt_print_bool, rt_print_int, rt_print_arg, rt_read_file, rt_read_stdin
.global rt_write_file, rt_write_exe, rt_same_file, rt_exit, rt_panic
.global rt_bounds, rt_divzero, rt_overflow, rt_uoverflow, rt_assert, rt_require, rt_ensure, rt_invariant, rt_decreases
.global rt_recursion, rt_monotonic_ns, rt_float_range

# Section boundaries let the native linker retain just the transitive
# dependencies of the runtime entries used by a program.
.macro part name
    .section .text.gd.\name,"ax",@progbits
__part_\name:
.endm

.include "arena.s"
.global rt_snapshot, rt_release_snapshot
.include "snapshots.s"
.include "strings.s"
.include "io.s"
.global rt_stream_file, rt_stream_stdin, rt_stream_read, rt_stream_next
.include "streams.s"
.global rt_byte_sum, rt_byte_matches, rt_byte_positions, rt_histogram, rt_byte_fill
.global rt_period_counts, rt_uniform_counts, rt_avx2, rt_word_sum, rt_dword_sum
.include "scan.s"
.global rt_crc32c, rt_sha256_blocks, rt_b64_encode, rt_b64_decode
.global rt_json_parse, rt_json_at_get_i64
.include "crypto.s"
.include "base64.s"
.include "json_simd.s"
.global rt_stride_bytes, rt_stride_dwords, rt_stride_words, rt_copy_elements
.include "strides.s"
.global rt_hoare_partition32, rt_hoare_partition64
.include "partition.s"
.global rt_prefix_reverse, rt_sort32, rt_sort64
.include "array_loops.s"
.global rt_madd32, rt_madd32_capped, rt_maddf, rt_maddf_capped
.include "madd.s"
.global rt_rows32
.include "rows.s"
.global rt_flags, rt_flag_stride, rt_flag_positions, rt_flush_flags
.include "flag_queue.s"
.include "flags.s"
.global rt_parallel
.include "parallel.s"
.global rt_radix_sort, rt_int_heap_push, rt_int_heap_pop
.include "sort.s"
.include "heap.s"
.global rt_hm_put, rt_hm_get_or, rt_hm_contains, rt_hm_remove
.global rt_hm_put_fast, rt_hm_get_or_fast, rt_hm_contains_fast, rt_hm_remove_fast
.include "hashmap.s"

part rt_monotonic_ns
rt_monotonic_ns:
    sub rsp, 16
    mov eax, SYS_clock_gettime
    mov edi, CLOCK_MONOTONIC
    mov rsi, rsp
    syscall
    test eax, eax
    jne .clock_fail
    imul rax, qword ptr [rsp], 1000000000
    jo .clock_fail
    add rax, [rsp + 8]
    jo .clock_fail
    add rsp, 16
    ret

part rt_exit
rt_exit:
    mov eax, SYS_exit_group
    syscall
    ud2

part rt_panic
rt_panic:
    push rdi
    mov edi, 2
    lea rsi, [rip + .panic_prefix]
    mov edx, 7
    call .write_all
    pop rdi
    mov esi, 2
    mov edx, 1
    call rt_print_str
    jmp .abort
.panic_prefix:
    .ascii "panic: "

.macro trap label, message
    part \label
\label:
    lea rsi, [rip + 1f]
    mov edx, 2f - 1f
    jmp .fatal
1:  .ascii "runtime error: \message\n"
2:
.endm

trap rt_bounds, "index out of bounds"
trap rt_divzero, "division by zero"
trap rt_overflow, "signed integer overflow"
trap rt_uoverflow, "unsigned integer overflow"
trap rt_float_range, "f64 cannot be represented as i64"
trap rt_assert, "assertion failed"
trap rt_require, "precondition failed"
trap rt_ensure, "postcondition failed"
trap rt_invariant, "loop invariant failed"
trap rt_decreases, "loop decreases check failed"
trap rt_recursion, "function decreases check failed"
trap .bad_size, "invalid allocation size"
trap .oom, "out of memory"
trap .bad_int, "invalid integer"
trap .bad_path, "invalid path"
trap .read_fail, "read failed"
trap .clock_fail, "monotonic clock failed"
trap .write_fail, "write failed"

part .fatal
.fatal:
    mov edi, 2
    call .write_all
.abort:
    mov edi, 101
    jmp rt_exit
