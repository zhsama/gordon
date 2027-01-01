# Split one loaded block. Equal keys consume no output space until the
# final gap fill, so a run of duplicates is retired in one partition.
.macro split src, width, compare, compress, mask
    \compare k1\mask, \src, zmm7, 1
    \compare k2\mask, \src, zmm7, 6
    kmovw eax, k1
    kmovw ecx, k2
    popcnt eax, eax
    popcnt ecx, ecx
    \compress [rdi + r10 * \width + 8]{k1}, \src
    sub r11, rcx
    add r10, rax
    \compress [rdi + r11 * \width + 8]{k2}, \src
.endm

# RDI = vector, RSI..RDX = inclusive checked range of at least 32 keys.
# Return i in R11 and j in R10, preserving the arguments.
# Both strict halves shrink because the pivot belongs to this range.
.macro partition name, width, lanes, load, broadcast, compare, compress, value
part \name
\name:
    lea rax, [rsi + rdx]
    shr rax, 1
    \broadcast zmm7, [rdi + rax * \width + 8]
    mov r10, rsi
    lea r11, [rdx + 1]
    # Keep two blocks in registers. At each step the two gaps between
    # output and unread input total at least two vectors. Read from the
    # left whenever that side has less than one full vector of slack.
    \load zmm5, [rdi + rsi * \width + 8]
    lea r8, [rsi + \lanes]
    lea r9, [r11 - \lanes]
    \load zmm6, [rdi + r9 * \width + 8]
1:  lea rax, [r8 + \lanes]
    cmp rax, r9
    ja 4f
    lea rcx, [r10 + \lanes]
    cmp r8, rcx
    jae 2f
    \load zmm0, [rdi + r8 * \width + 8]
    mov r8, rax
    jmp 3f
2:  sub r9, \lanes
    \load zmm0, [rdi + r9 * \width + 8]
3:  split zmm0, \width, \compare, \compress
    jmp 1b
4:  mov rcx, r9
    sub rcx, r8
    jz 5f
    mov eax, 1
    shl eax, cl
    dec eax
    kmovw k3, eax
    \load zmm0{k3}{z}, [rdi + r8 * \width + 8]
    split zmm0, \width, \compare, \compress, {k3}
5:  split zmm5, \width, \compare, \compress
    split zmm6, \width, \compare, \compress
    mov rcx, r10
    vmovq rax, xmm7
6:  mov [rdi + rcx * \width + 8], \value
    inc rcx
    cmp rcx, r11
    jb 6b
    dec r10
    ret
.endm

partition rt_hoare_partition32, 4, 16, vmovdqu32, vpbroadcastd, vpcmpud, vpcompressd, eax
partition rt_hoare_partition64, 8, 8, vmovdqu64, vpbroadcastq, vpcmpq, vpcompressq, rax
