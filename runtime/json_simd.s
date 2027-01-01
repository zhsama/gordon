# RSI is the cursor, R8 the exclusive end. R9 holds the remaining quotes
# relative to R10. Cache the quote mask only when the complete window is
# free of escapes, controls and high bytes. Nothing past R8 is readable.
.macro json_start
    push rbx
    push r12
    push rsi
    push rcx
    lea r8, [rdi + 8]
    add rsi, r8
    add r8, [rdi]
    xor r9d, r9d
    mov r12d, 32
    test eax, eax
    jnz 1f
    cmp byte ptr [r15 + 49], 0
    je 1f
    mov r12d, 64
    vpbroadcastb zmm3, [rip + .json_space]
    vpbroadcastb zmm4, [rip + .json_slash]
    vpbroadcastb zmm5, [rip + .json_double]
    jmp 2f
1:  vpbroadcastb ymm3, [rip + .json_space]
    vpbroadcastb ymm4, [rip + .json_slash]
    vpbroadcastb ymm5, [rip + .json_double]
2:
.endm

.macro json_finish
    vzeroupper
    pop rcx
    pop rsi
    pop r12
    pop rbx
    ret
.endm

.macro json_string retry
    blsr r9, r9                    # consume the opening quote, if cached
    jnz 1f
    call .json_refill
    jc \retry
1:  tzcnt rax, r9
    lea rsi, [r10 + rax + 1]
    blsr r9, r9
.endm

part .json_refill
.json_refill:
    lea r10, [rsi + 1]
.json_window:
    lea rax, [r10 + r12]
    cmp rax, r8
    ja .json_short
    cmp r12d, 64
    jne .json_narrow
    vmovdqu64 zmm0, [r10]
    vpcmpb k1, zmm0, zmm3, 1
    vpcmpeqb k2, zmm0, zmm4
    kortestq k1, k2
    jnz .json_short
    vpcmpeqb k1, zmm0, zmm5
    kmovq r9, k1
    test r9, r9
    jz .json_advance
    ret
.json_narrow:
    vmovdqu ymm0, [r10]
    vpcmpgtb ymm1, ymm3, ymm0
    vpcmpeqb ymm2, ymm0, ymm4
    vpor ymm1, ymm1, ymm2
    vpmovmskb eax, ymm1
    test eax, eax
    jnz .json_short
    vpcmpeqb ymm0, ymm0, ymm5
    vpmovmskb r9d, ymm0
    test r9d, r9d
    jz .json_advance
    ret
.json_advance:
    add r10, r12
    jmp .json_window
.json_short:
    # The portable scanner owns Unicode and escape decoding. Retry from
    # the original arguments if this string actually contains either.
    cmp r10, r8
    jae 3f
1:  movsx eax, byte ptr [r10]
    cmp eax, '"'
    je 2f
    cmp eax, 32
    jl 3f
    cmp eax, 92
    je 3f
    inc r10
    cmp r10, r8
    jb 1b
3:  stc
    ret
2:  mov r9d, 1
    clc
    ret
.json_space:  .byte 32
.json_slash:  .byte 92
.json_double: .byte 34

# Whitespace is exactly SP, HT, LF and CR. The common case consumes none.
.macro json_next
    cmp rsi, r8
    jae .jp_invalid
    movzx eax, byte ptr [rsi]
    cmp al, 32
    ja 1f
    call .jp_ws
    cmp rsi, r8
    jae .jp_invalid
1:
.endm

part rt_json_parse
rt_json_parse:
    test ecx, ecx
    jz .jp_portable
    cmp rsi, [rdi]
    jae .jp_portable
    cmp dword ptr [rdi + 4], 0
    jne .jp_portable
    call rt_avx2
    jne .jp_portable
    cmp byte ptr [r15 + 51], 0   # BMI1
    je .jp_portable
    json_start
    sub rsp, 512
    xor ebx, ebx
    xor r11d, r11d
    json_next
    jmp .jp_value
.jp_portable:
    stc
    ret

.jp_array:
    cmp ebx, 1
    jne .jp_value
    inc r11
    cmp r11, [rdx]
    ja .jp_value
    lea rcx, [rsi - 8]
    sub rcx, rdi
    mov [rdx + r11*4 + 4], ecx
.jp_value:
    cmp al, '"'
    je .jp_string
    cmp al, '{'
    je .jp_object_open
    cmp al, '['
    je .jp_array_open
    lea ecx, [rax - '0']
    cmp ecx, 9
    jbe .jp_number
    cmp al, 't'
    je .jp_true
    cmp al, 'f'
    je .jp_false
    cmp al, 'n'
    je .jp_null
    cmp al, '-'
    jne .jp_invalid
    inc rsi
    cmp rsi, r8
    jae .jp_invalid
    movzx eax, byte ptr [rsi]
    lea ecx, [rax - '0']
    cmp ecx, 9
    ja .jp_invalid
