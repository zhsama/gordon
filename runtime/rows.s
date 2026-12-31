# RDI, RSI and RDX point to the destination, source and factor vectors.
# RCX and R8 are base indices into the destination and factors, R9 is
# the source stride. Stack arguments are width, stop and start.
# EAX bit 0 permits AVX-512, bit 1 replaces the destination with the sum.
part rt_rows32
rt_rows32:
    mov r11d, eax
    cmp rdi, rsi
    je .rows_skip
    cmp rdi, rdx
    je .rows_skip
    cmp qword ptr [rsp + 8], 32
    jl .rows_skip
    test r9, r9
    jle .rows_skip
    mov rax, [rsp + 24]
    test rax, rax
    js .rows_skip
    mov r10, [rsp + 16]
    cmp r10, rax
    jle .rows_skip
    sub r10, rax
    cmp r10, 2
    jb .rows_skip
    add r8, rax
    mov rax, [rdx]
    sub rax, r10
    jb .rows_skip
    cmp r8, rax
    ja .rows_skip
    mov rax, [rdi]
    sub rax, [rsp + 8]
    jb .rows_skip
    cmp rcx, rax
    ja .rows_skip
    lea rdi, [rdi + rcx * 4 + 8]
    lea r8, [rdx + r8 * 4 + 8]

    # With nonnegative indices and positive stride, a nonwrapping last
    # row in bounds implies the same for every earlier row.
    mov rax, [rsp + 16]
    dec rax
    mul r9
    test rdx, rdx
    jnz .rows_skip
    mov rdx, [rsi]
    sub rdx, [rsp + 8]
    jb .rows_skip
    cmp rax, rdx
    ja .rows_skip
    call rt_avx2
    jne .rows_skip
    mov rax, [rsp + 24]
    imul rax, r9
    lea rsi, [rsi + rax * 4 + 8]
    shl r9, 2
    lea rdx, [r8 + r10 * 4]
    mov rax, r10
    test r11d, 2
    jz .rows_accumulate
    # For independent column dots the outer loop counts columns, and
    # the initial accumulator is zero regardless of the old destination.
    mov r10, rdi
    mov rcx, [rsp + 8]
    xor eax, eax
    rep stosd
    mov rdi, r10
    mov rax, [rsp + 8]
.rows_accumulate:
    mov rcx, [rsp + 8]
    lea rcx, [rdi + rcx * 4]
# The batch cleanup also enters here with a nonempty rectangle.
# Advance RDI/RSI by its width in bytes, preserving R8 and R9.
.rows_columns:
    test r11d, 1
    jz .rows_avx2
    cmp byte ptr [r15 + 49], 0
    je .rows_avx2

.macro row_block reg, move, size, factor, tmp, count, lanes:vararg
1:  lea r10, [rdi + \count * \size]
    cmp r10, rcx
    ja 3f
    .irp i, \lanes
    \move \reg\i, [rdi + \i * \size]
    .endr
    mov r10, rsi
    mov r11, r8
2:  vpbroadcastd \factor, [r11]
    .irp i, \lanes
    vpmulld \tmp, \factor, [r10 + \i * \size]
    vpaddd \reg\i, \reg\i, \tmp
    .endr
    add r10, r9
    add r11, 4
    cmp r11, rdx
    jb 2b
    .irp i, \lanes
    \move [rdi + \i * \size], \reg\i
    .endr
    add rdi, \count * \size
    add rsi, \count * \size
    cmp rdi, rcx
    je .rows_done
    jmp 1b
3:
.endm

    row_block zmm, vmovdqu32, 64, zmm16, zmm17, 16, 0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15
    row_block zmm, vmovdqu32, 64, zmm4, zmm5, 4, 0,1,2,3
    row_block zmm, vmovdqu32, 64, zmm4, zmm5, 1, 0
    jmp .rows_tail
.rows_avx2:
    row_block ymm, vmovdqu, 32, ymm8, ymm9, 8, 0,1,2,3,4,5,6,7
    row_block ymm, vmovdqu, 32, ymm4, ymm5, 1, 0

    # The guards already cover the final partial block. Never read
    # through the end of a row, even if it happens to be mapped.
