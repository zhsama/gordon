// Arena blocks and independent snapshots share the same linear memory.
// Return the tail immediately and coalesce interior holes when snapshots
// and arena blocks are released out of order.
typedef struct GSpan {
    struct GSpan *prev;
    size_t size;
    struct GSpan *next_free, **link;
} GSpan;

static GSpan *g_bins[32], *g_last;
static uintptr_t g_cursor, g_high;

static unsigned g_bin(size_t size) {
    return 31u - (unsigned)__builtin_clz(size);
}

static void g_unlink(GSpan *s) {
    *s->link = s->next_free;
    if (s->next_free) s->next_free->link = s->link;
    s->link = NULL;
}

static GSpan *g_next(GSpan *s) {
    return (GSpan *)((uintptr_t)s + s->size);
}

static void g_recycle(GSpan *s) {
    g_next(s)->prev = s;
    s->link = &g_bins[g_bin(s->size)];
    s->next_free = *s->link;
    if (s->next_free) s->next_free->link = &s->next_free;
    *s->link = s;
}

static void g_release(void *p) {
    if (!p) return;
    GSpan *s = (GSpan *)p - 1;
    if (s->prev && s->prev->link) {
        GSpan *prev = s->prev;
        g_unlink(prev);
        prev->size += s->size;
        s = prev;
    }
    if ((uintptr_t)g_next(s) == g_cursor) {
        g_cursor = (uintptr_t)s;
        g_last = s->prev;
        return;
    }
    GSpan *next = g_next(s);
    if (next->link) {
        g_unlink(next);
        s->size += next->size;
    }
    g_recycle(s);
}

static int g_extend(size_t bytes) {
    size_t pages = __builtin_wasm_memory_size(0);
    // The backend appends literals and globals beyond the linker's heap base.
    if (!g_cursor) {
        if (pages > UINT32_MAX >> 16) return 0;
        g_cursor = pages << 16;
    }
    if (bytes > UINT32_MAX - g_cursor) return 0;
    uintptr_t end = g_cursor + bytes;
    size_t needed = ((end - 1) >> 16) + 1;
    if (needed > pages && __builtin_wasm_memory_grow(0, needed - pages) == (size_t)-1) return 0;
    g_cursor = end;
    if (end > g_high) g_high = end;
    return 1;
}

static void *g_reserve(size_t n) {
    // Callers bound payloads by PTRDIFF_MAX, leaving room for padding and the header.
    size_t size = sizeof(GSpan) + ((n + 15) & ~(size_t)15);
    // Probe at most one span per size class, independent of the number of holes.
    for (unsigned i = g_bin(size); i < 32; ++i) {
        GSpan *s = g_bins[i];
        if (!s || s->size < size) continue;
        g_unlink(s);
        if (s->size - size >= sizeof(GSpan) + 16) {
            size_t extra = s->size - size;
            s->size = size;
            GSpan *rest = g_next(s);
            rest->prev = s;
            rest->size = extra;
            g_recycle(rest);
        }
        return s + 1;
    }
    if (!g_extend(size)) return NULL;
    GSpan *s = (GSpan *)(g_cursor - size);
    s->prev = g_last;
    s->size = size;
    s->link = NULL;
    g_last = s;
    return s + 1;
}

static GBlock *g_new_block(size_t n) {
    uintptr_t dirty = g_high;
    GBlock *b = g_reserve(n);
    if (!b) return NULL;
    // Wasm initializes new pages to zero. Let g_alloc clear only reused bytes.
    size_t reused = dirty > (uintptr_t)b ? dirty - (uintptr_t)b : 0;
    b->dirty = reused < n ? reused : n;
    return b;
}

static GBlock *g_resize_block(GBlock *b, size_t n) {
    GSpan *s = (GSpan *)b - 1;
    if (s == g_last && g_extend(n - b->size)) {
        s->size += n - b->size;
        return b;
    }
    GBlock *next = g_reserve(n);
    if (!next) return NULL;
    memcpy(next, b, b->size);
    g_free_block(b);
    return next;
}
