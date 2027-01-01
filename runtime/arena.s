# r15+0 and r15+8 belong to argc and argv.
.equ CURSOR, 16
.equ LIMIT, 24
.equ BLOCK, 32
.equ SPARE, 56
.equ SPARE_BYTES, 64
.equ MIN_BLOCK, 262144
.equ MAX_RETAIN, 16777216

.global rt_vec_uninit, rt_vec32_uninit, rt_buf_uninit, rt_mod_fill

# Each mapping starts with {previous block, limit, dirty end, padding}.
# Only record a high-water mark when leaving or rewinding a block.
.equ PREV, 0
.equ END_PTR, 8
.equ DIRTY, 16
.equ HEADER, 32

.macro seal
    cmp rax, [rdx + DIRTY]
    jbe 9f
    mov [rdx + DIRTY], rax
9:
.endm

part rt_alloc
rt_alloc:
    # Round up to 16, reserving a distinct address even for an empty struct.
    cmp rdi, 1
    adc rdi, 15
    jc .bad_size
    js .bad_size
    and rdi, -16
    mov rax, [r15 + CURSOR]
    lea rdx, [rax + rdi]
    cmp rdx, [r15 + LIMIT]
    ja .grow
    mov [r15 + CURSOR], rdx
    ret

.grow:
    mov rsi, rdi
    add rsi, HEADER + 4095
    jo .bad_size
    and rsi, -4096
    mov ecx, MIN_BLOCK
    cmp rsi, rcx
    cmovb rsi, rcx
    mov rdx, [r15 + BLOCK]
    test rdx, rdx
    jz .try_spare
    lea rcx, [rdx + HEADER]
    cmp rax, rcx
    je .replace
    seal
.try_spare:
    lea r8, [r15 + SPARE]
.spare_scan:
    mov rax, [r8]
    test rax, rax
    jz .map
    mov rcx, [rax + END_PTR]
    sub rcx, rax
    cmp rcx, rsi
    jae .use_spare
    lea r8, [rax + PREV]
    jmp .spare_scan
.use_spare:
    mov rdx, [rax + PREV]
    mov [r8], rdx
    sub [r15 + SPARE_BYTES], rcx
    mov rdx, [r15 + BLOCK]
    mov [rax + PREV], rdx
    mov [r15 + BLOCK], rax
    mov rcx, [rax + END_PTR]
    mov [r15 + LIMIT], rcx
    add rax, HEADER
    add rdi, rax
    mov [r15 + CURSOR], rdi
    ret
.map:
    push rdi
    push rsi
.mmap_try:
    xor edi, edi
    mov edx, 3                      # PROT_READ | PROT_WRITE
    mov r10d, 0x22                  # MAP_PRIVATE | MAP_ANONYMOUS
    mov r8, -1
    xor r9d, r9d
    mov eax, SYS_mmap
    syscall
    test rax, rax
    jns .mmap_ok
    cmp qword ptr [r15 + SPARE], 0
    je .oom
    call .drain_spare
    mov rsi, [rsp]
    jmp .mmap_try
.mmap_ok:
    pop rsi
    pop rdi
    mov rdx, [r15 + BLOCK]
    mov [rax + PREV], rdx
    mov [r15 + BLOCK], rax
    add rsi, rax
    mov [rax + END_PTR], rsi
    mov [r15 + LIMIT], rsi
    add rax, HEADER
    add rdi, rax
    mov [r15 + CURSOR], rdi
    ret

.replace:
    # An empty cached block has no live address marks. Drop it before
    # mapping a larger first object so both need not fit simultaneously.
    push rdi
    push rsi
    mov rdi, rdx
    mov rsi, [rdx + END_PTR]
    sub rsi, rdx
    mov eax, SYS_munmap
    syscall
    test eax, eax
    jnz .oom
    mov [r15 + BLOCK], rax
    pop rsi
    pop rdi
    jmp .try_spare

part .drain_spare
.drain_spare:
    mov rdx, [r15 + SPARE]
    mov qword ptr [r15 + SPARE], 0
    mov qword ptr [r15 + SPARE_BYTES], 0
