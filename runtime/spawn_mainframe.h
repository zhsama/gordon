__asm__(".pushsection .gd.pool,\"ax\"\n"
        ".p2align 2\n"
        ".global g_spawn\n"
        ".hidden g_spawn\n"
        ".hidden g_child\n"
        ".type g_spawn, @function\n"
        "g_spawn:\n"
#if defined(__powerpc64__) && defined(__LITTLE_ENDIAN__) && _CALL_ELF == 2
        // ELFv2 local calls inherit r2. The child keeps that TOC across sc.
        "addis 2, 12, (.TOC.-g_spawn)@ha\n addi 2, 2, (.TOC.-g_spawn)@l\n"
        ".localentry g_spawn, .-g_spawn\n"
        // clone(flags, stack, ptid, tls, ctid)
        "mr 7, 4\n mr 4, 3\n lis 3, 0x25\n ori 3, 3, 0xf00\n"
        "li 5, 0\n li 6, 0\n li 0, 120\n sc\n"
        "bns 1f\n neg 3, 3\n 1: cmpdi 3, 0\n bnelr\n"
        "stdu 3, -96(1)\n addi 3, 1, 96\n bl g_child\n nop\n"
#elif defined(__s390x__)
        // clone(stack, flags, ptid, ctid, tls). Only the parent restores r6.
        "stg %r6, 48(%r15)\n lgr %r5, %r3\n llilf %r3, 0x250f00\n"
        "lghi %r4, 0\n lghi %r6, 0\n svc 120\n"
        "ltgr %r2, %r2\n jz 1f\n lg %r6, 48(%r15)\n br %r14\n"
        "1: lgr %r2, %r15\n aghi %r15, -160\n xc 0(8,%r15), 0(%r15)\n"
        "brasl %r14, g_child\n"
#else
#error "Unsupported Linux clone ABI"
#endif
        ".size g_spawn, .-g_spawn\n"
        ".popsection\n");