.rows_tail:
    push rax
    push rbx
1:  mov ebx, [rdi]
    mov r10, rsi
    mov r11, r8
2:  mov eax, [r11]
    imul eax, [r10]
    add ebx, eax
    add r10, r9
    add r11, 4
    cmp r11, rdx
    jb 2b
    mov [rdi], ebx
    add rdi, 4
    add rsi, 4
    cmp rdi, rcx
    jb 1b
    pop rbx
    pop rax
.rows_done:
    vzeroupper
    ret
.rows_skip:
    xor eax, eax
    ret

# Batch independent output rows. Same vectors as rt_rows32, but RCX/R8
# are destination/factor pitches and two extra stack arguments give the
# outer stop/start. Return a multiple of four rows or zero for fallback.
.global rt_batch32
part rt_batch32
rt_batch32:
    cmp rdi, rsi
    je .batch_skip
    cmp rdi, rdx
    je .batch_skip
    cmp qword ptr [rsp + 8], 32
    jl .batch_skip
    cmp rcx, [rsp + 8]
    jl .batch_skip
    test r8, r8
    jle .batch_skip
    test r9, r9
    jle .batch_skip
    cmp qword ptr [rsp + 24], 0
    jl .batch_skip
    mov r10, [rsp + 16]
    sub r10, [rsp + 24]
    jo .batch_skip
    cmp r10, 8
    jl .batch_skip
    cmp qword ptr [rsp + 40], 0
    jl .batch_skip
    mov r11, [rsp + 32]
    sub r11, [rsp + 40]
    jo .batch_skip
    and r11, -4
    cmp r11, 4
    jl .batch_skip
    call rt_avx2
    jne .batch_skip

    # Nonnegative ranges and positive pitches bound each rectangle by
    # its last row. Reject signed overflow before comparing the lengths.
.macro batch_span vec, pitch, stop, width
    mov rax, [rsp + \stop]
    dec rax
    imul rax, \pitch
    jo .batch_skip
    add rax, [rsp + \width]
    jo .batch_skip
    cmp rax, [\vec]
    ja .batch_skip
.endm
    vmovd xmm3, eax
    batch_span rdi, rcx, 32, 8
    batch_span rdx, r8, 32, 16
    batch_span rsi, r9, 16, 8
    mov rax, [rsp + 40]
    imul rax, rcx
    lea rdi, [rdi + rax * 4 + 8]
    mov rax, [rsp + 40]
    imul rax, r8
    add rax, [rsp + 24]
    lea rdx, [rdx + rax * 4 + 8]
    mov rax, [rsp + 24]
    imul rax, r9
    lea rsi, [rsi + rax * 4 + 8]
    shl rcx, 2
    shl r9, 2
    push rbx
    push r12
    push r13
    push r14
    push rbp
    mov rbp, rsp
    mov r12, [rbp + 48]
    shl r12, 2
    lea r13, [r8 * 4]
    shl r10, 2

    # A dword has an exact signed-word representative modulo 2^32
    # iff adding 32768 leaves its upper half zero. Test both inputs
    # before the first store. The final load may overlap the previous one.
    mov eax, 32768
    vmovd xmm0, eax
    vpbroadcastd ymm0, xmm0
    vpxor ymm2, ymm2, ymm2
.macro check_words base, pitch, rows, width
    mov rax, \base
    .ifnc \rows,rbx
    mov rbx, \rows
    .endif
1:  lea r8, [rax + \width - 32]
    mov r14, rax
2:  vpaddd ymm1, ymm0, [r14]
    vpor ymm2, ymm2, ymm1
    add r14, 32
    cmp r14, r8
    jb 2b
    vpaddd ymm1, ymm0, [r8]
    vpor ymm2, ymm2, ymm1
    add rax, \pitch
    dec rbx
    jnz 1b
    vpsrld ymm2, ymm2, 16
    vptest ymm2, ymm2
    jnz .batch_wide
