/* CPU-only contract test. A caller may attach this bridge only to the
 * pre-existing, SDK-qualified synchronization of the recording stream.
 * No ACL implementation until the installed SDK and overhead are verified. */
#ifndef STEP_TRACE_DIRECT_TIMING_H
#define STEP_TRACE_DIRECT_TIMING_H
#include "completion_bridge.h"
#ifndef STEP_TRACE_TEST
#error "No production timing reader"
#endif

/* Same launch owner as window_mark. Check only a previously published pair.
 * A matching stream is required even when another bridge has the same owner,
 * context, generation and covered bit (cross-stream progress). */
static inline int direct_timing_read(TraceWindow *w, const CompletionBridge *b,
                                     const void *ctx, uint64_t generation,
                                     TraceInterval *out) {
    if (!w || !b || !out || !ctx || !generation || !b->stream ||
        w!=b->owner || ctx!=b->context || ctx!=w->context ||
        generation!=b->generation) return 0;
    const unsigned covered=bridge_covered(b);
    for (unsigned n=0;n<TRACE_SHOTS;n++) {
        const unsigned i=w->cursor;
        w->cursor=(i+1)%TRACE_SHOTS;
        TraceSlot *s=&w->slot[i];
        if (!(covered & (1u<<i)) || s->retired || s->count!=2 ||
            s->goal!=2 || s->stream!=b->stream || s->step!=w->pick[i].step)
            continue;
        s->retired=1;
        float ms=-1;
        if (aclrtEventElapsedTime(&ms,s->events[0],s->events[1])!=ACL_SUCCESS ||
            !isfinite(ms) || ms<=0) return 0;
        out->pick=w->pick[i];
        out->site=w->site;
        out->span_ms=ms;
        return 1;
    }
    return 0;
}
#endif
