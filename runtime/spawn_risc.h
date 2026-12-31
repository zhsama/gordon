// The kernel installs the aligned stack pointer only in the child. Passing
// it straight to g_child leaves the worker descriptor above the stack intact.
__asm__(".pushsection .gd.pool,\"ax\"\n"
        ".p2align 2\n"
        ".global g_spawn\n"
        ".hidden g_spawn\n"
        ".hidden g_child\n"
        ".type g_spawn, %function\n"
        "g_spawn:\n"
#if defined(__aarch64__)
        "mov x4, x1\n mov x1, x0\n"
        "mov x2, xzr\n mov x3, xzr\n"
        "mov w0, #0x0f00\n movk w0, #0x25, lsl #16\n"
        "mov x8, #220\n svc #0\n"
        "cbz x0, 1f\n ret\n"
        "1: mov x0, sp\n bl g_child\n"
#elif defined(__riscv)
        "mv a4, a1\n mv a1, a0\n"
        "li a2, 0\n li a3, 0\n"
        "li a0, 0x250f00\n li a7, 220\n ecall\n"
        "beqz a0, 1f\n ret\n"
        "1: mv a0, sp\n call g_child\n"
#elif defined(__loongarch_lp64)
        // LoongArch takes child_tid before tls, unlike AArch64 and RISC-V.
        "move $a3, $a1\n move $a1, $a0\n"
        "move $a2, $zero\n move $a4, $zero\n"
        "li.w $a0, 0x250f00\n ori $a7, $zero, 220\n syscall 0\n"
        "beqz $a0, 1f\n jirl $zero, $ra, 0\n"
        "1: move $a0, $sp\n bl g_child\n"
#else
#error "Unsupported Linux clone target"
#endif
        ".size g_spawn, .-g_spawn\n"
        ".popsection\n");
