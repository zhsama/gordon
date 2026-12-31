# RDI, RSI = half-open range, RDX = shared context, RCX = worker,
# R8 = worker limit including the caller, R9 = minimum chunk size.
# R10D = ASCII reduction operator or zero. RAX combines only the workers'
# partial results. The caller applies the original accumulator once.
.equ SYS_clone, 56
.equ SYS_futex, 202
.equ WORKER_STACK, 131072
# CLONE_VM | CLONE_FS | CLONE_FILES | CLONE_SIGHAND | CLONE_THREAD
# | CLONE_SYSVSEM | CLONE_CHILD_CLEARTID. QEMU also requires SYSVSEM.
.equ WORKER_FLAGS, 0x250f00

part rt_parallel
rt_parallel:
    mov rax, rsi
    sub rax, rdi
    jbe .parallel_empty
    push rbp
    mov rbp, rsp
    push rbx
    push r12
    push r13
    push r14
    and rsp, -16
    sub rsp, 32
    mov rbx, rcx
    mov r12, rdi
    mov r13, rsi
    mov r14, rdx
    mov qword ptr [rsp + 8], 0      # No mapping on the serial path.
    mov [rsp + 24], r10d
    xor edx, edx
    div r9
    cmp rax, r8
    cmovb r8, rax
    cmp r8, 1
    jbe .parallel_caller

    mov [rsp + 16], r8
    dec r8
    imul rsi, r8, WORKER_STACK
    xor edi, edi
    mov edx, 3                      # PROT_READ | PROT_WRITE
    mov r10d, 0x22                  # MAP_PRIVATE | MAP_ANONYMOUS
    mov r8, -1
    xor r9d, r9d
    mov eax, SYS_mmap
    syscall
    test rax, rax
    js .parallel_caller
    mov [rsp], rax
    mov [rsp + 8], rsi
    mov r8, rax                     # End of successfully started stacks.
    mov edi, WORKER_FLAGS
.parallel_spawn:
    # Dividing the remainder avoids overflow even at INT64_MAX.
    mov rax, r13
    sub rax, r12
    xor edx, edx
    div qword ptr [rsp + 16]
    lea r9, [r12 + rax]

    # Reserve the top 16 bytes for the futex and the child's result.
    # Publish the nonzero word before clone, since the child may exit first.
    lea rsi, [r8 + WORKER_STACK - 16]
    mov dword ptr [rsi], 1
    mov r10, rsi
    mov eax, SYS_clone
    syscall
    test rax, rax
    jz .parallel_child
    js .parallel_caller
    add r8, WORKER_STACK
    mov r12, r9
    dec qword ptr [rsp + 16]
    cmp qword ptr [rsp + 16], 1
    ja .parallel_spawn

.parallel_caller:
    # On failure the cursor still includes the entire unstarted suffix.
    mov rdi, r12
    mov rsi, r13
    mov rdx, r14
    mov r12, r8
    call rbx
    cmp qword ptr [rsp + 8], 0
    je .parallel_done
    mov rbx, rax                    # Preserve the partial result across syscalls.
    mov rdi, r12
    xor esi, esi                    # FUTEX_WAIT, matching the kernel's shared wake.
    mov edx, 1
    xor r10d, r10d                  # No timeout.
.parallel_join:
    cmp rdi, [rsp]
    je .parallel_unmap
    sub rdi, 16
.parallel_wait:
    # The aligned load is acquire on x86. Recheck after every wake,
    # including EINTR, EAGAIN and spurious wakeups.
    cmp dword ptr [rdi], 0
    je .parallel_combine
    mov eax, SYS_futex
    syscall
    jmp .parallel_wait
.parallel_combine:
    # The kernel clears the futex after the child stores its result.
    mov eax, [rsp + 24]
    cmp al, '+'
    jne 1f
    add rbx, [rdi + 8]
    jmp .parallel_next
1:  cmp al, '*'
    jne 2f
    imul rbx, [rdi + 8]
    jmp .parallel_next
2:  cmp al, '&'
    jne 3f
    and rbx, [rdi + 8]
    jmp .parallel_next
3:  cmp al, '|'
    jne 4f
    or rbx, [rdi + 8]
    jmp .parallel_next
4:  cmp al, '^'
    jne .parallel_next
    xor rbx, [rdi + 8]
.parallel_next:
    sub rdi, WORKER_STACK - 16
    jmp .parallel_join
.parallel_unmap:
    mov rsi, [rsp + 8]
    mov eax, SYS_munmap
    syscall
    mov rax, rbx
.parallel_done:
    lea rsp, [rbp - 32]
    pop r14
    pop r13
    pop r12
    pop rbx
    pop rbp
    ret

.parallel_child:
    mov rdi, r12
    mov rsi, r9
    mov rdx, r14
    call rbx
    mov [rsp + 8], rax
    xor edi, edi
    mov eax, SYS_exit
    syscall
    ud2

.parallel_empty:
    xor eax, eax
    cmp r10d, '*'
    sete al
    cmp r10d, '&'
    jne 1f
    dec rax
1:  ret
