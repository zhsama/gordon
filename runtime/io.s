.equ SIGPIPE_BLOCKED, 40
.equ PATH_MAX, 4096
.equ SYS_recvfrom, 45
.equ SYS_getsockopt, 55
.equ ENOTSOCK, 88
.equ SOL_SOCKET, 1
.equ SO_TYPE, 3
.equ SOCK_STREAM, 1
.equ SOCK_DGRAM, 2
.equ SOCK_SEQPACKET, 5
.equ MSG_PEEK, 2
.equ MSG_TRUNC, 32
.equ BYTE_STDIN, -1
.equ PACKET_STDIN, -2

part rt_print_int
rt_print_int:
    sub rsp, 24
    mov r9, rsi
    mov r10, rdx
    lea rsi, [rsp + 23]
    call .decimal
    mov byte ptr [rsp + 23], 10
    mov rdi, r9
    lea rdx, [rcx + r10]
    call .write_all
    add rsp, 24
    test rax, rax
    js .write_fail
    ret

part .true
.true:
    .quad 4
    .ascii "true"
.false:
    .quad 5
    .ascii "false"
rt_print_bool:
    test rdi, rdi
    lea rdi, [rip + .true]
    lea rax, [rip + .false]
    cmovz rdi, rax
    jmp rt_print_str

part rt_print_arg
rt_print_arg:
    cmp rdi, [r15]
    jae rt_bounds
    push rdx
    mov rax, [r15 + 8]
    mov rdi, [rax + rdi * 8]
    mov rdx, rdi
    xor eax, eax
    mov rcx, -1
    repne scasb
    not rcx
    dec rcx
    mov rdi, rsi
    mov rsi, rdx
    mov rdx, rcx
    jmp .print_bytes

part rt_print_str
rt_print_str:
    push rdx
    mov rdx, [rdi]
    xchg rdi, rsi
    add rsi, 8
.print_bytes:
    call .write_all
    pop rcx
    test rax, rax
    js .write_fail
    test rcx, rcx
    jz 1f
    lea rsi, [rip + .lf]
    mov edx, 1
    call .write_all
    test rax, rax
    js .write_fail
1:  ret
.lf:
    .byte 10

# Return zero or a negative errno. Keep rdi intact for a following newline.
part .write_all
.write_all:
    cmp byte ptr [r15 + SIGPIPE_BLOCKED], 0
    jne .write_loop
    # Convert a closed pipe to EPIPE so the same failure path handles it.
    push rdi
    push rsi
    push rdx
    push 4096                       # 1 << (SIGPIPE - 1)
    xor edi, edi                    # SIG_BLOCK
    mov rsi, rsp
    xor edx, edx
    mov r10d, 8
    mov eax, SYS_rt_sigprocmask
    syscall
    add rsp, 8
    pop rdx
    pop rsi
    pop rdi
    test rax, rax
    js 1f
    mov byte ptr [r15 + SIGPIPE_BLOCKED], 1
.write_loop:
    xor eax, eax
    test rdx, rdx
    jz 1f
    mov eax, SYS_write
    syscall
    cmp rax, -EINTR
    je .write_loop
    test rax, rax
    js 1f
    jz 2f
    add rsi, rax
    sub rdx, rax
    jmp .write_loop
1:  ret
2:  mov rax, -1
    ret

# Linux paths need a terminator. Embedded NULs must never alias a shorter path.
part .path
.path:
    mov rcx, [rdi]
    cmp rcx, PATH_MAX
    jae .bad_path
    lea rdi, [rdi + 8]
    mov rdx, rdi
    xor eax, eax
    repne scasb
    je .bad_path
    mov rcx, rdi
    sub rcx, rdx
    mov rdi, rsi
    mov rsi, rdx
    rep movsb
    mov byte ptr [rdi], 0
    ret

.open:
    mov eax, SYS_open
    syscall
    cmp rax, -EINTR
    je .open
    test rax, rax
    ret

part rt_same_file
rt_same_file:
    push rbx
    mov rbx, rsi
    # Linux x86-64 places st_dev and st_ino first in its 144-byte struct stat.
    sub rsp, PATH_MAX + 288
    mov rsi, rsp
    call .path
    lea rsi, [rsp + PATH_MAX]
    call .stat_path
    js 1f
    mov rdi, rbx
    mov rsi, rsp
    call .path
    lea rsi, [rsp + PATH_MAX + 144]
    call .stat_path
    js 1f
    mov rax, [rsi]
    mov rcx, [rsi + 8]
    xor rax, [rsi - 144]
    xor rcx, [rsi - 136]
    or rax, rcx
    sete al
    movzx eax, al
    jmp 2f
1:  xor eax, eax
2:  add rsp, PATH_MAX + 288
    pop rbx
    ret
