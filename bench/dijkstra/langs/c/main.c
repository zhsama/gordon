#define _POSIX_C_SOURCE 200809L

#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#define GRAPH_MAGIC 0x31465247u
#define INITIAL_HEAP_CAP 4096u

#if defined(__GNUC__) || defined(__clang__)
#define UNLIKELY(x) __builtin_expect(!!(x), 0)
#define NOINLINE __attribute__((noinline))
#define ALWAYS_INLINE static inline __attribute__((always_inline))
#else
#define UNLIKELY(x) (x)
#define NOINLINE
#define ALWAYS_INLINE static inline
#endif

typedef struct {
    uint32_t n_nodes;
    uint32_t n_edges;
    const uint32_t *offsets;
    const uint32_t *targets;
    const uint32_t *weights;
    void *raw_buf;
} Graph;

typedef struct {
    uint32_t dist;
    uint32_t settled;
    uint32_t path_len;
    int found;
} SearchResult;

typedef struct {
    uint32_t settled;
    int64_t rel_ns;
} Checkpoint;

typedef struct {
    uint32_t dist;
    uint32_t settled;
    uint32_t path_len;
    int64_t setup_ns;
    int64_t search_ns;
    int64_t total_ns;
} RunRecord;

static inline int64_t now_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (int64_t)ts.tv_sec * 1000000000LL + (int64_t)ts.tv_nsec;
}

static NOINLINE void die(const char *msg) {
    fprintf(stderr, "error: %s\n", msg);
    exit(1);
}

static int parse_u32(const char *s, uint32_t *out) {
    if (s == NULL || s[0] == '\0' || s[0] == '-') {
        return 0;
    }
    errno = 0;
    char *end = NULL;
    unsigned long long v = strtoull(s, &end, 10);
    if (errno != 0 || end == s || *end != '\0' || v > UINT32_MAX) {
        return 0;
    }
    *out = (uint32_t)v;
    return 1;
}

static int parse_i64(const char *s, int64_t *out) {
    if (s == NULL || s[0] == '\0') {
        return 0;
    }
    errno = 0;
    char *end = NULL;
    long long v = strtoll(s, &end, 10);
    if (errno != 0 || end == s || *end != '\0') {
        return 0;
    }
    *out = (int64_t)v;
    return 1;
}

static void load_graph(const char *path, Graph *g) {
    int fd = open(path, O_RDONLY);
    if (fd < 0) {
        die("failed to open graph file");
    }

    struct stat st;
    if (fstat(fd, &st) != 0 || st.st_size < 16) {
        close(fd);
        die("invalid graph file size");
    }

    size_t file_size = (size_t)st.st_size;
    uint8_t *buf = malloc(file_size);
    if (buf == NULL) {
        close(fd);
        die("out of memory loading graph");
    }

    size_t pos = 0;
    while (pos < file_size) {
        ssize_t n = read(fd, buf + pos, file_size - pos);
        if (n < 0) {
            if (errno == EINTR) {
                continue;
            }
            free(buf);
            close(fd);
            die("failed reading graph file");
        }
        if (n == 0) {
            free(buf);
            close(fd);
            die("unexpected EOF reading graph file");
        }
        pos += (size_t)n;
    }
    close(fd);

    const uint32_t *hdr = (const uint32_t *)buf;
    uint32_t magic = hdr[0];
    uint32_t n_nodes = hdr[1];
    uint32_t n_edges = hdr[2];
    uint32_t flags = hdr[3];

    if (magic != GRAPH_MAGIC || flags != 0) {
        free(buf);
        die("invalid graph header");
    }

    uint64_t expected_size =
        16ULL + ((uint64_t)n_nodes + 1ULL + 2ULL * (uint64_t)n_edges) * sizeof(uint32_t);
    if (expected_size != (uint64_t)file_size) {
        free(buf);
        die("graph file size mismatch");
    }

    const uint32_t *offsets = hdr + 4;
    const uint32_t *targets = offsets + ((size_t)n_nodes + 1);
    const uint32_t *weights = targets + (size_t)n_edges;
    if (offsets[0] != 0 || offsets[n_nodes] != n_edges) {
        free(buf);
        die("invalid CSR offsets");
    }

    g->n_nodes = n_nodes;
    g->n_edges = n_edges;
    g->offsets = offsets;
    g->targets = targets;
    g->weights = weights;
    g->raw_buf = buf;
}

