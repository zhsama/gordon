#if !defined(_WIN32) && !defined(_POSIX_C_SOURCE)
#define _POSIX_C_SOURCE 200809L
#endif
#include <stdint.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <limits.h>
#include <math.h>
#include <inttypes.h>
#include <stddef.h>
#include <float.h>

#if defined(__i386__)
#ifndef __SSE2_MATH__
#error "Gordon requires SSE2 math on 32-bit x86"
#endif
// i386 normally gives 64-bit fields only four-byte alignment.
typedef uint64_t G __attribute__((aligned(8)));
#else
typedef uint64_t G;
#endif

#if (defined(__wasm32__) && defined(__wasip1__)) || \
    (defined(__linux__) && (defined(__i386__) || defined(__arm__) || \
                           (defined(__riscv) && __riscv_xlen == 32)))
_Static_assert(CHAR_BIT == 8 && sizeof(uintptr_t) == 4 && sizeof(size_t) == 4,
               "Gordon requires 32-bit pointers and 8-bit bytes");
#else
_Static_assert(CHAR_BIT == 8 && sizeof(uintptr_t) == 8 && sizeof(size_t) == 8,
               "Gordon requires a 64-bit target with 8-bit bytes");
#endif
_Static_assert(sizeof(double) == 8 && FLT_RADIX == 2 && DBL_MANT_DIG == 53 &&
               DBL_MIN_EXP == -1021 && DBL_MAX_EXP == 1024 && FLT_EVAL_METHOD == 0,
               "Gordon requires IEEE binary64 without excess precision");

#ifndef G_DIRECT
static _Noreturn void g_fail(const char *message) {
    fprintf(stderr, "runtime error: %s\n", message);
    exit(101);
}
#endif

static inline int64_t gi(G x) {
    int64_t i;
    memcpy(&i, &x, sizeof i);
    return i;
}

static inline double gf(G x) {
    double f;
    memcpy(&f, &x, sizeof f);
    return f;
}

static inline G gbits(double f) {
    G x;
    memcpy(&x, &f, sizeof x);
    return x;
}

static inline G gfloat(double f) {
#if defined(__GNUC__) || defined(__clang__)
    return __builtin_isnan(f) ? UINT64_C(0x7ff8000000000000) : gbits(f);
#else
    return isnan(f) ? UINT64_C(0x7ff8000000000000) : gbits(f);
#endif
}

static inline G g_to_i64(G x) {
    double f = gf(x);
    if (!(f >= -0x1p63 && f < 0x1p63)) g_fail("f64 cannot be represented as i64");
    return (G)(int64_t)f;
}

static inline G g_div(G x, G y) {
    if (!y) g_fail("division by zero");
    if (y == UINT64_MAX) return -x;
    return (G)(gi(x) / gi(y));
}

static inline G g_rem(G x, G y) {
    if (!y) g_fail("division by zero");
    if (y == UINT64_MAX) return 0;
    return (G)(gi(x) % gi(y));
}

static inline G g_sar(G x, G n) {
#if defined(__GNUC__) || defined(__clang__)
    return (G)(gi(x) >> (n & 63));
#else
    // Right shift of a negative signed integer is implementation-defined in C11.
    n &= 63;
    return gi(x) < 0 ? ~(~x >> n) : x >> n;
#endif
}

// Only the sign bits matter: overflow flips the expected sign of the result.
static inline G g_add_fits(G x, G y) {
    G sum = x + y;
    return ((x ^ sum) & (y ^ sum)) <= INT64_MAX;
}

static inline G g_sub_fits(G x, G y) {
    return ((x ^ y) & (x ^ (x - y))) <= INT64_MAX;
}

static inline G g_mul_fits(G x, G y) {
    G limit = (G)INT64_MAX + ((x ^ y) >> 63);
    G a = gi(x) < 0 ? -x : x;
    G b = gi(y) < 0 ? -y : y;
    return !b || a <= limit / b;
}

static inline G g_checked_add(G x, G y) {
    if (!g_add_fits(x, y)) g_fail("signed integer overflow");
    return x + y;
}