1:  test rdx, rdx
    jz 2f
    mov rdi, rdx
    mov rsi, [rdx + END_PTR]
    sub rsi, rdx
    mov rdx, [rdx + PREV]
    mov eax, SYS_munmap
    syscall
    test eax, eax
    jnz .oom
    jmp 1b
2:  ret

part rt_mark
rt_mark:
    # An empty arena has no stable address. Its first input may move the
    # entire mapping, even when reusing a previously allocated block.
    mov rax, [r15 + CURSOR]
    lea rcx, [rax - HEADER]
    cmp rcx, [r15 + BLOCK]
    jne 1f
    xor eax, eax
1:  ret

rt_reset:
    mov rax, [r15 + CURSOR]
    cmp rdi, rax
    je 3f
    mov rdx, [r15 + BLOCK]
    seal
    mov r8, rdi
    # Mappings can be in any address order. The cursor may equal the limit.
1:  mov rsi, [rdx + END_PTR]
    cmp r8, rdx
    jbe 2f
    cmp r8, rsi
    jbe .rewind
2:  cmp qword ptr [rdx + PREV], 0
    jne .release
    # At a zero mark the empty root shares the spare list's budget.
    mov rcx, rsi
    sub rcx, rdx
    add rcx, [r15 + SPARE_BYTES]
    cmp rcx, MAX_RETAIN
    ja .unmap
    lea r8, [rdx + HEADER]
.rewind:
    mov [r15 + BLOCK], rdx
    mov [r15 + LIMIT], rsi
    mov [r15 + CURSOR], r8
3:  ret
.release:
    mov rcx, rsi
    sub rcx, rdx
    cmp rcx, MAX_RETAIN
    ja .unmap
    mov r9, [r15 + SPARE_BYTES]
    add r9, rcx
    cmp r9, MAX_RETAIN
    ja .unmap
    mov r10, [rdx + PREV]
    mov rax, [r15 + SPARE]
    mov [rdx + PREV], rax
    mov [r15 + SPARE], rdx
    mov [r15 + SPARE_BYTES], r9
    mov rdx, r10
    test rdx, rdx
    jnz 1b
    xor esi, esi
    jmp .rewind
.unmap:
    mov rdi, rdx
    mov rdx, [rdx + PREV]
    sub rsi, rdi
    mov eax, SYS_munmap
    syscall
    test eax, eax
    jnz .oom
    test rdx, rdx
    jnz 1b
    xor esi, esi
    jmp .rewind

part rt_vec32
rt_vec32:
    mov rax, rdi
    shr rax, 61
    jnz .bad_size
    lea rax, [rdi * 4]
    jmp .zeroed

part rt_vec
rt_vec:
    mov rax, rdi
    shr rax, 60
    jnz .bad_size
    lea rax, [rdi * 8]
    jmp .zeroed

rt_buf:
    test rdi, rdi
    js .bad_size
    mov rax, rdi
.zeroed:
    push rdi
    lea rdi, [rax + 8]
    call rt_alloc
    pop qword ptr [rax]
    # Fresh anonymous pages already read as zero. Clear only reused bytes.
    mov rdx, [r15 + BLOCK]
    mov rcx, [rdx + DIRTY]
    lea rdi, [rax + 8]
    cmp rcx, rdi
    jbe 1f
    cmp rcx, [r15 + CURSOR]
    cmova rcx, [r15 + CURSOR]
    sub rcx, rdi
    mov rdx, rax
    xor eax, eax
    cmp rcx, 256
    jae 2f
    # The payload follows an eight-byte length. Both the dirty end and
    # the allocation end are 16-byte aligned, so the rest is whole lanes.
    mov [rdi], rax
    pxor xmm0, xmm0
    sub rcx, 8
    jz 3f
4:  movdqa [rdi + rcx - 8], xmm0
    sub rcx, 16
    jnz 4b
3:  mov rax, rdx
    ret
2:  rep stosb
    mov rax, rdx
1:  ret

part rt_vec32_uninit
rt_vec32_uninit:
    mov rax, rdi
    shr rax, 61
    jnz .bad_size
    lea rax, [rdi * 4]
    jmp .uninit