.endm
    check_words rdx, r13, r11, r10
    mov rbx, r10
    shr rbx, 2
    check_words rsi, r9, rbx, r12

    # Reuse the five outgoing argument slots for the panel loop.
    # Each source panel uses at most 32 rows x 64 words (4 KiB).
    .equ batch_width, 48
    .equ batch_count, 56
    .equ batch_left, 64
    .equ batch_dst, 72
    .equ batch_src, 80
    .equ batch_wide_ok, -8
    .equ batch_stride, -16
    .equ batch_rows_left, -24
    .equ batch_rows_now, -32
    .equ batch_in, -40
    .equ batch_out, -48
    sub rsp, 48
    vmovd [rbp + batch_wide_ok], xmm3
    mov [rbp + batch_stride], r9
    mov [rbp + batch_width], r12
    mov [rbp + batch_count], r11
    mov [rbp + batch_left], r10
    mov [rbp + batch_dst], rdi
    mov [rbp + batch_src], rsi
.batch_panel:
    mov r10, [rbp + batch_left]
    mov eax, 128
    cmp r10, rax
    cmova r10, rax
    mov rdi, [rbp + batch_dst]
    mov rsi, [rbp + batch_src]
    mov r12, [rbp + batch_width]
    cmp r10, 4
    je .batch_edge
    and r10, -8
    cmp byte ptr [rbp + batch_wide_ok], 0
    je .batch_avx2
    cmp byte ptr [r15 + 52], 0
    je .batch_avx2
    cmp r12, 256
    jb .batch_avx2
    mov r11, [rbp + batch_count]
    mov [rbp + batch_out], rdi
    mov [rbp + batch_in], rdx

    # The last even panel can have 2..32 terms. Mask both halves
    # before packing, including an entirely absent second half.
    mov r8, rcx
    mov ecx, 128
    sub ecx, r10d
    shr ecx, 2
    mov eax, -1
    shr eax, cl
    mov rcx, r8
    kmovw k1, eax
    shr eax, 16
    kmovw k2, eax
    vpmovzxbw zmm31, [rip + .batch_even]

    # Pack at most 256 coefficient rows (16 KiB) per strip. Walk
    # backward to grow the stack a cache line at a time and leave
    # coefficients in row order for reuse across the column tiles.
.batch_strip:
    lea rsp, [rbp + batch_out]
    and rsp, -64
    mov ebx, 256
    cmp rbx, r11
    cmova rbx, r11
    sub r11, rbx
    mov [rbp + batch_rows_left], r11
    mov [rbp + batch_rows_now], rbx
    kxnorw k3, k3, k3
    kxnorw k4, k4, k4
    kxnorw k5, k5, k5
    kxnorw k6, k6, k6
    mov rax, rbx
    imul rax, r13
    add rax, [rbp + batch_in]
    mov [rbp + batch_in], rax
1:  sub rax, r13
    sub rsp, 64
    vmovdqu32 zmm0{k1}{z}, [rax]
    vmovdqu32 zmm1{k2}{z}, [rax + 64]
    vpermt2w zmm0, zmm31, zmm1
    vmovdqa32 [rsp], zmm0
    dec rbx
    jnz 1b
    sub rsp, 4096

