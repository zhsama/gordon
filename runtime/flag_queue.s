# Only disjoint storage with monotone bit sets reaches this code. OR is
# associative, commutative and idempotent, so deferred runs may be tiled.
# An array owns its queue: [pending bytes, first pending bit, length, bits,
# (cursor, exclusive limit, stride)...]. Reads flush before observing a
# potentially pending bit. A released arena needs no cleanup.
.equ FLAG_TILE, 262144
.equ FLAG_DEFER, 131072
.equ FLAG_RECORD, 24
.equ FLAG_CAPACITY, 512 * FLAG_RECORD

part rt_flags
rt_flags:
    mov rax, ((0x7fffffffffffffff - HEADER - 4095) & -16) - 8
    cmp rdi, rax
    ja .bad_size
    push rdi
    lea rax, [rdi + 63]
    shr rax, 6
    cmp rdi, FLAG_TILE + FLAG_DEFER
    lea rdi, [rax * 8 + 16]
    jb 1f
    add rdi, FLAG_CAPACITY
1:  call rt_buf
    mov qword ptr [rax], 0
    mov qword ptr [rax + 8], -1
    add rax, 16
    pop qword ptr [rax]
    ret

.macro queue_base reg
    mov \reg, [rdi]
    add \reg, 63
    shr \reg, 6
    lea \reg, [rdi + \reg * 8 + 8]
.endm

# The caller has checked both endpoints and ruled out cursor overflow.
# Complete the first tile now so near reads do not force a whole-array pass.
part flag_enqueue
.flag_enqueue:
    cmp qword ptr [rdi - 16], FLAG_CAPACITY
    jb 1f
    call rt_flush_flags
1:  cmp qword ptr [rdi - 16], 0
    jne .save_prefix
    # Long runs admitted here touch every full page in the span. A write
    # fault up front avoids reading a shared zero page before the first OR.
    mov rax, rsi
    shr rax, 3
    lea r8, [rdx - 1]
    shr r8, 3
.touch_page:
    or byte ptr [rdi + rax + 8], 0
    add rax, 4096
    cmp rax, r8
    jbe .touch_page
.save_prefix:
    cmp rsi, FLAG_TILE
    jae 2f
    push rdx
    push rcx
    mov edx, FLAG_TILE
    call .flag_store
    pop rcx
    pop rdx
2:  # The cursor reported to the source loop belongs to the original
    # progression, even when some writes are already covered.
    mov r9, rdx
    mov rax, rdx
    sub rax, rsi
    dec rax
    xor edx, edx
    div rcx
    inc rax
    imul rax, rcx
    lea r11, [rsi + rax]
    queue_base r8

    # One constant-cost coverage check against the first queued run.
    # A zero step residue repeats one class. A half-period residue
    # alternates two classes, so at most one subprogression is new.
    cmp qword ptr [rdi - 16], 0
    je .queue_append
    cmp r9, [r8 + 8]
    ja .queue_append
    mov rax, rsi
    sub rax, [r8]
    jb .queue_append
    xor edx, edx
    div qword ptr [r8 + 16]
    mov r10, rdx
    mov rax, rcx
    xor edx, edx
    div qword ptr [r8 + 16]
    test rdx, rdx
    jnz .alternate
    test r10, r10
    jz .enqueued
    jmp .queue_append
.alternate:
    lea rax, [rdx + rdx]
    cmp rax, [r8 + 16]
    jne .queue_append
    lea rax, [r9 + rcx * 2 - 1]
    test rax, rax
    js .queue_append
    cmp r10, rdx
    je .double_step
    test r10, r10
    jnz .queue_append
    add rsi, rcx
.double_step:
    add rcx, rcx
.queue_append:
    add r8, [rdi - 16]
    mov [r8], rsi
    mov [r8 + 8], r9
    mov [r8 + 16], rcx
    add qword ptr [rdi - 16], FLAG_RECORD
    cmp rsi, [rdi - 8]
    jae .enqueued
    mov [rdi - 8], rsi
.enqueued:
    mov rsi, r11
    ret

# Preserve every integer register, including a spilled base or index in
# RAX or RCX. Callers only enter with a nonempty queue.
part rt_flush_flags
rt_flush_flags:
    .irp reg, rax, rcx, rdx, rsi, r8, r9, r10, r11, rbx, rbp, r12, r13, r14
    push \reg
    .endr
    queue_base rbx
    mov r12, [rdi - 16]
    add r12, rbx
    mov rbp, [rdi - 8]
.tile:
    # Jump over gaps between disjoint runs, including sparse high indices.
    mov r14, rbp
    or r14, FLAG_TILE - 1
    inc r14
    mov rbp, -1
    mov r13, rbx
.run:
    mov rsi, [r13]
    mov rdx, [r13 + 8]
    cmp rsi, rdx
    jae .next_run
    cmp rdx, r14
    cmova rdx, r14
    cmp rsi, rdx
    jae .deferred
    mov rcx, [r13 + 16]
    call .flag_store
    mov [r13], rsi
    cmp rsi, [r13 + 8]
    jae .next_run
.deferred:
    cmp rsi, rbp
    cmovb rbp, rsi
.next_run:
    add r13, FLAG_RECORD
    cmp r13, r12
    jb .run
    cmp rbp, -1
    jne .tile
    mov qword ptr [rdi - 16], 0
    mov [rdi - 8], rbp
    .irp reg, r14, r13, r12, rbp, rbx, r11, r10, r9, r8, rsi, rdx, rcx, rax
    pop \reg
    .endr
    ret
