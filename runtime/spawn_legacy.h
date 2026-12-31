// Both ABIs use syscall 120 with child_tid after the unused ptid and tls.
__asm__(".pushsection .gd.pool,\"ax\"\n"
        ".p2align 2\n"
        ".global g_spawn\n"
        ".hidden g_spawn, g_child\n"
        ".type g_spawn, %function\n"
        "g_spawn:\n"
#if defined(__i386__)
        "push %ebx\n push %esi\n push %edi\n"
        "mov 16(%esp), %ecx\n mov 20(%esp), %edi\n"
        "xor %edx, %edx\n xor %esi, %esi\n"
        "mov $0x250f00, %ebx\n mov $120, %eax\n int $0x80\n"
        "test %eax, %eax\n jz 1f\n"
        "pop %edi\n pop %esi\n pop %ebx\n ret\n"
        // Save the record address before aligning the call site and pushing the argument.
        "1: mov %esp, %eax\n and $-16, %esp\n sub $12, %esp\n push %eax\n"
        "call g_child\n"
#elif defined(__arm__)
        "push {r4, r7}\n"
        "mov r4, r1\n mov r1, r0\n mov r2, #0\n mov r3, #0\n"
        "mov r0, #0xf00\n orr r0, r0, #0x250000\n mov r7, #120\n svc #0\n"
        "cmp r0, #0\n beq 1f\n"
        "pop {r4, r7}\n bx lr\n"
        "1: mov r0, sp\n bic sp, sp, #7\n bl g_child\n"
#else
#error "Unsupported Linux clone target"
#endif
        ".size g_spawn, .-g_spawn\n"
        ".popsection\n");
