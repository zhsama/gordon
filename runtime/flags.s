.macro flag_prefix
    # Peel the first word so RSI - RDX is in [0, stride) on fallthrough.
    mov rdx, rsi
    or rdx, 63
    inc rdx
    lea rax, [rdx + 64]
    cmp rax, r11
    ja .single_flags
1:  bts qword ptr [rdi + 8], rsi
    add rsi, rcx
    cmp rsi, rdx
    jb 1b
.endm

.macro flag_words bmi2
1:
.if \bmi2
    shlx rax, r9, rsi
.else
    mov ecx, esi
    mov rax, r9
    shl rax, cl
.endif
    or [rdi], rax
    add rdx, 64
    add rdi, 8
    add rsi, r8
    jns 2f
    add rsi, r10
2:  cmp rdx, r11
    jbe 1b
.endm

.equ FLAG_MAX_STEP, 128
.equ FLAG_MASK_BYTES, 2 * FLAG_MAX_STEP + 32

# RDI = flags, RSI = cursor, RDX = exclusive end, RCX = positive stride.
# Fall back before the first write if the cursor might wrap.
part rt_flag_stride
rt_flag_stride:
    cmp rdx, [rdi]
    ja .flag_done
    cmp rsi, rdx
    jae .flag_done
    test rcx, rcx
    jle .flag_done
    lea rax, [rdx - 1]
    add rax, rcx
    jo .flag_done
    cmp rdx, FLAG_TILE + FLAG_DEFER
    jb .flag_store
    cmp rcx, FLAG_TILE / 16
    ja .flag_store
    mov rax, rdx
    sub rax, rsi
    cmp rax, FLAG_DEFER
    jae .flag_enqueue
.flag_store:
    mov r11, rdx
    mov r10, rcx
    call rt_avx2
    jne .short_flags
    # Amortize mask setup over long runs with at least two marks per vector.
    cmp rcx, FLAG_MAX_STEP
    ja .single_flags
    mov rax, rdx
    sub rax, rsi
    cmp rax, 131072
    jb .short_flags

    flag_prefix
    sub rsi, rdx

    # Sixteen marks repeat every 2 * stride bytes. Double shorter periods
    # to cover a vector, then append a vector for loads spanning two periods.
    mov r8, r10
1:  add r8, r8
    cmp r8, 32
    jb 1b
    lea r9, [r8 * 8 + 256]
    push rdi
    sub rsp, FLAG_MASK_BYTES
    mov rdi, rsp
    mov ecx, FLAG_MASK_BYTES / 8
    xor eax, eax
    rep stosq
    mov rcx, rsi
1:  bts qword ptr [rsp], rcx
    add rcx, r10
    cmp rcx, r9
    jb 1b

    # Advance by R8 bytes (R9 bits) per period, carrying any excess in RCX.
    # Keep a vector in reserve so even the last crossing stays in bounds.
    mov rdi, [rsp + FLAG_MASK_BYTES]
    mov rax, rdx
    shr rax, 3
    lea rdi, [rdi + rax + 8]
    sub r11, r9
    sub r9, 256
    xor ecx, ecx
1:  vmovdqu ymm0, [rdi + rcx]
    vpor ymm0, ymm0, [rsp + rcx]
    vmovdqu [rdi + rcx], ymm0
    add rcx, 32
    cmp rcx, r8
    jb 1b
    sub rcx, r8
    add rdi, r8
    add rdx, r9
    cmp rdx, r11
    jbe 1b
    vzeroupper
    # Resume at the last period boundary. Repeating any overlap is safe.
    lea r11, [r11 + r9 + 256]
    add rsi, rdx
    add rsp, FLAG_MASK_BYTES
    pop rdi
    mov rcx, r10
.short_flags:
    cmp rcx, 32
    ja .single_flags
    flag_prefix
    # R9 is the periodic mask starting at bit zero. R8 is the largest
    # multiple of the stride strictly less than a word.
    xor r9d, r9d
    xor r8d, r8d
1:  bts r9, r8
    add r8, rcx
    cmp r8, 64
    jb 1b
    sub r8, rcx
    push rdi
    mov rax, rdx
    shr rax, 6
    lea rdi, [rdi + rax * 8 + 8]
    # Keep the cursor as a phase in [0, stride). The distance from
    # the largest mark to the next word lies in [1, stride], so one
    # conditional correction suffices even when the stride divides 64.
    sub r11, 64
    sub rsi, rdx
    sub r8, 64
    cmp byte ptr [r15 + 50], 0
    je .plain_words
    flag_words 1
    jmp .word_tail
.plain_words:
    flag_words 0
.word_tail:
    add r11, 64
    add rsi, rdx
    pop rdi
    cmp rsi, r11
    jae .flag_done

.single_flags:
    # SHLX computes each mask independently. Its shift count is modulo 64.
    cmp byte ptr [r15 + 50], 0
    je .baseline_flags
    mov r8d, 1
    # Four writes are valid exactly when cursor < end - 3 * stride.
    imul rcx, r10, 3
    jo .flag_cleanup
    neg rcx
    add rcx, r11
    cmp rsi, rcx
    jge .flag_cleanup
1:
    .rept 4
    mov rdx, rsi
    shr rdx, 6
    shlx rax, r8, rsi
    or [rdi + rdx * 8 + 8], rax
    add rsi, r10
    .endr
    cmp rsi, rcx
    jb 1b
    cmp rsi, r11
    jae .flag_done
.flag_cleanup:
1:  mov rdx, rsi
    shr rdx, 6
    shlx rax, r8, rsi
    or [rdi + rdx * 8 + 8], rax
    add rsi, r10
    cmp rsi, r11
    jb 1b
    ret
