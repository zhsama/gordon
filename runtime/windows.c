// Freestanding Win64 console startup for the shared scalar runtime.
#define G_DIRECT
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <io.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

// gd_entry is a leaf tail jump. Before the compiler binds it, the template
// returns zero. Stack probes must leave SP, the size and all arguments intact.
#if defined(__x86_64__)
__asm__(".text\n"
        ".globl gd_entry\n"
        "gd_entry:\n"
        ".byte 0xe9\n .long 0\n"
        "xor %eax, %eax\n ret\n"
        ".globl ___chkstk_ms\n"
        "___chkstk_ms:\n"
        "lea 8(%rsp), %r10\n"
        "mov %r10, %r11\n"
        "sub %rax, %r11\n"
        "1: sub $4096, %r10\n"
        "cmp %r11, %r10\n"
        "cmovb %r11, %r10\n"
        "testb %al, (%r10)\n"
        "cmp %r11, %r10\n"
        "ja 1b\n ret\n");
#elif defined(__aarch64__)
// Windows ARM64 passes the allocation size in 16-byte units in x15.
__asm__(".text\n"
        ".globl gd_entry\n"
        "gd_entry:\n"
        "b 1f\n"
        "1: mov x0, xzr\n ret\n"
        ".globl __chkstk\n"
        "__chkstk:\n"
        "mov x16, sp\n"
        "sub x17, x16, x15, lsl #4\n"
        "1: sub x16, x16, #4096\n"
        "cmp x16, x17\n"
        "csel x16, x16, x17, hi\n"
        "ldr xzr, [x16]\n"
        "b.hi 1b\n ret\n");
#else
#error "The Windows runtime requires x86-64 or ARM64"
#endif

static struct GBlock *g_block;
static int g_arg_count;
static wchar_t **g_args;
static _Noreturn void g_fail(const char *message);
static int g_temp_name(wchar_t *dest, size_t cap, const wchar_t *format, unsigned long id);

#define g_new_block(n) HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, (n))
#define g_resize_block(p, n) HeapReAlloc(GetProcessHeap(), 0, (p), (n))
#define g_free_block(p) HeapFree(GetProcessHeap(), 0, (p))
#define g_new_snapshot(n) HeapAlloc(GetProcessHeap(), 0, (n))
#define g_free_snapshot(p) g_free_block(p)
#define calloc(n, size) g_new_block((n) * (size))
#define free(p) g_free_block(p)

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

void *memmove(void *dest, const void *src, size_t n) {
    unsigned char *d = dest;
    const unsigned char *s = src;
    if ((uintptr_t)d < (uintptr_t)s) {
        for (size_t i = 0; i < n; ++i) d[i] = s[i];
    } else {
        while (n) { --n; d[n] = s[n]; }
    }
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

wchar_t *wcsrchr(const wchar_t *s, wchar_t c) {
    const wchar_t *last = NULL;
    do {
        if (*s == c) last = s;
    } while (*s++);
    return (wchar_t *)last;
}

int wcsncmp(const wchar_t *s, const wchar_t *t, size_t n) {
    for (size_t i = 0; i < n; ++i) {
        if (s[i] != t[i]) return s[i] - t[i];
        if (!s[i]) break;
    }
    return 0;
}

// Keep fixed-size word copies inline. All standard streams already use
// binary Win32 handles, so there is no CRT descriptor mode to change.
#define memcpy __builtin_memcpy
#define memset __builtin_memset
#define wmemcpy(d, s, n) __builtin_memcpy((d), (s), (n) * sizeof(wchar_t))
#define wcslen(s) lstrlenW(s)
#define _wcsicmp(s, t) (CompareStringOrdinal((s), -1, (t), -1, TRUE) - CSTR_EQUAL)
#define swprintf g_temp_name
#define _setmode(fd, mode) ((void)0)
#define exit(code) ExitProcess(code)
#define abort() ExitProcess(101)
#define main g_main
#include "llvm.c"
#include "schedule.h"

// Keep a real base relocation even when every instruction is PC-relative.
__attribute__((used)) static G (*const g_entry_address)(void) = gd_entry;

// portable_io.h needs just a literal prefix followed by one %lu.
static int g_temp_name(wchar_t *dest, size_t cap, const wchar_t *format, unsigned long id) {
    char digits[20];
    char *end = digits + sizeof digits;
    char *p = g_decimal(end, id);
    size_t n = 0;
    while (n < cap && format[n] && format[n] != '%') {
        dest[n] = format[n];
        ++n;
    }
    if (cap - n <= (size_t)(end - p) || wcsncmp(format + n, L"%lu", 4)) return -1;
    while (p != end) dest[n++] = *p++;
    dest[n] = 0;
    return (int)n;
}

static _Noreturn void g_fail(const char *message) {
    // Do not re-enter the checked printing path on a broken stderr.
    HANDLE file = GetStdHandle(STD_ERROR_HANDLE);
    g_write_all(file, "runtime error: ", 15);
    g_write_all(file, message, lstrlenA(message));
    g_write_all(file, "\n", 1);
    ExitProcess(101);
}

_Noreturn void g_start(void) {
    ExitProcess(g_main(0, NULL));
}
