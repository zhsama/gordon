# Keep the entry value separate from the arena. A callee can return
# normally after making allocations whose lifetimes outlast the snapshot.
part rt_snapshot
rt_snapshot:
    imul rsi, [rdi]
    add rsi, 8
    push rdi
    push rsi
.snap_try:
    xor edi, edi
    mov edx, 3
    mov r10d, 0x22
    mov r8, -1
    xor r9d, r9d
    mov eax, SYS_mmap
    syscall
    test rax, rax
    jns .snap_ok
    cmp qword ptr [r15 + SPARE], 0
    je .oom
    call .drain_spare
    mov rsi, [rsp]
    jmp .snap_try
.snap_ok:
    pop rcx
    pop rsi
    mov rdi, rax
    rep movsb
    ret

rt_release_snapshot:
    imul rsi, [rdi]
    add rsi, 8
    mov eax, SYS_munmap
    syscall
    test rax, rax
    jnz .oom
    ret