static void free_graph(Graph *g) {
    free(g->raw_buf);
    g->raw_buf = NULL;
}

static NOINLINE uint64_t *heap_grow(uint64_t *heap, size_t *cap_out) {
    size_t old_cap = *cap_out;
    size_t new_cap = old_cap << 1;
    if (new_cap <= old_cap || new_cap > (SIZE_MAX / sizeof(uint64_t)) - 1) {
        die("heap capacity overflow");
    }
    uint64_t *new_heap = realloc(heap, (new_cap + 1) * sizeof(uint64_t));
    if (new_heap == NULL) {
        die("out of memory growing heap");
    }
    *cap_out = new_cap;
    return new_heap;
}

/*
 * 1-indexed packed u64 binary min-heap with Floyd bottom-up sift-down:
 * - heap[0] == 0 acts as a lower sentinel since all real keys have dist >= 1.
 * - On pop, writing UINT64_MAX to the vacated tail slot heap[old_len] lets the
 *   sift-down loop compare both children unconditionally without a length check.
 * - dist[u] == 0 means unvisited; visited distances are stored as (actual + 1),
 *   making `(nd - 1u) < (dv - 1u)` a single unsigned check for (dv == 0 || nd < dv).
 */
ALWAYS_INLINE SearchResult dijkstra_core(
    const Graph *g,
    uint32_t src,
    uint32_t dst,
    uint32_t *restrict dist,
    uint32_t *restrict prev,
    uint64_t **heap_ptr,
    size_t *heap_cap_ptr,
    int record_dump,
    uint32_t *restrict settled_pairs,
    int record_cp,
    uint32_t cp_interval,
    int64_t t_spawn,
    Checkpoint *restrict cps,
    size_t *cp_count_out
) {
    const uint32_t *restrict offsets = g->offsets;
    const uint32_t *restrict targets = g->targets;
    const uint32_t *restrict weights = g->weights;

    uint64_t *heap = *heap_ptr;
    size_t heap_cap = *heap_cap_ptr;
    size_t heap_len = 1;

    uint32_t settled = 0;
    uint32_t next_cp = cp_interval;
    size_t cp_count = 0;
    int found = 0;
    uint32_t final_dist = UINT32_MAX;

    while (heap_len > 0) {
        uint64_t top = heap[1];
        uint64_t last = heap[heap_len];
        heap[heap_len] = UINT64_MAX;
        size_t n = --heap_len;
        size_t half = n >> 1;
        size_t i = 1;
        while (i <= half) {
            size_t c = i << 1;
            uint64_t lv = heap[c];
            uint64_t rv = heap[c + 1];
            int right_smaller = rv < lv;
            heap[i] = right_smaller ? rv : lv;
            i = c + (size_t)right_smaller;
        }
        while (last < heap[i >> 1]) {
            heap[i] = heap[i >> 1];
            i >>= 1;
        }
        heap[i] = last;

        uint32_t d = (uint32_t)(top >> 32);
        uint32_t u = (uint32_t)top;
        if (d != dist[u]) {
            continue;
        }

        if (record_dump) {
            settled_pairs[(size_t)settled * 2] = prev[u];
            settled_pairs[(size_t)settled * 2 + 1] = u;
        }
        settled++;

        if (record_cp && settled == next_cp) {
            cps[cp_count].settled = settled;
            cps[cp_count].rel_ns = now_ns() - t_spawn;
            cp_count++;
            next_cp += cp_interval;
        }

        if (u == dst) {
            found = 1;
            final_dist = d - 1u;
            break;
        }

        uint32_t start = offsets[u];
        uint32_t end = offsets[u + 1];
        for (uint32_t e = start; e < end; e++) {
            uint32_t v = targets[e];
            uint32_t nd = d + weights[e];
            uint32_t dv = dist[v];
            if ((uint32_t)(nd - 1u) < (uint32_t)(dv - 1u)) {
                dist[v] = nd;
                prev[v] = u;
                if (UNLIKELY(heap_len == heap_cap)) {
                    heap = heap_grow(heap, &heap_cap);
                }
                uint64_t key = ((uint64_t)nd << 32) | v;
                size_t j = ++heap_len;
                while (key < heap[j >> 1]) {
                    heap[j] = heap[j >> 1];
                    j >>= 1;
                }
                heap[j] = key;
            }
        }
    }

    *heap_ptr = heap;
    *heap_cap_ptr = heap_cap;
    if (record_cp) {
        *cp_count_out = cp_count;
    }

    uint32_t path_len = 0;
    if (found) {
        uint32_t cur = dst;
        path_len = 1;
        while (cur != src) {
            cur = prev[cur];
            path_len++;
        }
    }

    SearchResult res = {
        .dist = final_dist,
        .settled = settled,
        .path_len = path_len,
        .found = found,
    };
    return res;
}

