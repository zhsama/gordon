# Match the IntHeap layout and the writable-field alias check in Gordon.
# RDI = data, RDX = state, RCX = size, R8 = run length (-1 while batching).
.macro heap_open
    mov rdx, [rdi + 8]
    mov rdi, [rdi]
    cmp rdi, rdx
    je rt_require
    cmp qword ptr [rdx], 2
    jne rt_require
    mov rcx, [rdx + 8]
    mov r8, [rdx + 16]
    cmp rcx, [rdi]
    ja rt_require
    cmp r8, -1
    jl rt_require
    cmp r8, rcx
    jg rt_require
.endm

part rt_int_heap_push
rt_int_heap_push:
    heap_open
    xor eax, eax
    cmp rcx, [rdi]
    je 3f
    inc qword ptr [rdx + 8]
    test r8, r8
    jns .heap_up
    test rcx, rcx
    jz 2f
    cmp rsi, [rdi + 8]
    jle 2f
    mov rax, [rdi + 8]
    mov [rdi + 8], rsi
    mov rsi, rax
2:  mov [rdi + rcx*8 + 8], rsi
    mov eax, 1
3:  ret
.heap_up:
    sub rcx, r8
1:  test rcx, rcx
    jz 2b
    lea rax, [rcx - 1]
    shr rax, 1
    mov rdx, [rdi + rax*8 + 8]
    cmp rdx, rsi
    jge 2b
    mov [rdi + rcx*8 + 8], rdx
    mov rcx, rax
    jmp 1b

part rt_int_heap_pop
rt_int_heap_pop:
    heap_open
    test rcx, rcx
    jz rt_require
    dec qword ptr [rdx + 8]
    test r8, r8
    js .heap_batch
    jz .heap_root
    mov r9, [rdi]
    sub r9, r8
    mov rax, [rdi + r9*8 + 8]
    cmp rcx, r8
    je 1f
    cmp rax, [rdi + 8]
    jl .heap_root
1:  dec qword ptr [rdx + 16]
    cmp rcx, 1
    je .heap_empty
    ret

.heap_root:
    mov rax, [rdi + 8]
    cmp rcx, 1
    je .heap_empty
    sub rcx, r8
    dec rcx
    jz 4f
    mov rsi, [rdi + rcx*8 + 8]
    xor edx, edx
1:  lea r8, [rdx*2 + 1]
    cmp r8, rcx
    jae 3f
    mov r9, [rdi + r8*8 + 8]
    lea r10, [r8 + 1]
    cmp r10, rcx
    jae 2f
    mov r11, [rdi + r10*8 + 8]
    cmp r11, r9
    cmovg r9, r11
    cmovg r8, r10
2:  cmp rsi, r9
    jge 3f
    mov [rdi + rdx*8 + 8], r9
    mov rdx, r8
    jmp 1b
3:  mov [rdi + rdx*8 + 8], rsi
4:  ret

.heap_empty:
    mov qword ptr [rdx + 16], -1
    ret

.heap_batch:
    mov rax, [rdi + 8]
    cmp rcx, 1
    je .heap_empty
    lea rsi, [rcx - 1]
    mov [rdx + 16], rsi
    push rax
    push rdi
    push rcx
    mov rsi, rcx
    call .sort_prefix
    pop rcx
    pop rdi
    mov rsi, [rdi]
    lea rsi, [rdi + rsi*8]
    add rdi, 8
1:  cmp rdi, rsi
    jae 2f
    mov rax, [rdi]
    mov rdx, [rsi]
    mov [rsi], rax
    mov [rdi], rdx
    add rdi, 8
    sub rsi, 8
    dec rcx
    jne 1b
2:  pop rax
    ret
