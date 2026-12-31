# RDI = destination, RSI = cursor, RDX = exclusive end, RCX = source,
# R8 = element width. Two arrays either coincide or are disjoint. Equal
# indices are required, so aliasing is an identity copy after both guards.
part rt_copy_elements
rt_copy_elements:
    cmp rdx, [rdi]
    ja 2f
    cmp rdx, [rcx]
    ja 2f
    cmp rsi, rdx
    jae 2f
    cmp rdi, rcx
    je 1f
    mov rax, rdx
    sub rax, rsi
    imul rax, r8
    imul rsi, r8
    lea rdi, [rdi + rsi + 8]
    lea rsi, [rcx + rsi + 8]
    mov rcx, rax
    rep movsb
1:  mov rsi, rdx
2:  ret

# RDI = sequence, RSI = cursor, RDX = exclusive end, RCX = stride, R8 = value.
# Return the original cursor on any failed guard. The scalar loop then keeps
# the source's exact behavior, including a nonpositive step or signed wrap.
.macro stride_fill name, size, value, unit
part \name
\name:
    cmp rdx, [rdi]
    ja 9f
    cmp rsi, rdx
    jae 9f
    test rcx, rcx
    jle 9f
    mov rax, rdx
    sub rax, rsi
    dec rax
    xor edx, edx
    div rcx
    inc rax
    mov rdx, rax
    imul rdx, rcx
    jo 9f
    add rdx, rsi
    jo 9f
    lea rdi, [rdi + rsi * \size + 8]
    mov rsi, rdx
    cmp rcx, 1
    jne 1f
    mov rcx, rax
    mov rax, r8
    rep \unit
    ret
1:
    .if \size == 8
    shl rcx, 3
    .elseif \size == 4
    shl rcx, 2
    .endif
    mov rdx, rax
    shr rdx, 3
    jz 3f
    lea r9, [rcx + rcx * 2]
    lea r10, [rcx * 4]
2:
    .rept 2
    mov [rdi], \value
    mov [rdi + rcx], \value
    mov [rdi + rcx * 2], \value
    mov [rdi + r9], \value
    add rdi, r10
    .endr
    dec rdx
    jnz 2b
3:  and eax, 7
    jz 9f
4:  mov [rdi], \value
    add rdi, rcx
    dec eax
    jnz 4b
9:  ret
.endm

stride_fill rt_stride_bytes, 1, r8b, stosb
stride_fill rt_stride_dwords, 4, r8d, stosd
stride_fill rt_stride_words, 8, r8, stosq