part rt_vec_uninit
rt_vec_uninit:
    mov rax, rdi
    shr rax, 60
    jnz .bad_size
    lea rax, [rdi * 8]
    jmp .uninit

rt_buf_uninit:
    test rdi, rdi
    js .bad_size
    mov rax, rdi
.uninit:
    push rdi
    lea rdi, [rax + 8]
    call rt_alloc
    pop qword ptr [rax]
    ret

part rt_mod_fill
rt_mod_fill:
    # RDI = array, RSI = limit n, RDX = intercept b, RCX = slope a,
    # R8 = modulus m, R9 = width | (allow_avx512 << 4).
    # Fills all n elements on valid non-wrapping inputs and returns
    # RAX = n, RDX = sum(elements). Returns RAX = 0, RDX = 0 on bailout.
    test rsi, rsi
    jle .mod_bail
    cmp rsi, [rdi]
    ja .mod_bail
    test rdx, rdx
    js .mod_bail
    test rcx, rcx
    js .mod_bail
    cmp r8, 1
    jle .mod_bail
    cmp r8, 0x3fffffff
    ja .mod_bail
    # Verify b + (n - 1) * a <= INT64_MAX (no signed wrap on i in 0..n).
    mov r10, rdx
    lea rax, [rsi - 1]
    mul rcx
    test rdx, rdx
    jnz .mod_bail
    test rax, rax
    js .mod_bail
    add rax, r10
    jc .mod_bail
    js .mod_bail
    # Reduce b0 = b % m (-> r10) and a0 = a % m (-> rcx).
    mov rax, r10
    xor edx, edx
    div r8
    mov r10, rdx
    mov rax, rcx
    xor edx, edx
    div r8
    mov rcx, rdx
    push rbx
    xor ebx, ebx
    xor eax, eax
    # Peel leading elements so the vector store address is 64-byte aligned.
    lea rdx, [rdi + 8]
    mov r11d, r9d
    and r11d, 15
    cmp r11d, 4
    je .mod_peel_w4
    shr rdx, 3
    neg rdx
    and edx, 7
    cmp rdx, rsi
    cmova rdx, rsi
    cmp rax, rdx
    jae .mod_peel_done
.mod_peel_w8_loop:
    mov [rdi + rax * 8 + 8], r10
    add rbx, r10
    add r10, rcx
    mov r11, r10
    sub r11, r8
    cmovae r10, r11
    inc rax
    cmp rax, rdx
    jb .mod_peel_w8_loop
    jmp .mod_peel_done
.mod_peel_w4:
    shr rdx, 2
    neg rdx
    and edx, 15
    cmp rdx, rsi
    cmova rdx, rsi
    cmp rax, rdx
    jae .mod_peel_done
.mod_peel_w4_loop:
    mov [rdi + rax * 4 + 8], r10d
    add rbx, r10
    add r10, rcx
    mov r11, r10
    sub r11, r8
    cmovae r10, r11
    inc rax
    cmp rax, rdx
    jb .mod_peel_w4_loop
.mod_peel_done:
    mov r11, rsi
    sub r11, rax
    cmp r11, 8
    jb .mod_tail
    # Build 32 initial vector lanes [cur, (cur+a0)%m, ...] on stack.
    sub rsp, 128
    push rax
    mov rdx, r10
    xor eax, eax
.mod_init:
    mov [rsp + rax * 4 + 8], edx
    add rdx, rcx
    mov r11, rdx
    sub r11, r8
    cmovae rdx, r11
    inc eax
    cmp eax, 32
    jb .mod_init
    pop rax
    mov r11, rsi
    sub r11, rax
    # Dispatch: AVX-512 (32/iter) -> AVX2 (16/iter) -> SSE2 (8/iter).
    call rt_avx2
    jne .mod_sse2
    cmp r11, 32
    jb .mod_try_avx2
    test r9b, 0x10
    jz .mod_try_avx2
    cmp byte ptr [r15 + 49], 0
    je .mod_try_avx2
    # AVX-512F path: 32 elements/iter, 64-byte aligned stores + fused sum.
    push rax
    mov rax, rcx
    shl rax, 5
    xor edx, edx
    div r8
    pop rax
    vmovd xmm14, edx
    vpbroadcastd ymm14, xmm14
    vmovd xmm15, r8d
    vpbroadcastd ymm15, xmm15
    vmovdqu ymm0, [rsp]
    vmovdqu ymm1, [rsp + 32]
    vmovdqu ymm2, [rsp + 64]
    vmovdqu ymm3, [rsp + 96]
    and r11, -32
    add r11, rax
    vpxorq zmm12, zmm12, zmm12
    vpxorq zmm13, zmm13, zmm13
    mov edx, r9d
    and edx, 15
    cmp edx, 4
    je .mod_z512_w4