static inline G g_checked_sub(G x, G y) {
    if (!g_sub_fits(x, y)) g_fail("signed integer overflow");
    return x - y;
}

static inline G g_checked_mul(G x, G y) {
    if (!g_mul_fits(x, y)) g_fail("signed integer overflow");
    return x * y;
}

static inline G g_uadd_fits(G x, G y) { return x + y >= x; }
static inline G g_usub_fits(G x, G y) { return x >= y; }
static inline G g_umul_fits(G x, G y) { return !y || x <= UINT64_MAX / y; }

static inline G g_checked_uadd(G x, G y) {
    if (!g_uadd_fits(x, y)) g_fail("unsigned integer overflow");
    return x + y;
}

static inline G g_checked_usub(G x, G y) {
    if (!g_usub_fits(x, y)) g_fail("unsigned integer overflow");
    return x - y;
}

static inline G g_checked_umul(G x, G y) {
    if (!g_umul_fits(x, y)) g_fail("unsigned integer overflow");
    return x * y;
}

typedef struct GBlock {
    struct GBlock *prev;
    size_t size, used, dirty;
} GBlock;

// The arena advances in 16-byte steps from the end of the block header.
_Static_assert(_Alignof(G) >= 8 && _Alignof(max_align_t) >= 8 && sizeof(GBlock) % 8 == 0,
               "Gordon requires 8-byte aligned words");

typedef struct {
    GBlock *block;
    size_t used;
} GMark;

#ifndef G_DIRECT
static GBlock *g_block;
static GBlock *g_spare;
static size_t g_spare_bytes;
#define G_HAS_SPARE 1
#define g_new_block(n) calloc(1, (n))
#define g_free_block(b) free(b)
#define g_resize_block(b, n) realloc((b), (n))
#define g_new_snapshot(n) malloc(n)
#define g_free_snapshot(p) free(p)
#endif

enum { G_MIN_BLOCK = 256 * 1024, G_MAX_RETAIN = 16 * 1024 * 1024 };
// Block offsets must fit ptrdiff_t, including the header and page rounding.
static const size_t g_max_alloc = PTRDIFF_MAX - sizeof(GBlock) - 4095;

#ifdef G_HAS_SPARE
static inline void g_drain_spare(void) {
    while (g_spare) {
        GBlock *b = g_spare;
        g_spare = b->prev;
        g_free_block(b);
    }
    g_spare_bytes = 0;
}
#endif

static inline GMark g_mark(void) {
    // An empty scope must survive replacement of the cached first block.
    // Reserve the all-zero mark for final cleanup.
    if (!g_block || g_block->used == sizeof(GBlock)) return (GMark){NULL, sizeof(GBlock)};
    return (GMark){g_block, g_block->used};
}

static void g_reset_slow(GMark mark) {
#ifdef G_HAS_SPARE
    if (!mark.block && !mark.used) {
        while (g_block) {
            GBlock *b = g_block;
            g_block = b->prev;
            g_free_block(b);
        }
        g_drain_spare();
        return;
    }
#endif
    while (g_block != mark.block) {
        GBlock *b = g_block;
        // On an empty reset the cached root and spare blocks share one budget.
        size_t budget = G_MAX_RETAIN;
#ifdef G_HAS_SPARE
        budget -= g_spare_bytes;
#endif
        if (mark.used && !b->prev && b->size <= budget) break;
        g_block = b->prev;
#ifdef G_HAS_SPARE
        if (b->used > b->dirty) b->dirty = b->used;
        if (b->size <= budget) {
            b->prev = g_spare;
            g_spare = b;
            g_spare_bytes += b->size;
            continue;
        }
#endif
        g_free_block(b);
    }
    if (g_block) {
        if (g_block->used > g_block->dirty) g_block->dirty = g_block->used;
        g_block->used = mark.used;
    }
}

static inline void g_reset(GMark mark) {
    if (g_block && g_block == mark.block) {
        if (g_block->used > g_block->dirty) g_block->dirty = g_block->used;
        g_block->used = mark.used;
        return;
    }
    g_reset_slow(mark);
}

