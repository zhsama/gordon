// Freestanding Wasm32 command and library templates.
#define _POSIX_C_SOURCE 200809L
#define G_DIRECT
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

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

// Keep the fixed-size bit casts and mark transfers inline in freestanding mode.
#define memcpy __builtin_memcpy
#define memset __builtin_memset

static _Noreturn void g_fail(const char *message);
static struct GBlock *g_block;
static struct GBlock *g_new_block(size_t n);
static struct GBlock *g_resize_block(struct GBlock *b, size_t n);
static void *g_reserve(size_t n);
static void g_release(void *p);
#define g_free_block g_release
#define g_new_snapshot g_reserve
#define g_free_snapshot g_release

#include "wasm_io.h"

// The library linker discards all unexported command wrappers and WASI
// imports. Panic is the only shared operation that normally uses I/O.
#ifdef G_WASM_LIBRARY
#define gd_panic g_command_panic
#endif

// Only the pointer-based mark wrappers differ from the LLVM ABI.
#define gd_mark g_indirect_mark
#define gd_reset g_indirect_reset
#include "llvm.c"
#undef gd_mark
#undef gd_reset
#undef gd_panic

#include "wasm_alloc.h"

_Static_assert(sizeof(GMark) == sizeof(G), "Wasm32 arena marks must fit one word");

G gd_mark(void) {
    GMark mark = g_mark();
    G word;
    memcpy(&word, &mark, sizeof word);
    return word;
}

void gd_reset(G word) {
    GMark mark;
    memcpy(&mark, &word, sizeof mark);
    g_reset(mark);
}

G gd_temp(G slots) {
    if (slots > g_max_alloc / sizeof(G)) g_fail("invalid allocation size");
    void *p = g_new_snapshot((size_t)slots * sizeof(G));
    if (!p) g_fail("out of memory");
    return (G)(uintptr_t)p;
}

#ifdef G_WASM_LIBRARY
// The host reads this pointer after the trap. All diagnostics are literals.
static const char *volatile g_last_error;

G gd_error(void) {
    return (G)(uintptr_t)g_last_error;
}

static _Noreturn void g_fail(const char *message) {
    g_last_error = message;
    __builtin_trap();
}

_Noreturn G gd_panic(G s) {
    (void)s;
    g_fail("panic");
}
#else
static _Noreturn void g_fail(const char *message) {
    // Do not recurse through checked printing if stderr itself failed.
    g_write_all(2, "runtime error: ", 15);
    g_write_all(2, message, strlen(message));
    g_write_all(2, "\n", 1);
    exit(101);
}
#endif

// The backend replaces this body in the linked module. Keep the call and result.
__attribute__((noinline)) G gd_entry(void) {
    static volatile G result;
    return result;
}

#ifndef G_WASM_LIBRARY
void _start(void) {
    size_t count, bytes;
    if (__wasi_args_sizes_get(&count, &bytes)) g_fail("invalid argument");
    // Keep argv outside the arena so the first input can grow in place.
    G table = ((G)count + 1) * sizeof(char *);
    if (table + bytes > g_max_alloc) g_fail("invalid allocation size");
    char **args = g_reserve((size_t)table + bytes);
    if (!args) g_fail("out of memory");
    if (__wasi_args_get((uint8_t **)args, (uint8_t *)args + table)) g_fail("invalid argument");
    args[count] = NULL;
    int code = main((int)count, args);
    g_release(args);
    exit(code);
}
#endif