.mod_z512_w8:
    vpmovzxdq zmm4, ymm0
    vpmovzxdq zmm5, ymm1
    vpmovzxdq zmm6, ymm2
    vpmovzxdq zmm7, ymm3
    vmovdqa64 [rdi + rax * 8 + 8], zmm4
    vmovdqa64 [rdi + rax * 8 + 72], zmm5
    vmovdqa64 [rdi + rax * 8 + 136], zmm6
    vmovdqa64 [rdi + rax * 8 + 200], zmm7
    vpaddq zmm12, zmm12, zmm4
    vpaddq zmm13, zmm13, zmm5
    vpaddq zmm12, zmm12, zmm6
    vpaddq zmm13, zmm13, zmm7
    vpaddd ymm0, ymm0, ymm14
    vpaddd ymm1, ymm1, ymm14
    vpaddd ymm2, ymm2, ymm14
    vpaddd ymm3, ymm3, ymm14
    vpsubd ymm8, ymm0, ymm15
    vpsubd ymm9, ymm1, ymm15
    vpsubd ymm10, ymm2, ymm15
    vpsubd ymm11, ymm3, ymm15
    vpminud ymm0, ymm0, ymm8
    vpminud ymm1, ymm1, ymm9
    vpminud ymm2, ymm2, ymm10
    vpminud ymm3, ymm3, ymm11
    add rax, 32
    cmp rax, r11
    jb .mod_z512_w8
    jmp .mod_z512_done
.mod_z512_w4:
    vmovdqa [rdi + rax * 4 + 8], ymm0
    vmovdqa [rdi + rax * 4 + 40], ymm1
    vmovdqa [rdi + rax * 4 + 72], ymm2
    vmovdqa [rdi + rax * 4 + 104], ymm3
    vpmovzxdq zmm4, ymm0
    vpmovzxdq zmm5, ymm1
    vpmovzxdq zmm6, ymm2
    vpmovzxdq zmm7, ymm3
    vpaddq zmm12, zmm12, zmm4
    vpaddq zmm13, zmm13, zmm5
    vpaddq zmm12, zmm12, zmm6
    vpaddq zmm13, zmm13, zmm7
    vpaddd ymm0, ymm0, ymm14
    vpaddd ymm1, ymm1, ymm14
    vpaddd ymm2, ymm2, ymm14
    vpaddd ymm3, ymm3, ymm14
    vpsubd ymm8, ymm0, ymm15
    vpsubd ymm9, ymm1, ymm15
    vpsubd ymm10, ymm2, ymm15
    vpsubd ymm11, ymm3, ymm15
    vpminud ymm0, ymm0, ymm8
    vpminud ymm1, ymm1, ymm9
    vpminud ymm2, ymm2, ymm10
    vpminud ymm3, ymm3, ymm11
    add rax, 32
    cmp rax, r11
    jb .mod_z512_w4
.mod_z512_done:
    vpaddq zmm12, zmm12, zmm13
    vextracti64x4 ymm13, zmm12, 1
    vpaddq ymm12, ymm12, ymm13
    vextracti128 xmm13, ymm12, 1
    vpaddq xmm12, xmm12, xmm13
    vpsrldq xmm13, xmm12, 8
    vpaddq xmm12, xmm12, xmm13
    vmovq rdx, xmm12
    add rbx, rdx
    vmovd r10d, xmm0
    vzeroupper
    add rsp, 128
    jmp .mod_tail
