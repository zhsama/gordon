#if !defined(_WIN32) && !defined(_POSIX_C_SOURCE)
#define _POSIX_C_SOURCE 200809L
#endif
#include <stdint.h>
#include <stdlib.h>
#include "reduce.h"

typedef uint64_t (*gd_reduce_worker)(uint64_t, uint64_t, const uint64_t *);

#if !defined(__wasi__) && !defined(__wasip1__)
#ifdef _WIN32
#include <windows.h>
#else
#include <pthread.h>
#endif

struct gd_parallel_task {
    uint64_t lo, hi;
    const uint64_t *context;
    gd_reduce_worker worker;
    uint64_t partial;
#ifdef _WIN32
    HANDLE thread;
#else
    pthread_t thread;
#endif
};

#ifdef _WIN32
static DWORD WINAPI gd_parallel_run(void *arg) {
#else
static void *gd_parallel_run(void *arg) {
#endif
    struct gd_parallel_task *task = arg;
    task->partial = task->worker(task->lo, task->hi, task->context);
    return 0;
}
#endif

#ifndef GORDAN_PARALLEL_STATIC
uint64_t gd_reduce(uint64_t start, uint64_t end, const uint64_t *context,
                   gd_reduce_worker worker, uint64_t max_workers, uint64_t grain, uint64_t op);
#else
static inline
#endif
uint64_t gd_reduce(uint64_t start, uint64_t end, const uint64_t *context,
                   gd_reduce_worker worker, uint64_t max_workers, uint64_t grain, uint64_t op) {
    if (start >= end) return gd_identity(op);
#if defined(__wasi__) || defined(__wasip1__)
    (void)max_workers;
    (void)grain;
#else
    // Generated workers use less than 64 KiB. Leave room for thread startup.
    enum { limit = 64, stack_size = 128 * 1024 };
    uint64_t length = end - start;
    uint64_t count = length / grain;
    if (count > max_workers) count = max_workers;
    if (count > limit) count = limit;
    if (count < 2) goto serial;

#ifndef _WIN32
    pthread_attr_t attr;
    if (pthread_attr_init(&attr)) goto serial;
    if (pthread_attr_setstacksize(&attr, stack_size)) {
        pthread_attr_destroy(&attr);
        goto serial;
    }
#endif

    struct gd_parallel_task tasks[limit - 1];
    uint64_t width = length / count, extra = length % count;
    unsigned started = 0;
    while (started + 1 < count) {
        struct gd_parallel_task *task = &tasks[started];
        task->lo = start;
        task->hi = start + width + (started < extra);
        task->context = context;
        task->worker = worker;
#ifdef _WIN32
        task->thread = CreateThread(NULL, stack_size, gd_parallel_run, task,
                                    STACK_SIZE_PARAM_IS_A_RESERVATION, NULL);
        if (!task->thread) break;
#else
        if (pthread_create(&task->thread, &attr, gd_parallel_run, task)) break;
#endif
        // Only a successful launch transfers ownership of this interval.
        start = task->hi;
        ++started;
    }
#ifndef _WIN32
    pthread_attr_destroy(&attr);
#endif
    // Only the caller of gd_reduce combines this result with the original accumulator.
    uint64_t result = worker(start, end, context);

    // Returning with a live worker would invalidate its task and context.
    while (started) {
        struct gd_parallel_task *task = &tasks[--started];
#ifdef _WIN32
        if (WaitForSingleObject(task->thread, INFINITE) != WAIT_OBJECT_0) abort();
        CloseHandle(task->thread);
#else
        if (pthread_join(task->thread, NULL)) abort();
#endif
        result = gd_merge(op, task->partial, result);
    }
    return result;
serial:
#endif
    return worker(start, end, context);
}

#ifndef GORDAN_PARALLEL_STATIC
// Saved LLVM modules use a void callback, which cannot be called as a reduction.
typedef void (*gd_parallel_worker)(uint64_t, uint64_t, const uint64_t *);

struct gd_parallel_legacy {
    const uint64_t *context;
    gd_parallel_worker worker;
};

static uint64_t gd_parallel_adapt(uint64_t lo, uint64_t hi, const uint64_t *arg) {
    const struct gd_parallel_legacy *legacy = (const struct gd_parallel_legacy *)(uintptr_t)*arg;
    legacy->worker(lo, hi, legacy->context);
    return 0;
}

void gd_parallel(uint64_t start, uint64_t end, const uint64_t *context,
                 gd_parallel_worker worker, uint64_t max_workers, uint64_t grain);

void gd_parallel(uint64_t start, uint64_t end, const uint64_t *context,
                 gd_parallel_worker worker, uint64_t max_workers, uint64_t grain) {
    const struct gd_parallel_legacy legacy = {context, worker};
    const uint64_t address = (uintptr_t)&legacy;
    gd_reduce(start, end, &address, gd_parallel_adapt, max_workers, grain, 0);
}
#endif