static NOINLINE SearchResult run_dijkstra_fast(
    const Graph *g,
    uint32_t src,
    uint32_t dst,
    uint32_t *dist,
    uint32_t *prev,
    uint64_t **heap_ptr,
    size_t *heap_cap_ptr
) {
    return dijkstra_core(
        g, src, dst, dist, prev, heap_ptr, heap_cap_ptr,
        0, NULL, 0, 0, 0, NULL, NULL
    );
}

static NOINLINE SearchResult run_dijkstra_cp(
    const Graph *g,
    uint32_t src,
    uint32_t dst,
    uint32_t *dist,
    uint32_t *prev,
    uint64_t **heap_ptr,
    size_t *heap_cap_ptr,
    uint32_t cp_interval,
    int64_t t_spawn,
    Checkpoint *cps,
    size_t *cp_count_out
) {
    return dijkstra_core(
        g, src, dst, dist, prev, heap_ptr, heap_cap_ptr,
        0, NULL, 1, cp_interval, t_spawn, cps, cp_count_out
    );
}

static NOINLINE SearchResult run_dijkstra_dump(
    const Graph *g,
    uint32_t src,
    uint32_t dst,
    uint32_t *dist,
    uint32_t *prev,
    uint64_t **heap_ptr,
    size_t *heap_cap_ptr,
    uint32_t *settled_pairs
) {
    return dijkstra_core(
        g, src, dst, dist, prev, heap_ptr, heap_cap_ptr,
        1, settled_pairs, 0, 0, 0, NULL, NULL
    );
}

static inline void init_search_state(
    uint32_t src,
    uint32_t *dist,
    uint32_t *prev,
    uint64_t *heap
) {
    dist[src] = 1;
    prev[src] = src;
    heap[0] = 0;
    heap[1] = ((uint64_t)1 << 32) | src;
}

static int cmd_dump(int argc, char **argv) {
    if (argc != 6) {
        die("usage: dump <graph> <src> <dst> <out_path>");
    }
    const char *graph_path = argv[2];
    const char *out_path = argv[5];
    uint32_t src = 0, dst = 0;
    if (!parse_u32(argv[3], &src) || !parse_u32(argv[4], &dst)) {
        die("invalid src/dst");
    }

    Graph g;
    load_graph(graph_path, &g);
    if (src >= g.n_nodes || dst >= g.n_nodes) {
        free_graph(&g);
        die("src/dst out of range");
    }

    size_t heap_cap = INITIAL_HEAP_CAP;
    uint32_t *dist = calloc(g.n_nodes, sizeof(uint32_t));
    uint32_t *prev = malloc((size_t)g.n_nodes * sizeof(uint32_t));
    uint64_t *heap = malloc((heap_cap + 1) * sizeof(uint64_t));
    uint32_t *settled_pairs = malloc((size_t)g.n_nodes * 2 * sizeof(uint32_t));
    if (!dist || !prev || !heap || !settled_pairs) {
        die("out of memory");
    }

    init_search_state(src, dist, prev, heap);
    SearchResult res = run_dijkstra_dump(&g, src, dst, dist, prev, &heap, &heap_cap, settled_pairs);

    uint32_t *path = NULL;
    if (res.found && res.path_len > 0) {
        path = malloc((size_t)res.path_len * sizeof(uint32_t));
        if (!path) {
            die("out of memory");
        }
        uint32_t cur = dst;
        for (uint32_t idx = res.path_len; idx-- > 0;) {
            path[idx] = cur;
            cur = prev[cur];
        }
    }

    FILE *fp = fopen(out_path, "wb");
    if (!fp) {
        die("failed to open output path");
    }
    uint32_t header[3] = {res.dist, res.settled, res.path_len};
    if (fwrite(header, sizeof(uint32_t), 3, fp) != 3) {
        fclose(fp);
        die("failed writing dump header");
    }
    if (res.settled > 0 &&
        fwrite(settled_pairs, sizeof(uint32_t), (size_t)res.settled * 2, fp) != (size_t)res.settled * 2) {
        fclose(fp);
        die("failed writing settled pairs");
    }
    if (res.path_len > 0 &&
        fwrite(path, sizeof(uint32_t), res.path_len, fp) != res.path_len) {
        fclose(fp);
        die("failed writing path");
    }
    if (fclose(fp) != 0) {
        die("failed closing output file");
    }

    printf("DUMPED dist=%u settled=%u path_len=%u\n", res.dist, res.settled, res.path_len);

    free(path);
    free(settled_pairs);
    free(heap);
    free(prev);
    free(dist);
    free_graph(&g);
    return 0;
}

