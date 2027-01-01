// Freestanding Linux platform layer for the shared scalar runtime.
#define _GNU_SOURCE
#define G_DIRECT
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/sysmacros.h>
#include <time.h>
#include <unistd.h>

#if defined(__i386__)
// Preserve argv before aligning the stack to 16 bytes at each call site.
#define START "mov %esp, %eax\n and $-16, %esp\n sub $8, %esp\n lea 4(%eax), %ecx\n" \
              "push %ecx\n push (%eax)\n call main\n mov %eax, (%esp)\n call exit\n"
#elif defined(__arm__) && defined(__ARM_PCS_VFP) && !defined(__thumb__) && !defined(__ARM_NEON)
#define ARG_REG "r"
#define NR_REG "r7"
#define TRAP "svc #0"
#define START "ldr r0, [sp]\n add r1, sp, #4\n bl main\n b exit\n"
#elif defined(__aarch64__)
#define ARG_REG "x"
#define NR_REG "x8"
#define TRAP "svc #0"
#define START "ldr x0, [sp]\n add x1, sp, #8\n bl main\n b exit\n"
#elif defined(__riscv) && defined(__riscv_float_abi_double)
#define ARG_REG "a"
#define NR_REG "a7"
#define TRAP "ecall"
#if __riscv_xlen == 32
#define START "lw a0, 0(sp)\n addi a1, sp, 4\n call main\n tail exit\n"
#elif __riscv_xlen == 64
#define START "ld a0, 0(sp)\n addi a1, sp, 8\n call main\n tail exit\n"
#endif
#elif defined(__loongarch_lp64) && defined(__loongarch_double_float)
#define ARG_REG "$a"
#define NR_REG "$a7"
#define TRAP "syscall 0"
#define START "ld.d $a0, $sp, 0\n addi.d $a1, $sp, 8\n bl main\n b exit\n"
// Linux may clobber the temporary registers on return from a syscall.
#define SYSCALL_CLOBBERS "memory", "$t0", "$t1", "$t2", "$t3", "$t4", "$t5", "$t6", "$t7", "$t8"
#elif defined(__powerpc64__) && defined(__LITTLE_ENDIAN__) && _CALL_ELF == 2
// Derive the shared TOC from the PC before branching to main's local entry.
#define START "bcl 20, 31, 1f\n 1: mflr 2\n addis 2, 2, (.TOC.-1b)@ha\n addi 2, 2, (.TOC.-1b)@l\n" \
              "ld 3, 0(1)\n addi 4, 1, 8\n li 0, 0\n stdu 0, -96(1)\n bl main\n nop\n b exit\n"
#elif defined(__s390x__)
// Reserve the ABI save area below argc and argv, with a null back chain.
#define START "lg %r2, 0(%r15)\n la %r3, 8(%r15)\n aghi %r15, -160\n" \
              "xc 0(8,%r15), 0(%r15)\n brasl %r14, main\n jg exit\n"
#else
#error "Unsupported direct Linux runtime target or ABI"
#endif

#ifndef SYSCALL_CLOBBERS
#define SYSCALL_CLOBBERS "memory", "cc"
#endif

// Linux places argc and argv at the initial stack pointer.
__asm__(".pushsection .text.start,\"ax\"\n"
        ".global _start\n"
        "_start:\n" START
        ".popsection\n");

typedef struct {
    struct GBlock *block;
    struct GBlock *spare;
    size_t spare_bytes;
    char **args;
    int count, error;
} GState;

_Static_assert(sizeof(GState) <= 128, "runtime state overlaps user globals");
extern GState *gd_state(void) __attribute__((const));
#define g_block (gd_state()->block)
#define g_spare (gd_state()->spare)
#define g_spare_bytes (gd_state()->spare_bytes)
#define G_HAS_SPARE 1
#define g_args (gd_state()->args)
#define g_arg_count (gd_state()->count)
#undef errno
#define errno (gd_state()->error)

