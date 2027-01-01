# RDI = vector. The heap also uses the prefix entry with RSI = element count.
# Only bucket ends survive descent. At most eight 4 KiB tables are live:
# each partition consumes nine key bits, or all remaining bits.
.equ SORT_TEMP, 262144
.equ SORT_BYTES, SORT_TEMP + 8192
.equ SORT_BUCKETS, 512
.equ SORT_TABLE, SORT_BUCKETS * 8

part rt_radix_sort
rt_radix_sort:
    mov rsi, [rdi]
.sort_prefix:
    add rdi, 8
    lea rsi, [rdi + rsi*8]
    lea rax, [rdi + 48*8]
    cmp rsi, rax
    jbe .sort_insert
    # A sorted vector (including all-equal input) needs no scratch.
    lea rax, [rdi + 8]
1:  mov rdx, [rax]
    cmp rdx, [rax - 8]
    jl 2f
    add rax, 8
    cmp rax, rsi
    jb 1b
    ret
2:  push rbp
    push rdi
    push rsi
    call rt_avx2
.sort_mmap_try:
    xor edi, edi
    mov esi, SORT_BYTES
    mov edx, 3
    mov r10d, 0x22
    mov r8, -1
    xor r9d, r9d
    mov eax, SYS_mmap
    syscall
    test rax, rax
    jns .sort_mmap_ok
    cmp qword ptr [r15 + SPARE], 0
    je .oom
    call .drain_spare
    jmp .sort_mmap_try
.sort_mmap_ok:
    mov rbp, rax
    pop rsi
    pop rdi
    mov rax, rsi
    sub rax, rdi
    cmp byte ptr [r15 + 48], 2
    jne 1f
    cmp rax, 65536*8
    jb 1f
    shr rax, 35                     # Packed cursors hold 32-bit element counts.
    jnz 1f
    call .sort_packed
    jmp 2f
1:  call .sort_range
2:  mov rdi, rbp
    mov esi, SORT_BYTES
    mov eax, SYS_munmap
    syscall
    pop rbp
    ret

.sort_insert:
    lea r8, [rdi + 8]
    jmp 4f
1:  mov rax, [r8]
    mov rdx, r8
2:  mov rcx, [rdx - 8]
    cmp rax, rcx
    jge 3f
    mov [rdx], rcx
    sub rdx, 8
    cmp rdx, rdi
    jne 2b
3:  mov [rdx], rax
    add r8, 8
4:  cmp r8, rsi
    jb 1b
    ret

.sort_range:
    lea rax, [rdi + 48*8]
    cmp rsi, rax
    jbe .sort_insert
    push rbx
    push r12
    push r13
    push r14
    mov r12, rdi
    mov r13, rsi
    mov r14, [rdi]
    mov rdx, r14
    add rdi, 8
    xor ebx, ebx
    cmp byte ptr [r15 + 48], 2
    jne .sort_scalar
    vpbroadcastq ymm0, [r12]
    vmovdqa ymm1, ymm0
    vpxor ymm2, ymm2, ymm2
    lea rcx, [rsi - 32]
1:  vmovdqu ymm3, [rdi]
    vmovdqu ymm4, [rdi - 8]
    vpcmpgtq ymm4, ymm4, ymm3
    vpor ymm2, ymm2, ymm4
    vpcmpgtq ymm4, ymm0, ymm3
    vpblendvb ymm0, ymm0, ymm3, ymm4
    vpcmpgtq ymm4, ymm3, ymm1
    vpblendvb ymm1, ymm1, ymm3, ymm4
    add rdi, 32
    cmp rdi, rcx
    jbe 1b
    vmovmskpd ebx, ymm2
    vmovdqu [rbp], ymm0
    vmovdqu [rbp + 32], ymm1
    vzeroupper
    xor eax, eax
2:  cmp r14, [rbp + rax]
    cmovg r14, [rbp + rax]
    cmp rdx, [rbp + rax + 32]
    cmovl rdx, [rbp + rax + 32]
    add eax, 8
    cmp eax, 32
    jb 2b
    jmp 4f
.sort_scalar:
    mov rax, [rdi]
    cmp rax, r14
    cmovl r14, rax
    cmp rax, rdx
    cmovg rdx, rax
    cmp rax, [rdi - 8]
    setl al
    or bl, al
    add rdi, 8