static int cmd_spawn(int argc, char **argv, int64_t t_main) {
    if (argc != 7) {
        die("usage: spawn <graph> <src> <dst> <cp_interval> <t_spawn_ns>");
    }
    const char *graph_path = argv[2];
    uint32_t src = 0, dst = 0, cp_interval = 0;
    int64_t t_spawn = 0;
    if (!parse_u32(argv[3], &src) ||
        !parse_u32(argv[4], &dst) ||
        !parse_u32(argv[5], &cp_interval) ||
        !parse_i64(argv[6], &t_spawn)) {
        die("invalid spawn arguments");
    }

    Graph g;
    load_graph(graph_path, &g);
    if (src >= g.n_nodes || dst >= g.n_nodes) {
        free_graph(&g);
        die("src/dst out of range");
    }
    int64_t t_loaded = now_ns();

    size_t heap_cap = INITIAL_HEAP_CAP;
    uint32_t *dist = calloc(g.n_nodes, sizeof(uint32_t));
    uint32_t *prev = malloc((size_t)g.n_nodes * sizeof(uint32_t));
    uint64_t *heap = malloc((heap_cap + 1) * sizeof(uint64_t));
    Checkpoint *cps = NULL;
    size_t cp_count = 0;
    if (cp_interval > 0) {
        size_t max_cps = (size_t)(g.n_nodes / cp_interval) + 1;
        cps = malloc(max_cps * sizeof(Checkpoint));
        if (!cps) {
            die("out of memory");
        }
    }
    if (!dist || !prev || !heap) {
        die("out of memory");
    }

    init_search_state(src, dist, prev, heap);
    int64_t t_search = now_ns();

    SearchResult res;
    if (cp_interval > 0) {
        res = run_dijkstra_cp(
            &g, src, dst, dist, prev, &heap, &heap_cap,
            cp_interval, t_spawn, cps, &cp_count
        );
    } else {
        res = run_dijkstra_fast(&g, src, dst, dist, prev, &heap, &heap_cap);
    }
    int64_t t_done = now_ns();

    printf(
        "RESULT dist=%u settled=%u path_len=%u startup_ns=%" PRId64
        " load_ns=%" PRId64 " setup_ns=%" PRId64
        " search_start_ns=%" PRId64 " search_ns=%" PRId64
        " found_ns=%" PRId64 "\n",
        res.dist,
        res.settled,
        res.path_len,
        t_main - t_spawn,
        t_loaded - t_main,
        t_search - t_loaded,
        t_search - t_spawn,
        t_done - t_search,
        t_done - t_spawn
    );
    for (size_t i = 0; i < cp_count; i++) {
        printf("CP %u %" PRId64 "\n", cps[i].settled, cps[i].rel_ns);
    }

    free(cps);
    free(heap);
    free(prev);
    free(dist);
    free_graph(&g);
    return 0;
}

