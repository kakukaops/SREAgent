/* Lab prototype only. One preallocated counter per reviewed communicator
 * incarnation and operation family. SINGLE SERIAL OWNER required before entry.
 * Never infer a total order by racing multiple dispatch threads through here. */
#ifndef STEP_TRACE_GROUP_SEQUENCE_H
#define STEP_TRACE_GROUP_SEQUENCE_H
#include <stdint.h>

typedef struct {
    uint64_t incarnation;  /* unique local binding, not a cross-rank identifier */
    uint64_t stream;
    uint64_t count;
    int active;            /* zero-init disabled; arm only at a verified common origin */
} StepTraceCounter;

/* Called at the serialized API boundary after a submission, including unsampled
 * ones. Zero means no publication. Any gap/failure retires this incarnation.
 * Callers must report known bypasses and errors even on unsampled submissions. */
static inline uint64_t step_trace_submitted(StepTraceCounter *c, uint64_t incarnation,
                                            uint64_t stream, int verified_success, int selected) {
    if (!c->active) return 0;
    if (!incarnation || incarnation != c->incarnation || stream != c->stream ||
        verified_success != 1 || c->count == UINT64_MAX) {
        c->active = 0;
        return 0;
    }
    ++c->count;
    return selected == 1 ? c->count : 0;
}
#endif