.stat_path:
    lea rdi, [rsp + 8]
1:  mov eax, SYS_stat
    syscall
    cmp rax, -EINTR
    je 1b
    test rax, rax
    ret

part .open_input
.open_input:
    push rdi
    sub rsp, PATH_MAX
    mov rsi, rsp
    call .path
    mov rdi, rsp
    xor esi, esi                    # O_RDONLY
    call .open
    js .input_error
    add rsp, PATH_MAX
    pop rdi
    ret
.input_error:
    mov rdi, [rsp + PATH_MAX]
    mov esi, 2
    mov edx, 1
    call rt_print_str
    jmp .read_fail

# Linux x86-64 struct stat. A failed probe gives no type or size hint.
part .input_info
.input_info:
    sub rsp, 144
    mov rsi, rsp
    mov eax, SYS_fstat
    syscall
    mov edx, [rsp + 24]
    mov rsi, [rsp + 48]
    add rsp, 144
    test rax, rax
    jns 1f
    xor edx, edx
1:  and edx, 0xf000
    ret

part rt_read_file
rt_read_file:
    call .open_input
    mov rdi, rax
    call .input_info
    # Only use a regular file's current length as a reservation hint.
    cmp edx, 0x8000
    jne .read_owned
    cmp rsi, MIN_BLOCK - HEADER - 8
    jbe .read_owned
    cmp rsi, 1073741824
    ja .read_owned
    add rsi, 8
    jmp .read_reserved

part .read_owned
.read_owned:
    mov esi, 8
.read_reserved:
    push rdi
    call .read_stream
    pop rdi
    push rax
    mov eax, SYS_close
    syscall
    test rax, rax
    js .read_fail
    pop rax
    ret

# Negative handles denote borrowed stdin. RDI stays zero and EDX returns
# the socket type, or zero for a non-socket. Probe once per input.
part .stdin_mode
.stdin_mode:
    push 4                          # socklen_t followed by the socket type
    xor edi, edi
    mov esi, SOL_SOCKET
    mov edx, SO_TYPE
    lea r10, [rsp + 4]
    mov r8, rsp
1:  mov eax, SYS_getsockopt
    syscall
    cmp rax, -EINTR
    je 1b
    pop rdx
    shr rdx, 32
    cmp rax, -ENOTSOCK
    je 2f
    test rax, rax
    js .read_fail
    cmp edx, SOCK_DGRAM
    je 3f
    cmp edx, SOCK_SEQPACKET
    je 3f
2:  mov rax, BYTE_STDIN
    ret
3:  mov rax, PACKET_STDIN
    ret

# A short receive discards the rest of a record. Linux MSG_TRUNC reports
# its full size even with a zero-length buffer. Peek before reserving space.
.packet_size:
    xor esi, esi
    xor edx, edx
    mov r10d, MSG_PEEK | MSG_TRUNC
    jmp .recv
.recv_packet:
    mov r10d, MSG_TRUNC
    call .recv
    # Another reader could have replaced the peeked record with a larger one.
    cmp rax, rdx
    ja .read_fail
    ret
.recv:
    xor edi, edi
    xor r8d, r8d
    xor r9d, r9d
1:  mov eax, SYS_recvfrom
    syscall
    cmp rax, -EINTR
    je 1b
    test rax, rax
    js .read_fail
    ret

# Separate packet materialization from byte input so the linker can omit
# the socket code when a path only needs the ordinary read fallback.
.macro input_buffer
    push rbx
    push rbp
    push r12
    mov r12, rdi
    mov rdi, rsi
    call rt_alloc
    mov rbx, rax
    xor ebp, ebp
.endm

part rt_read_stdin
rt_read_stdin:
    call .stdin_mode
    cmp eax, PACKET_STDIN
    jne .read_bytes
    mov esi, 8
    input_buffer
.read_packets:
    call .packet_size
1:  lea rsi, [rbx + rbp + 8]
    mov rdx, [r15 + LIMIT]
    sub rdx, rsi
    cmp rax, rdx
    jbe 2f
    push rax
    call .grow_input
    pop rax
    jmp 1b
2:  call .recv_packet
    test rax, rax
    jz .eof
    add rbp, rax
    jmp .read_packets

part .read_stream
.read_bytes:
    mov esi, 8
.read_stream:
    input_buffer
    # Borrow the unused tail of the current block until EOF.
.read_more:
    lea rsi, [rbx + rbp + 8]
    mov rdx, [r15 + LIMIT]
    sub rdx, rsi
    jz .more_space
    call .read_some
    jz .eof
    add rbp, rax
    jmp .read_more
.read_some:
    mov rdi, r12
    mov eax, SYS_read
    syscall
    cmp rax, -EINTR
    je .read_some
    test rax, rax
    js .read_fail
    ret
