# 16-way SSE2 aligned-group SwissTable runtime matching std/src/hashmap.gd.
# Control byte encoding: 0x00 = EMPTY, 0x01 = DELETED, 0x80|h2 = FULL.
# Struct HashMap layout: [rdi+0]=ctrl (buf*), [rdi+8]=kv (vec*), [rdi+16]=groups, [rdi+24]=cap.
# ctrl+16 = 16-byte aligned control groups (length = groups*16 + 8).
# kv+8 = size, kv+16 = tombstones, kv+24 = pad, kv+32 = 16-byte aligned [key, val] pairs.

.equ HM_MAX_GROUPS, 36000000000000
.equ HM_HASH_MUL, 0xbf58476d1ce4e5b9

# Compute 1-mul hash and xor-folded 7-bit tag, plus Lemire group byte offset.
# Inputs: rsi=key, rcx=groups.
# Outputs: rdx=pos (group_idx << 4), r11b=tag in [128, 255], xmm3=splat(tag).
# Clobbers: rax, rdx, r11.
.macro hm_hash_group
    movabs rax, HM_HASH_MUL
    imul rax, rsi
    mov r11, rax
    mul rcx
    shr r11, 32
    mov eax, r11d
    shr eax, 25
    xor r11d, eax
    or r11b, 0x80
    movzx eax, r11b
    imul eax, eax, 0x01010101
    movd xmm3, eax
    pshufd xmm3, xmm3, 0
    shl rdx, 4
.endm

# Shared structural validator matching hash_map_valid(map).
# Preserves rdi, rsi, rdx. Clobbers rax, rcx, r8, r9, r10, r11.
part .hm_validate
.hm_validate:
    mov r8, [rdi]
    mov r9, [rdi + 8]
    mov rcx, [rdi + 16]
    mov r10, [rdi + 24]
    lea rax, [rcx - 1]
    movabs r11, HM_MAX_GROUPS - 1
    cmp rax, r11
    ja .hm_val_fail
    mov rax, rcx
    shl rax, 4
    add rax, 8
    cmp [r8], rax
    jne .hm_val_fail
    mov rax, rcx
    shl rax, 5
    add rax, 3
    cmp [r9], rax
    jne .hm_val_fail
    mov rax, rcx
    shl rax, 4
    lea r11, [rcx + rcx]
    sub rax, r11
    cmp r10, rax
    ja .hm_val_fail
    mov r11, [r9 + 8]
    cmp r11, r10
    ja .hm_val_fail
    mov rax, [r9 + 16]
    test rax, rax
    jz .hm_val_ok
    mov r10, rcx
    shl r10, 4
    sub r10, rcx
    sub r10, r11
    cmp rax, r10
    ja .hm_val_fail
.hm_val_ok:
    ret
.hm_val_fail:
    add rsp, 8
    jmp rt_require

# Validating entry wrappers (used when HashMap is not statically sealed).
part rt_hm_get_or
rt_hm_get_or:
    call .hm_validate
    jmp rt_hm_get_or_fast

part rt_hm_contains
rt_hm_contains:
    call .hm_validate
    jmp rt_hm_contains_fast

part rt_hm_remove
rt_hm_remove:
    call .hm_validate
    mov rax, [rdi + 8]
    cmp qword ptr [rax + 8], 0
    je 1f
    jmp rt_hm_remove_fast
1:  xor eax, eax
    ret

part rt_hm_put
rt_hm_put:
    call .hm_validate
    jmp rt_hm_put_fast

# Fast entry points (valid HashMap guaranteed by .hm_validate or static sealing).
# rt_hm_get_or_fast(rdi=map, rsi=key, rdx=fallback) -> rax
part rt_hm_get_or_fast
rt_hm_get_or_fast:
    mov r10, rdx
    mov rcx, [rdi + 16]
    mov r8, [rdi]
    mov r9, [rdi + 8]
    hm_hash_group
    pcmpeqb xmm3, [r8 + rdx + 16]
    pmovmskb eax, xmm3
    test eax, eax
    jz .get_cold
    rep bsf ecx, eax
    add rcx, rdx
    shl rcx, 4
    cmp [r9 + rcx + 32], rsi
    jne .get_m1_more
    mov rax, [r9 + rcx + 40]
    ret
.get_m1_more:
    lea ecx, [rax - 1]
    and eax, ecx
    jz .get_cold_rcx