.mod_try_avx2:
    cmp r11, 16
    jb .mod_sse2
    # AVX2 path: 16 elements/iter, 32-byte aligned stores + fused sum.
    push rax
    mov rax, rcx
    shl rax, 4
    xor edx, edx
    div r8
    pop rax
    vmovd xmm14, edx
    vpbroadcastd xmm14, xmm14
    vmovd xmm15, r8d
    vpbroadcastd xmm15, xmm15
    vmovdqu xmm0, [rsp]
    vmovdqu xmm1, [rsp + 16]
    vmovdqu xmm2, [rsp + 32]
    vmovdqu xmm3, [rsp + 48]
    and r11, -16
    add r11, rax
    vpxor ymm12, ymm12, ymm12
    vpxor ymm13, ymm13, ymm13
    mov edx, r9d
    and edx, 15
    cmp edx, 4
    je .mod_avx2_w4
.mod_avx2_w8:
    vpmovzxdq ymm4, xmm0
    vpmovzxdq ymm5, xmm1
    vpmovzxdq ymm6, xmm2
    vpmovzxdq ymm7, xmm3
    vmovdqa [rdi + rax * 8 + 8], ymm4
    vmovdqa [rdi + rax * 8 + 40], ymm5
    vmovdqa [rdi + rax * 8 + 72], ymm6
    vmovdqa [rdi + rax * 8 + 104], ymm7
    vpaddq ymm12, ymm12, ymm4
    vpaddq ymm13, ymm13, ymm5
    vpaddq ymm12, ymm12, ymm6
    vpaddq ymm13, ymm13, ymm7
    vpaddd xmm0, xmm0, xmm14
    vpaddd xmm1, xmm1, xmm14
    vpaddd xmm2, xmm2, xmm14
    vpaddd xmm3, xmm3, xmm14
    vpsubd xmm8, xmm0, xmm15
    vpsubd xmm9, xmm1, xmm15
    vpsubd xmm10, xmm2, xmm15
    vpsubd xmm11, xmm3, xmm15
    vpminud xmm0, xmm0, xmm8
    vpminud xmm1, xmm1, xmm9
    vpminud xmm2, xmm2, xmm10
    vpminud xmm3, xmm3, xmm11
    add rax, 16
    cmp rax, r11
    jb .mod_avx2_w8
    jmp .mod_avx2_done
.mod_avx2_w4:
    vmovdqa [rdi + rax * 4 + 8], xmm0
    vmovdqa [rdi + rax * 4 + 24], xmm1
    vmovdqa [rdi + rax * 4 + 40], xmm2
    vmovdqa [rdi + rax * 4 + 56], xmm3
    vpmovzxdq ymm4, xmm0
    vpmovzxdq ymm5, xmm1
    vpmovzxdq ymm6, xmm2
    vpmovzxdq ymm7, xmm3
    vpaddq ymm12, ymm12, ymm4
    vpaddq ymm13, ymm13, ymm5
    vpaddq ymm12, ymm12, ymm6
    vpaddq ymm13, ymm13, ymm7
    vpaddd xmm0, xmm0, xmm14
    vpaddd xmm1, xmm1, xmm14
    vpaddd xmm2, xmm2, xmm14
    vpaddd xmm3, xmm3, xmm14
    vpsubd xmm8, xmm0, xmm15
    vpsubd xmm9, xmm1, xmm15
    vpsubd xmm10, xmm2, xmm15
    vpsubd xmm11, xmm3, xmm15
    vpminud xmm0, xmm0, xmm8
    vpminud xmm1, xmm1, xmm9
    vpminud xmm2, xmm2, xmm10
    vpminud xmm3, xmm3, xmm11
    add rax, 16
    cmp rax, r11
    jb .mod_avx2_w4
.mod_avx2_done:
    vpaddq ymm12, ymm12, ymm13
    vextracti128 xmm13, ymm12, 1
    vpaddq xmm12, xmm12, xmm13
    vpsrldq xmm13, xmm12, 8
    vpaddq xmm12, xmm12, xmm13
    vmovq rdx, xmm12
    add rbx, rdx
    vmovd r10d, xmm0
    vzeroupper
    add rsp, 128
    jmp .mod_tail
