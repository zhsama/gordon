# [mark, owned fd or stdin mode, running total, capacity, chunk length, bytes]
# Ordinary strings and final length headers are 16-byte aligned. Active
# chunks have aligned payloads, so bit 3 of their length pointer is set.
.equ CHUNK_SIZE, 65536
.equ SYS_fcntl, 72
.equ F_GETFL, 3
.equ O_DIRECT, 0x4000

part rt_stream_file
rt_stream_file:
    call .open_input
    mov rdi, rax
    call .streamable
    jnc .read_owned
    jmp .stream_bytes

part .streamable
.streamable:
    # Only use the size to choose buffering. Both paths read through EOF.
    call .input_info
    cmp edx, 0x1000                 # S_IFIFO
    je 1f
    cmp edx, 0x8000                 # S_IFREG
    jne 2f
    cmp rsi, CHUNK_SIZE
    jle 2f
1:  stc
    ret
2:  clc
    ret

part rt_stream_stdin
rt_stream_stdin:
    call .stdin_mode
    cmp eax, PACKET_STDIN
    je .packet_start
    cmp edx, SOCK_STREAM
    je .borrow
    call .streamable
    jnc .read_bytes
    # A chunk and an ordinary string can differ in O_DIRECT alignment.
    # Use the original read if flags are unknown or direct I/O is active.
    mov eax, SYS_fcntl
    mov esi, F_GETFL
    syscall
    test eax, eax
    js .read_bytes
    test eax, O_DIRECT
    jnz .read_bytes
.borrow:
    mov rdi, BYTE_STDIN
    jmp .stream_bytes
.packet_start:
    mov rdi, rax
    call .stream_alloc
    jmp .packet_chunk

rt_stream_next:
    test dil, 8
    jz .complete
    cmp qword ptr [rdi - 24], PACKET_STDIN
    jne .read_chunk
.packet_chunk:
    push rbx
    mov rbx, rdi
    call .packet_size
    mov rdx, [rbx - 8]
    cmp rax, rdx
    jbe 1f
    # Geometric growth bounds storage by the largest packet. Keep the
    # payload aligned when relocating the four-word stream header.
    add rdx, rdx
    cmp rdx, rax
    cmovb rdx, rax
    mov [rbx - 8], rdx
    lea rdi, [rdx + 48]
    call rt_alloc
    lea rsi, [rbx - 32]
    lea rdi, [rax + 8]
    mov ecx, 4
    rep movsq
    mov rbx, rdi
1:  lea rsi, [rbx + 8]
    mov rdx, [rbx - 8]
    call .recv_packet
    mov r8, rbx
    pop rbx
    jmp .chunk_ready

part rt_stream_read
.stream_alloc:
    push rdi
    call rt_mark
    push rax
    mov edi, CHUNK_SIZE + 40 + 63
    call rt_alloc
    add rax, 40 + 63
    and rax, -64
    lea rdi, [rax - 8]
    pop qword ptr [rdi - 32]
    pop qword ptr [rdi - 24]
    mov qword ptr [rdi - 16], 0
    mov qword ptr [rdi - 8], CHUNK_SIZE
    ret

# Opening returns a readable first chunk, including an empty string at EOF.
# Refills return a chunk with ZF clear or the final length with ZF set.
.stream_bytes:
    call .stream_alloc
    jmp .read_chunk
rt_stream_read:
    test dil, 8
    jz .complete
.read_chunk:
    mov r8, rdi
    mov rdi, [r8 - 24]
    xor eax, eax
    test rdi, rdi
    cmovs rdi, rax
    lea rsi, [r8 + 8]
    mov edx, CHUNK_SIZE
1:  mov eax, SYS_read
    syscall
    cmp rax, -EINTR
    je 1b
.chunk_ready:
    test rax, rax
    js .read_fail
    jz .stream_end
    mov [r8], rax
    add [r8 - 16], rax              # A positive total leaves ZF clear
    jo .bad_size
    mov rax, r8
    ret

.stream_end:
    push qword ptr [r8 - 16]
    push qword ptr [r8 - 32]
    mov rdi, [r8 - 24]
    test rdi, rdi
    js 1f
    mov eax, SYS_close
    syscall
    test rax, rax
    js .read_fail
1:  pop rdi
    call rt_reset
    mov edi, 8
    call rt_alloc
    pop qword ptr [rax]
    xor edx, edx
    ret
.complete:
    mov rax, rdi
    ret
