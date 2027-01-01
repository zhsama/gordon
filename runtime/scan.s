# SSE2 is part of the x86-64 baseline. Consume only complete in-bounds blocks.
# RSI returns the new cursor. The original scalar loop handles the remainder
# and every invalid range, preserving the first trapping access.
.macro span
    xor eax, eax
    mov r9, rdx
    xor edx, edx
    cmp r9, [rdi]
    ja 9f
    cmp rsi, r9
    jae 9f
    sub r9, rsi
    and r9, -16
    jz 9f
    add r9, rsi
    pxor xmm7, xmm7
.endm

.macro horizontal dest, lanes
    movhlps xmm5, \lanes
    paddq \lanes, xmm5
    movq \dest, \lanes
.endm

part rt_byte_sum
rt_byte_sum:
    span
    pxor xmm0, xmm0
    # A complete AVX2 group leaves at most seven SSE2 vectors. Keep
    # independent qword sums until all full groups have been consumed.
    mov rax, r9
    sub rax, rsi
    shr rax, 7
    jz 1f
    call rt_avx2
    jne 1f
    vzeroupper                      # Extend both zeroed XMM registers
    vpxor ymm1, ymm1, ymm1
    vpxor ymm2, ymm2, ymm2
    vpxor ymm3, ymm3, ymm3
2:
    .irp lane, 0, 1, 2, 3
    vpsadbw ymm4, ymm7, [rdi + rsi + 8 + 32 * \lane]
    vpaddq ymm\lane, ymm\lane, ymm4
    .endr
    add rsi, 128
    dec rax
    jnz 2b
    vpaddq ymm0, ymm0, ymm1
    vpaddq ymm2, ymm2, ymm3
    vpaddq ymm0, ymm0, ymm2
    vextracti128 xmm1, ymm0, 1
    vpaddq xmm0, xmm0, xmm1
    vzeroupper
    cmp rsi, r9
    je 3f
1:  movdqu xmm1, [rdi + rsi + 8]
    psadbw xmm1, xmm7
    paddq xmm0, xmm1
    add rsi, 16
    cmp rsi, r9
    jb 1b
3:  horizontal rax, xmm0
9:  ret

# Reassociate only wrapping addition. Widen unsigned dwords before the
# first add, so a carry within a dword cannot corrupt its neighbor.
.macro integer_sum name, width
part \name
\name:
    span
    lea r10, [rsi + 128]
    cmp r10, r9
    ja 3f
    call rt_avx2
    jne 3f
    # A nonzero ECX caps this reduction at AVX2. Both vector loops
    # process exactly 16 elements and share the final horizontal sum.
    test ecx, ecx
    jnz 2f
    cmp byte ptr [r15 + 49], 1
    jne 2f
    vpxord zmm0, zmm0, zmm0
    vpxord zmm1, zmm1, zmm1
6:
    .if \width == 8
    vpaddq zmm0, zmm0, [rdi + rsi * 8 + 8]
    vpaddq zmm1, zmm1, [rdi + rsi * 8 + 72]
    .else
    vpmovzxdq zmm2, ymmword ptr [rdi + rsi * 4 + 8]
    vpmovzxdq zmm3, ymmword ptr [rdi + rsi * 4 + 40]
    vpaddq zmm0, zmm0, zmm2
    vpaddq zmm1, zmm1, zmm3
    .endif
    add rsi, 16
    cmp rsi, r9
    jb 6b
    vpaddq zmm0, zmm0, zmm1
    vextracti64x4 ymm1, zmm0, 1
    jmp 7f
2:  vpxor ymm0, ymm0, ymm0
    vpxor ymm1, ymm1, ymm1
1:
    .irp offset, 0, 8
    .if \width == 8
    vpaddq ymm0, ymm0, [rdi + rsi * 8 + 8 + \offset * 8]
    vpaddq ymm1, ymm1, [rdi + rsi * 8 + 40 + \offset * 8]
    .else
    vpmovzxdq ymm2, xmmword ptr [rdi + rsi * 4 + 8 + \offset * 4]
    vpmovzxdq ymm3, xmmword ptr [rdi + rsi * 4 + 24 + \offset * 4]
    vpaddq ymm0, ymm0, ymm2
    vpaddq ymm1, ymm1, ymm3
    .endif
    .endr
    add rsi, 16
    cmp rsi, r9
    jb 1b
