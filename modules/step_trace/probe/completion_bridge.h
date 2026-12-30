/* CPU experiment only. One immutable binding per attempt/rank/context/stream
 * generation/site/window. Single launch writer, single sync observer.
 * No window access on the observer. Quiesce both before destroying binding. */
#ifndef STEP_TRACE_COMPLETION_BRIDGE_H
#define STEP_TRACE_COMPLETION_BRIDGE_H
#include <stdatomic.h>
#include "event_window.h"
#if ATOMIC_INT_LOCK_FREE != 2
#error "Experiment requires lock-free unsigned atomics"
#endif
typedef struct {
    const TraceWindow *owner;
    const void *context;
    aclrtStream stream;
    uint64_t generation;
    atomic_uint submitted, covered;
} CompletionBridge;

typedef struct {
    CompletionBridge *bridge;
    unsigned snapshot;
} SyncReceipt;

/* The owner freezes both events after publication. Never reuse a bit. */
static inline int bridge_publish(CompletionBridge *b, const TraceWindow *w,
                                 uint64_t generation, unsigned i) {
    if (w!=b->owner || !generation || generation!=b->generation || i>=TRACE_SHOTS ||
        !b->context || w->context!=b->context || !b->stream) return 0;
    const TraceSlot *s=&w->slot[i];
    if (s->retired || s->count!=2 || s->stream!=b->stream) return 0;
    unsigned old=atomic_load_explicit(&b->submitted,memory_order_relaxed);
    if (old & (1u<<i)) return 0;
    atomic_store_explicit(&b->submitted,old|(1u<<i),memory_order_release);
    return 1;
}

/* Same observer brackets the existing ACL call. */
static inline SyncReceipt bridge_before(CompletionBridge *b, const void *ctx,
                                        aclrtStream stream, uint64_t generation) {
    SyncReceipt r={b,0};
    if (generation && b->generation==generation && ctx==b->context && stream==b->stream)
        r.snapshot=atomic_load_explicit(&b->submitted,memory_order_acquire);
    return r;
}

static inline void bridge_after(SyncReceipt *r, int raw_result) {
    if (r->snapshot && raw_result==ACL_SUCCESS)
        atomic_store_explicit(&r->bridge->covered,r->snapshot,memory_order_release);
    r->snapshot=0;
}

/* Owner only. A bit permits further SDK checks, never implies a duration. */
static inline unsigned bridge_covered(const CompletionBridge *b) {
    return atomic_load_explicit(&b->covered,memory_order_acquire);
}
#endif
