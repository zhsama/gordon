# All vector loads and stores stay inside the logical buffers, including
# the last quantum. Enforce the same exclusive writes as Gordon modifies.
part .b64_width
.b64_width:
    call rt_avx2
    jne 1f
    test eax, eax                   # --avx2 caps this call
    jnz 2f
    cmp byte ptr [r15 + 49], 0
    je 2f
    push rbx
    mov eax, 7
    xor ecx, ecx
    cpuid
    test ebx, ebx                   # AVX512VL
    pop rbx
    jns 2f
    test ecx, 2                     # VBMI
    jz 2f
    mov eax, 64
    ret
2:  mov eax, 32
    ret
1:  xor eax, eax
    ret

part rt_b64_encode
rt_b64_encode:
    cmp rdi, rsi
    je rt_require
    mov r8, [rdi]
    cmp r8, 32
    jb .b64_portable
    mov r9, [rsi]
    test r9b, 3
    jnz .b64_portable
    shr r9, 2
    lea r9, [r9 + r9*2]
    sub r9, r8
    cmp r9, 2
    ja .b64_portable
    call .b64_width
    test eax, eax
    jz .b64_portable
    add rdi, 8
    add rsi, 8
    lea r10, [rip + .b64_digits]
    cmp eax, 64
    jne .b64_enc_avx2
    cmp r8, 64
    jb .b64_enc_avx2
    vmovdqu64 zmm4, [rip + .b64_pairs]
    vpbroadcastq zmm5, [rip + .b64_shifts]
    vmovdqu64 zmm6, [r10]
    # The output starts on a four-byte boundary. Advance a whole
    # number of quanta to align subsequent cache-line stores.
    mov ecx, esi
    neg ecx
    and ecx, 63
    jz 1f
    vpermb zmm0, zmm4, [rdi]
    vpmultishiftqb zmm0, zmm5, zmm0
    vpermb zmm0, zmm0, zmm6
    vmovdqu64 [rsi], zmm0
    add rsi, rcx
    shr ecx, 2
    lea ecx, [rcx + rcx*2]
    add rdi, rcx
    sub r8, rcx
    cmp r8, 64
    jb .b64_enc_tail
1:  vpermb zmm0, zmm4, [rdi]
    vpmultishiftqb zmm0, zmm5, zmm0
    vpermb zmm0, zmm0, zmm6
    vmovdqa64 [rsi], zmm0
    add rdi, 48
    add rsi, 64
    sub r8, 48
    cmp r8, 64
    jae 1b
    jmp .b64_enc_tail
.b64_portable:
    stc
    ret

.b64_enc_avx2:
    vmovdqu ymm3, [rip + .b64_lanes]
    vbroadcasti128 ymm4, [rip + .b64_expand]
    vpbroadcastd ymm5, [rip + .b64_even]
    vpbroadcastd ymm6, [rip + .b64_odd]
    vpbroadcastd ymm7, [rip + .b64_hi]
    vpbroadcastd ymm8, [rip + .b64_lo]
    vpbroadcastb ymm9, [rip + .b64_51]
    vpbroadcastb ymm10, [rip + .b64_25]
    vbroadcasti128 ymm11, [rip + .b64_adjust]
1:  vpermd ymm0, ymm3, [rdi]
    vpshufb ymm0, ymm0, ymm4
    vpand ymm1, ymm0, ymm5
    vpand ymm0, ymm0, ymm6
    vpmulhuw ymm1, ymm1, ymm7
    vpmullw ymm0, ymm0, ymm8
    vpor ymm0, ymm0, ymm1
    vpsubusb ymm1, ymm0, ymm9
    vpcmpgtb ymm2, ymm0, ymm10
    vpsubb ymm1, ymm1, ymm2
    vpshufb ymm1, ymm11, ymm1
    vpaddb ymm0, ymm0, ymm1
    vmovdqu [rsi], ymm0
    add rdi, 24
    add rsi, 32
    sub r8, 24
    cmp r8, 32
    jae 1b

.b64_enc_tail:
    vzeroupper
    cmp r8, 3
    jb 2f
1:  movzx eax, word ptr [rdi]
    xchg ah, al
    shl eax, 8
    mov al, [rdi + 2]
    mov edx, eax
    shr edx, 18
    mov dl, [r10 + rdx]
    mov [rsi], dl
    .irp shift, 12,6,0
        mov edx, eax
        shr edx, \shift
        and edx, 63
        mov dl, [r10 + rdx]
        mov [rsi + 3 - \shift/6], dl
    .endr
    add rdi, 3
    add rsi, 4
    sub r8, 3
    cmp r8, 3
    jae 1b