.baseline_flags:
1:  mov rdx, rsi
    shr rdx, 6
    mov ecx, esi
    mov eax, 1
    shl rax, cl
    or [rdi + rdx * 8 + 8], rax
    add rsi, r10
    cmp rsi, r11
    jb 1b

.flag_done:
    ret

# Return the number of matches in RAX and their index sum in RDX. Only
# complete words are read. The original loop consumes any remaining tail.
part rt_flag_positions
rt_flag_positions:
    cmp rdx, [rdi - 8]
    jbe 1f
    call rt_flush_flags
1:  xor eax, eax
    mov r9, rdx
    xor edx, edx
    cmp r9, [rdi]
    ja 9f
    and r9, -64
    cmp rsi, r9
    jae 9f
    cmp rcx, 1
    ja 9f
    xor r8, rcx
    dec r8
    mov rcx, rsi
    mov r10, -1
    shl r10, cl
    and rsi, -64
    mov rcx, rsi
    shr rcx, 6
    lea rdi, [rdi + rcx * 8 + 8]

    # Mask only the first word below the requested lower bound.
    lea rcx, [rsi + 256]
    cmp rcx, r9
    ja .scalar_positions
    call rt_avx2
    jne .scalar_positions
    vmovq xmm14, r10
    vpcmpeqd ymm15, ymm15, ymm15
    vpblendd ymm15, ymm15, ymm14, 3
    mov r10, -1
    vmovq xmm0, r8
    vpbroadcastq ymm0, xmm0
    vpxor ymm1, ymm1, ymm1
    vpbroadcastb ymm2, [rip + .nibble]
    vbroadcasti128 ymm3, [rip + .pop4]
    vbroadcasti128 ymm4, [rip + .lo4]
    vbroadcasti128 ymm5, [rip + .hi4]
    vpbroadcastq ymm6, [rip + .places]
    vpxor ymm7, ymm7, ymm7
    vpxor ymm8, ymm8, ymm8
    vpxor ymm9, ymm9, ymm9
    # Each nibble table supplies either a count or the sum of the
    # matching bit positions within one byte. Byte pairs contribute
    # at most (6+7)*8 = 104, so PSADBW can sum the word products.
1:  vpxor ymm10, ymm0, [rdi]
    vpand ymm10, ymm10, ymm15
    vpcmpeqd ymm15, ymm15, ymm15
    vpsrlw ymm11, ymm10, 4
    vpand ymm10, ymm10, ymm2
    vpand ymm11, ymm11, ymm2
    vpshufb ymm12, ymm3, ymm10
    vpshufb ymm13, ymm3, ymm11
    vpaddb ymm12, ymm12, ymm13
    vpshufb ymm10, ymm4, ymm10
    vpshufb ymm11, ymm5, ymm11
    vpaddb ymm10, ymm10, ymm11
    vpmaddubsw ymm13, ymm12, ymm6
    vpsadbw ymm14, ymm12, ymm1
    vpsadbw ymm10, ymm10, ymm1
    vpsadbw ymm13, ymm13, ymm1
    vpsllq ymm13, ymm13, 3
    vpaddq ymm10, ymm10, ymm13
    vpaddq ymm9, ymm9, ymm10
    # Each prior match is one block farther from the final base.
    # Accumulating this distance keeps all indices at 64 bits.
    vpaddq ymm8, ymm8, ymm7
    vpaddq ymm7, ymm7, ymm14
    add rdi, 32
    add rsi, 256
    lea rcx, [rsi + 256]
    cmp rcx, r9
    jbe 1b
    vpsllq ymm8, ymm8, 8
    vpsubq ymm9, ymm9, ymm8
    # Merge lane pairs with offsets of 128, then 64 bits. Add the
    # final block base once. All accumulated sums wrap modulo 2^64.
    vextracti128 xmm10, ymm7, 1
    vextracti128 xmm11, ymm9, 1
    vpsllq xmm12, xmm10, 7
    vpaddq xmm9, xmm9, xmm11
    vpaddq xmm9, xmm9, xmm12
    vpaddq xmm7, xmm7, xmm10
    vpsrldq xmm10, xmm7, 8
    vpsrldq xmm11, xmm9, 8
    vpsllq xmm12, xmm10, 6
    vpaddq xmm9, xmm9, xmm11
    vpaddq xmm9, xmm9, xmm12
    vpaddq xmm7, xmm7, xmm10
    vmovq r11, xmm7
    add rax, r11
    lea rcx, [rsi - 256]
    imul rcx, r11
    add rdx, rcx
    vmovq r11, xmm9
    add rdx, r11
    vzeroupper
.scalar_positions:
    cmp rsi, r9
    jae 9f
1:  mov r11, [rdi]
    xor r11, r8
    and r11, r10
    jz 4f
    cmp r11, -1
    je 3f
2:  bsf rcx, r11
    add rdx, rsi
    add rdx, rcx
    inc rax
    lea rcx, [r11 - 1]
    and r11, rcx
    jnz 2b
    jmp 4f
3:  add rax, 64
    mov rcx, rsi
    shl rcx, 6
    lea rdx, [rdx + rcx + 2016]   # sum of offsets 0 through 63
4:  mov r10, -1
    add rdi, 8
    add rsi, 64
    cmp rsi, r9
    jb 1b
9:  ret

.nibble:
    .byte 15
.places:
    .byte 0, 1, 2, 3, 4, 5, 6, 7
.pop4:
    .byte 0, 1, 1, 2, 1, 2, 2, 3, 1, 2, 2, 3, 2, 3, 3, 4
.lo4:
    .byte 0, 0, 1, 1, 2, 2, 3, 3, 3, 3, 4, 4, 5, 5, 6, 6
.hi4:
    .byte 0, 4, 5, 9, 6, 10, 11, 15, 7, 11, 12, 16, 13, 17, 18, 22