7:  vpaddq ymm0, ymm0, ymm1
    vextracti128 xmm1, ymm0, 1
    vpaddq xmm0, xmm0, xmm1
    vzeroupper
    jmp 5f
3:  pxor xmm0, xmm0
    pxor xmm1, xmm1
4:
    .irp offset, 0, 4
    .if \width == 8
    movdqu xmm2, [rdi + rsi * 8 + 8 + \offset * 8]
    movdqu xmm3, [rdi + rsi * 8 + 24 + \offset * 8]
    .else
    movq xmm2, [rdi + rsi * 4 + 8 + \offset * 4]
    movq xmm3, [rdi + rsi * 4 + 16 + \offset * 4]
    punpckldq xmm2, xmm7
    punpckldq xmm3, xmm7
    .endif
    paddq xmm0, xmm2
    paddq xmm1, xmm3
    .endr
    add rsi, 8
    cmp rsi, r9
    jb 4b
    paddq xmm0, xmm1
5:  horizontal rax, xmm0
9:  ret
.endm

integer_sum rt_word_sum, 8
integer_sum rt_dword_sum, 4

# RCX holds the needle, R8 bit 0 selects inequality.
.macro byte_mask
    punpcklbw xmm0, xmm0
    pshuflw xmm0, xmm0, 0
    pshufd xmm0, xmm0, 0
    movd xmm6, r8d
    pslld xmm6, 31
    psrad xmm6, 31
    pshufd xmm6, xmm6, 0
    movdqu xmm1, [rip + .ones]
.endm

# Probe once, including OS support for saving YMM, opmask and ZMM state.
# Leave ZF set when AVX2 is available. All input registers survive.
part rt_avx2
rt_avx2:
    cmp byte ptr [r15 + 48], 0
    jne 2f
    push rax
    push rcx
    push rdx
    push rbx
    push rsi
    mov byte ptr [r15 + 48], 1
    xor eax, eax
    cpuid
    cmp eax, 7
    jb 1f
    mov eax, 1
    cpuid
    mov esi, ecx
    and ecx, 0x18000000
    cmp ecx, 0x18000000
    jne 1f
    xor ecx, ecx
    xgetbv
    and eax, 0xe6
    cmp eax, 0xe6
    je .wide_state
    xor esi, esi
    and eax, 6
    cmp eax, 6
    jne 1f
.wide_state:
    mov eax, 7
    xor ecx, ecx
    cpuid
    test bl, 8                      # BMI1 for ANDN in table-based reductions
    setnz byte ptr [r15 + 51]
    test ebx, 0x100                  # BMI2 is independent of AVX2
    setnz byte ptr [r15 + 50]
    test ebx, 32
    jz 1f
    mov byte ptr [r15 + 48], 2
    test esi, 0x00800000             # POPCNT, also cleared without ZMM state
    jz 1f
    mov edx, ebx
    and ebx, 0x40010000              # AVX512F and AVX512BW
    cmp ebx, 0x40010000
    jne 1f
    mov byte ptr [r15 + 49], 1
    test edx, 0x20000                # AVX512DQ for full-width integer products
    setnz byte ptr [r15 + 53]
    test ecx, 0x800                  # AVX512_VNNI also requires the wide OS state
    setnz byte ptr [r15 + 52]
1:  pop rsi
    pop rbx
    pop rdx
    pop rcx
    pop rax
2:  cmp byte ptr [r15 + 48], 2
    ret

# Subtract a comparison mask to increment matching byte lanes. R10 holds
# the byte length of the vectorized prefix for the final inequality count.
part rt_byte_matches
rt_byte_matches:
    span
    cmp rcx, 255
    ja 9f
    mov r10, r9
    sub r10, rsi
    mov rax, r10
    shr rax, 7
    jz .narrow
    call rt_avx2
    je .wide