4:  cmp rdi, rsi
    jb .sort_scalar
    test ebx, ebx
    jz .sort_done
    # Unsigned offsets from the signed minimum preserve the order even
    # when the difference between the two extremes wraps through INT64_MIN.
    sub rdx, r14
    bsr rbx, rdx
    lea rax, [r12 + SORT_TEMP]
    cmp r13, rax
    ja .sort_split

    # Sort the most significant 22 varying bits in two stable passes.
    # One histogram scan supplies both sets of 16-bit cursors.
    sub ebx, 21
    jnc 1f
    xor ebx, ebx
1:  lea r8, [rbp + SORT_TEMP]
    mov rdi, r8
    mov ecx, 1024
    xor eax, eax
    rep stosq
    mov ecx, ebx
    mov rdi, r12
2:  mov rax, [rdi]
    sub rax, r14
    shr rax, cl
    mov edx, eax
    and eax, 2047
    shr edx, 11
    and edx, 2047
    inc word ptr [r8 + rax*2]
    inc word ptr [r8 + rdx*2 + 4096]
    add rdi, 8
    cmp rdi, r13
    jb 2b
    call .sort_offsets
    mov rdi, r12
4:  mov rax, [rdi]
    mov rdx, rax
    sub rdx, r14
    shr rdx, cl
    and edx, 2047
    movzx r9d, word ptr [r8 + rdx*2]
    lea r10d, [r9 + 1]
    mov [r8 + rdx*2], r10w
    mov [rbp + r9*8], rax
    add rdi, 8
    cmp rdi, r13
    jb 4b
    sub rdi, r12
    add rdi, rbp
    mov rsi, rbp
    add r8, 4096
    add ecx, 11
5:  mov rax, [rsi]
    mov rdx, rax
    sub rdx, r14
    shr rdx, cl
    and edx, 2047
    movzx r9d, word ptr [r8 + rdx*2]
    lea r10d, [r9 + 1]
    mov [r8 + rdx*2], r10w
    mov [r12 + r9*8], rax
    add rsi, 8
    cmp rsi, rdi
    jb 5b
    test ebx, ebx
    jz .sort_done

    # An inversion can only occur within a group with equal high digits.
    # Recurse on that whole group, skipping ordered groups without tables.
.sort_check:
    lea rdi, [r12 + 8]
    jmp 2f
1:  mov rax, [rdi]
    cmp rax, [rdi - 8]
    jl .sort_collision
    add rdi, 8
2:  cmp rdi, r13
    jb 1b
.sort_done:
    pop r14
    pop r13
    pop r12
    pop rbx
    ret

.sort_collision:
    mov ecx, ebx
    sub rax, r14
    shr rax, cl
    lea rsi, [rdi + 8]
1:  sub rdi, 8
    cmp rdi, r12
    je 2f
    mov rdx, [rdi - 8]
    sub rdx, r14
    shr rdx, cl
    cmp rdx, rax
    je 1b
2:  cmp rsi, r13
    je 3f
    mov rdx, [rsi]
    sub rdx, r14
    shr rdx, cl
    cmp rdx, rax
    jne 3f
    add rsi, 8
    jmp 2b
3:  mov r12, rsi
    call .sort_range
    jmp .sort_check

.sort_split:
    sub ebx, 8
    jnc 1f
    xor ebx, ebx
1:  sub rsp, SORT_TABLE
    mov rdi, rsp
    xor eax, eax
    mov ecx, SORT_BUCKETS
    rep stosq
    lea r8, [rbp + SORT_BUCKETS*256]
    lea r9, [r8 + SORT_TABLE]
    mov rax, rbp
    xor edx, edx
2:  mov [r8 + rdx*8], rax
    add rax, 256
    inc edx
    cmp edx, SORT_BUCKETS
    jb 2b
    mov ecx, ebx
    mov rsi, r12
    mov rdi, r12
    # A full block can only be emitted behind the read cursor. Keep
    # partial blocks in scratch until the permutation is complete.
.sort_classify:
    mov rax, [rsi]
    mov rdx, rax
    sub rdx, r14
    shr rdx, cl
    mov r10, [r8 + rdx*8]
    mov [r10], rax
    add r10, 8
    mov [r8 + rdx*8], r10
    test r10b, r10b
    jz .sort_flush
