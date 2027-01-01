part rt_arg
rt_arg:
    cmp rdi, [r15]
    jae rt_bounds
    mov rax, [r15 + 8]
    mov rsi, [rax + rdi * 8]
    mov rdi, rsi
    xor eax, eax
    mov rcx, -1
    repne scasb
    not rcx
    dec rcx
    jmp .copy

part rt_text
rt_text:
    mov rdx, rsi
    xor esi, esi
rt_slice:
    cmp rdx, [rdi]
    ja rt_bounds
    sub rdx, rsi
    jb rt_bounds
    lea rsi, [rdi + rsi + 8]
    mov rcx, rdx
.copy:
    push rsi
    push rcx
    lea rdi, [rcx + 8]
    call rt_alloc
    pop rcx
    pop rsi
    mov [rax], rcx
    lea rdi, [rax + 8]
    rep movsb
    ret

part rt_concat
rt_concat:
    mov rcx, [rdi]
    add rcx, [rsi]
    jo .bad_size
    push rsi
    push rdi
    push rcx
    lea rdi, [rcx + 8]
    call rt_alloc
    pop qword ptr [rax]
    lea rdi, [rax + 8]
    pop rsi
    mov rcx, [rsi]
    add rsi, 8
    rep movsb
    pop rsi
    mov rcx, [rsi]
    add rsi, 8
    rep movsb
    ret

part rt_eq
rt_eq:
    xor eax, eax
    cmp rdi, rsi
    je 2f
    mov rcx, [rdi]
    cmp rcx, [rsi]
    jne 1f
    lea rdi, [rdi + 8]
    lea rsi, [rsi + 8]
    repe cmpsb
2:  sete al
1:  ret

part rt_parse_int
rt_parse_int:
    mov rcx, [rdi]
    add rdi, 8
    test rcx, rcx
    jz .bad_int
    xor eax, eax
    cmp byte ptr [rdi], '-'
    sete sil
    jne 1f
    inc rdi
    dec rcx
    jz .bad_int
    # Accumulate a negative value so that INT64_MIN is representable.
1:  movzx edx, byte ptr [rdi]
    sub edx, '0'
    cmp edx, 9
    ja .bad_int
    imul rax, rax, 10
    jo .bad_int
    sub rax, rdx
    jo .bad_int
    inc rdi
    dec rcx
    jnz 1b
    test sil, sil
    jnz 2f
    neg rax
    jo .bad_int
2:  ret

part rt_str_int
rt_str_int:
    sub rsp, 24
    lea rsi, [rsp + 24]
    call .decimal
    call .copy
    add rsp, 24
    ret

# Write backwards from rsi. Return start in rsi and length in rcx.
part .decimal
.decimal:
    mov rcx, rsi
    mov rax, rdi
    test rax, rax
    jns 1f
    neg rax
1:  mov r8d, 10
2:  xor edx, edx
    div r8
    add dl, '0'
    dec rsi
    mov [rsi], dl
    test rax, rax
    jnz 2b
    test rdi, rdi
    jns 3f
    dec rsi
    mov byte ptr [rsi], '-'
3:  sub rcx, rsi
    ret