static void g_grow(size_t bytes) {
    if (g_block && g_block->used == sizeof(GBlock)) {
        g_free_block(g_block);
        g_block = NULL;
    } else if (g_block && g_block->used > g_block->dirty) {
        g_block->dirty = g_block->used;
    }
    size_t size = (sizeof(GBlock) + bytes + 4095) & ~(size_t)4095;
    if (size < G_MIN_BLOCK) size = G_MIN_BLOCK;
#ifdef G_HAS_SPARE
    for (GBlock **link = &g_spare; *link; link = &(*link)->prev) {
        GBlock *b = *link;
        if (b->size >= size) {
            *link = b->prev;
            g_spare_bytes -= b->size;
            b->prev = g_block;
            b->used = sizeof(GBlock);
            g_block = b;
            return;
        }
    }
#endif
    GBlock *b = g_new_block(size);
#ifdef G_HAS_SPARE
    if (!b && g_spare) {
        g_drain_spare();
        b = g_new_block(size);
    }
#endif
    if (!b) g_fail("out of memory");
    b->prev = g_block;
    b->size = size;
    b->used = sizeof(GBlock);
    g_block = b;
}

static inline void *g_alloc_raw(size_t n) {
    if (n > g_max_alloc) g_fail("invalid allocation size");
    size_t bytes = n ? (n + 15) & ~(size_t)15 : 16;
    if (!g_block || bytes > g_block->size - g_block->used) g_grow(bytes);
    GBlock *b = g_block;
    unsigned char *p = (unsigned char *)b + b->used;
    b->used += bytes;
    return p;
}

static inline void *g_alloc(size_t n) {
    if (n > g_max_alloc) g_fail("invalid allocation size");
    size_t bytes = n ? (n + 15) & ~(size_t)15 : 16;
    if (!g_block || bytes > g_block->size - g_block->used) g_grow(bytes);
    GBlock *b = g_block;
    unsigned char *p = (unsigned char *)b + b->used;
    // Only a rewind can expose nonzero bytes in a calloc block.
    if (b->used < b->dirty) {
        size_t old = b->dirty - b->used;
        memset(p, 0, n < old ? n : old);
    }
    b->used += bytes;
    return p;
}

static inline G g_record(G slots) {
    if (slots > g_max_alloc / sizeof(G)) g_fail("invalid allocation size");
    return (G)(uintptr_t)g_alloc_raw((size_t)slots * sizeof(G));
}

static inline G *g_fields(G record) {
    return (G *)(uintptr_t)record;
}

static inline size_t g_array_size(G count, G width) {
    if (width != 1 && width != 4 && width != 8) g_fail("invalid allocation size");
    size_t stride = (size_t)width;
    if (count > (g_max_alloc - sizeof(G)) / stride) g_fail("invalid allocation size");
    return sizeof(G) + (size_t)count * stride;
}

static inline G g_array(G count, G width) {
    G *a = g_alloc(g_array_size(count, width));
    *a = count;
    return (G)(uintptr_t)a;
}

static inline G g_len(G a) {
    // Stored lengths fit size_t. Keep them wide for index and allocation checks.
    return *(const G *)(uintptr_t)a;
}

static inline unsigned char *g_data(G a) {
    return (unsigned char *)(uintptr_t)a + sizeof(G);
}

// An unfinished input owns the block's unused tail. No intervening allocation
// or mark is allowed until the final length has been committed.
static inline size_t g_input_capacity(G input) {
    return g_block->size - (size_t)(g_data(input) - (unsigned char *)g_block);
}

static inline G g_grow_input(G input, size_t n) {
    if ((void *)(uintptr_t)input != g_block + 1) {
        // Older references and marks must stay in place. Move only the input.
        size_t capacity = g_input_capacity(input);
        g_block->used = g_block->size;
        G next = g_array((G)capacity * 2, 1);
        memcpy(g_data(next), g_data(input), n);
        return next;
    }
    // A mark taken on an empty root never points to the root block.
    if (g_block->size > PTRDIFF_MAX / 2) g_fail("invalid allocation size");
    size_t size = g_block->size * 2;
    GBlock *next = g_resize_block(g_block, size);
#ifdef G_HAS_SPARE
    if (!next && g_spare) {
        g_drain_spare();
        next = g_resize_block(g_block, size);
    }
#endif
    if (!next) g_fail("out of memory");
    g_block = next;
    next->size = size;
    return (G)(uintptr_t)(next + 1);
}

