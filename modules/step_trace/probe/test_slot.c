#include <assert.h>
#include <stdio.h>
#define STEP_TRACE_TEST
#define ACL_SUCCESS 0
#define ACL_EVENT_RECORDED_STATUS_COMPLETE 1
typedef struct { float time; int ready; } Fake;
typedef Fake *aclrtEvent;
typedef float *aclrtStream;
typedef int aclrtEventRecordedStatus;
static int records, queries, reads, failure;
static int aclrtRecordEvent(aclrtEvent e, aclrtStream stream) {
    ++records; e->time = *stream; e->ready = 0; return failure == 1;
}
static int aclrtQueryEventStatus(aclrtEvent e, int *status) {
    ++queries; *status = e->ready; return failure == 2;
}
static int aclrtEventElapsedTime(float *ms, aclrtEvent a, aclrtEvent b) {
    assert(a->ready && b->ready);
    ++reads; *ms = b->time - a->time; return failure == 3;
}
#include "natural_boundary.h"
/* Identical visible A/B/C despite different upstream propagation.
 * Reposition A after the last upstream wait, keeping the same event count. */
static TraceSample replay(int upstream, int local, int downstream, int narrow) {
    Fake e[3] = {0};
    TraceSlot s = {.events={e,e+1,e+2}};
    float t = narrow ? upstream : 0;
    assert(trace_mark(&s,1,&t,0,3));
    t=upstream+local;
    assert(trace_mark(&s,1,&t,1,3));
    t+=downstream;
    assert(trace_mark(&s,1,&t,2,3));
    e[0].ready=e[1].ready=e[2].ready=1;
    TraceSample out;
    assert(trace_try_read(&s,&out));
    return out;
}

#include "direct_timing.h"
#include <pthread.h>
static void *sync_observer(void *arg) {
    CompletionBridge *b=arg;
    SyncReceipt r=bridge_before(b,b->context,b->stream,b->generation);
    bridge_after(&r,ACL_SUCCESS);
    return NULL;
}

