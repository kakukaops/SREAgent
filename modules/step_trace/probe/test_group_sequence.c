#include <assert.h>
#include <stdio.h>
#include "group_sequence.h"

int main(void) {
    StepTraceCounter off = {0}, a = {11, 3, 0, 1}, b = {22, 7, 0, 1}, other = {33, 3, 0, 1};
    assert(!step_trace_submitted(&off, 11, 3, 1, 1));
    for (unsigned i=0; i<100; ++i) {
        assert(!step_trace_submitted(&a, 11, 3, 1, 0));
        assert(!step_trace_submitted(&b, 22, 7, 1, 0));
        if (i%2) assert(!step_trace_submitted(&other, 33, 3, 1, 0));
    }
    assert(step_trace_submitted(&other, 33, 3, 1, 1)==51);
    assert(step_trace_submitted(&a, 11, 3, 1, 1)==101);
    assert(step_trace_submitted(&b, 22, 7, 1, 1)==101);
    /* A missed submission on b shifts the next sample. */
    assert(!step_trace_submitted(&a, 11, 3, 1, 0));
    assert(step_trace_submitted(&a, 11, 3, 1, 1)!=step_trace_submitted(&b, 22, 7, 1, 1));
    assert(!step_trace_submitted(&a, 11, 4, 1, 1) && !a.active);
    assert(!step_trace_submitted(&a, 11, 3, 1, 1));
    assert(!step_trace_submitted(&b, 23, 7, 1, 1) && !b.active);
    assert(!step_trace_submitted(&other, 33, 3, 0, 0) && !other.active);
    StepTraceCounter full = {44, 0, UINT64_MAX, 1};
    assert(!step_trace_submitted(&full, 44, 0, 1, 1) && !full.active);
    printf("counter=%zu bytes, selected=101\n", sizeof(StepTraceCounter));
}