.narrow:
    imul ecx, ecx, 0x01010101
    movd xmm0, ecx
    pshufd xmm0, xmm0, 0
    pxor xmm1, xmm1
.sse_blocks:
    # At most 255 vectors contribute to both counters together. Add
    # their byte lanes before widening, even for an all-matching batch.
    mov rcx, r9
    sub rcx, rsi
    shr rcx, 4
    mov eax, 255
    cmp rcx, rax
    cmova rcx, rax
    pxor xmm2, xmm2
    pxor xmm3, xmm3
    # With an odd number of vectors, consume one before the pairs.
    shr ecx, 1
    jnc 1f
    inc ecx
    add rsi, 16
    jmp 2f
1:  add rsi, 32
    movdqu xmm6, [rdi + rsi - 24]
    pcmpeqb xmm6, xmm0
    psubb xmm2, xmm6
2:  movdqu xmm6, [rdi + rsi - 8]
    pcmpeqb xmm6, xmm0
    psubb xmm3, xmm6
    dec ecx
    jnz 1b
    paddb xmm2, xmm3
    psadbw xmm2, xmm7
    paddq xmm1, xmm2
    cmp rsi, r9
    jb .sse_blocks
.matched:
    horizontal rax, xmm1
    test r8b, 1
    jz 9f
    sub r10, rax
    mov rax, r10
9:  ret

.wide:
    # RAX counts the remaining 128-byte groups. Each of the four vectors
    # can accumulate 255 rounds independently before widening.
    movd xmm0, ecx
    vpbroadcastb ymm0, xmm0
    vpxor ymm7, ymm7, ymm7
    vpxor ymm1, ymm1, ymm1
.outer:
    mov ecx, 255
    cmp rax, rcx
    cmovb rcx, rax
    sub rax, rcx
    vpxor ymm2, ymm2, ymm2
    vpxor ymm3, ymm3, ymm3
    vpxor ymm4, ymm4, ymm4
    vpxor ymm5, ymm5, ymm5
1:  vpcmpeqb ymm8, ymm0, [rdi + rsi + 8]
    vpcmpeqb ymm9, ymm0, [rdi + rsi + 40]
    vpcmpeqb ymm10, ymm0, [rdi + rsi + 72]
    vpcmpeqb ymm11, ymm0, [rdi + rsi + 104]
    vpsubb ymm2, ymm2, ymm8
    vpsubb ymm3, ymm3, ymm9
    vpsubb ymm4, ymm4, ymm10
    vpsubb ymm5, ymm5, ymm11
    add rsi, 128
    dec ecx
    jnz 1b
    vpsadbw ymm2, ymm2, ymm7
    vpsadbw ymm3, ymm3, ymm7
    vpsadbw ymm4, ymm4, ymm7
    vpsadbw ymm5, ymm5, ymm7
    vpaddq ymm2, ymm2, ymm3
    vpaddq ymm4, ymm4, ymm5
    vpaddq ymm2, ymm2, ymm4
    vpaddq ymm1, ymm1, ymm2
    test rax, rax
    jnz .outer
    vextracti128 xmm3, ymm1, 1
    vpaddq xmm1, xmm1, xmm3
    # The low halves retain the needle, partial sums and zero vector.
    # Let SSE2 consume complete vectors in the last partial AVX2 group.
    vzeroupper
    cmp rsi, r9
    jb .sse_blocks
    jmp .matched

# In addition to the count, compute the sum of matching indices in RDX.
part rt_byte_positions
rt_byte_positions:
    span
    cmp rcx, 255
    ja 9f
    movd xmm0, ecx
    byte_mask
    movdqu xmm2, [rip + .lanes]