static void test_bridge(void) {
    Fake e[6]={0};
    aclrtEvent handles[]={e,e+1,e+2,e+3,e+4,e+5};
    TracePick plan[]={{1,11},{2,22},{3,33}};
    float t=0, other=0;
    TraceWindow w={0};
    CompletionBridge b={.owner=&w,.context=e,.stream=&t,.generation=5};
    assert(window_bind(&w,e,TRACE_WAIT,plan,handles));
    for (unsigned i=0;i<3;i++) {
        assert(window_mark(&w,e,TRACE_WAIT,plan[i],&t,0));
        assert(!bridge_publish(&b,&w,5,i));
        t++;
        assert(window_mark(&w,e,TRACE_WAIT,plan[i],&t,1));
    }
    assert(!bridge_publish(&b,&w,4,0));
    assert(bridge_publish(&b,&w,5,0));
    assert(!bridge_publish(&b,&w,5,0));
    assert(!bridge_before(&b,e,&other,5).snapshot);
    assert(!bridge_before(&b,e+1,&t,5).snapshot);
    assert(!bridge_before(&b,e,&t,6).snapshot);
    SyncReceipt r=bridge_before(&b,e,&t,5);
    assert(bridge_publish(&b,&w,5,1));
    bridge_after(&r,ACL_SUCCESS);
    assert(bridge_covered(&b)==1);
    TraceInterval result;
    e[0].ready=e[1].ready=1;
    assert(!direct_timing_read(&w,&b,e,4,&result));
    assert(!direct_timing_read(&w,&b,e+1,5,&result));
    assert(!reads);
    assert(direct_timing_read(&w,&b,e,5,&result));
    assert(result.pick.ticket==11 && result.span_ms==1 && result.site==TRACE_WAIT);
    assert(!direct_timing_read(&w,&b,e,5,&result) && reads==1);
    r=bridge_before(&b,e,&t,5);
    bridge_after(&r,42);
    assert(bridge_covered(&b)==1);
    pthread_t thread;
    assert(!pthread_create(&thread,NULL,sync_observer,&b));
    assert(bridge_publish(&b,&w,5,2));
    assert(!pthread_join(thread,NULL));
    unsigned mask=bridge_covered(&b);
    assert(mask==3 || mask==7);
    sync_observer(&b);
    assert(bridge_covered(&b)==7 && records==6 && !queries && reads==1);
    for (int i=2;i<6;i++) e[i].ready=1;
    failure=3;
    assert(!direct_timing_read(&w,&b,e,5,&result) && reads==2);
    failure=0;
    e[5].time=NAN;
    assert(!direct_timing_read(&w,&b,e,5,&result) && reads==3);
    assert(!direct_timing_read(&w,&b,e,5,&result) && reads==3 && !queries);
    records=reads=0;
}
static void test_window(void) {
    Fake e[6]={0};
    aclrtEvent handles[]={e,e+1,e+2,e+3,e+4,e};
    TracePick plan[]={{51,100},{52,101},{53,102}}, other={51,99};
    TraceWindow w={0};
    TraceInterval out;
    float t=0, second=0;
    assert(!window_bind(&w,e,TRACE_COMM,plan,handles));
    handles[5]=e+5;
    assert(window_bind(&w,e,TRACE_COMM,plan,handles));
    assert(!window_bind(&w,e,TRACE_COMM,plan,handles));
    assert(!window_mark(&w,e+1,TRACE_COMM,plan[0],&t,0));
    assert(!window_mark(&w,e,TRACE_WAIT,plan[0],&t,0));
    for (unsigned i=0;i<3;i++) {
        assert(window_mark(&w,e,TRACE_COMM,plan[i],&t,0));
        if (!i) assert(!window_mark(&w,e,TRACE_COMM,other,&t,1));
        t+=i+1;
        assert(window_mark(&w,e,TRACE_COMM,plan[i],&t,1));
    }
    int before=queries+reads+records;
    TraceBoundary b=boundary_begin(&w,e,&second);
    assert(!boundary_end(&b,&w,e,&second,ACL_SUCCESS));
    b=boundary_begin(&w,e,&t);
    assert(!boundary_end(&b,&w,e,&t,42)); /* overflow */
    assert(!boundary_end(&b,&w,e,&t,ACL_SUCCESS));
    b=boundary_begin(&w,e,&t);
    assert(!boundary_end(&b,&w,e+1,&t,ACL_SUCCESS));
    b=boundary_begin(&w,e,&t);
    assert(boundary_end(&b,&w,e,&t,ACL_SUCCESS)==7);
    assert(before==queries+reads+records);
    assert(records==6 && !mock_delayed_read(&w,e,&out) && queries==1);
    for (int i=0;i<6;i++) e[i].ready=1;
    for (int i=1;i<=3;i++) {
        assert(mock_delayed_read(&w,e,&out));
        assert(out.pick.ticket==plan[i%3].ticket && out.span_ms==1+i%3);
    }
    assert(!window_mark(&w,e,TRACE_COMM,plan[0],&t,0));
    assert(!mock_delayed_read(&w,e,&out) && reads==3 && records==6);
    Fake fresh[6]={0};
    for (int i=0;i<6;i++) handles[i]=fresh+i;
    TraceWindow wait={0};
    assert(window_bind(&wait,fresh,TRACE_WAIT,plan,handles));
    assert(window_mark(&wait,fresh,TRACE_WAIT,plan[0],&t,0));
    assert(!window_mark(&wait,fresh,TRACE_WAIT,plan[0],&second,1));
    assert(wait.slot[0].retired);
    assert(window_mark(&wait,fresh,TRACE_WAIT,plan[1],&t,0));
    assert(!window_mark(&wait,fresh,TRACE_WAIT,plan[1],&t,0));
    assert(wait.slot[1].retired);
    assert(window_mark(&wait,fresh,TRACE_WAIT,plan[2],&t,0));
    b=boundary_begin(&wait,fresh,&t);
    assert(window_mark(&wait,fresh,TRACE_WAIT,plan[2],&t,1));
    assert(!boundary_end(&b,&wait,fresh,&t,ACL_SUCCESS));
    b=boundary_begin(&wait,fresh,&t);
    assert(boundary_end(&b,&wait,fresh,&t,ACL_SUCCESS)==4);
    for (int i=0;i<5;i++) assert(!mock_delayed_read(&wait,fresh,&out));
    assert(wait.slot[2].retired && queries==11);
    records=queries=reads=0;
}
#include "cross_stream.h"
static void test_cross(void) {
    Fake e[6]={0};
    aclrtEvent handles[]={e,e+1,e+2,e+3,e+4,e+5};
    TracePick plan[]={{11,1},{12,2},{13,3}};
    float src=0,dst=0,other=0;
    TraceWindow w={0};
    assert(window_bind(&w,e,TRACE_COMM,plan,handles));
    CrossStream x={.consumer={.owner=&w,.context=e,.stream=&dst,.generation=7},
                   .producer=&src};
    DependencyKey k={plan[0],7,88,1,e}, bad=k;
    for (unsigned i=0;i<3;i++) {
        assert(window_mark(&w,e,TRACE_COMM,plan[i],&src,0));
        if (i==1) {
            bad.key=plan[i];
            cross_record(&x,i,bad,&src,ACL_SUCCESS); /* E before B */
        }
        src++;
        assert(window_mark(&w,e,TRACE_COMM,plan[i],&src,1));
    }
    assert(!cross_wait(&x,0,k,&dst,ACL_SUCCESS));
    cross_record(&x,0,k,&src,ACL_SUCCESS);
    bad=k; bad.key.ticket++;
    assert(!cross_wait(&x,0,bad,&dst,ACL_SUCCESS));
    bad=k; bad.handle_serial++;
    assert(!cross_wait(&x,0,bad,&dst,ACL_SUCCESS));
    bad=k; bad.record_serial++;
    assert(!cross_wait(&x,0,bad,&dst,ACL_SUCCESS));
    assert(!cross_wait(&x,0,k,&other,ACL_SUCCESS));
    assert(!cross_wait(&x,0,k,&dst,42));
    SyncReceipt r=bridge_before(&x.consumer,e,&dst,7);
    assert(cross_wait(&x,0,k,&dst,ACL_SUCCESS));
    assert(!cross_wait(&x,0,k,&dst,ACL_SUCCESS));
    bridge_after(&r,ACL_SUCCESS);
    assert(!cross_completed(&x));
    r=bridge_before(&x.consumer,e,&other,7);
    bridge_after(&r,ACL_SUCCESS);
    assert(!cross_completed(&x));
    r=bridge_before(&x.consumer,e,&dst,7);
    bridge_after(&r,42);
    assert(!cross_completed(&x));
    bad=k; bad.key=plan[1];
    assert(!cross_wait(&x,1,bad,&dst,ACL_SUCCESS));
    bad.key=plan[2];
    cross_record(&x,2,bad,&src,ACL_SUCCESS);
    bad.record_serial++;
    cross_record(&x,2,bad,&src,ACL_SUCCESS);
    assert(!cross_wait(&x,2,bad,&dst,ACL_SUCCESS));
    r=bridge_before(&x.consumer,e,&dst,7);
    bridge_after(&r,ACL_SUCCESS);
    assert(cross_completed(&x)==1);
    TraceInterval result;
    e[0].ready=e[1].ready=1;
    assert(!direct_timing_read(&w,&x.consumer,e,7,&result));
    assert(records==6 && !queries && !reads);
    cross_reject(&x,0);
    assert(!cross_completed(&x));
    records=0;
}
int main(void) {
    test_cross();
    test_bridge();
    test_window();
    Fake e[3] = {0};
    TraceSlot init = {.events={e,e+1,e+2}}, s = init;
    TraceSample out = {0};
    float t = 30, other = 0;
    assert(!trace_mark(&s,4,&t,0,3) && !records);
    assert(trace_mark(&s,1,&t,0,3));
    assert(!trace_try_read(&s,&out) && !queries);
    t=120; assert(trace_mark(&s,1,&t,1,3));
    t=140; assert(trace_mark(&s,1,&t,2,3));
    assert(!trace_mark(&s,2,&t,0,3) && records==3);
    e[0].ready=e[1].ready=1;
    assert(!trace_try_read(&s,&out) && !reads);
    e[2].ready=1;
    assert(trace_try_read(&s,&out) && out.step==1 && out.local_span_ms==90 && out.wait_span_ms==20);
    assert(!trace_mark(&s,1,&t,0,2));
    assert(trace_mark(&s,2,&t,0,2));
    t=190; assert(trace_mark(&s,2,&t,1,2));
    e[0].ready=e[1].ready=1;
    assert(trace_try_read(&s,&out) && out.local_span_ms==50 && out.wait_span_ms<0);
    assert(trace_mark(&s,3,&t,0,3));
    assert(!trace_mark(&s,3,&other,1,3) && s.retired);
    s=init;
    assert(trace_mark(&s,1,&t,0,2));
    for(int i=0;i<5;i++) assert(!trace_try_read(&s,&out));
    assert(s.retired);
    for(failure=1;failure<=4;failure++) {
        s=init; t=30;
        trace_mark(&s,1,&t,0,2);
        t=failure==4 ? NAN : 90;
        trace_mark(&s,1,&t,1,2);
        e[0].ready=e[1].ready=1;
        assert(!trace_try_read(&s,&out) && s.retired);
    }
    failure=0; s=init; records=0;
    for(int step=1;step<=128;step++){
        for(int j=0;j<3;j++) {t=j*10; trace_mark(&s,step,&t,j,3);}
        e[0].ready=e[1].ready=e[2].ready=1;
        assert(trace_try_read(&s,&out)==(step<=3));
    }
    assert(records==9);
    int period_records=records;
    TraceSample slow=replay(0,90,20,0), propagated=replay(40,50,20,0);
    assert(slow.local_span_ms==propagated.local_span_ms && slow.wait_span_ms==propagated.wait_span_ms);
    slow=replay(0,90,20,1); propagated=replay(40,50,20,1);
    assert(slow.local_span_ms==90 && propagated.local_span_ms==50);
    assert(slow.wait_span_ms==20 && propagated.wait_span_ms==20);
    printf("mock only: %d records / 128 steps, slot=%zu bytes, sample=%zu bytes\n",
           period_records,sizeof(s),sizeof(out));
}
