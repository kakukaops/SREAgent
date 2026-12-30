/* Lab only. Zero-initialized, single dispatch owner, one site and context.
 * Bind once per allocation. Never copy, re-arm or share event handles.
 * Each ticket identifies one planned operation occurrence in this attempt. */
#ifndef STEP_TRACE_WINDOW_H
#define STEP_TRACE_WINDOW_H
#include "trace_slot.h"
enum { TRACE_SHOTS = 3 };
typedef enum { TRACE_COMM = 1, TRACE_WAIT = 2 } TraceSite;
typedef struct { uint64_t step, ticket; } TracePick;
typedef struct {
    TraceSlot slot[TRACE_SHOTS];
    TracePick pick[TRACE_SHOTS];
    const void *context;
    TraceSite site;
    unsigned cursor;
} TraceWindow;
typedef struct { TracePick pick; TraceSite site; float span_ms; } TraceInterval;

static inline int window_bind(TraceWindow *w, const void *ctx, TraceSite site,
                              const TracePick *plan, const aclrtEvent *events) {
    if (w->context || !ctx || !plan || !events ||
        (site != TRACE_COMM && site != TRACE_WAIT)) return 0;
    for (unsigned i=0; i<TRACE_SHOTS; ++i) {
        if (!plan[i].step || !plan[i].ticket ||
            (i && plan[i].step <= plan[i-1].step)) return 0;
        for (unsigned j=0; j<i; ++j)
            if (plan[i].ticket == plan[j].ticket) return 0;
    }
    for (unsigned i=0; i<2*TRACE_SHOTS; ++i) {
        if (!events[i]) return 0;
        for (unsigned j=0; j<i; ++j) if (events[i]==events[j]) return 0;
    }
    for (unsigned i=0; i<TRACE_SHOTS; ++i) {
        w->pick[i]=plan[i];
        w->slot[i].events[0]=events[2*i];
        w->slot[i].events[1]=events[2*i+1];
    }
    w->site=site;
    w->context=ctx;
    return 1;
}

static inline int window_mark(TraceWindow *w, const void *ctx, TraceSite site,
                              TracePick key, aclrtStream stream, unsigned point) {
    if (!ctx || ctx!=w->context || site!=w->site) return 0;
    for (unsigned i=0; i<TRACE_SHOTS; ++i) {
        if (key.step!=w->pick[i].step || key.ticket!=w->pick[i].ticket) continue;
        TraceSlot *s=&w->slot[i];
        if (point>1 || point!=s->count || !stream) {
            s->retired=1;
            return 0;
        }
        return trace_mark_selected(s,key.step,stream,point,2);
    }
    return 0;
}

/* Legacy mock for delayed queries only. Not an SDK timing contract. */
static inline int mock_delayed_read(TraceWindow *w, const void *ctx, TraceInterval *out) {
    if (!ctx || ctx!=w->context || !out) return 0;
    for (unsigned n=0; n<TRACE_SHOTS; ++n) {
        unsigned i=w->cursor;
        w->cursor=(i+1)%TRACE_SHOTS;
        TraceSlot *s=&w->slot[i];
        if (s->retired || s->count!=2) continue;
        TraceSample sample;
        if (!trace_try_read(s,&sample)) return 0;
        s->retired=1;
        out->pick=w->pick[i];
        out->site=w->site;
        out->span_ms=sample.local_span_ms;
        return 1;
    }
    return 0;
}
#endif