# Four output rows share each packed pair of source rows. AVX2 still
# takes the two low words directly from adjacent dword coefficients.
.macro batch_row phase, reg, size, move, dst, src, packed, a, b, c, d
    .ifc \phase,load
    \move \reg\a, [rbx + \dst]
    \move \reg\b, [rbx + \dst + \size]
    .if \size == 64
    vmovdqu32 zmm\c, [rbx + \dst + 128]
    vmovdqu32 zmm\d, [rbx + \dst + 192]
    .endif
    .endif
    .ifc \phase,update
    .if \size == 64
    vpbroadcastd zmm10, [r8 + \packed]
    vpdpwssd zmm\a, zmm10, zmm12
    vpdpwssd zmm\b, zmm10, zmm13
    vpdpwssd zmm\c, zmm10, zmm14
    vpdpwssd zmm\d, zmm10, zmm15
    .else
    vpbroadcastq ymm10, [r8 + \src]
    vpshufb ymm10, ymm10, ymm15
    vpmaddwd ymm11, ymm10, ymm12
    vpaddd ymm\a, ymm\a, ymm11
    vpmaddwd ymm11, ymm10, ymm13
    vpaddd ymm\b, ymm\b, ymm11
    .endif
    .endif
    .ifc \phase,partial
    vpmaskmovd [rbx + \dst], ymm8, ymm\a
    vpmaskmovd [rbx + \dst + 32], ymm9, ymm\b
    .endif
    .ifc \phase,store
    .if \size == 64
    vmovdqu32 [rbx + \dst]{k3}, zmm\a
    vmovdqu32 [rbx + \dst + 64]{k4}, zmm\b
    vmovdqu32 [rbx + \dst + 128]{k5}, zmm\c
    vmovdqu32 [rbx + \dst + 192]{k6}, zmm\d
    .else
    vmovdqu [rbx + \dst], ymm\a
    vmovdqu [rbx + \dst + 32], ymm\b
    .endif
    .endif
.endm

.macro batch_rows phase, reg, size, move
    batch_row \phase, \reg, \size, \move, 0, 0, 0, 0,1,16,17
    batch_row \phase, \reg, \size, \move, rcx, r13, 64, 2,3,18,19
    batch_row \phase, \reg, \size, \move, rcx*2, r13*2, 128, 4,5,20,21
    batch_row \phase, \reg, \size, \move, r14, r14, 192, 6,7,22,23
.endm

.macro batch_pair reg, size, move, bytes
    \move \reg\()12, [rax]
    \move \reg\()13, [rax + \size]
    .if \size == 64
    vmovdqa32 zmm14, [rax + 128]
    vmovdqa32 zmm15, [rax + 192]
    .endif
    batch_rows update, \reg, \size, \move
    .if \size == 64
    add r8, 4
    .else
    add r8, 8
    .endif
    add rax, \bytes
.endm

.macro batch_tiles reg, size, move, bytes
1:  cmp r12, \bytes
    jae 7f
    .if \size == 64
    # A single remaining AVX2 tile is cheaper. Otherwise overlap
    # the last full VNNI tile and write only its unprocessed suffix.
    cmp r12, 64
    jbe 5f
    lea rdi, [rdi + r12 - 256]
    lea rsi, [rsi + r12 - 256]
    mov rbx, rcx
    mov ecx, 256
    sub ecx, r12d
    shr ecx, 2
    mov rax, -1
    shl rax, cl
    mov rcx, rbx
    kmovq k3, rax
    kshiftrq k4, k3, 16
    kshiftrq k5, k3, 32
    kshiftrq k6, k3, 48
    .else
    # Back up to the last complete 16 columns. The checked row has at
    # least 32 columns. Store only the lanes that have not been updated.
    lea rdi, [rdi + r12 - 64]
    lea rsi, [rsi + r12 - 64]
    vmovd xmm8, r12d
    vpbroadcastd ymm8, xmm8
    vpmovzxbd ymm9, qword ptr [rip + .batch_offsets + 8]
    vpcmpgtd ymm9, ymm8, ymm9
    vpmovzxbd ymm10, qword ptr [rip + .batch_offsets]
    vpcmpgtd ymm8, ymm8, ymm10
    .endif
7:  mov rax, rsi
    mov r8, rsp
    mov rbx, r10
2:  .irp offset, 0, 32, 64, 96, 128, 160, 192, 224
    .if \offset < \bytes
    vmovdqu ymm0, [rax + r9 + \offset]
    vpslld ymm0, ymm0, 16
    vpblendw ymm0, ymm0, [rax + \offset], 0x55
    vmovdqa [r8 + \offset], ymm0
    .endif
    .endr
    add r8, \bytes
    lea rax, [rax + r9 * 2]
    sub rbx, 8
    jnz 2b
    mov r9, r8
    .if \size == 64
    lea r8, [rsp + 4096]
    mov r11, [rbp + batch_rows_now]
    .else
    mov r8, rdx
    mov r11, [rbp + batch_count]
    .endif
    mov rbx, rdi