2:  test r8, r8
    jz 4f
    movzx eax, byte ptr [rdi]
    mov edx, eax
    shr edx, 2
    mov dl, [r10 + rdx]
    mov [rsi], dl
    and eax, 3
    shl eax, 4
    mov word ptr [rsi + 2], 0x3d3d
    cmp r8, 2
    jb 3f
    movzx ecx, byte ptr [rdi + 1]
    mov edx, ecx
    shr edx, 4
    or eax, edx
    and ecx, 15
    mov dl, [r10 + rcx*4]
    mov [rsi + 2], dl
3:  mov al, [r10 + rax]
    mov [rsi + 1], al
4:  clc
    ret

.b64_digits: .ascii "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
# Two big-endian 24-bit groups per qword, read in sextets by MULTISHIFT.
.b64_pairs:
    .irp i, 0,6,12,18,24,30,36,42
        .byte \i+2,\i+1,\i,\i+5,\i+4,\i+3,0,0
    .endr
.b64_shifts: .byte 18,12,6,0,42,36,30,24
.b64_lanes:  .long 0,1,2,3,3,4,5,6
.b64_expand: .byte 1,0,2,1,4,3,5,4,7,6,8,7,10,9,11,10
.b64_even:   .long 0x0fc0fc00
.b64_odd:    .long 0x003f03f0
.b64_hi:     .long 0x04000040
.b64_lo:     .long 0x01000010
.b64_51:     .byte 51
.b64_25:     .byte 25
.b64_adjust: .byte 65,71,-4,-4,-4,-4,-4,-4,-4,-4,-4,-4,-19,-16,0,0

part rt_b64_decode
rt_b64_decode:
    cmp rdi, rsi
    je rt_require
    mov r8, [rdi]
    cmp r8, 32
    jbe .b64_dec_portable
    test r8b, 3
    jnz .b64_dec_bad
    mov r9, r8
    shr r9, 2
    lea r9, [r9 + r9*2]
    cmp byte ptr [rdi + r8 + 7], '='
    jne 1f
    dec r9
    cmp byte ptr [rdi + r8 + 6], '='
    jne 1f
    dec r9
1:  cmp r9, [rsi]
    ja .b64_dec_bad
    call .b64_width
    test eax, eax
    jz .b64_dec_portable
    add rdi, 8
    add rsi, 8
    lea r10, [rip + .b64_table]
    cmp eax, 64
    jne .b64_dec_avx2
    cmp r8, 64
    jbe .b64_dec_avx2
    vmovdqu64 zmm3, [r10]
    vmovdqu64 zmm4, [r10 + 64]
    vpbroadcastw zmm5, [rip + .b64_64]
    vpbroadcastd zmm6, [rip + .b64_4096]
    vmovdqu64 zmm7, [rip + .b64_pack]
    mov rax, 0xffffffffffff
    kmovq k2, rax
    # A high bit in either the input or the table result rejects the
    # whole block. Keep the last quartet for canonical padding checks.
1:  vmovdqu64 zmm0, [rdi]
    vmovdqa64 zmm1, zmm0
    vpermi2b zmm1, zmm3, zmm4
    vpord zmm0, zmm0, zmm1
    vpmovb2m k1, zmm0
    kortestq k1, k1
    jnz .b64_dec_tail
    vpmaddubsw zmm1, zmm1, zmm5
    vpmaddwd zmm1, zmm1, zmm6
    vpermb zmm1, zmm7, zmm1
    vmovdqu8 [rsi]{k2}, zmm1
    add rdi, 64
    add rsi, 48
    sub r8, 64
    cmp r8, 64
    ja 1b
    jmp .b64_dec_tail
.b64_dec_portable:
    stc
    ret

.b64_dec_avx2:
    vpbroadcastb ymm3, [rip + .b64_f]
    vbroadcasti128 ymm4, [rip + .b64_bad_lo]
    vbroadcasti128 ymm5, [rip + .b64_bad_hi]
    vbroadcasti128 ymm6, [rip + .b64_delta]
    vpbroadcastb ymm7, [rip + .b64_slash]
    vpbroadcastb ymm8, [rip + .b64_three]
    vpbroadcastw ymm9, [rip + .b64_64]
    vpbroadcastd ymm10, [rip + .b64_4096]
    vbroadcasti128 ymm11, [rip + .b64_pack]
    vmovdqu ymm12, [rip + .b64_join]