static long g_syscall(long number, long a, long b, long c, long d, long e, long f) {
#ifdef __i386__
    register long r6 __asm__("ebp") = f;
    long result;
    __asm__ volatile("int $0x80" : "=a"(result)
                     : "a"(number), "b"(a), "c"(b), "d"(c), "S"(d), "D"(e), "r"(r6)
                     : SYSCALL_CLOBBERS);
#elif defined(__powerpc64__)
    register long nr __asm__("r0") = number;
    register long result __asm__("r3") = a;
    register long r4 __asm__("r4") = b;
    register long r5 __asm__("r5") = c;
    register long r6 __asm__("r6") = d;
    register long r7 __asm__("r7") = e;
    register long r8 __asm__("r8") = f;
    // sc reports positive errno in r3 with CR0.SO set. All argument registers are volatile.
    __asm__ volatile("sc\n bns 1f\n neg %0, %0\n 1:"
                     : "+r"(result), "+r"(nr), "+r"(r4), "+r"(r5), "+r"(r6), "+r"(r7), "+r"(r8)
                     : : "memory", "cr0", "r9", "r10", "r11", "r12", "ctr", "xer");
#elif defined(__s390x__)
    register long nr __asm__("r1") = number;
    register long result __asm__("r2") = a;
    register long r3 __asm__("r3") = b;
    register long r4 __asm__("r4") = c;
    register long r5 __asm__("r5") = d;
    register long r6 __asm__("r6") = e;
    register long r7 __asm__("r7") = f;
    __asm__ volatile("svc 0" : "+r"(result) : "r"(nr), "r"(r3), "r"(r4), "r"(r5), "r"(r6), "r"(r7)
                     : SYSCALL_CLOBBERS);
#else
    register long nr __asm__(NR_REG) = number;
    register long result __asm__(ARG_REG "0") = a;
    register long r1 __asm__(ARG_REG "1") = b;
    register long r2 __asm__(ARG_REG "2") = c;
    register long r3 __asm__(ARG_REG "3") = d;
    register long r4 __asm__(ARG_REG "4") = e;
    register long r5 __asm__(ARG_REG "5") = f;
    __asm__ volatile(TRAP : "+r"(result) : "r"(nr), "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r5)
                     : SYSCALL_CLOBBERS);
#endif
    if ((unsigned long)result >= -4095UL) {
        errno = (int)-result;
        return -1;
    }
    return result;
}

_Noreturn void exit(int code) {
    g_syscall(SYS_exit_group, code, 0, 0, 0, 0, 0);
    __builtin_unreachable();
}

static _Noreturn void g_fail(const char *message);

static void g_block_sigpipe(void) {
    uint64_t mask = UINT64_C(1) << (SIGPIPE - 1);
    if (g_syscall(SYS_rt_sigprocmask, SIG_BLOCK, (long)&mask, 0, sizeof mask, 0, 0))
        g_fail("write failed");
}

#if UINTPTR_MAX == UINT32_MAX
#define G_SYS_MMAP SYS_mmap2
#define G_SYS_CLOCK SYS_clock_gettime64
#define G_OPEN_FLAGS O_LARGEFILE
// Little-endian musl uses a 64-bit time_t and a padded nanosecond field.
_Static_assert(sizeof(struct timespec) == 16 && offsetof(struct timespec, tv_nsec) == 8,
               "unexpected clock_gettime64 layout");
#else
#define G_SYS_MMAP SYS_mmap
#define G_SYS_CLOCK SYS_clock_gettime
#define G_OPEN_FLAGS 0
#endif

