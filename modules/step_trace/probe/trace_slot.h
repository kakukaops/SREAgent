/* Lab-only. Single owner on the native dispatch thread, one slot per rank.
 * Caller owns distinct, pre-created ACL_EVENT_TIME_LINE events and context.
 * Drain/destroy only after ordinary job teardown has quiesced the stream.
 * No calls from the Python frontend or from concurrent readers. */
#ifndef STEP_TRACE_SLOT_H
#define STEP_TRACE_SLOT_H
#include <stdint.h>
#include <math.h>
#if defined(STEP_TRACE_LAB_ACL)
#error "ACL disabled until target SDK confirms timing without extra synchronization"
#elif !defined(STEP_TRACE_TEST)
#error "Disabled: explicitly select lab ACL or test backend"
#endif

typedef struct {
    aclrtEvent events[3];
    aclrtStream stream;
    uint64_t step;
    unsigned count, goal, polls;
    int retired;
} TraceSlot;

typedef struct {
    uint64_t step;
    float local_span_ms, wait_span_ms; /* negative wait = not measured */
} TraceSample;

/* Preselected points for experiments only. One chosen site per step.
 * Caller filters on run/attempt/group/site/microbatch before invoking.
 * A, B, optional C must be submitted in order on the actual consumer stream. */
static inline int trace_mark_selected(TraceSlot *s, uint64_t step, aclrtStream stream,
                             unsigned point, unsigned goal) {
    if (s->retired || !step) return 0;
    if (point == 0) {
        if (s->count || step <= s->step) return 0;
        if ((goal != 2 && goal != 3) || !stream) return 0;
        for (unsigned i=0; i<goal; ++i) {
            if (!s->events[i]) return 0;
            for (unsigned j=0; j<i; ++j)
                if (s->events[i] == s->events[j]) return 0;
        }
        s->step = step;
        s->goal = goal;
        s->stream = stream;
    } else if (!s->count || s->step != step || s->count == s->goal) {
        return 0;
    }
    if (s->count != point || stream != s->stream || goal != s->goal ||
        aclrtRecordEvent(s->events[point], stream) != ACL_SUCCESS) {
        s->retired = 1;
        return 0;
    }
    ++s->count;
    return 1;
}

/* Legacy experiment schedule only. */
static inline int trace_mark(TraceSlot *s, uint64_t step, aclrtStream stream,
                             unsigned point, unsigned goal) {
    return step && (step-1)%128 < 3 && trace_mark_selected(s,step,stream,point,goal);
}

/* At a later dispatch opportunity. Never spin, sync, reset or overwrite.
 * Retire on errors/timeout; no recovery in the training path. */
static inline int trace_try_read(TraceSlot *s, TraceSample *out) {
    if (s->retired || !s->count) return 0;
    if (++s->polls > 4) { s->retired = 1; return 0; }
    if (s->count != s->goal) return 0;
    for (unsigned i=0; i<s->goal; ++i) {
        aclrtEventRecordedStatus status;
        if (aclrtQueryEventStatus(s->events[i], &status) != ACL_SUCCESS) {
            s->retired = 1;
            return 0;
        }
        if (status != ACL_EVENT_RECORDED_STATUS_COMPLETE) return 0;
    }
    float ms[2] = {-1, -1};
    for (unsigned i=1; i<s->goal; ++i) {
        if (aclrtEventElapsedTime(&ms[i-1], s->events[i-1], s->events[i]) != ACL_SUCCESS ||
            !isfinite(ms[i-1]) || ms[i-1] < 0 || (i == 1 && ms[0] == 0)) {
            s->retired = 1;
            return 0;
        }
    }
    out->step = s->step;
    out->local_span_ms = ms[0];
    out->wait_span_ms = ms[1];
    s->count = s->polls = 0;
    return 1;
}
#endif