.get_m1_loop:
    rep bsf ecx, eax
    add rcx, rdx
    shl rcx, 4
    cmp [r9 + rcx + 32], rsi
    je .get_hit_rcx
    lea ecx, [rax - 1]
    and eax, ecx
    jnz .get_m1_loop
.get_cold_rcx:
    mov rcx, [rdi + 16]
.get_cold:
    movzx eax, r11b
    imul eax, eax, 0x01010101
    movd xmm3, eax
    pshufd xmm3, xmm3, 0
    pxor xmm0, xmm0
    shl rcx, 4
    mov rdi, rdx
.get_emp:
    movdqa xmm1, xmm0
    pcmpeqb xmm1, [r8 + rdx + 16]
    pmovmskb eax, xmm1
    test eax, eax
    jnz .get_miss
    add rdx, 16
    cmp rdx, rcx
    jb 1f
    xor edx, edx
1:  cmp rdx, rdi
    je .get_miss
    movdqa xmm2, xmm3
    pcmpeqb xmm2, [r8 + rdx + 16]
    pmovmskb eax, xmm2
    test eax, eax
    jz .get_emp
.get_m2:
    rep bsf r11d, eax
    add r11, rdx
    shl r11, 4
    cmp [r9 + r11 + 32], rsi
    je .get_hit_r11
    lea r11d, [rax - 1]
    and eax, r11d
    jnz .get_m2
    jmp .get_emp
.get_hit_rcx:
    mov rax, [r9 + rcx + 40]
    ret
.get_hit_r11:
    mov rax, [r9 + r11 + 40]
    ret
.get_miss:
    mov rax, r10
    ret

# rt_hm_contains_fast(rdi=map, rsi=key) -> rax (0 or 1)
part rt_hm_contains_fast
rt_hm_contains_fast:
    mov rcx, [rdi + 16]
    mov r8, [rdi]
    mov r9, [rdi + 8]
    hm_hash_group
    pcmpeqb xmm3, [r8 + rdx + 16]
    pmovmskb eax, xmm3
    test eax, eax
    jz .cnt_cold
    rep bsf ecx, eax
    add rcx, rdx
    shl rcx, 4
    cmp [r9 + rcx + 32], rsi
    jne .cnt_m1_more
    mov eax, 1
    ret
.cnt_m1_more:
    lea ecx, [rax - 1]
    and eax, ecx
    jz .cnt_cold_rcx
.cnt_m1_loop:
    rep bsf ecx, eax
    add rcx, rdx
    shl rcx, 4
    cmp [r9 + rcx + 32], rsi
    je .cnt_hit
    lea ecx, [rax - 1]
    and eax, ecx
    jnz .cnt_m1_loop
.cnt_cold_rcx:
    mov rcx, [rdi + 16]
.cnt_cold:
    movzx eax, r11b
    imul eax, eax, 0x01010101
    movd xmm3, eax
    pshufd xmm3, xmm3, 0
    pxor xmm0, xmm0
    shl rcx, 4
    mov rdi, rdx
.cnt_emp:
    movdqa xmm1, xmm0
    pcmpeqb xmm1, [r8 + rdx + 16]
    pmovmskb eax, xmm1
    test eax, eax
    jnz .cnt_miss
    add rdx, 16
    cmp rdx, rcx
    jb 1f
    xor edx, edx
1:  cmp rdx, rdi
    je .cnt_miss
    movdqa xmm2, xmm3
    pcmpeqb xmm2, [r8 + rdx + 16]
    pmovmskb eax, xmm2
    test eax, eax
    jz .cnt_emp
.cnt_m2:
    rep bsf r11d, eax
    add r11, rdx
    shl r11, 4
    cmp [r9 + r11 + 32], rsi
    je .cnt_hit
    lea r11d, [rax - 1]
    and eax, r11d
    jnz .cnt_m2
    jmp .cnt_emp
.cnt_hit:
    mov eax, 1
    ret
.cnt_miss:
    xor eax, eax
    ret

# rt_hm_remove_fast(rdi=map, rsi=key) -> rax (0 or 1)
part rt_hm_remove_fast
rt_hm_remove_fast:
    mov rcx, [rdi + 16]
    mov r8, [rdi]
    mov r9, [rdi + 8]
    hm_hash_group
    pcmpeqb xmm3, [r8 + rdx + 16]
    pmovmskb eax, xmm3
    test eax, eax
    jz .rem_cold
    rep bsf ecx, eax
    add rcx, rdx
    mov r10, rcx
    shl rcx, 4
    cmp [r9 + rcx + 32], rsi
    jne .rem_m1_more
    mov byte ptr [r8 + r10 + 16], 1
    inc qword ptr [r9 + 16]
    dec qword ptr [r9 + 8]
    mov eax, 1
    ret