static void *g_new_block(size_t n) {
#ifdef __s390x__
    // Linux s390x takes a pointer to all six mmap arguments in r2.
    long args[] = {0, (long)n, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0};
    long p = g_syscall(SYS_mmap, (long)args, 0, 0, 0, 0, 0);
#else
    long p = g_syscall(G_SYS_MMAP, 0, (long)n, PROT_READ | PROT_WRITE,
                       MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
#endif
    return p == -1 ? NULL : (void *)p;
}

static void *g_remap(void *base, size_t old, size_t n) {
    long p = g_syscall(SYS_mremap, (long)base, (long)old, (long)n, MREMAP_MAYMOVE, 0, 0);
    return p == -1 ? NULL : (void *)p;
}

static void g_unmap(void *base, size_t n) {
    if (g_syscall(SYS_munmap, (long)base, (long)n, 0, 0, 0, 0)) g_fail("out of memory");
}

#define g_free_block(b) g_unmap((b), (b)->size)
#define g_resize_block(b, n) g_remap((b), (b)->size, (n))

// A snapshot outlives arena resets and gd_drop receives no element width.
static void *g_new_snapshot(size_t n) {
    size_t *p = g_new_block(n + 16);
    if (!p) return NULL;
    *p = n + 16;
    return p + 2;
}

static void g_free_snapshot(void *snapshot) {
    if (!snapshot) return;
    size_t *p = (size_t *)snapshot - 2;
    g_unmap(p, *p);
}

void *memcpy(void *restrict dest, const void *restrict src, size_t n) {
    unsigned char *d = dest;
    const unsigned char *s = src;
    for (size_t i = 0; i < n; ++i) d[i] = s[i];
    return dest;
}

void *memset(void *dest, int value, size_t n) {
    unsigned char *d = dest;
    for (size_t i = 0; i < n; ++i) d[i] = (unsigned char)value;
    return dest;
}

int memcmp(const void *a, const void *b, size_t n) {
    const unsigned char *x = a, *y = b;
    for (size_t i = 0; i < n; ++i) if (x[i] != y[i]) return x[i] - y[i];
    return 0;
}

void *memchr(const void *s, int c, size_t n) {
    const unsigned char *p = s;
    for (size_t i = 0; i < n; ++i) if (p[i] == (unsigned char)c) return (void *)(p + i);
    return NULL;
}

size_t strlen(const char *s) {
    size_t n = 0;
    while (s[n]) ++n;
    return n;
}

int strcmp(const char *a, const char *b) {
    while (*a && *a == *b) { ++a; ++b; }
    return (unsigned char)*a - (unsigned char)*b;
}

char *strrchr(const char *s, int c) {
    const char *last = NULL;
    do {
        if (*s == (char)c) last = s;
    } while (*s++);
    return (char *)last;
}

// Keep fixed-size word and mark copies inline even with -ffreestanding.
#define memcpy __builtin_memcpy
#define memset __builtin_memset

#define clock_gettime(id, p) g_syscall(G_SYS_CLOCK, id, (long)(p), 0, 0, 0, 0)
#define read(fd, p, n) g_syscall(SYS_read, fd, (long)(p), (long)(n), 0, 0, 0)
#define write(fd, p, n) g_syscall(SYS_write, fd, (long)(p), (long)(n), 0, 0, 0)
#define recvmsg(fd, p, flags) g_syscall(SYS_recvmsg, fd, (long)(p), flags, 0, 0, 0)
#define getsockopt(fd, level, opt, p, n) \
    ((int)g_syscall(SYS_getsockopt, fd, level, opt, (long)(p), (long)(n), 0))
#if defined(__loongarch__) || UINTPTR_MAX == UINT32_MAX
// Convert only fields used by portable_io.h, avoiding legacy 32-bit stat layouts.
static int g_stat(int fd, const char *path, int flags, struct stat *info) {
    struct statx st;
    if (g_syscall(SYS_statx, fd, (long)path, flags | AT_NO_AUTOMOUNT, STATX_BASIC_STATS,
                  (long)&st, 0)) return -1;
    info->st_dev = makedev(st.stx_dev_major, st.stx_dev_minor);
    info->st_ino = st.stx_ino;
    info->st_mode = st.stx_mode;
    info->st_size = st.stx_size;
    return 0;
}
#define stat(path, p) g_stat(AT_FDCWD, path, 0, p)
#define fstat(fd, p) g_stat(fd, "", AT_EMPTY_PATH, p)
#else
#define stat(path, p) \
    ((int)g_syscall(SYS_newfstatat, AT_FDCWD, (long)(path), (long)(p), 0, 0, 0))
#define fstat(fd, p) g_syscall(SYS_fstat, fd, (long)(p), 0, 0, 0, 0)
#endif
#define open(path, flags, mode) \
    ((int)g_syscall(SYS_openat, AT_FDCWD, (long)(path), (flags) | G_OPEN_FLAGS, mode, 0, 0))
#define close(fd) g_syscall(SYS_close, fd, 0, 0, 0, 0, 0)
#define getpid() g_syscall(SYS_getpid, 0, 0, 0, 0, 0, 0)
#define rename(a, b) g_syscall(SYS_renameat2, AT_FDCWD, (long)(a), AT_FDCWD, (long)(b), 0, 0)
#define unlink(path) g_syscall(SYS_unlinkat, AT_FDCWD, (long)(path), 0, 0, 0, 0)

#include "llvm.c"
#include "parallel_linux.h"
#include "schedule.h"

#if UINTPTR_MAX == UINT32_MAX
G gd_div(G x, G y) { return g_div(x, y); }
G gd_rem(G x, G y) { return g_rem(x, y); }
G gd_mul_fits(G x, G y) { return g_mul_fits(x, y); }
G gd_checked_mul(G x, G y) { return g_checked_mul(x, y); }
G gd_umul_fits(G x, G y) { return g_umul_fits(x, y); }
G gd_checked_umul(G x, G y) { return g_checked_umul(x, y); }
G gd_to_i64(G x) { return g_to_i64(x); }
G gd_to_f64(G x) { return gbits((double)gi(x)); }
#endif

static _Noreturn void g_fail(const char *message) {
    // A broken stderr must not re-enter the checked printing path.
    g_write_all(2, "runtime error: ", 15);
    g_write_all(2, message, strlen(message));
    g_write_all(2, "\n", 1);
    exit(101);
}