3:  lea r14, [rcx + rcx * 2]
    batch_rows load, \reg, \size, \move
    .if \size == 32
    lea r14, [r13 + r13 * 2]
    .endif
    mov rax, rsp
    .if \size == 64
    # Enter the second half first if the panel contains an odd pair count.
    test r10, 8
    jnz 4f
8:  batch_pair \reg, \size, \move, \bytes
    .endif
4:  batch_pair \reg, \size, \move, \bytes
    cmp rax, r9
    .if \size == 64
    jb 8b
    .else
    jb 4b
    .endif
    .if \size == 32
    lea r14, [rcx + rcx * 2]
    cmp r12, \bytes
    jae 6f
    batch_rows partial, \reg, \size, \move
    jmp 7f
6:
    .endif
    batch_rows store, \reg, \size, \move
7:
    .if \size == 64
    mov rax, r10
    shr rax, 1
    sub r8, rax
    add r8, 256
    .else
    sub r8, r10
    lea r8, [r8 + r13 * 4]
    .endif
    lea rbx, [rbx + rcx * 4]
    sub r11, 4
    jnz 3b
    mov r9, [rbp + batch_stride]
    add rdi, \bytes
    add rsi, \bytes
    sub r12, \bytes
    ja 1b
    .if \size == 32
    jmp .batch_next
    .endif
5:
.endm
    batch_tiles zmm, 64, vmovdqu32, 256
    mov r11, [rbp + batch_rows_left]
    test r11, r11
    jz .batch_strip_done
    mov rax, [rbp + batch_rows_now]
    imul rax, rcx
    mov r12, [rbp + batch_width]
    mov rdi, [rbp + batch_out]
    add rdi, rax
    mov [rbp + batch_out], rdi
    mov rsi, [rbp + batch_src]
    jmp .batch_strip
.batch_strip_done:
    # The overlap leaves a negative byte count, a full tile leaves zero.
    test r12, r12
    jle .batch_next
    mov rdi, [rbp + batch_dst]
    mov rax, [rbp + batch_width]
    sub rax, r12
    add rdi, rax
.batch_avx2:
    lea rsp, [rbp + batch_out]
    and rsp, -64
    sub rsp, 4096
    vbroadcasti128 ymm15, [rip + .batch_shuffle]
    batch_tiles ymm, 32, vmovdqu, 64

    # Reuse the single-row kernel for a final unpaired reduction term.
.batch_edge:
    mov rbx, [rbp + batch_count]
    mov r14, rcx
    mov r8, rdx
    push rdx
    push r10
1:  lea rcx, [rdi + r12]
    mov rdx, [rsp]
    add rdx, r8
    mov r11d, [rbp + batch_wide_ok]
    call .rows_columns
    sub rdi, r12
    sub rsi, r12
    add rdi, r14
    add r8, r13
    dec rbx
    jnz 1b
    pop r10
    pop rdx
    mov rcx, r14
.batch_next:
    sub [rbp + batch_left], r10
    jz .batch_done
    add rdx, r10
    shr r10, 2
    imul r10, r9
    add [rbp + batch_src], r10
    jmp .batch_panel
.batch_done:
    mov r11, [rbp + batch_count]
    jmp .batch_return
.batch_wide:
    xor r11d, r11d
.batch_return:
    vzeroupper
    mov rsp, rbp
    pop rbp
    pop r14
    pop r13
    pop r12
    pop rbx
    mov rax, r11
    ret
.batch_skip:
    xor eax, eax
    ret
.batch_shuffle:
    .long 0x05040100, 0x05040100, 0x05040100, 0x05040100
.batch_offsets:
    .byte 60, 56, 52, 48, 44, 40, 36, 32, 28, 24, 20, 16, 12, 8, 4, 0
.batch_even:
    .irp i,0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31
    .byte 2 * \i
    .endr