.jp_number:
    test ecx, ecx
    jz .jp_zero
    # Subtract '0' and add 127-'9'. A high bit in either word marks
    # a non-digit. Only use the whole-word test when four bytes fit.
    lea rcx, [rsi + 4]
    cmp rcx, r8
    ja .jp_integer
    mov eax, [rsi]
    lea ecx, [rax + 0x46464646]
    sub eax, 0x30303030
    or eax, ecx
    test eax, 0x80808080
    jnz .jp_integer
    add rsi, 3
.jp_integer:
    inc rsi
    cmp rsi, r8
    jae .jp_end
    movzx eax, byte ptr [rsi]
    sub eax, '0'
    cmp eax, 9
    jbe .jp_integer
    add eax, '0'
.jp_fraction:
    cmp al, '.'
    jne .jp_exponent
    call .jp_digits
    jc .jp_invalid
    cmp rsi, r8
    jae .jp_end
.jp_exponent:
    cmp al, 'e'
    je 1f
    cmp al, 'E'
    jne .jp_after_byte
1:  inc rsi
    cmp rsi, r8
    jae .jp_invalid
    movzx eax, byte ptr [rsi]
    cmp al, '+'
    je 2f
    cmp al, '-'
    je 2f
    dec rsi
2:  call .jp_digits
    jc .jp_invalid
    jmp .jp_after
.jp_zero:
    inc rsi
    cmp rsi, r8
    jae .jp_end
    movzx eax, byte ptr [rsi]
    jmp .jp_fraction

.jp_string:
    json_string .jp_retry
.jp_after:
    cmp rsi, r8
    jae .jp_end
    movzx eax, byte ptr [rsi]
.jp_after_byte:
    cmp al, 32
    jbe .jp_after_space
    test ebx, ebx
    jz .jp_invalid
    cmp al, ','
    jne .jp_close
    inc rsi
    json_next
    cmp byte ptr [rsp + rbx - 1], ']'
    je .jp_array
.jp_key:
    cmp al, '"'
    jne .jp_invalid
    cmp ebx, 1
    jne 1f
    inc r11
1:  json_string .jp_retry
    lea rcx, [rsi + 2]
    cmp rcx, r8
    ja .jp_invalid
    cmp byte ptr [rsi], ':'
    jne .jp_key_space
    movzx eax, byte ptr [rsi + 1]
    inc rsi
    cmp al, 32
    jbe .jp_value_space
    jmp .jp_value
.jp_after_space:
    call .jp_ws
    cmp rsi, r8
    jae .jp_end
    cmp al, 32
    jbe .jp_invalid
    jmp .jp_after_byte
.jp_key_space:
    movzx eax, byte ptr [rsi]
    call .jp_ws
    cmp al, ':'
    jne .jp_invalid
    inc rsi
    json_next
    jmp .jp_value
.jp_value_space:
    call .jp_ws
    cmp rsi, r8
    jae .jp_invalid
    jmp .jp_value
.jp_close:
    cmp al, [rsp + rbx - 1]
    jne .jp_invalid
    dec ebx
    inc rsi
    jmp .jp_after

.jp_array_open:
    cmp ebx, 512
    je .jp_invalid
    inc rsi
    json_next
    cmp al, ']'
    je .jp_empty
    mov byte ptr [rsp + rbx], ']'
    inc ebx
    jmp .jp_array
.jp_object_open:
    cmp ebx, 512
    je .jp_invalid
    inc rsi
    json_next
    cmp al, '}'
    je .jp_empty
    mov byte ptr [rsp + rbx], '}'
    inc ebx
    jmp .jp_key
.jp_empty:
    inc rsi
    jmp .jp_after

.jp_true:
    lea rcx, [rsi + 4]
    cmp rcx, r8
    ja .jp_invalid
    cmp dword ptr [rsi], 0x65757274
    jne .jp_invalid
    mov rsi, rcx
    jmp .jp_after
.jp_false:
    lea rcx, [rsi + 5]
    cmp rcx, r8
    ja .jp_invalid
    cmp dword ptr [rsi + 1], 0x65736c61
    jne .jp_invalid
    mov rsi, rcx
    jmp .jp_after
.jp_null:
    lea rcx, [rsi + 4]
    cmp rcx, r8
    ja .jp_invalid
    cmp dword ptr [rsi], 0x6c6c756e
    jne .jp_invalid
    mov rsi, rcx
    jmp .jp_after

.jp_end:
    test ebx, ebx
    jnz .jp_invalid
    mov rax, r11
    jmp .jp_done
.jp_invalid:
    mov rax, -1
.jp_done:
    add rsp, 512
    clc
    json_finish
.jp_retry:
    add rsp, 512
    stc
    json_finish

.jp_ws:
    lea rcx, [rsi + 32]
    cmp rcx, r8
    ja .jp_ws_byte
    cmp byte ptr [rsi + 1], 32
    ja .jp_ws_byte
    vmovdqu ymm0, [rsi]
    vpcmpeqb ymm1, ymm0, ymm3
    vpbroadcastb ymm2, [rip + .jp_tab]
    vpcmpeqb ymm2, ymm0, ymm2
    vpor ymm1, ymm1, ymm2
    vpbroadcastb ymm2, [rip + .jp_lf]
    vpcmpeqb ymm2, ymm0, ymm2
    vpor ymm1, ymm1, ymm2
    vpbroadcastb ymm2, [rip + .jp_cr]
    vpcmpeqb ymm2, ymm0, ymm2
    vpor ymm1, ymm1, ymm2
    vpmovmskb ecx, ymm1
    not ecx
    tzcnt ecx, ecx
    add rsi, rcx
    cmp rsi, r8
    jae 2f
    movzx eax, byte ptr [rsi]
    cmp ecx, 32
    je .jp_ws
    ret