1:  movdqu xmm3, [rdi + rsi + 8]
    pcmpeqb xmm3, xmm0
    pxor xmm3, xmm6
    movdqa xmm4, xmm3
    pand xmm3, xmm1
    pand xmm4, xmm2
    psadbw xmm3, xmm7
    psadbw xmm4, xmm7
    horizontal r10, xmm3
    horizontal r11, xmm4
    add rax, r10
    imul r10, rsi
    add rdx, r11
    add rdx, r10
    add rsi, 16
    cmp rsi, r9
    jb 1b
9:  ret
part .ones
.ones:
    .fill 16, 1, 1
.lanes:
    .byte 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15

# RSI points to a caller-owned length and 256 word counters.
part rt_histogram
rt_histogram:
    mov rdx, [rdi]
.hist_limit:
    xchg rsi, rdi
    mov [rdi], rdx
    add rdi, 8
    mov r8, rdi
    xor eax, eax
    mov ecx, 256
    rep stosq
.hist_remainder:
    test rdx, rdx
    jz 2f
    add rsi, 8
    add rdx, rsi
1:  movzx ecx, byte ptr [rsi]
    inc qword ptr [r8 + rcx * 8]
    inc rsi
    cmp rsi, rdx
    jb 1b
2:  ret

# All complete periods contribute (length - remainder) / 256 to every bin.
# RDX is the power-of-two period, RSI points to {length, counts[256]}.
part rt_uniform_counts
rt_uniform_counts:
    xchg rsi, rdi
    mov rax, [rsi]
    mov [rdi], rax
    add rdi, 8
    mov r8, rdi
    dec rdx
    and rdx, rax
    sub rax, rdx
    shr rax, 8
    mov ecx, 256
    rep stosq
    jmp .hist_remainder

# Count one complete period, scale the bins, then add the residual prefix.
# The full logical length in the first word also supports inequality queries.
part rt_period_counts
rt_period_counts:
    mov rax, [rdi]
    cmp rax, rdx
    jbe rt_histogram
    mov rcx, rdx
    xor edx, edx
    div rcx
    push rdi
    push rsi
    push rdx
    push rax
    mov rdx, rcx
    call .hist_limit
    pop rcx
    pop rdx
    pop r8
    pop rsi
    mov rax, [rsi]
    mov [r8], rax
    add r8, 8
    mov edi, 256
1:  mov rax, [r8 + rdi * 8 - 8]
    imul rax, rcx
    mov [r8 + rdi * 8 - 8], rax
    dec edi
    jnz 1b
    jmp .hist_remainder

# RDI = buf, RSI = exclusive limit, DL = intercept, CL = slope,
# R8 = shift, R9 = increment per shifted block. Return the scalar cursor.
part rt_byte_fill
rt_byte_fill:
    xor eax, eax
    cmp rsi, [rdi]
    ja 3f
    and rsi, -16
    jz 3f
    # Form [0, a, 2a, ... 15a] by a packed prefix sum.
    imul ecx, ecx, 0x01010101
    movd xmm0, ecx
    pshufd xmm0, xmm0, 0
    .irp shift, 1, 2, 4, 8
        movdqa xmm1, xmm0
        pslldq xmm1, \shift
        paddb xmm0, xmm1
    .endr
    pslldq xmm0, 1
    movzx edx, dl
    imul edx, edx, 0x01010101
    movd xmm1, edx
    pshufd xmm1, xmm1, 0
    paddb xmm0, xmm1
    # Each vector advances the linear term by 16*a modulo 256.
    shl ecx, 4
    movzx ecx, cl
    imul ecx, ecx, 0x01010101
    movd xmm2, ecx
    pshufd xmm2, xmm2, 0
    imul r9d, r9d, 0x01010101
    movd xmm3, r9d
    pshufd xmm3, xmm3, 0
    mov ecx, r8d
    mov r10, -1
    test ecx, ecx
    jz 1f
    shl r10, cl
    not r10
1:  movdqu [rdi + rax + 8], xmm0
    paddb xmm0, xmm2
    add rax, 16
    test rax, r10
    jnz 2f
    paddb xmm0, xmm3
2:  cmp rax, rsi
    jb 1b
3:  ret
