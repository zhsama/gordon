# RDI/RSI contain the destination and source arrays. RDX/RCX are the
# respective first indices, R8 the unsigned length, R9 the multiplier.
# Return the number of elements processed. A failed guard returns zero.
.macro madd_guard width, block, done
    xor eax, eax
    mov r10, [rdi]
    sub r10, r8
    jb \done
    cmp rdx, r10
    ja \done
    mov r10, [rsi]
    sub r10, r8
    jb \done
    cmp rcx, r10
    ja \done
    cmp rdi, rsi
    jne 8f
    # Reading from an earlier location that was just written is a real
    # recurrence. Equal starting points and forward reads are independent.
    cmp rdx, rcx
    jbe 8f
    mov r10, rdx
    sub r10, rcx
    cmp r10, r8
    jb \done
8:
    mov rax, r8
    and rax, -\block
    jz \done
    lea rdi, [rdi + rdx * \width + 8]
    lea rsi, [rsi + rcx * \width + 8]
    xor ecx, ecx
.endm

part rt_madd32
rt_madd32_capped:
    xor r11d, r11d
    jmp .madd_begin
rt_madd32:
    mov r11d, 1
.madd_begin:
    madd_guard 4, 16, .madd_end
    movd xmm0, r9d
    call rt_avx2
    jne .madd_sse2
    test r11d, r11d
    jz .madd_avx2
    cmp byte ptr [r15 + 49], 0
    je .madd_avx2
    vpbroadcastd zmm0, r9d
1:  vpmulld zmm1, zmm0, [rsi + rcx * 4]
    vpaddd zmm1, zmm1, [rdi + rcx * 4]
    vmovdqu32 [rdi + rcx * 4], zmm1
    add rcx, 16
    cmp rcx, rax
    jb 1b
    vzeroupper
    ret

.madd_avx2:
    vpbroadcastd ymm0, xmm0
1:  .irp disp, 0, 32
    vpmulld ymm1, ymm0, [rsi + rcx * 4 + \disp]
    vpaddd ymm1, ymm1, [rdi + rcx * 4 + \disp]
    vmovdqu [rdi + rcx * 4 + \disp], ymm1
    .endr
    add rcx, 16
    cmp rcx, rax
    jb 1b
    vzeroupper
    ret

.madd_sse2:
    pshufd xmm0, xmm0, 0
1:  movdqu xmm1, [rsi + rcx * 4]
    movdqa xmm2, xmm1
    psrlq xmm2, 32
    pmuludq xmm1, xmm0
    pmuludq xmm2, xmm0
    pshufd xmm1, xmm1, 0x88
    pshufd xmm2, xmm2, 0x88
    punpckldq xmm1, xmm2
    movdqu xmm2, [rdi + rcx * 4]
    paddd xmm1, xmm2
    movdqu [rdi + rcx * 4], xmm1
    add rcx, 4
    cmp rcx, rax
    jb 1b
.madd_end:
    ret

# Preserve the rounding of each operation. Intermediate NaNs necessarily
# propagate to the sum, where each affected lane gets the canonical payload.
part rt_maddf
rt_maddf_capped:
    xor r11d, r11d
    jmp .maddf_begin
rt_maddf:
    mov r11d, 1
.maddf_begin:
    madd_guard 8, 8, .maddf_end
    mov rdx, 0x7ff8000000000000
    movq xmm0, r9
    movq xmm3, rdx
    call rt_avx2
    jne .maddf_sse2
    test r11d, r11d
    jz .maddf_avx2
    cmp byte ptr [r15 + 49], 0
    je .maddf_avx2
    vpbroadcastq zmm0, r9
    vpbroadcastq zmm3, rdx
1:  vmulpd zmm1, zmm0, [rsi + rcx * 8]
    vaddpd zmm1, zmm1, [rdi + rcx * 8]
    vcmpunordpd k1, zmm1, zmm1
    vmovapd zmm1{k1}, zmm3
    vmovupd [rdi + rcx * 8], zmm1
    add rcx, 8
    cmp rcx, rax
    jb 1b
    vzeroupper
    ret
.maddf_avx2:
    vbroadcastsd ymm0, xmm0
    vbroadcastsd ymm3, xmm3
1:  vmulpd ymm1, ymm0, [rsi + rcx * 8]
    vaddpd ymm1, ymm1, [rdi + rcx * 8]
    vcmpunordpd ymm2, ymm1, ymm1
    vblendvpd ymm1, ymm1, ymm3, ymm2
    vmovupd [rdi + rcx * 8], ymm1
    add rcx, 4
    cmp rcx, rax
    jb 1b
    vzeroupper
    ret
.maddf_sse2:
    unpcklpd xmm0, xmm0
    unpcklpd xmm3, xmm3
1:  movupd xmm1, [rsi + rcx * 8]
    mulpd xmm1, xmm0
    movupd xmm2, [rdi + rcx * 8]
    addpd xmm1, xmm2
    movapd xmm2, xmm1
    cmpordpd xmm2, xmm2
    andpd xmm1, xmm2
    andnpd xmm2, xmm3
    orpd xmm1, xmm2
    movupd [rdi + rcx * 8], xmm1
    add rcx, 2
    cmp rcx, rax
    jb 1b
.maddf_end:
    ret
