#ifndef GORDAN_SEED_H
#define GORDAN_SEED_H

#include <float.h>
#include <math.h>
#include <inttypes.h>
#include <limits.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifndef _WIN32
#include <sys/stat.h>
#include <unistd.h>
#endif

// Strings may contain NUL and may point inside other immutable strings.
// All Gordan allocations live until the compiler process exits.
typedef struct { int64_t len; const unsigned char *data; } seed_str;
typedef struct { int64_t len; unsigned char *data; } seed_buffer;
typedef struct { int64_t len; int64_t *data; } seed_vector;
typedef struct { int64_t len; uint32_t *data; } seed_vector32;

#define SEED_STR(s) ((seed_str){sizeof(s) - 1, (const unsigned char *)(s)})
#define seed_len(s) ((s).len)
// C promotes two boolean arms to int. Recover the Gordan type without
// evaluating the first arm, since this type also selects the print routine.
#define SEED_CHOICE(test, yes, no) ({ __typeof__(yes) v = (test) ? (yes) : (no); v; })

static int seed_nargs;
static char **seed_args;

static inline _Noreturn void seed_exit(int64_t status) {
    exit((uint8_t)status);
}

static inline _Noreturn void seed_panic(seed_str message) {
    fputs("panic: ", stderr);
    fwrite(message.data, 1, message.len, stderr);
    fputc('\n', stderr);
    seed_exit(101);
}

static inline void seed_assert(bool ok) {
    if (!ok) seed_panic(SEED_STR("assertion failed"));
}

static inline int64_t seed_div(int64_t x, int64_t y) {
    if (!y) seed_panic(SEED_STR("division by zero"));
    if (x == INT64_MIN && y == -1) return INT64_MIN;
    return x / y;
}

_Static_assert(sizeof(double) == sizeof(int64_t) && FLT_RADIX == 2 &&
               DBL_MANT_DIG == 53 && DBL_MAX_EXP == 1024 && DBL_MIN_EXP == -1021,
               "the compiler needs IEEE binary64 doubles");

// Constant evaluation in the compiler uses the same binary64 semantics as
// generated code. Only arithmetic normalizes NaNs, never a bit conversion.
static inline int64_t seed_f64_bits(double x) {
    int64_t bits;
    memcpy(&bits, &x, sizeof(bits));
    return bits;
}

static inline double seed_f64_from_bits(int64_t bits) {
    double x;
    memcpy(&x, &bits, sizeof(x));
    return x;
}

static inline double seed_float_result(double x) {
    return x == x ? x : seed_f64_from_bits(INT64_C(0x7ff8000000000000));
}

static inline double seed_to_f64(int64_t n) { return (double)n; }
static inline int64_t seed_to_i64(double x) {
    if (!(x >= -0x1p63 && x < 0x1p63)) seed_panic(SEED_STR("invalid f64 conversion"));
    return (int64_t)x;
}

static inline double seed_sqrt(double x) {
    return seed_float_result(sqrt(x));
}

static inline bool seed_float_eq(double a, double b) { return a == b; }
static inline double seed_float_div(double a, double b) {
    // C need not implement division by zero as an IEEE operation.
    if (b == 0.0) {
        if (a == 0.0 || isnan(a)) return seed_float_result(NAN);
        return copysign(INFINITY, copysign(1.0, a) * copysign(1.0, b));
    }
    return seed_float_result(a / b);
}

#define SEED_ARITH(a, op, b) _Generic((a), double: seed_float_result((a) op (b)), \
    default: (int64_t)((uint64_t)(a) op (uint64_t)(b)))
#define seed_quot(a, b) _Generic((a), double: seed_float_div, default: seed_div)(a, b)
#define seed_neg(a) _Generic((a), double: -(a), default: (int64_t)(-(uint64_t)(a)))

static inline int64_t seed_mod(int64_t x, int64_t y) {
    if (!y) seed_panic(SEED_STR("division by zero"));
    if (y == -1) return 0;
    return x % y;
}

static inline int64_t seed_shl(int64_t x, int64_t count) {
    return (int64_t)((uint64_t)x << ((uint64_t)count & 63));
}