.sort_next:
    add rsi, 8
    cmp rsi, r13
    jb .sort_classify
    xor edx, edx
    mov rax, r12
3:  mov [r9 + rdx*8], rax
    add rax, [rsp + rdx*8]
    mov [rsp + rdx*8], rax
    inc edx
    cmp edx, SORT_BUCKETS
    jb 3b

    # Every destination cursor advances by exactly one homogeneous
    # block. Carry the displaced block until it fills the original hole.
    xor esi, esi
.sort_bucket:
    mov rdi, [r9 + rsi*8]
    cmp rdi, [rsp + rsi*8]
    jae .sort_advance
    cmp byte ptr [r15 + 48], 2
    jne .sort_sse
    .irp i,0,1,2,3,4,5,6,7
    vmovdqu ymm\i, [rdi + 32*\i]
    .endr
.sort_cycle:
    vmovq rdx, xmm0
    sub rdx, r14
    shr rdx, cl
    mov rax, [r9 + rdx*8]
    lea r10, [rax + 256]
    mov [r9 + rdx*8], r10
    prefetcht0 [r10]
    .irp i,0,1,2,3,4,5,6,7
    vmovdqu ymm8, [rax + 32*\i]
    vmovdqu [rax + 32*\i], ymm\i
    vmovdqa ymm\i, ymm8
    .endr
    cmp rax, rdi
    jne .sort_cycle
    jmp .sort_bucket
.sort_sse:
    mov rdx, [rdi]
    sub rdx, r14
    shr rdx, cl
    mov rax, [r9 + rdx*8]
    add qword ptr [r9 + rdx*8], 256
    xor edx, edx
4:  movups xmm0, [rdi + rdx]
    movups xmm1, [rax + rdx]
    movups [rax + rdx], xmm0
    movups [rdi + rdx], xmm1
    add edx, 16
    cmp edx, 256
    jb 4b
    jmp .sort_bucket
.sort_advance:
    inc esi
    cmp esi, SORT_BUCKETS
    jb .sort_bucket
    cmp byte ptr [r15 + 48], 2
    jne 5f
    vzeroupper

    # Expand right to left. A bucket is unordered, so moving its first
    # few keys into the gap at its end avoids shifting the entire bucket.
5:  mov r11, r13
    mov edx, SORT_BUCKETS - 1
6:  mov rsi, [r8 + rdx*8]
    movzx ecx, sil
    sub rsi, rcx
    sub r11, rcx
    mov rdi, r11
    shr ecx, 3
    rep movsq
    mov rdi, [rsp + rdx*8]
    mov rsi, r12
    test edx, edx
    jz 7f
    mov rsi, [rsp + rdx*8 - 8]
7:  mov rcx, rdi
    sub rcx, rsi
    sub r11, rcx
    cmp rdi, r11
    cmovb rdi, r11
    mov rcx, r11
    add rcx, [rsp + rdx*8]
    sub rcx, rsi
    sub rcx, rdi
    shr rcx, 3
    rep movsq
    mov [rsp + rdx*8], r11
    dec edx
    jns 6b
    test ebx, ebx
    jz 9f
    mov ebx, SORT_BUCKETS - 1
8:  mov rdi, [rsp + rbx*8]
    mov rsi, r13
    mov r13, rdi
    cmp rdi, rsi
    je 1f
    call .sort_range
1:  dec ebx
    jns 8b
9:  add rsp, SORT_TABLE
    jmp .sort_done

.sort_flush:
    sub r10, 256
    mov [r8 + rdx*8], r10
    add qword ptr [rsp + rdx*8], 256
    xor edx, edx
    cmp byte ptr [r15 + 48], 2
    jne 1f
    .irp i,0,32,64,96,128,160,192,224
    vmovdqa ymm0, [r10 + \i]
    vmovdqu [rdi + \i], ymm0
    .endr
    add rdi, 256
    jmp .sort_next
1:  movaps xmm0, [r10 + rdx]
    movups [rdi + rdx], xmm0
    add edx, 16
    cmp edx, 256
    jb 1b
    add rdi, 256
    jmp .sort_next

