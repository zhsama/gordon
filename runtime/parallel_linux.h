#include <linux/futex.h>
#include "reduce.h"

#define G_POOL __attribute__((section(".gd.pool")))

__attribute__((visibility("hidden"))) long g_spawn(void *stack, int *tid);

#if defined(__aarch64__) || defined(__riscv) || defined(__loongarch__)
#include "spawn_risc.h"
#elif defined(__i386__) || defined(__arm__)
#include "spawn_legacy.h"
#elif defined(__powerpc64__) || defined(__s390x__)
#include "spawn_mainframe.h"
#endif

// The child starts with its stack pointer at the base of this record.
typedef struct {
    _Alignas(16) union {
        uint64_t task[3];
        uint64_t partial;
    };
    uint64_t (*worker)(uint64_t);
    int tid;
} GThread;

G_POOL __attribute__((used, noinline, visibility("hidden")))
_Noreturn void g_child(void *arg) {
    GThread *thread = arg;
    thread->partial = thread->worker((uint64_t)(uintptr_t)thread->task);
    // Publish both halves of the result before the kernel clears tid on exit.
    __atomic_thread_fence(__ATOMIC_RELEASE);
    // Only this worker may exit. The runtime exit() terminates the thread group.
    g_syscall(SYS_exit, 0, 0, 0, 0, 0, 0);
    __builtin_unreachable();
}

G_POOL static uint64_t g_schedule_linux(uint64_t lo, uint64_t hi, const uint64_t *captures,
                                        uint64_t (*worker)(uint64_t), uint64_t count, uint64_t op) {
    enum { stack_size = 128 * 1024 };
    size_t bytes = (size_t)(count - 1) * stack_size;
    unsigned char *stacks = g_new_block(bytes);
    unsigned char *top = stacks;
    while (stacks && count > 1) {
        uint64_t next = lo + (hi - lo) / count;
        GThread *thread = (GThread *)(top + stack_size - sizeof *thread);
        thread->task[0] = lo;
        thread->task[1] = next;
        thread->task[2] = (uintptr_t)captures;
        thread->worker = worker;
        // CLONE_CHILD_CLEARTID may clear this word before the parent returns.
        thread->tid = 1;
        if (g_spawn(thread, &thread->tid) < 0) break;
        top += stack_size;
        lo = next;
        --count;
    }

    // The caller owns the entire unstarted suffix, even if mmap or clone failed.
    uint64_t task[3] = {lo, hi, (uintptr_t)captures};
    uint64_t result = worker((uint64_t)(uintptr_t)task);

    while (top != stacks) {
        GThread *thread = (GThread *)(top - sizeof *thread);
        // The kernel uses a shared wake. Recheck after EINTR, EAGAIN or a spurious wake.
        while (__atomic_load_n(&thread->tid, __ATOMIC_ACQUIRE))
            g_syscall(SYS_futex, (long)&thread->tid, FUTEX_WAIT, 1, 0, 0, 0);
        result = gd_merge(op, thread->partial, result);
        top -= stack_size;
    }
    if (stacks) g_unmap(stacks, bytes);
    return result;
}