static inline G g_finish_input(G input, size_t n) {
    // Both packet peeks and realloc can leave nonzero bytes past the result.
    g_block->dirty = g_block->size;
    g_block->used = g_block->size - ((g_input_capacity(input) - n) & ~(size_t)15);
    *(G *)(uintptr_t)input = n;
    return input;
}

static inline unsigned char *g_address(G a, G i, unsigned width) {
    return g_data(a) + i * width;
}

static inline unsigned char *g_at(G a, G i, unsigned width) {
    if (i >= g_len(a)) g_fail("index out of bounds");
    return g_address(a, i, width);
}

static inline G g_load(const unsigned char *p, unsigned width) {
    if (width == 1) return *p;
    if (width == 4) {
        uint32_t x;
        memcpy(&x, p, sizeof x);
        return x;
    }
    G x;
    memcpy(&x, p, sizeof x);
    return x;
}

static inline void g_store(void *p, G value, unsigned width) {
    if (width == 1) {
        *(unsigned char *)p = (unsigned char)value;
    } else if (width == 4) {
        uint32_t x = (uint32_t)value;
        memcpy(p, &x, sizeof x);
    } else {
        memcpy(p, &value, sizeof value);
    }
}

static inline G g_snapshot(G a, G width) {
    size_t n = g_array_size(g_len(a), width);
    void *copy = g_new_snapshot(n);
#ifdef G_HAS_SPARE
    if (!copy && g_spare) {
        g_drain_spare();
        copy = g_new_snapshot(n);
    }
#endif
    if (!copy) g_fail("out of memory");
    memcpy(copy, (const void *)(uintptr_t)a, n);
    return (G)(uintptr_t)copy;
}

static inline void g_drop(G snapshot) {
    g_free_snapshot((void *)(uintptr_t)snapshot);
}

static inline G g_string(const void *bytes, size_t n) {
    G s = g_array(n, 1);
    if (n) memcpy(g_data(s), bytes, n);
    return s;
}

static inline G g_slice(G s, G lo, G hi) {
    if (lo > hi || hi > g_len(s)) g_fail("index out of bounds");
    return g_string(g_data(s) + lo, (size_t)(hi - lo));
}

static inline G g_text(G buf, G n) {
    return g_slice(buf, 0, n);
}

static inline G g_concat(G a, G b) {
    G n = g_len(a), m = g_len(b);
    G s = g_array(n + m, 1);
    memcpy(g_data(s), g_data(a), (size_t)n);
    memcpy(g_data(s) + n, g_data(b), (size_t)m);
    return s;
}

static inline G g_equal(G a, G b) {
    size_t n = (size_t)g_len(a);
    if (n != (size_t)g_len(b)) return 0;
    return g_data(a) == g_data(b) || memcmp(g_data(a), g_data(b), n) == 0;
}

static inline G g_parse_int(G s) {
    const unsigned char *bytes = g_data(s);
    G n = g_len(s);
    G negative = n && bytes[0] == '-';
    if (n == negative) g_fail("invalid integer");
    G limit = (G)INT64_MAX + negative;
    G value = 0;
    for (G i = negative; i < n; ++i) {
        unsigned digit = (unsigned)bytes[i] - '0';
        if (digit > 9 || value > (limit - digit) / 10) g_fail("invalid integer");
        value = value * 10 + digit;
    }
    return negative ? -value : value;
}

static inline char *g_decimal(char *end, G x) {
    G magnitude = gi(x) < 0 ? -x : x;
    do {
        *--end = (char)('0' + magnitude % 10);
        magnitude /= 10;
    } while (magnitude);
    if (gi(x) < 0) *--end = '-';
    return end;
}

static inline G g_str_int(G x) {
    char digits[20];
    char *end = digits + sizeof digits;
    char *start = g_decimal(end, x);
    return g_string(start, (size_t)(end - start));
}