.eof:
    mov [rbx], rbp
    mov rax, rbx
    lea rsi, [rbx + rbp + 8 + 15]
    and rsi, -16
    mov [r15 + CURSOR], rsi
    pop r12
    pop rbp
    pop rbx
    ret

.more_space:
    # Only byte streams can safely probe for EOF with a one-byte read.
    push 0
    mov rsi, rsp
    mov edx, 1
    call .read_some
    jnz 1f
    pop rax
    jmp .eof
1:  call .grow_input
    pop rax
    mov [rbx + rbp + 8], al
    inc rbp
    jmp .read_more

.grow_input:
    mov rsi, [r15 + LIMIT]
    mov rdi, [r15 + BLOCK]
    lea rax, [rdi + HEADER]
    cmp rbx, rax
    je .extend
    # Move out of a shared block once. Record the entire tail as dirty.
    mov [r15 + CURSOR], rsi
    lea rdi, [rbp * 2 + 8]
    call rt_alloc
    lea rsi, [rbx + 8]
    mov rbx, rax
    lea rdi, [rax + 8]
    mov rcx, rbp
    rep movsb
    ret
.extend:
    # Only this string occupies the block. No mark or earlier reference moves.
    sub rsi, rdi
    lea rdx, [rsi * 2]
.extend_try:
    mov r10d, 1                     # MREMAP_MAYMOVE
    mov eax, SYS_mremap
    syscall
    test rax, rax
    jns .extend_ok
    cmp qword ptr [r15 + SPARE], 0
    je .oom
    push rdi
    push rsi
    push rdx
    call .drain_spare
    pop rdx
    pop rsi
    pop rdi
    jmp .extend_try
.extend_ok:
    mov [r15 + BLOCK], rax
    # A reused root can have a dirty end in the old address range.
    # The old mapping may contain input bytes, the extension is fresh.
    lea rcx, [rax + rsi]
    mov [rax + DIRTY], rcx
    add rdx, rax
    mov [rax + END_PTR], rdx
    mov [r15 + LIMIT], rdx
    lea rbx, [rax + HEADER]
    ret

part rt_write_file
rt_write_file:
    push rsi
    sub rsp, PATH_MAX
    mov rsi, rsp
    call .path
    mov rdi, rsp
    mov esi, 0x241                  # O_WRONLY | O_CREAT | O_TRUNC
    mov edx, 0666
    call .open
    js .write_fail
    add rsp, PATH_MAX
    pop rsi
    call .write_close
    js .write_fail
    ret

# rax = fd, rsi = string. A failed close can report a delayed write error.
part .write_close
.write_close:
    push rax
    mov rdi, rax
    mov rdx, [rsi]
    add rsi, 8
    call .write_all
    mov r8, rax
    pop rdi
    mov eax, SYS_close
    syscall
    or rax, r8
    ret

part rt_write_exe
rt_write_exe:
    # Replace by rename, including a currently running compiler. A fresh
    # inode applies the caller's umask even if the old output had mode 0644.
    push rbx
    push rbp
    mov rbx, rsi
    sub rsp, 2 * PATH_MAX + 48
    mov rsi, rsp
    call .path
    mov rcx, rdi
    sub rcx, rsp
1:  test rcx, rcx
    jz 2f
    cmp byte ptr [rsp + rcx - 1], '/'
    je 2f
    dec rcx
    jmp 1b
2:  mov rsi, rsp
    lea rdi, [rsp + PATH_MAX]
    rep movsb
    mov rax, 0x2d6e6f64726f672e     # ".gordon-"
    stosq
    mov rbp, rdi
    mov eax, SYS_getpid
    syscall
    mov r10, rax
    mov r9d, 32
.temp:
    mov rdi, r10
    lea rsi, [rsp + 2 * PATH_MAX + 48]
    call .decimal
    mov rdi, rbp
    rep movsb
    mov byte ptr [rdi], 0
    lea rdi, [rsp + PATH_MAX]
    mov esi, 0xc1                   # O_WRONLY | O_CREAT | O_EXCL
    mov edx, 0755
    call .open
    jns .created
    cmp rax, -EEXIST
    jne .write_fail
    inc r10
    dec r9d
    jnz .temp
    jmp .write_fail
.created:
    mov rsi, rbx
    call .write_close
    js .cleanup
    lea rdi, [rsp + PATH_MAX]
    mov rsi, rsp
    mov eax, SYS_rename
    syscall
    test rax, rax
    js .cleanup
    add rsp, 2 * PATH_MAX + 48
    pop rbp
    pop rbx
    ret
.cleanup:
    lea rdi, [rsp + PATH_MAX]
    mov eax, SYS_unlink
    syscall
    jmp .write_fail
