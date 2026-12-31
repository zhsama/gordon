#include "portable_core.h"
#include "portable_io.h"

// Generated code passes every language value as a 64-bit word, including
// pointers on narrower targets. A void builtin that returns normally yields zero.
extern G gd_entry(void);

static G g_entry(void) {
    return gd_entry();
}

// The caller reserves 16 opaque bytes. Copy only the native mark so callers
// need no knowledge of its alignment, pointer width or aggregate calling ABI.
_Static_assert(sizeof(GMark) <= 16, "arena mark exceeds the generated stack slot");

void gd_mark(void *p) {
    GMark mark = g_mark();
    memcpy(p, &mark, sizeof mark);
}

void gd_reset(void *p) {
    GMark mark;
    memcpy(&mark, p, sizeof mark);
    g_reset(mark);
}

_Noreturn void gd_fail(G code) {
    switch (code) {
    case 1: g_fail("index out of bounds");
    case 2: g_fail("division by zero");
    case 3: g_fail("signed integer overflow");
    case 4: g_fail("f64 cannot be represented as i64");
    case 5: g_fail("assertion failed");
    case 6: g_fail("precondition failed");
    case 7: g_fail("postcondition failed");
    case 8: g_fail("loop invariant failed");
    case 9: g_fail("loop decreases check failed");
    case 10: g_fail("function decreases check failed");
    case 11: g_fail("unsigned integer overflow");
    default: g_fail("unknown runtime error");
    }
}

G gd_array(G n, G width) {
    return g_array(n, width);
}

G gd_record(G slots) {
    return g_record(slots);
}

G gd_snapshot(G a, G width) {
    return g_snapshot(a, width);
}

G gd_drop(G s) {
    g_drop(s);
    return 0;
}

G gd_len(G a) {
    return g_len(a);
}

G gd_equal(G s, G t) {
    return g_equal(s, t);
}

G gd_text(G buf, G n) {
    return g_text(buf, n);
}

G gd_slice(G s, G lo, G hi) {
    return g_slice(s, lo, hi);
}

G gd_concat(G a, G b) {
    return g_concat(a, b);
}

G gd_parse_int(G s) {
    return g_parse_int(s);
}

G gd_str_int(G x) {
    return g_str_int(x);
}

G gd_argc(void) {
    return g_argc();
}

G gd_arg(G i) {
    return g_arg(i);
}

G gd_monotonic_ns(void) {
    return g_monotonic_ns();
}

G gd_read_file(G path) {
    return g_read_file(path);
}

G gd_read_stdin(void) {
    return g_read_stdin();
}

G gd_same_file(G a, G b) {
    return g_same_file(a, b);
}

G gd_write_file(G path, G data) {
    g_write_file(path, data);
    return 0;
}

G gd_write_exe(G path, G data) {
    g_write_exe(path, data);
    return 0;
}

G gd_print_int(G x, G fd, G newline) {
    g_print_int(x, fd, newline);
    return 0;
}

G gd_print_str(G x, G fd, G newline) {
    g_print_str(x, fd, newline);
    return 0;
}

G gd_print_bool(G x, G fd, G newline) {
    g_print_bool(x, fd, newline);
    return 0;
}

_Noreturn G gd_exit(G code) {
    g_exit(code);
}

_Noreturn G gd_panic(G s) {
    g_panic(s);
}
