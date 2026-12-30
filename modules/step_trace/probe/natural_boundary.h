/* Offline experiment. Observe only existing synchronizations on the same
 * serial owner. No new runtime call, no inference across streams. */
#ifndef STEP_TRACE_NATURAL_BOUNDARY_H
#define STEP_TRACE_NATURAL_BOUNDARY_H
#include "event_window.h"

typedef struct {
    const TraceWindow *owner;
    const void *context;
    aclrtStream stream;
    unsigned mask;
} TraceBoundary;

/* Snapshot BEFORE the framework calls its native stream synchronization.
 * Caller must preserve context/stream generation and window lifetime. */
static inline TraceBoundary boundary_begin(const TraceWindow *w, const void *ctx,
                                          aclrtStream stream) {
    TraceBoundary b={w,ctx,stream,0};
    if (!ctx || ctx!=w->context || !stream) return b;
    for (unsigned i=0;i<TRACE_SHOTS;i++) {
        const TraceSlot *s=&w->slot[i];
        if (!s->retired && s->count==2 && s->stream==stream) b.mask |= 1u<<i;
    }
    return b;
}

/* Consume the snapshot once. A bit proves direct stream coverage only.
 * Raw ACL result required: framework bool may hide overflow. */
static inline unsigned boundary_end(TraceBoundary *b, const TraceWindow *w,
                                    const void *ctx, aclrtStream stream,
                                    int raw_result) {
    unsigned covered=0, mask=b->mask;
    b->mask=0;
    if (raw_result!=ACL_SUCCESS || b->owner!=w || b->context!=ctx ||
        b->stream!=stream) return 0;
    for (unsigned i=0;i<TRACE_SHOTS;i++) {
        const TraceSlot *s=&w->slot[i];
        if ((mask & (1u<<i)) && !s->retired && s->count==2 && s->stream==stream)
            covered |= 1u<<i;
    }
    return covered;
}
#endif