static int cmd_bench(int argc, char **argv) {
    if (argc != 8) {
        die("usage: bench <graph> <src> <dst> <warmups> <runs> <mode>");
    }
    const char *graph_path = argv[2];
    uint32_t src = 0, dst = 0, warmups = 0, runs = 0;
    if (!parse_u32(argv[3], &src) ||
        !parse_u32(argv[4], &dst) ||
        !parse_u32(argv[5], &warmups) ||
        !parse_u32(argv[6], &runs)) {
        die("invalid bench arguments");
    }
    const char *mode = argv[7];
    int is_warm = strcmp(mode, "warm") == 0;
    int is_alloc = strcmp(mode, "alloc") == 0;
    if (!is_warm && !is_alloc) {
        die("bench mode must be 'warm' or 'alloc'");
    }

    Graph g;
    load_graph(graph_path, &g);
    if (src >= g.n_nodes || dst >= g.n_nodes) {
        free_graph(&g);
        die("src/dst out of range");
    }

    RunRecord *records = runs > 0 ? malloc((size_t)runs * sizeof(RunRecord)) : NULL;
    if (runs > 0 && !records) {
        die("out of memory");
    }

    uint64_t total_iters = (uint64_t)warmups + (uint64_t)runs;

    if (is_warm) {
        size_t heap_cap = INITIAL_HEAP_CAP;
        uint32_t *dist = malloc((size_t)g.n_nodes * sizeof(uint32_t));
        uint32_t *prev = malloc((size_t)g.n_nodes * sizeof(uint32_t));
        uint64_t *heap = malloc((heap_cap + 1) * sizeof(uint64_t));
        if (!dist || !prev || !heap) {
            die("out of memory");
        }

        for (uint64_t iter = 0; iter < total_iters; iter++) {
            int64_t t0 = now_ns();
            memset(dist, 0, (size_t)g.n_nodes * sizeof(uint32_t));
            init_search_state(src, dist, prev, heap);
            int64_t t_search = now_ns();

            SearchResult res = run_dijkstra_fast(&g, src, dst, dist, prev, &heap, &heap_cap);
            int64_t t_done = now_ns();

            if (iter >= warmups) {
                records[iter - warmups] = (RunRecord){
                    .dist = res.dist,
                    .settled = res.settled,
                    .path_len = res.path_len,
                    .setup_ns = t_search - t0,
                    .search_ns = t_done - t_search,
                    .total_ns = t_done - t0,
                };
            }
        }

        free(heap);
        free(prev);
        free(dist);
    } else {
        for (uint64_t iter = 0; iter < total_iters; iter++) {
            int64_t t0 = now_ns();
            size_t heap_cap = INITIAL_HEAP_CAP;
            uint32_t *dist = calloc(g.n_nodes, sizeof(uint32_t));
            uint32_t *prev = malloc((size_t)g.n_nodes * sizeof(uint32_t));
            uint64_t *heap = malloc((heap_cap + 1) * sizeof(uint64_t));
            if (!dist || !prev || !heap) {
                die("out of memory");
            }
            init_search_state(src, dist, prev, heap);
            int64_t t_search = now_ns();

            SearchResult res = run_dijkstra_fast(&g, src, dst, dist, prev, &heap, &heap_cap);

            free(heap);
            free(prev);
            free(dist);
            int64_t t_done = now_ns();

            if (iter >= warmups) {
                records[iter - warmups] = (RunRecord){
                    .dist = res.dist,
                    .settled = res.settled,
                    .path_len = res.path_len,
                    .setup_ns = t_search - t0,
                    .search_ns = t_done - t_search,
                    .total_ns = t_done - t0,
                };
            }
        }
    }

    for (uint32_t r = 0; r < runs; r++) {
        printf(
            "RUN %u dist=%u settled=%u path_len=%u setup_ns=%" PRId64
            " search_ns=%" PRId64 " total_ns=%" PRId64 "\n",
            r,
            records[r].dist,
            records[r].settled,
            records[r].path_len,
            records[r].setup_ns,
            records[r].search_ns,
            records[r].total_ns
        );
    }

    free(records);
    free_graph(&g);
    return 0;
}

int main(int argc, char **argv) {
    int64_t t_main = now_ns();
    if (argc < 2) {
        die("usage: <dump|spawn|bench> ...");
    }
    if (strcmp(argv[1], "dump") == 0) {
        return cmd_dump(argc, argv);
    }
    if (strcmp(argv[1], "spawn") == 0) {
        return cmd_spawn(argc, argv, t_main);
    }
    if (strcmp(argv[1], "bench") == 0) {
        return cmd_bench(argc, argv);
    }
    die("unknown mode");
    return 1;
}