# Eight independent dwords per iteration, then a bounded scalar tail.
.macro sort_pass operation, src, limit
    lea rax, [\limit - 31]
    cmp \src, rax
    jae 8f
7:  .irp i,0,4,8,12,16,20,24,28
    \operation \i
    .endr
    # Eight narrow keys will expand into one cache line of output.
    .ifc \operation,sort_count
    prefetcht1 [rdi]
    add rdi, 64
    .endif
    add \src, 32
    lea rax, [\limit - 31]
    cmp \src, rax
    jb 7b
8:  cmp \src, \limit
    jae 9f
6:  \operation 0
    add \src, 4
    cmp \src, \limit
    jb 6b
9:
.endm

.macro sort_count off
    mov eax, [rsi + \off]
    mov edx, eax
    and eax, 2047
    shr edx, 11
    inc word ptr [r8 + rax*2]
    inc word ptr [r9 + rdx*2]
.endm

.macro sort_low off
    mov eax, [rsi + \off]
    mov edx, eax
    and edx, 2047
    movzx ecx, word ptr [r8 + rdx*2]
    lea edi, [rcx + 1]
    mov [r8 + rdx*2], di
    mov [rbp + rcx*4], eax
.endm

.macro sort_high off
    mov eax, [rdi + \off]
    mov edx, eax
    shr edx, 11
    movzx ecx, word ptr [r8 + rdx*2]
    lea r9d, [rcx + 1]
    mov [r8 + rdx*2], r9w
    mov [r10 + rcx*4], eax
.endm

# When all high bits agree, a base plus a dword represents each key.
# Pack into the lower half, scatter into the upper half, then expand in
# order. Even the very last output ends before the next unread dword.
.sort_packed:
    push rbx
    push r12
    push r13
    push r14
    sub rsp, SORT_BUCKETS*4
    mov r12, rdi
    mov r13, rsi
    mov r14, [rdi]
    and r14, -2147483648
    mov rdi, rsp
    mov ecx, 256
    xor eax, eax
    rep stosq
    mov rsi, r12
    mov rdi, r12
    vmovq xmm0, r14
    vpbroadcastq ymm0, xmm0
    lea rdx, [r13 - 64]
6:
    vmovdqu ymm2, [rsi]
    vmovdqu ymm3, [rsi + 32]
    vpsubq ymm2, ymm2, ymm0
    vpsubq ymm3, ymm3, ymm0
    vpor ymm1, ymm3, ymm2
    vpsrlq ymm1, ymm1, 31
    vptest ymm1, ymm1
    jnz .sort_unpack
    .irp off,0,8,16,24,32,40,48,56
    mov eax, [rsi + \off]
    shr eax, 22
    and eax, 511
    inc dword ptr [rsp + rax*4]
    .endr
    vshufps ymm2, ymm2, ymm3, 0x88
    vpermq ymm2, ymm2, 0xd8
    vmovdqu [rdi], ymm2
    add rsi, 64
    add rdi, 32
    cmp rsi, rdx
    jbe 6b
    vzeroupper
    cmp rsi, r13
    je 7f
1:  mov rax, [rsi]
    sub rax, r14
    cmp rax, 0x7fffffff
    ja .sort_unpack
    mov [rdi], eax
    shr eax, 22
    inc dword ptr [rsp + rax*4]
    add rsi, 8
    add rdi, 4
    cmp rsi, r13
    jb 1b
7:  mov r13, rdi
    xor edx, edx
    xor eax, eax
2:  mov ecx, [rsp + rdx*4]
    mov [rsp + rdx*4], eax
    add eax, ecx
    inc edx
    cmp edx, SORT_BUCKETS
    jb 2b
    mov rsi, r12
    # Prefetch the destination eight elements ahead. The final
    # iteration still reads twelve in-bounds dwords including lookahead.
    lea rdi, [r13 - 44]
3:
    .irp i,0,4,8,12
    mov edx, [rsi + 32 + \i]
    shr edx, 22
    mov edx, [rsp + rdx*4]
    prefetcht0 [r13 + rdx*4]
    mov eax, [rsi + \i]
    mov edx, eax
    shr edx, 22
    mov ecx, [rsp + rdx*4]
    lea r8d, [rcx + 1]
    mov [rsp + rdx*4], r8d
    mov [r13 + rcx*4], eax
    .endr
    add rsi, 16
    cmp rsi, rdi
    jb 3b