.rem_m1_more:
    lea ecx, [rax - 1]
    and eax, ecx
    jz .rem_cold_rcx
.rem_m1_loop:
    rep bsf ecx, eax
    add rcx, rdx
    mov r10, rcx
    shl rcx, 4
    cmp [r9 + rcx + 32], rsi
    je .rem_hit
    lea ecx, [rax - 1]
    and eax, ecx
    jnz .rem_m1_loop
.rem_cold_rcx:
    mov rcx, [rdi + 16]
.rem_cold:
    movzx eax, r11b
    imul eax, eax, 0x01010101
    movd xmm3, eax
    pshufd xmm3, xmm3, 0
    pxor xmm0, xmm0
    shl rcx, 4
    mov rdi, rdx
.rem_emp:
    movdqa xmm1, xmm0
    pcmpeqb xmm1, [r8 + rdx + 16]
    pmovmskb eax, xmm1
    test eax, eax
    jnz .rem_miss
    add rdx, 16
    cmp rdx, rcx
    jb 1f
    xor edx, edx
1:  cmp rdx, rdi
    je .rem_miss
    movdqa xmm2, xmm3
    pcmpeqb xmm2, [r8 + rdx + 16]
    pmovmskb eax, xmm2
    test eax, eax
    jz .rem_emp
.rem_m2:
    rep bsf r11d, eax
    add r11, rdx
    mov r10, r11
    shl r11, 4
    cmp [r9 + r11 + 32], rsi
    je .rem_hit
    lea r11d, [rax - 1]
    and eax, r11d
    jnz .rem_m2
    jmp .rem_emp
.rem_hit:
    mov byte ptr [r8 + r10 + 16], 1
    inc qword ptr [r9 + 16]
    dec qword ptr [r9 + 8]
    mov eax, 1
    ret
.rem_miss:
    xor eax, eax
    ret

# rt_hm_put_fast(rdi=map, rsi=key, rdx=value) -> rax (0 or 1)
part rt_hm_put_fast
rt_hm_put_fast:
    mov r9, [rdi + 8]
    cmp qword ptr [r9 + 16], 0
    jne .put_slow
    mov r10, rdx
    mov rcx, [rdi + 16]
    mov r8, [rdi]
    hm_hash_group
    movdqa xmm1, [r8 + rdx + 16]
    pcmpeqb xmm3, xmm1
    pmovmskb eax, xmm3
    test eax, eax
    jnz .put0_m1
.put0_e1:
    pmovmskb eax, xmm1
    xor eax, 0xffff
    jz .put0_overflow
    rep bsf eax, eax
    add rax, rdx
    mov rdx, [r9 + 8]
    cmp rdx, [rdi + 24]
    je .put_ret0
    inc rdx
    mov [r9 + 8], rdx
    mov [r8 + rax + 16], r11b
    shl rax, 4
    mov [r9 + rax + 32], rsi
    mov [r9 + rax + 40], r10
    mov eax, 1
    ret
.put0_m1:
    rep bsf r8d, eax
    add r8, rdx
    shl r8, 4
    cmp [r9 + r8 + 32], rsi
    je .put0_ovw
    lea r8d, [rax - 1]
    and eax, r8d
    jnz .put0_m1
    mov r8, [rdi]
    jmp .put0_e1
.put0_ovw:
    mov [r9 + r8 + 40], r10
    mov eax, 1
    ret
.put_ret0:
    xor eax, eax
    ret

.put0_overflow:
    push rbx
    mov rbx, rdx
    movzx eax, r11b
    imul eax, eax, 0x01010101
    movd xmm3, eax
    pshufd xmm3, xmm3, 0
    shl rcx, 4
.put0_loop:
    add rdx, 16
    cmp rdx, rcx
    jb 1f
    xor edx, edx
1:  cmp rdx, rbx
    je .put0_of_ret0
    movdqa xmm1, [r8 + rdx + 16]
    movdqa xmm2, xmm3
    pcmpeqb xmm2, xmm1
    pmovmskb eax, xmm2
    test eax, eax
    jnz .put0_m2
