# The codec entries return with carry set to resume in Gordon. The compiler
# omits them altogether for --scalar and --sse2. EAX limits width to AVX2.
part rt_crc32c
rt_crc32c:
    mov r10d, eax
    push rbx
    mov eax, 1
    cpuid
    pop rbx
    test ecx, 1 << 20               # SSE4.2
    jz .crc_portable
    mov r8, [rdi]
    add rdi, 8
    mov eax, -1
    cmp r8, 256
    jb .crc_tail
    test ecx, 2                     # PCLMULQDQ
    jz .crc_tail
    test r10d, r10d
    jnz .crc_three
    call rt_avx2
    cmp byte ptr [r15 + 49], 0      # AVX512F/BW and ZMM state
    je .crc_three
    push rbx
    mov eax, 7
    xor ecx, ecx
    cpuid
    test ebx, ebx                   # AVX512VL
    pop rbx
    mov eax, -1
    jns .crc_three
    test ecx, 1 << 10               # VPCLMULQDQ
    jz .crc_three

    vmovd xmm0, eax
    vpxord zmm0, zmm0, [rdi]
    vmovdqu64 zmm1, [rdi + 64]
    vmovdqu64 zmm2, [rdi + 128]
    vmovdqu64 zmm3, [rdi + 192]
    vbroadcasti32x4 zmm4, [rip + .crc_k256]
    add rdi, 256
    sub r8, 256
    cmp r8, 256
    jb .crc_merge
.crc_fold:
    .irp lane, 0,1,2,3
        prefetcht0 [rdi + 1536 + 64*\lane]
        vpclmulqdq zmm5, zmm\lane, zmm4, 0
        vpclmulqdq zmm\lane, zmm\lane, zmm4, 0x11
        vpternlogd zmm\lane, zmm5, [rdi + 64*\lane], 0x96
    .endr
    add rdi, 256
    sub r8, 256
    cmp r8, 256
    jae .crc_fold
.crc_merge:
    vbroadcasti32x4 zmm4, [rip + .crc_k128]
    .irp lane, 0,1
        vpclmulqdq zmm5, zmm\lane, zmm4, 0
        vpclmulqdq zmm\lane, zmm\lane, zmm4, 0x11
    .if \lane == 0
        vpternlogd zmm0, zmm5, zmm2, 0x96
    .else
        vpternlogd zmm1, zmm5, zmm3, 0x96
    .endif
    .endr
    vbroadcasti32x4 zmm4, [rip + .crc_k64]
    vpclmulqdq zmm5, zmm0, zmm4, 0
    vpclmulqdq zmm0, zmm0, zmm4, 0x11
    vpternlogd zmm0, zmm5, zmm1, 0x96
    vextracti64x4 ymm1, zmm0, 1
    vbroadcasti128 ymm4, [rip + .crc_k32]
    vpclmulqdq ymm5, ymm0, ymm4, 0
    vpclmulqdq ymm0, ymm0, ymm4, 0x11
    vpternlogd ymm0, ymm5, ymm1, 0x96
    vextracti128 xmm1, ymm0, 1
    vmovdqu xmm4, [rip + .crc_k16]
    vpclmulqdq xmm5, xmm0, xmm4, 0
    vpclmulqdq xmm0, xmm0, xmm4, 0x11
    vpternlogd xmm0, xmm5, xmm1, 0x96
    vmovq rcx, xmm0
    vpsrldq xmm0, xmm0, 8
    vmovq rdx, xmm0
    vzeroupper
    xor eax, eax
    crc32 rax, rcx
    crc32 rax, rdx
    jmp .crc_tail

.crc_three:
    cmp r8, 3072
    jb .crc_tail
    movdqu xmm3, [rip + .crc_streams]
.crc_page:
    xor edx, edx
    xor esi, esi
    lea r9, [rdi + 1024]
1:  .irp delta, 0,8,16,24,32,40,48,56
        crc32 rax, qword ptr [rdi + \delta]
        crc32 rdx, qword ptr [rdi + 1024 + \delta]
        crc32 rsi, qword ptr [rdi + 2048 + \delta]
    .endr
    add rdi, 64
    cmp rdi, r9
    jb 1b
    movd xmm0, eax
    movd xmm1, edx
    pclmulqdq xmm0, xmm3, 0
    pclmulqdq xmm1, xmm3, 0x10
    pxor xmm0, xmm1
    movq rdx, xmm0
    xor eax, eax
    crc32 rax, rdx
    xor eax, esi
    add rdi, 2048
    sub r8, 3072
    cmp r8, 3072
    jae .crc_page