static inline int64_t seed_shr(int64_t x, int64_t count) {
    // GCC on the bootstrap target implements arithmetic signed right shift.
    return x >> ((uint64_t)count & 63);
}

static inline int64_t seed_index(int64_t size, int64_t i) {
    if (i < 0 || i >= size) seed_panic(SEED_STR("index out of bounds"));
    return i;
}

static inline void *seed_alloc(int64_t n, size_t width) {
    if (n < 0 || (uint64_t)n > PTRDIFF_MAX / width)
        seed_panic(SEED_STR("invalid allocation size"));
    void *data = calloc(n ? n : 1, width);
    if (!data) seed_panic(SEED_STR("out of memory"));
    return data;
}

static inline seed_buffer seed_buf(int64_t n) {
    return (seed_buffer){n, seed_alloc(n, 1)};
}

static inline seed_vector seed_vec(int64_t n) {
    return (seed_vector){n, seed_alloc(n, sizeof(int64_t))};
}

static inline seed_vector32 seed_vec32(int64_t n) {
    return (seed_vector32){n, seed_alloc(n, sizeof(uint32_t))};
}

static inline seed_str seed_text(seed_buffer buf, int64_t n) {
    if (n < 0 || n > buf.len) seed_panic(SEED_STR("invalid text length"));
    return (seed_str){n, memcpy(seed_alloc(n, 1), buf.data, n)};
}

static inline seed_str seed_slice(seed_str s, int64_t lo, int64_t hi) {
    if (lo < 0 || hi < lo || hi > s.len) seed_panic(SEED_STR("invalid slice"));
    return (seed_str){hi - lo, s.data + lo};
}

static inline seed_str seed_concat(seed_str a, seed_str b) {
    if (a.len > INT64_MAX - b.len) seed_panic(SEED_STR("string too long"));
    int64_t len = a.len + b.len;
    unsigned char *data = seed_alloc(len, 1);
    memcpy(data, a.data, a.len);
    memcpy(data + a.len, b.data, b.len);
    return (seed_str){len, data};
}

static inline bool seed_str_eq(seed_str a, seed_str b) {
    return a.len == b.len && !memcmp(a.data, b.data, a.len);
}

static inline bool seed_int_eq(int64_t a, int64_t b) {
    return a == b;
}

#define seed_eq(a, b) _Generic((a), seed_str: seed_str_eq, double: seed_float_eq, default: seed_int_eq)(a, b)

static inline seed_str seed_str_int(int64_t n) {
    char *data = seed_alloc(21, 1);
    int len = snprintf(data, 21, "%" PRId64, n);
    return (seed_str){len, (unsigned char *)data};
}

static inline int64_t seed_parse_int(seed_str s) {
    bool negative = s.len && s.data[0] == '-';
    uint64_t limit = (uint64_t)INT64_MAX + negative;
    uint64_t n = 0;
    if (s.len <= negative) seed_panic(SEED_STR("invalid integer"));
    for (int64_t i = negative; i < s.len; ++i) {
        unsigned digit = s.data[i] - '0';
        if (digit > 9 || n > (limit - digit) / 10)
            seed_panic(SEED_STR("invalid integer"));
        n = n * 10 + digit;
    }
    return (int64_t)(negative ? -n : n);
}

static inline int64_t seed_argc(void) {
    return seed_nargs;
}

static inline seed_str seed_arg(int64_t i) {
    char *arg = seed_args[seed_index(seed_nargs, i)];
    return (seed_str){(int64_t)strlen(arg), (const unsigned char *)arg};
}

static inline void seed_print_str(FILE *out, seed_str s) {
    if (fwrite(s.data, 1, s.len, out) != (size_t)s.len)
        seed_panic(SEED_STR("write failed"));
}

static inline void seed_print_bool(FILE *out, bool b) {
    seed_print_str(out, b ? SEED_STR("true") : SEED_STR("false"));
}

static inline void seed_print_int(FILE *out, int64_t n) {
    if (fprintf(out, "%" PRId64, n) < 0) seed_panic(SEED_STR("write failed"));
}