.put0_e2:
    pmovmskb eax, xmm1
    xor eax, 0xffff
    jz .put0_loop
    rep bsf eax, eax
    add rax, rdx
    mov rdx, [r9 + 8]
    cmp rdx, [rdi + 24]
    je .put0_of_ret0
    inc rdx
    mov [r9 + 8], rdx
    mov [r8 + rax + 16], r11b
    shl rax, 4
    mov [r9 + rax + 32], rsi
    mov [r9 + rax + 40], r10
    pop rbx
    mov eax, 1
    ret
.put0_m2:
    rep bsf r8d, eax
    add r8, rdx
    shl r8, 4
    cmp [r9 + r8 + 32], rsi
    je .put0_of_ovw
    lea r8d, [rax - 1]
    and eax, r8d
    jnz .put0_m2
    mov r8, [rdi]
    jmp .put0_e2
.put0_of_ovw:
    mov [r9 + r8 + 40], r10
    pop rbx
    mov eax, 1
    ret
.put0_of_ret0:
    pop rbx
    xor eax, eax
    ret

# Slow path when tombstones > 0: tracks first DELETED and triggers in-place rehash when needed.
.put_slow:
    push rbx
    push rbp
    push r12
    push r13
    push r14
    mov rbp, rdi                    # map*
    mov r10, rdx                    # value
    mov r8, [rbp]                   # ctrl*
    mov rcx, [rbp + 16]             # groups
    hm_hash_group
    movzx r14d, r11b                # tag
    pxor xmm0, xmm0
    mov eax, 0x01010101
    movd xmm4, eax
    pshufd xmm4, xmm4, 0
    shl rcx, 4                      # slots
    mov rbx, rdx                    # cur pos
    mov r12, rdx                    # start pos
    mov r13, -1                     # first_del
.ps_loop:
    movdqa xmm1, [r8 + rbx + 16]
    movdqa xmm2, xmm1
    pcmpeqb xmm2, xmm3
    pmovmskb eax, xmm2
    test eax, eax
    jz .ps_del
.ps_match:
    rep bsf r11d, eax
    add r11, rbx
    shl r11, 4
    cmp [r9 + r11 + 32], rsi
    je .ps_overwrite
    lea r11d, [rax - 1]
    and eax, r11d
    jnz .ps_match
.ps_del:
    test r13, r13
    jns .ps_empty
    movdqa xmm2, xmm1
    pcmpeqb xmm2, xmm4
    pmovmskb eax, xmm2
    test eax, eax
    jz .ps_empty
    rep bsf eax, eax
    add rax, rbx
    mov r13, rax
.ps_empty:
    pcmpeqb xmm1, xmm0
    pmovmskb eax, xmm1
    test eax, eax
    jnz .ps_found_empty
    add rbx, 16
    cmp rbx, rcx
    jb 1f
    xor ebx, ebx
1:  cmp rbx, r12
    jne .ps_loop
.ps_ret0:
    xor eax, eax
    jmp .ps_done
.ps_overwrite:
    mov [r9 + r11 + 40], r10
    mov eax, 1
    jmp .ps_done
.ps_found_empty:
    rep bsf eax, eax
    add rax, rbx
    mov rdx, [r9 + 8]               # size
    cmp rdx, [rbp + 24]             # cap
    je .ps_ret0
    test r13, r13
    js .ps_use_empty
    mov [r8 + r13 + 16], r14b
    shl r13, 4
    mov [r9 + r13 + 32], rsi
    mov [r9 + r13 + 40], r10
    inc qword ptr [r9 + 8]
    mov rdx, [r9 + 16]
    test rdx, rdx
    jle 2f
    dec rdx
    mov [r9 + 16], rdx
2:  mov eax, 1
    jmp .ps_done
.ps_use_empty:
    mov r11, [rbp + 16]             # groups
    mov rdi, rcx                    # slots = 16 * groups
    sub rdi, r11                    # 15 * groups
    sub rdi, rdx                    # 15 * groups - size
    cmp [r9 + 16], rdi
    jge .ps_rehash
    mov [r8 + rax + 16], r14b
    shl rax, 4
    mov [r9 + rax + 32], rsi
    mov [r9 + rax + 40], r10
    inc qword ptr [r9 + 8]
    mov eax, 1
    jmp .ps_done