.crc_tail:
    cmp r8, 8
    jb 2f
1:  crc32 rax, qword ptr [rdi]
    add rdi, 8
    sub r8, 8
    cmp r8, 8
    jae 1b
2:  test r8, r8
    jz 4f
3:  crc32 eax, byte ptr [rdi]
    inc rdi
    dec r8
    jnz 3b
4:  not eax
    clc
    ret
.crc_portable:
    stc
    ret

# K(d) is 1 advanced through d zero bytes with the reflected polynomial
# 0x82f63b78. A 128-bit fold uses K(d) and K(d-8). The final CRC32Q in
# the three-stream merge advances both products by a further eight bytes.
.crc_k256:    .quad 0xdcb17aa4, 0xb9e02b86
.crc_k128:    .quad 0x6992cea2, 0x0d3b6092
.crc_k64:     .quad 0x740eef02, 0x9e4addf8
.crc_k32:     .quad 0x3da6d0cb, 0xba4fc28e
.crc_k16:     .quad 0xf20c0dfe, 0x493c7d27
.crc_streams: .quad 0xa51b6135, 0x170076fa

# RDI = buf, RSI = eight state words, RDX = 64 round constants. Keep
# padding and digest serialization in the portable implementation.
part rt_sha256_blocks
rt_sha256_blocks:
    cmp qword ptr [rsi], 8
    jne rt_require
    cmp qword ptr [rdx], 64
    jne rt_require
    mov r8, [rdi]
    shr r8, 6
    jz .sha_done
    push rbx
    push rdx
    xor eax, eax
    cpuid
    cmp eax, 7
    jb .sha_portable
    mov eax, 1
    cpuid
    test ecx, 1 << 9                # SSSE3
    jz .sha_portable
    mov eax, 7
    xor ecx, ecx
    cpuid
    test ebx, 1 << 29               # SHA
    jz .sha_portable
    pop rdx
    pop rbx
    movdqu xmm9, [rip + .sha_endian]
    movdqu xmm3, [rsi + 8]
    movdqu xmm1, [rsi + 24]
    pshufd xmm3, xmm3, 0xb1
    pshufd xmm1, xmm1, 0xb1
    movdqa xmm2, xmm1
    punpcklqdq xmm1, xmm3           # low to high: F E B A
    punpckhqdq xmm2, xmm3           # H G D C
    .irp lane, 4,5,6,7
        movdqu xmm\lane, [rdi + 8 + 16*(\lane-4)]
        pshufb xmm\lane, xmm9
    .endr
.sha_block:
    movdqa xmm10, xmm1
    movdqa xmm11, xmm2
    # Pipeline the next block's loads through the last 16 rounds. Reload
    # the final block instead of speculatively reading beyond the buffer.
    lea rax, [rdi + 64]
    cmp r8, 1
    cmovne rdi, rax
    # Advance a rotating window of four message vectors while the two
    # dependent pairs of rounds execute on the previous schedule.
    .macro sha_group a, b, c, d, pos
        movdqu xmm0, [rdx + 8 + 16*(\pos)]
        paddd xmm0, xmm\a
        sha256rnds2 xmm2, xmm1, xmm0
        .if \pos < 12
            sha256msg1 xmm\a, xmm\b
            movdqa xmm8, xmm\d
            palignr xmm8, xmm\c, 4
        .else
            movdqu xmm\a, [rdi + 8 + 16*(\a-4)]
        .endif
        pshufd xmm0, xmm0, 0x0e
        sha256rnds2 xmm1, xmm2, xmm0
        .if \pos < 12
            paddd xmm\a, xmm8
            sha256msg2 xmm\a, xmm\d
        .else
            pshufb xmm\a, xmm9
        .endif
    .endm
    .irp base, 0,4,8,12
        sha_group 4,5,6,7, \base
        sha_group 5,6,7,4, \base+1
        sha_group 6,7,4,5, \base+2
        sha_group 7,4,5,6, \base+3
    .endr
    paddd xmm1, xmm10
    paddd xmm2, xmm11
    dec r8
    jnz .sha_block
    movdqa xmm3, xmm1
    punpckhqdq xmm3, xmm2
    punpcklqdq xmm1, xmm2
    pshufd xmm3, xmm3, 0xb1
    pshufd xmm1, xmm1, 0xb1
    movdqu [rsi + 8], xmm3
    movdqu [rsi + 24], xmm1
.sha_done:
    clc
    ret
.sha_portable:
    pop rdx
    pop rbx
    stc
    ret
.sha_endian:
    .byte 3,2,1,0, 7,6,5,4, 11,10,9,8, 15,14,13,12