4:  mov eax, [rsi]
    mov edx, eax
    shr edx, 22
    mov ecx, [rsp + rdx*4]
    lea r8d, [rcx + 1]
    mov [rsp + rdx*4], r8d
    mov [r13 + rcx*4], eax
    add rsi, 4
    cmp rsi, r13
    jb 4b
    xor ebx, ebx
    xor eax, eax
.sort_bin:
    mov edx, [rsp + rbx*4]
    lea r10, [r13 + rax*4]
    lea r11, [r13 + rdx*4]
    lea r9, [r12 + rax*8]
    sub edx, eax
    jz .sort_bin_next
    cmp edx, 32768
    ja .sort_bin_large
    lea r8, [rbp + SORT_TEMP]
    mov rdi, r8
    mov ecx, 1024
    xor eax, eax
    rep stosq
    # All keys here have the same top nine bits. Bias the address
    # once so the middle digit needs only a shift in both passes.
    mov rdi, r9
    mov r9, rbx
    shl r9, 12
    neg r9
    lea r9, [r8 + r9 + 4096]
    mov rsi, r10
    sort_pass sort_count, rsi, r11
    call .sort_offsets
    mov rsi, r10
    sort_pass sort_low, rsi, r11
    sub rsi, r10
    add rsi, rbp
    mov rdi, rbp
    mov r8, r9
    sort_pass sort_high, rdi, rsi
    mov r9, r10
    sub r9, r13
    lea r9, [r12 + r9*2]
    call .sort_expand
.sort_bin_next:
    mov eax, [rsp + rbx*4]
    inc ebx
    cmp ebx, SORT_BUCKETS
    jb .sort_bin
    add rsp, SORT_BUCKETS*4
    jmp .sort_done
.sort_bin_large:
    call .sort_expand
    mov rsi, rdi
    mov rdi, r9
    call .sort_range
    jmp .sort_bin_next

.sort_expand:
    mov rdi, r9
    mov rsi, r10
    lea rcx, [r11 - 16]
    cmp rsi, rcx
    ja 2f
    vmovq xmm2, r14
    vpbroadcastq ymm2, xmm2
1:  vpmovzxdq ymm0, [rsi]
    vpaddq ymm0, ymm0, ymm2
    vmovdqu [rdi], ymm0
    add rsi, 16
    add rdi, 32
    cmp rsi, rcx
    jbe 1b
    vzeroupper
    cmp rsi, r11
    je 3f
2:  mov eax, [rsi]
    add rax, r14
    mov [rdi], rax
    add rsi, 4
    add rdi, 8
    cmp rsi, r11
    jb 2b
3:  ret

# A different high part invalidates the provisional encoding. Restore
# exactly the consumed prefix backwards before taking the general path.
.sort_unpack:
    vzeroupper
    cmp rdi, r12
    je 2f
1:  sub rdi, 4
    mov eax, [rdi]
    add rax, r14
    sub rsi, 8
    mov [rsi], rax
    cmp rdi, r12
    jne 1b
2:  mov rdi, r12
    mov rsi, r13
    add rsp, SORT_BUCKETS*4
    pop r14
    pop r13
    pop r12
    pop rbx
    jmp .sort_range

# Eight exclusive prefix sums per SSE2 vector. The only loop-carried
# dependency is the previous vector's total, broadcast to every lane.
.sort_offsets:
    mov rdi, r8
    lea rdx, [r8 + 4096]
    call .sort_scan
    add rdx, 4096
.sort_scan:
    pxor xmm2, xmm2
1:  movdqa xmm0, [rdi]
    .irp shift,2,4,8
    movdqa xmm1, xmm0
    pslldq xmm1, \shift
    paddw xmm0, xmm1
    .endr
    movdqa xmm1, xmm0
    pslldq xmm1, 2
    paddw xmm1, xmm2
    movdqa [rdi], xmm1
    pshufhw xmm0, xmm0, 255
    pshufd xmm0, xmm0, 255
    paddw xmm2, xmm0
    add rdi, 16
    cmp rdi, rdx
    jb 1b
    ret