#define SEED_PRINT(out, x) _Generic((x), seed_str: seed_print_str, \
    bool: seed_print_bool, default: seed_print_int)(out, x)
#define seed_print(x) SEED_PRINT(stdout, x)
#define seed_eprint(x) SEED_PRINT(stderr, x)
#define seed_println(x) (seed_print(x), seed_print(SEED_STR("\n")))
#define seed_eprintln(x) (seed_eprint(x), seed_eprint(SEED_STR("\n")))

static inline seed_str seed_read(FILE *file) {
    int64_t capacity = 4096, n = 0;
    unsigned char *data = seed_alloc(capacity, 1);
    for (;;) {
        n += (int64_t)fread(data + n, 1, capacity - n, file);
        if (ferror(file)) seed_panic(SEED_STR("read failed"));
        if (feof(file)) return (seed_str){n, data};
        if (capacity > PTRDIFF_MAX / 2) seed_panic(SEED_STR("input too large"));
        capacity *= 2;
        data = realloc(data, capacity);
        if (!data) seed_panic(SEED_STR("out of memory"));
    }
}

static inline seed_str seed_read_stdin(void) {
    return seed_read(stdin);
}

#ifdef _WIN32
#include "seed_windows.h"
#else
static inline char *seed_path(seed_str path) {
    if (path.len >= PATH_MAX || memchr(path.data, 0, path.len))
        seed_panic(SEED_STR("invalid path"));
    return memcpy(seed_alloc(path.len + 1, 1), path.data, path.len);
}

static inline FILE *seed_open_input(seed_str path) {
    return fopen(seed_path(path), "rb");
}

static inline bool seed_same_file(seed_str first, seed_str second) {
    struct stat a, b;
    return stat(seed_path(first), &a) == 0 && stat(seed_path(second), &b) == 0 &&
           a.st_dev == b.st_dev && a.st_ino == b.st_ino;
}

static inline void seed_write_file(seed_str path, seed_str data) {
    FILE *file = fopen(seed_path(path), "wb");
    if (!file) seed_panic(SEED_STR("cannot open output file"));
    seed_print_str(file, data);
    if (fclose(file)) seed_panic(SEED_STR("write failed"));
}

static inline void seed_write_exe(seed_str path, seed_str data) {
    // Rename a sibling file so even a running compiler can replace itself.
    char *target = seed_path(path);
    const char *slash = strrchr(target, '/');
    size_t prefix = slash ? (size_t)(slash - target + 1) : 0;
    const char pattern[] = ".gordan-XXXXXX";
    char tmp[PATH_MAX + sizeof(pattern)];
    memcpy(tmp, target, prefix);
    memcpy(tmp + prefix, pattern, sizeof(pattern));
    int fd = mkstemp(tmp);
    if (fd < 0) seed_panic(SEED_STR("cannot create executable"));
    FILE *file = fdopen(fd, "wb");
    if (!file) {
        close(fd);
        unlink(tmp);
        seed_panic(SEED_STR("cannot write executable"));
    }
    mode_t mask = umask(0);
    umask(mask);
    bool ok = fwrite(data.data, 1, data.len, file) == (size_t)data.len &&
              fchmod(fd, 0755 & ~mask) == 0;
    if (fclose(file) || !ok || rename(tmp, target)) {
        unlink(tmp);
        seed_panic(SEED_STR("cannot write executable"));
    }
}
#endif

static inline seed_str seed_read_file(seed_str path) {
    FILE *file = seed_open_input(path);
    if (!file) seed_panic(SEED_STR("cannot open input file"));
    seed_str data = seed_read(file);
    if (fclose(file)) seed_panic(SEED_STR("close failed"));
    return data;
}

static inline void seed_init(int argc, char **argv) {
#ifdef _WIN32
    argv = seed_windows_init(&argc);
#endif
    seed_nargs = argc;
    seed_args = argv;
    // Keep print and eprint ordered when both streams share a descriptor.
    setvbuf(stdout, NULL, _IONBF, 0);
}

#endif