.mod_sse2:
    # SSE2 path: 8 elements/iter, 16-byte aligned stores + fused sum.
    push rax
    mov rax, rcx
    shl rax, 3
    xor edx, edx
    div r8
    pop rax
    movd xmm6, edx
    pshufd xmm6, xmm6, 0
    movd xmm7, r8d
    pshufd xmm7, xmm7, 0
    pxor xmm5, xmm5
    pxor xmm4, xmm4
    movdqu xmm0, [rsp]
    movdqu xmm1, [rsp + 16]
    and r11, -8
    add r11, rax
    mov edx, r9d
    and edx, 15
    cmp edx, 4
    je .mod_sse2_w4
.mod_sse2_w8:
    movdqa xmm2, xmm0
    punpckldq xmm2, xmm5
    movdqa [rdi + rax * 8 + 8], xmm2
    paddq xmm4, xmm2
    movdqa xmm2, xmm0
    punpckhdq xmm2, xmm5
    movdqa [rdi + rax * 8 + 24], xmm2
    paddq xmm4, xmm2
    movdqa xmm2, xmm1
    punpckldq xmm2, xmm5
    movdqa [rdi + rax * 8 + 40], xmm2
    paddq xmm4, xmm2
    movdqa xmm2, xmm1
    punpckhdq xmm2, xmm5
    movdqa [rdi + rax * 8 + 56], xmm2
    paddq xmm4, xmm2
    paddd xmm0, xmm6
    psubd xmm0, xmm7
    movdqa xmm2, xmm0
    psrad xmm2, 31
    pand xmm2, xmm7
    paddd xmm0, xmm2
    paddd xmm1, xmm6
    psubd xmm1, xmm7
    movdqa xmm2, xmm1
    psrad xmm2, 31
    pand xmm2, xmm7
    paddd xmm1, xmm2
    add rax, 8
    cmp rax, r11
    jb .mod_sse2_w8
    jmp .mod_sse2_done
.mod_sse2_w4:
    movdqa [rdi + rax * 4 + 8], xmm0
    movdqa [rdi + rax * 4 + 24], xmm1
    movdqa xmm2, xmm0
    punpckldq xmm2, xmm5
    paddq xmm4, xmm2
    movdqa xmm2, xmm0
    punpckhdq xmm2, xmm5
    paddq xmm4, xmm2
    movdqa xmm2, xmm1
    punpckldq xmm2, xmm5
    paddq xmm4, xmm2
    movdqa xmm2, xmm1
    punpckhdq xmm2, xmm5
    paddq xmm4, xmm2
    paddd xmm0, xmm6
    psubd xmm0, xmm7
    movdqa xmm2, xmm0
    psrad xmm2, 31
    pand xmm2, xmm7
    paddd xmm0, xmm2
    paddd xmm1, xmm6
    psubd xmm1, xmm7
    movdqa xmm2, xmm1
    psrad xmm2, 31
    pand xmm2, xmm7
    paddd xmm1, xmm2
    add rax, 8
    cmp rax, r11
    jb .mod_sse2_w4
.mod_sse2_done:
    movhlps xmm3, xmm4
    paddq xmm4, xmm3
    movq rdx, xmm4
    add rbx, rdx
    movd r10d, xmm0
    add rsp, 128
.mod_tail:
    cmp rax, rsi
    jae .mod_finish
    mov edx, r9d
    and edx, 15
    cmp edx, 4
    je .mod_tail_w4
.mod_tail_w8:
    mov [rdi + rax * 8 + 8], r10
    add rbx, r10
    add r10, rcx
    mov r11, r10
    sub r11, r8
    cmovae r10, r11
    inc rax
    cmp rax, rsi
    jb .mod_tail_w8
    jmp .mod_finish
.mod_tail_w4:
    mov [rdi + rax * 4 + 8], r10d
    add rbx, r10
    add r10, rcx
    mov r11, r10
    sub r11, r8
    cmovae r10, r11
    inc rax
    cmp rax, rsi
    jb .mod_tail_w4
.mod_finish:
    mov rdx, rbx
    pop rbx
    ret
.mod_bail:
    xor eax, eax
    xor edx, edx
    ret