1:  vmovdqu ymm0, [rdi]
    vpsrlw ymm1, ymm0, 4
    vpand ymm1, ymm1, ymm3
    vpand ymm2, ymm0, ymm3
    vpshufb ymm2, ymm4, ymm2
    vpshufb ymm13, ymm5, ymm1
    vptest ymm2, ymm13
    jnz .b64_dec_tail
    vpshufb ymm1, ymm6, ymm1
    vpcmpeqb ymm2, ymm0, ymm7
    vpand ymm2, ymm2, ymm8
    vpaddb ymm0, ymm0, ymm1
    vpsubb ymm0, ymm0, ymm2
    vpmaddubsw ymm0, ymm0, ymm9
    vpmaddwd ymm0, ymm0, ymm10
    vpshufb ymm0, ymm0, ymm11
    vpermd ymm0, ymm12, ymm0
    vmovdqu [rsi], xmm0
    vextracti128 xmm1, ymm0, 1
    vmovq [rsi + 16], xmm1
    add rdi, 32
    add rsi, 24
    sub r8, 32
    cmp r8, 32
    ja 1b

.b64_dec_tail:
    vzeroupper
    # The final group has one, two or three output bytes.
1:  movzx eax, byte ptr [rdi]
    movzx eax, byte ptr [r10 + rax]
    movzx ecx, byte ptr [rdi + 1]
    movzx ecx, byte ptr [r10 + rcx]
    test al, 128
    jnz .b64_dec_bad
    test cl, 128
    jnz .b64_dec_bad
    shl eax, 6
    or eax, ecx
    movzx edx, byte ptr [rdi + 2]
    movzx r11d, byte ptr [rdi + 3]
    cmp r8, 4
    jne 2f
    cmp r11d, '='
    jne 2f
    cmp dl, '='
    je .b64_one
    movzx edx, byte ptr [r10 + rdx]
    test dl, 0x83
    jnz .b64_dec_bad
    shl eax, 6
    or eax, edx
    shr eax, 2
    xchg ah, al
    mov [rsi], ax
    jmp .b64_dec_done
2:  movzx edx, byte ptr [r10 + rdx]
    movzx r11d, byte ptr [r10 + r11]
    test dl, 128
    jnz .b64_dec_bad
    test r11b, 128
    jnz .b64_dec_bad
    shl eax, 6
    or eax, edx
    shl eax, 6
    or eax, r11d
    mov [rsi + 2], al
    bswap eax
    shr eax, 8
    mov [rsi], ax
    add rdi, 4
    add rsi, 3
    sub r8, 4
    jnz 1b
    jmp .b64_dec_done
.b64_one:
    test al, 15
    jnz .b64_dec_bad
    shr eax, 4
    mov [rsi], al
.b64_dec_done:
    mov rax, r9
    clc
    ret
.b64_dec_bad:
    mov rax, -1
    clc
    ret

.b64_table:
    .fill 43,1,255
    .byte 62,255,255,255,63,52,53,54,55,56,57,58,59,60,61
    .fill 7,1,255
    .irp start, 0,26
        .set digit, \start
        .rept 26
            .byte digit
            .set digit, digit+1
        .endr
        .fill 6,1,255
    .endr
    .fill 127,1,255
.b64_64:    .byte 64,1
.b64_4096:  .word 4096,1
.b64_pack:
    .irp i, 0,4,8,12,16,20,24,28,32,36,40,44,48,52,56,60
        .byte \i+2,\i+1,\i
    .endr
    .zero 16
.b64_join:  .long 0,1,2,4,5,6,0,0
.b64_f:     .byte 15
.b64_slash: .byte 47
.b64_three: .byte 3
# Each high nibble selects a character class. Each low nibble selects
# a bitset of classes in which it is forbidden, including non-ASCII.
.b64_bad_hi: .byte 128,128,1,2,4,8,4,8,128,128,128,128,128,128,128,128
.b64_bad_lo: .byte 133,129,129,129,129,129,129,129,129,129,131,138,139,139,139,138
.b64_delta:  .byte 0,0,19,4,-65,-65,-71,-71,0,0,0,0,0,0,0,0
