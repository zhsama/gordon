// The generated library embeds this before portable_core.h.
#define G_DIRECT
#include <setjmp.h>
#include <stdlib.h>

#if defined(_WIN32) && defined(GORDON_SHARED)
#define G_EXPORT __declspec(dllexport)
#elif defined(__GNUC__) || defined(__clang__)
#define G_EXPORT __attribute__((visibility("default")))
#else
#define G_EXPORT
#endif

typedef struct GSnapshot {
    struct GSnapshot *next, **link;
} GSnapshot;

// Exports cannot call back into the host or re-enter from a signal handler.
// Thread storage survives longjmp even when the wrapper's locals do not.
static _Thread_local struct {
    jmp_buf escape;
    const char *error;
    struct GBlock *block;
    GSnapshot *snapshots;
} g_call;

#define g_escape (g_call.escape)
#define g_block (g_call.block)
#define g_new_block(n) calloc(1, (n))
#define g_free_block(b) free(b)
#define g_resize_block(b, n) realloc((b), (n))

static _Noreturn void g_fail(const char *message) {
    g_call.error = message;
    longjmp(g_escape, 1);
}

// Snapshots outlive arena rewinds. Each link points to the slot that owns
// this node, so dropping any field can release its storage immediately.
static void *g_new_snapshot(size_t n) {
    // g_array_size leaves room for the two-pointer header on both word sizes.
    GSnapshot *s = malloc(sizeof *s + n);
    if (!s) return NULL;
    s->next = g_call.snapshots;
    s->link = &g_call.snapshots;
    if (s->next) s->next->link = &s->next;
    g_call.snapshots = s;
    return s + 1;
}

static void g_free_snapshot(void *p) {
    if (!p) return;
    GSnapshot *s = (GSnapshot *)p - 1;
    *s->link = s->next;
    if (s->next) s->next->link = s->link;
    free(s);
}

static const char *g_caught(void) {
    // longjmp bypasses the ordinary postcondition cleanup.
    while (g_call.snapshots) g_free_snapshot(g_call.snapshots + 1);
    return g_call.error;
}