.ps_rehash:
    push rsi
    push r10
    push r8
    push r9
    push rcx
    mov rdi, r8
    mov rsi, r9
    mov rdx, [rbp + 16]             # groups
    call .hm_rehash
    pop rcx
    pop r9
    pop r8
    pop r10
    pop rsi
    # Tombstones are now 0; probe fresh table from start_pos (r12).
    pxor xmm0, xmm0
    imul eax, r14d, 0x01010101
    movd xmm3, eax
    pshufd xmm3, xmm3, 0
    mov rbx, r12
.ps_fresh:
    movdqa xmm1, [r8 + rbx + 16]
    movdqa xmm2, xmm1
    pcmpeqb xmm2, xmm3
    pmovmskb eax, xmm2
    test eax, eax
    jz .ps_fresh_emp
.ps_fresh_match:
    rep bsf r11d, eax
    add r11, rbx
    shl r11, 4
    cmp [r9 + r11 + 32], rsi
    je .ps_overwrite
    lea r11d, [rax - 1]
    and eax, r11d
    jnz .ps_fresh_match
.ps_fresh_emp:
    pcmpeqb xmm1, xmm0
    pmovmskb eax, xmm1
    test eax, eax
    jnz .ps_fresh_ins
    add rbx, 16
    cmp rbx, rcx
    jb 3f
    xor ebx, ebx
3:  cmp rbx, r12
    jne .ps_fresh
    jmp .ps_ret0
.ps_fresh_ins:
    rep bsf eax, eax
    add rax, rbx
    mov [r8 + rax + 16], r14b
    shl rax, 4
    mov [r9 + rax + 32], rsi
    mov [r9 + rax + 40], r10
    inc qword ptr [r9 + 8]
    mov eax, 1
.ps_done:
    pop r14
    pop r13
    pop r12
    pop rbp
    pop rbx
    ret

# In-place tombstone-clearing rehash using an arena-scoped scratch buffer.
# Inputs: rdi=ctrl (buf*), rsi=kv (vec*), rdx=groups.
part .hm_rehash
.hm_rehash:
    push rbx
    push rbp
    push r12
    push r13
    push r14
    mov r12, rdi                    # ctrl*
    mov r13, rsi                    # kv*
    mov r14, rdx                    # groups
    call rt_mark
    push rax
    mov rdi, r14
    shl rdi, 8                      # groups * 16 * 16 bytes
    call rt_alloc
    mov rbx, rax                    # scratch*
    mov r10, r14
    shl r10, 4                      # slots
    xor ebp, ebp                    # live count
    xor ecx, ecx
.rh_scan:
    test byte ptr [r12 + rcx + 16], 0x80
    jz .rh_skip
    mov r8, rcx
    shl r8, 4
    mov rax, [r13 + r8 + 32]
    mov rdx, [r13 + r8 + 40]
    mov r9, rbp
    shl r9, 4
    mov [rbx + r9], rax
    mov [rbx + r9 + 8], rdx
    inc rbp
.rh_skip:
    inc rcx
    cmp rcx, r10
    jb .rh_scan
    lea rdi, [r12 + 16]
    mov rcx, r14
    shl rcx, 1                      # slots / 8 qwords
    xor eax, eax
    rep stosq
    mov qword ptr [r13 + 16], 0     # tombstones = 0
    xor r8d, r8d
    test rbp, rbp
    jz .rh_done
.rh_ins:
    mov r9, r8
    shl r9, 4
    mov rsi, [rbx + r9]
    mov rdi, [rbx + r9 + 8]
    movabs rax, HM_HASH_MUL
    imul rax, rsi
    mov r11, rax
    mul r14
    shr r11, 32
    mov eax, r11d
    shr eax, 25
    xor r11d, eax
    or r11b, 0x80
    shl rdx, 4
    mov r9, rdx
.rh_probe:
    movdqa xmm1, [r12 + rdx + 16]
    pmovmskb eax, xmm1
    xor eax, 0xffff
    jnz .rh_place
    add rdx, 16
    cmp rdx, r10
    jb 1f
    xor edx, edx
1:  cmp rdx, r9
    jne .rh_probe
    jmp .rh_next
.rh_place:
    rep bsf eax, eax
    add rax, rdx
    mov [r12 + rax + 16], r11b
    shl rax, 4
    mov [r13 + rax + 32], rsi
    mov [r13 + rax + 40], rdi
.rh_next:
    inc r8
    cmp r8, rbp
    jb .rh_ins
.rh_done:
    pop rdi
    call rt_reset
    pop r14
    pop r13
    pop r12
    pop rbp
    pop rbx
    ret
