# r15+0 and r15+8 belong to argc and argv.
.equ CURSOR, 16
.equ LIMIT, 24
.equ BLOCK, 32
.equ MIN_BLOCK, 262144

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
    jz .map
    lea rcx, [rdx + HEADER]
    cmp rax, rcx
    je .replace
    seal
.map:
    push rdi
    xor edi, edi
    mov edx, 3                      # PROT_READ | PROT_WRITE
    mov r10d, 0x22                  # MAP_PRIVATE | MAP_ANONYMOUS
    mov r8, -1
    xor r9d, r9d
    mov eax, SYS_mmap
    syscall
    test rax, rax
    js .oom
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
    mov esi, MIN_BLOCK
    mov eax, SYS_munmap
    syscall
    test eax, eax
    jnz .oom
    mov [r15 + BLOCK], rax
    pop rsi
    pop rdi
    jmp .map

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
    jne .unmap
    # A zero mark reaches the root. Retain only a minimum-size mapping.
    lea rcx, [rdx + MIN_BLOCK]
    cmp rsi, rcx
    jne .unmap
    lea r8, [rdx + HEADER]
.rewind:
    mov [r15 + BLOCK], rdx
    mov [r15 + LIMIT], rsi
    mov [r15 + CURSOR], r8
3:  ret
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
    shr rcx, 3
    mov rdx, rax
    xor eax, eax
    rep stosq
    mov rax, rdx
1:  ret
