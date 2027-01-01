# Repeatedly reverse [0,a[0]] until a[0] is zero. Return the number
# of reversals, or -1 without changing the array on a rejected input.
# RDI is the destination, RDX the source (possibly the same vector).
# ESI is the element width. Preserve R8..R11.
part rt_prefix_reverse
rt_prefix_reverse:
    mov rcx, [rdi]
    lea rax, [rcx - 1]
    cmp rax, 15
    ja .prefix_fallback
    cmp rcx, [rdx]
    ja .prefix_fallback
    call rt_avx2
    cmp byte ptr [r15 + 49], 1
    jne .prefix_fallback
    mov eax, 1
    shl eax, cl
    dec eax
    kmovw k1, eax
    cmp esi, 4
    je .prefix_load32
    shr eax, 8
    kmovw k2, eax
    vmovdqu64 zmm0{k1}{z}, [rdx + 8]
    vmovdqu64 zmm1{k2}{z}, [rdx + 72]
    vpbroadcastq zmm2, rcx
    vpmaxuq zmm3, zmm0, zmm1
    vpcmpuq k3, zmm3, zmm2, 5
    vpmovqb xmm0, zmm0
    vpmovqb xmm1, zmm1
    vpunpcklqdq xmm0, xmm0, xmm1
    jmp .prefix_check
.prefix_load32:
    vmovdqu32 zmm0{k1}{z}, [rdx + 8]
    vpbroadcastd zmm2, ecx
    vpcmpud k3, zmm0, zmm2, 5
    vpmovdb xmm0, zmm0
.prefix_check:
    # All lanes must be valid indices before narrowing to bytes. A
    # permutation preserves that property, including duplicate values.
    kortestw k3, k3
    jnz .prefix_reject
    vmovdqu xmm3, [rip + .indices]
    vpxor xmm4, xmm4, xmm4
    xor eax, eax
    jmp .prefix_test
.prefix_step:
    # Lane i selects k-i for i <= k and i otherwise.
    vpshufb xmm2, xmm0, xmm4
    vpsubb xmm2, xmm2, xmm3
    vpblendvb xmm2, xmm2, xmm3, xmm2
    vpshufb xmm0, xmm0, xmm2
    inc rax
.prefix_test:
    vmovd edx, xmm0
    test dl, dl
    jnz .prefix_step
    cmp esi, 4
    je .prefix_store32
    vpmovzxbq zmm1, xmm0
    vpsrldq xmm0, xmm0, 8
    vpmovzxbq zmm0, xmm0
    vmovdqu64 [rdi + 8]{k1}, zmm1
    vmovdqu64 [rdi + 72]{k2}, zmm0
    vzeroupper
    ret
.prefix_store32:
    vpmovzxbd zmm0, xmm0
    vmovdqu32 [rdi + 8]{k1}, zmm0
    vzeroupper
    ret
.prefix_reject:
    vzeroupper
.prefix_fallback:
    mov rax, -1
    ret
.indices:
    .byte 0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15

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

# RDI = vector, RSI..RDX = inclusive checked range. Return i in R11 and
# j in R10, preserving the arguments. Both strict halves shrink because
# the pivot is a member of the range. No rank stability is assumed.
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

# Only the smaller half recurses, bounding stack use even for skewed splits.
.macro sort name, partition_name, width, val, prev, ordered
part \name
\name:
    mov rax, rdx
    sub rax, rsi
    jle 9f
    cmp rax, 31
    jl 4f
    call \partition_name
    mov rax, r10
    sub rax, rsi
    mov rcx, rdx
    sub rcx, r11
    cmp rax, rcx
    jg 2f
    push rdx
    push r11
    mov rdx, r10
    call \name
    pop rsi
    pop rdx
    jmp \name
2:  push rsi
    push r10
    mov rsi, r11
    call \name
    pop rdx
    pop rsi
    jmp \name
4:  mov r8, rsi
5:  inc r8
    mov rcx, r8
    mov \val, [rdi + r8 * \width + 8]
6:  mov \prev, [rdi + rcx * \width + 8 - \width]
    cmp \prev, \val
    \ordered 7f
    mov [rdi + rcx * \width + 8], \prev
    dec rcx
    cmp rcx, rsi
    jne 6b
7:  mov [rdi + rcx * \width + 8], \val
    cmp r8, rdx
    jl 5b
9:  vzeroupper
    ret
.endm

partition rt_hoare_partition32, 4, 16, vmovdqu32, vpbroadcastd, vpcmpud, vpcompressd, eax
partition rt_hoare_partition64, 8, 8, vmovdqu64, vpbroadcastq, vpcmpq, vpcompressq, rax
sort rt_sort32, rt_hoare_partition32, 4, eax, r9d, jbe
sort rt_sort64, rt_hoare_partition64, 8, rax, r9, jle