.jp_tab: .byte 9
.jp_lf:  .byte 10
.jp_cr:  .byte 13
.jp_ws_byte:
    cmp al, 32
    je 1f
    cmp al, 9
    je 1f
    cmp al, 10
    je 1f
    cmp al, 13
    jne 2f
1:  inc rsi
    cmp rsi, r8
    jae 2f
    movzx eax, byte ptr [rsi]
    cmp al, 32
    jbe .jp_ws
2:  ret

.jp_digits:
    inc rsi
    cmp rsi, r8
    jae 2f
    movzx eax, byte ptr [rsi]
    sub eax, '0'
    cmp eax, 9
    ja 2f
1:  inc rsi
    cmp rsi, r8
    jae 3f
    movzx eax, byte ptr [rsi]
    sub eax, '0'
    cmp eax, 9
    jbe 1b
    add eax, '0'
3:  clc
    ret
2:  stc
    ret

# Look up an arbitrary key on a validated object. Use the portable walker
# for escapes, nested members and spaced delimiters. The raw input and
# offset can also be supplied by a caller, so check bounds on every load.
part rt_json_at_get_i64
rt_json_at_get_i64:
    cmp dword ptr [rdi + 4], 0
    jne .jg_portable
    cmp rsi, [rdi]
    jae .jg_portable
    call rt_avx2
    jne .jg_portable
    cmp byte ptr [r15 + 51], 0
    je .jg_portable
    json_start
    mov rbx, [rdx]
    cmp byte ptr [rsi], '{'
    jne .jg_missing
.jg_next:
    inc rsi
    cmp rsi, r8
    jae .jg_retry
    cmp byte ptr [rsi], '"'
    jne .jg_retry
    lea r11, [rsi + 1]
    json_string .jg_retry
    lea rax, [r11 + rbx + 1]
    cmp rsi, r8
    jae .jg_retry
    cmp byte ptr [rsi], ':'
    jne .jg_retry
    cmp rsi, rax
    jne .jg_skip
    lea rax, [rbx - 4]
    cmp rax, 4
    ja .jg_compare
    mov eax, [r11]
    cmp eax, [rdx + 8]
    jne .jg_skip
    mov eax, [r11 + rbx - 4]
    cmp eax, [rdx + rbx + 4]
    je .jg_int
.jg_skip:
    inc rsi
    cmp rsi, r8
    jae .jg_retry
    movzx eax, byte ptr [rsi]
    cmp al, '"'
    je .jg_string
    cmp al, '{'
    je .jg_retry
    cmp al, '['
    je .jg_retry
    cmp al, 32
    jbe .jg_retry
1:  inc rsi
    cmp rsi, r8
    jae .jg_retry
    movzx eax, byte ptr [rsi]
    cmp al, ','
    je .jg_next
    cmp al, '}'
    jne 1b
    jmp .jg_missing
.jg_string:
    json_string .jg_retry
    cmp rsi, r8
    jae .jg_retry
    cmp byte ptr [rsi], ','
    je .jg_next
    jmp .jg_retry
.jg_compare:
    xor ecx, ecx
1:  cmp rcx, rbx
    je .jg_int
    mov al, [r11 + rcx]
    cmp al, [rdx + rcx + 8]
    jne .jg_skip
    inc rcx
    jmp 1b
.jg_int:
    inc rsi
    cmp rsi, r8
    jae .jg_retry
    xor r11d, r11d
    cmp byte ptr [rsi], '-'
    jne 1f
    inc rsi
    inc r11d
    cmp rsi, r8
    jae .jg_retry
1:  xor eax, eax
    movzx ecx, byte ptr [rsi]
    sub ecx, '0'
    cmp ecx, 9
    ja .jg_retry
    test ecx, ecx
    jnz 2f
    inc rsi
    cmp rsi, r8
    jae .jg_retry
    movzx ecx, byte ptr [rsi]
    sub ecx, '0'
    cmp ecx, 9
    jbe .jg_retry
    jmp 4f
2:  imul rax, rax, 10
    jo .jg_missing
    sub rax, rcx
    jo .jg_missing
    inc rsi
    cmp rsi, r8
    jae .jg_retry
    movzx ecx, byte ptr [rsi]
    sub ecx, '0'
    cmp ecx, 9
    jbe 2b
4:  cmp ecx, ',' - '0'
    je 3f
    cmp ecx, '}' - '0'
    jne .jg_retry
3:  test r11d, r11d
    jnz .jg_done
    neg rax
    jno .jg_done
.jg_missing:
    mov rax, [rsp]
.jg_done:
    clc
    json_finish
.jg_retry:
    stc
    json_finish
.jg_portable:
    stc
    ret
