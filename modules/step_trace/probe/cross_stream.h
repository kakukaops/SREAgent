/* CPU-only. One launch owner, one preselected consumer per binding.
 * Record and wait callbacks run inline on that owner AFTER native calls.
 * Observe every new record/reset of the selected dependency until wait.
 * Use fresh serials, never addresses. No runtime handles retained for E. */
#ifndef STEP_TRACE_CROSS_STREAM_H
#define STEP_TRACE_CROSS_STREAM_H
#include "completion_bridge.h"

typedef struct {
    TracePick key;
    uint64_t binding, handle_serial, record_serial;
    const void *context;
} DependencyKey;

typedef struct {
    CompletionBridge consumer; /* stream is the existing wait destination */
    aclrtStream producer;
    DependencyKey recorded[TRACE_SHOTS];
    unsigned rejected;
} CrossStream;

static inline int cross_matches(const CrossStream *x, unsigned i, DependencyKey k) {
    const TraceWindow *w=x->consumer.owner;
    return i<TRACE_SHOTS && w && w->site==TRACE_COMM && k.context &&
        k.context==w->context && k.context==x->consumer.context &&
        k.binding && k.binding==x->consumer.generation &&
        k.handle_serial && k.record_serial && x->producer &&
        x->consumer.stream && x->consumer.stream!=x->producer &&
        k.key.ticket==w->pick[i].ticket && k.key.step==w->pick[i].step &&
        !(x->rejected & (1u<<i));
}

/* Also call for reset, failed record, or broken lifecycle before wait. */
static inline void cross_reject(CrossStream *x, unsigned i) {
    if (i<TRACE_SHOTS) x->rejected |= 1u<<i;
}

static inline void cross_record(CrossStream *x, unsigned i, DependencyKey k,
                                aclrtStream source, int result) {
    if (i>=TRACE_SHOTS) return;
    if (!cross_matches(x,i,k) || result!=ACL_SUCCESS || source!=x->producer ||
        x->recorded[i].record_serial) {
        cross_reject(x,i);
        return;
    }
    const TraceSlot *s=&x->consumer.owner->slot[i];
    if (s->count!=2 || s->retired || s->stream!=source) {
        cross_reject(x,i);
        return;
    }
    x->recorded[i]=k;
}

static inline int cross_wait(CrossStream *x, unsigned i, DependencyKey k,
                             aclrtStream destination, int result) {
    if (!cross_matches(x,i,k) || destination!=x->consumer.stream ||
        result!=ACL_SUCCESS || x->recorded[i].handle_serial!=k.handle_serial ||
        x->recorded[i].record_serial!=k.record_serial) return 0;
    unsigned old=atomic_load_explicit(&x->consumer.submitted,memory_order_relaxed);
    if (old & (1u<<i)) return 0;
    atomic_store_explicit(&x->consumer.submitted,old|(1u<<i),memory_order_release);
    return 1;
}

/* Owner only. Indirect completion is never a timing API permission. */
static inline unsigned cross_completed(const CrossStream *x) {
    unsigned mask=bridge_covered(&x->consumer) & ~x->rejected;
    for (unsigned i=0;i<TRACE_SHOTS;i++)
        if ((mask & (1u<<i)) && x->consumer.owner->slot[i].retired)
            mask &= ~(1u<<i);
    return mask;
}
#endif
