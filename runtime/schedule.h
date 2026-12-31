// The native emitters call one uniform two-word ABI, even on ILP32.
// Only this adapter converts between language words and C pointers.
typedef uint64_t (*GWorker)(uint64_t);

#ifndef G_POOL
#define GORDAN_PARALLEL_STATIC
#include "parallel.c"

static G g_dispatch(G lo, G hi, const G *context) {
    GWorker worker = (GWorker)(uintptr_t)context[0];
    G task[3] = {lo, hi, context[1]};
    return worker((uintptr_t)task);
}
#else
G_POOL
#endif
G gd_schedule(G frame, G address) {
    const G *args = (const G *)(uintptr_t)frame;
    const G lo = args[0], hi = args[1], grain = args[3];
    const G limit = args[2] & 255, op = args[2] >> 8;
    const G *captures = args + 5;
    GWorker worker = (GWorker)(uintptr_t)address;
    if (gi(lo) >= gi(hi)) return gd_identity(op);

    // An invalid bound may be guarded in the body. In that case retain
    // signed iteration order, including the timing of any checked access.
    if (gi(lo) < 0 || hi - lo < 2 * grain) goto serial;
    for (G mask = args[4], i = 0; mask; ++i, mask >>= 1)
        if ((mask & 1) && hi > g_len(captures[i])) goto serial;
#ifdef G_POOL
    G count = (hi - lo) / grain;
    return g_schedule_linux(lo, hi, captures, worker, count < limit ? count : limit, op);
#else
    G context[2] = {address, (uintptr_t)captures};
    return gd_reduce(lo, hi, context, g_dispatch, limit, grain, op);
#endif

serial: {
    G task[3] = {lo, hi, (uintptr_t)captures};
    return worker((uintptr_t)task);
}
}
