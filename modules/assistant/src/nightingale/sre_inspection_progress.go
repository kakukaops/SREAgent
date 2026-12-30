package router

import (
	"context"
	"encoding/json"
	"fmt"
	"os"
	"strconv"
	"sync"
	"time"

	"github.com/ccfos/nightingale/v6/aiagent"
)

// Each native chat turn has its own stream. Never write the router's message
// snapshot concurrently or leave a polling goroutine behind after cancellation.
type inspectionTurnKey struct{}

type inspectionTurn struct {
	stream   chan<- *aiagent.StreamChunk
	interval time.Duration
	once     sync.Once
	result   string
	err      error
}

func inspectionInterval() (time.Duration, error) {
	value := os.Getenv("SRE_INSPECTION_POLL_SECONDS")
	if value == "" {
		return 10 * time.Second, nil
	}
	n, err := strconv.Atoi(value)
	if err != nil || n < 1 || n > 120 {
		return 0, fmt.Errorf("SRE_INSPECTION_POLL_SECONDS must be 1..120")
	}
	return time.Duration(n) * time.Second, nil
}

func withInspectionProgress(ctx context.Context, stream chan<- *aiagent.StreamChunk) context.Context {
	interval, err := inspectionInterval()
	return context.WithValue(ctx, inspectionTurnKey{}, &inspectionTurn{stream: stream, interval: interval, err: err})
}

type inspectionProgress struct {
	ID      string `json:"task_id"`
	State   string `json:"state"`
	Done    int    `json:"processed_batches"`
	Total   int    `json:"planned_batches"`
	Gaps    int    `json:"incomplete_batches"`
	Cluster string `json:"cluster_id"`
	Source  string `json:"source"`
	Start   int64  `json:"start_ms"`
	End     int64  `json:"end_ms"`
}

func (turn *inspectionTurn) update(ctx context.Context, text string) {
	select {
	case turn.stream <- &aiagent.StreamChunk{Type: aiagent.StreamTypeToolCall, Content: text, Timestamp: time.Now().UnixMilli()}:
	case <-ctx.Done():
	}
}

func (s *sreToolSource) trackInspection(ctx context.Context, turn *inspectionTurn, initial string) (string, error) {
	var job inspectionProgress
	if json.Unmarshal([]byte(initial), &job) != nil || job.ID == "" {
		return "", fmt.Errorf("submission status unknown; check list_cluster_inspections, do not resubmit")
	}
	// Leave time for the final model response even when the backend is slow.
	until := time.Now().Add(270 * time.Second)
	if deadline, ok := ctx.Deadline(); ok && deadline.Add(-30*time.Second).Before(until) {
		until = deadline.Add(-30 * time.Second)
	}
	ctx, cancel := context.WithDeadline(ctx, until)
	defer cancel()
	args := map[string]interface{}{"task_id": job.ID}
	stop := func(reason string) (string, error) {
		body, _ := json.Marshal(map[string]interface{}{"task_id": job.ID, "last_known_state": job.State,
			"tracking_stopped": reason, "do_not_resubmit": true})
		return string(body), nil
	}
	for job.State == "running" || job.State == "queued" {
		step := fmt.Sprintf("巡检进度 %d/%d 批 · 缺口 %d 批 · 任务 %s", job.Done, job.Total, job.Gaps, job.ID)
		if job.State == "queued" {
			step = "巡检已排队 · 任务 " + job.ID
		} else if job.Total > 0 && job.Done == job.Total {
			step = "巡检批次已处理，正在汇总 · 任务 " + job.ID
		}
		turn.update(ctx, step)
		select {
		case <-ctx.Done():
			return stop(ctx.Err().Error())
		case <-time.After(turn.interval):
		}
		raw, err := s.requestTool(ctx, "get_inspection_status", args)
		var next inspectionProgress
		if err != nil || json.Unmarshal([]byte(raw), &next) != nil || next.ID != job.ID {
			return stop("status unavailable")
		}
		job = next
	}
	if job.State != "completed" {
		return stop("task ended without a completed report")
	}
	turn.update(ctx, "巡检完成，正在读取报告 · 任务 "+job.ID)
	// The service budgets the report before serialization, including scope,
	// every source's coverage, and a cursor for remaining objects.
	raw, err := s.requestTool(ctx, "get_inspection_brief", args)
	var report inspectionProgress
	if err != nil || len(raw) > aiagent.ToolOutputMaxBytes || json.Unmarshal([]byte(raw), &report) != nil ||
		report.ID != job.ID || report.State != "completed" {
		return stop("get_inspection_brief unavailable")
	}
	return raw, nil
}
