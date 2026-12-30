package router

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/ccfos/nightingale/v6/aiagent"
	"github.com/ccfos/nightingale/v6/models"
)

func TestSREToolSources(t *testing.T) {
	t.Setenv("SRE_INSPECTION_REGISTRY", "")
	t.Setenv("SRE_DIAGNOSIS_MODULES", "cluster_inspection,step_trace")
	service := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost ||
			r.Header.Get("Authorization") != "Bearer local-test-token" {
			t.Errorf("unexpected request received by tool service")
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		switch r.URL.Path {
		case "/tools/get_training_context":
			_, _ = w.Write([]byte(`{"job_uid":"demo"}`))
		case "/tools/analyze_fault_window":
			_, _ = w.Write([]byte(`{"status":"available"}`))
		default:
			t.Errorf("unexpected tool path %q", r.URL.Path)
			w.WriteHeader(http.StatusNotFound)
		}
	}))
	defer service.Close()
	t.Setenv("SRE_TOOLS_URL", service.URL)
	t.Setenv("SRE_TOOLS_TOKEN", "local-test-token")
	t.Setenv("SRE_TOOLS_USERS", " operator , ")
	if sources := SREToolSources(nil, &models.User{Username: "other-user"}); len(sources) != 0 {
		t.Fatalf("unexpected access to SRE tools")
	}
	sources := SREToolSources(nil, &models.User{Username: "operator"})
	if len(sources) != 1 {
		t.Fatalf("got %d tool sources", len(sources))
	}
	ctx := context.Background()
	tools, err := sources[0].DiscoverTools(ctx)
	if err != nil || len(tools) != 11 {
		t.Fatalf("discover tools: %v, error: %v", tools, err)
	}
	result, err := sources[0].CallTool(ctx, &tools[0], map[string]interface{}{"job_name": "demo-train"})
	if err != nil || result != `{"job_uid":"demo"}` {
		t.Fatalf("unexpected tool result %q, error: %v", result, err)
	}
	for _, tool := range tools {
		if tool.Name != "analyze_fault_window" {
			continue
		}
		if len(tool.Parameters) != 6 || tool.Parameters[5].Name != "event_time" || tool.Parameters[5].Required {
			t.Fatalf("expected exact Step identity and an optional event time, got %v", tool.Parameters)
		}
		result, err := sources[0].CallTool(ctx, &tool, map[string]interface{}{
			"cluster_id": "demo", "namespace": "training", "run_id": "run", "attempt_id": "first", "step_id": "2",
		})
		if err != nil || result != `{"status":"available"}` {
			t.Fatalf("unexpected fault-window result %q, error: %v", result, err)
		}
		return
	}
	t.Fatal("fault-window tool is not registered")
}

func TestSREModuleSelection(t *testing.T) {
	for _, name := range []string{"cluster_inspection", "step_trace"} {
		t.Setenv("SRE_DIAGNOSIS_MODULES", name)
		if sreToolEnabled("query_k8s") != (name == "cluster_inspection") ||
			sreToolEnabled("analyze_fault_window") != (name == "step_trace") ||
			!sreToolEnabled("get_training_topology") {
			t.Fatalf("unexpected tool registration for %s", name)
		}
	}
}

func TestInspectionTools(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
		if req.Header.Get("X-SRE-N9E-User") != "6f70657261746f72" || req.Header.Get("Authorization") != "Bearer test" {
			t.Error("missing authenticated actor")
		}
		_, _ = w.Write([]byte(`{"state":"queued"}`))
	}))
	defer srv.Close()
	t.Setenv("SRE_TOOLS_USERS", "operator")
	t.Setenv("SRE_TOOLS_TOKEN", "test")
	t.Setenv("SRE_TOOLS_URL", srv.URL)
	t.Setenv("SRE_INSPECTION_REGISTRY", "/input/registry.json")
	t.Setenv("SRE_DIAGNOSIS_MODULES", "cluster_inspection")
	src := SREToolSources(nil, &models.User{Username: "operator"})[0]
	ctx := context.Background()
	tools, err := src.DiscoverTools(ctx)
	if err != nil {
		t.Fatal(err)
	}
	want := map[string]bool{"get_inspection_brief": true, "list_inspection_plans": true, "investigate_training_job": true, "list_cluster_inspections": true, "get_inspection_diagnosis": true,
		"start_cluster_inspection": true, "get_inspection_status": true,
		"get_inspection_summary": true, "get_inspection_evidence": true}
	for _, tool := range tools {
		if !want[tool.Name] {
			continue
		}
		delete(want, tool.Name)
		if _, err := src.CallTool(ctx, &tool, map[string]interface{}{}); err != nil {
			t.Fatal(err)
		}
	}
	if len(want) != 0 {
		t.Fatal(want)
	}
	t.Setenv("SRE_DIAGNOSIS_MODULES", "step_trace")
	if sreToolEnabled("start_cluster_inspection") {
		t.Error("unexpected inspection route")
	}
}

func TestInspectionAttachment(t *testing.T) {
	const task = "1234567890abcdef1234567890abcdef"
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/inspections/report" || r.Method != "POST" || r.Header.Get("X-SRE-N9E-User") != "6f7073" || r.Header.Get("Authorization") != "Bearer secret" {
			t.Error("invalid report request")
		}
		_, _ = w.Write([]byte("<!doctype html><title>report</title>"))
	}))
	defer srv.Close()
	t.Setenv("SRE_TOOLS_USERS", "ops")
	t.Setenv("SRE_TOOLS_URL", srv.URL)
	t.Setenv("SRE_TOOLS_TOKEN", "secret")
	t.Setenv("SRE_INSPECTION_REGISTRY", "/input/registry.json")
	t.Setenv("SRE_DIAGNOSIS_MODULES", "cluster_inspection")
	request := httptest.NewRequest(http.MethodGet, "/", nil)
	for _, test := range []struct {
		owner string
		task  string
		want  int
	}{{"ops", task, 200}, {"other", task, 404}, {"ops", "../private", 404}} {
		w := httptest.NewRecorder()
		SREInspectionReport(w, request, &models.User{Username: test.owner}, test.task)
		if w.Code != test.want || w.Header().Get("Cache-Control") != "no-store" {
			t.Errorf("unexpected response %d for %s", w.Code, test.owner)
		}
		if w.Code == 200 && w.Header().Get("Content-Disposition") != "attachment; filename=inspection-"+task+".html" {
			t.Error("report must be downloaded")
		}
	}
}

func TestSREInspectionInterval(t *testing.T) {
	for value, want := range map[string]int{"": 10, "1": 1, "25": 25, "120": 120, "0": 0, "-1": 0, "121": 0, "bad": 0} {
		t.Setenv("SRE_INSPECTION_POLL_SECONDS", value)
		got, err := inspectionInterval()
		if (err != nil) != (want == 0) || got != time.Duration(want)*time.Second {
			t.Fatal(value, got, err)
		}
	}
}

func TestSRETrackPreset(t *testing.T) {
	t.Setenv("SRE_INSPECTION_POLL_SECONDS", "1")
	t.Setenv("SRE_INSPECTION_REGISTRY", "enabled")
	t.Setenv("SRE_DIAGNOSIS_MODULES", "cluster_inspection")
	var calls []string
	var started time.Time
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		name := strings.TrimPrefix(r.URL.Path, "/tools/")
		calls = append(calls, name)
		if name == "start_cluster_inspection" {
			started = time.Now()
			w.Write([]byte(`{"task_id":"abc","state":"queued"}`))
			return
		}
		var args map[string]string
		if json.NewDecoder(r.Body).Decode(&args) != nil || args["task_id"] != "abc" || time.Since(started) < time.Second {
			t.Error("wrong task or polling before configured interval")
		}
		switch name {
		case "get_inspection_status":
			w.Write([]byte(`{"task_id":"abc","state":"completed","processed_batches":6,"planned_batches":6}`))
		case "get_inspection_brief":
			w.Write([]byte(`{"task_id":"abc","state":"completed","alerts":{"coverage":"not_configured"},"logs":{"gaps":{"history":3}},"findings":[{"switch_uid":"leaf","relation":"shared"}],"next_position":1}`))

		}
	}))
	defer srv.Close()
	s := &sreToolSource{endpoint: srv.URL, client: srv.Client()}
	stream := make(chan *aiagent.StreamChunk, 5)
	ctx := withInspectionProgress(context.Background(), stream)
	for i := 0; i < 2; i++ {
		got, err := s.CallTool(ctx, &aiagent.AgentTool{Name: "start_cluster_inspection"}, map[string]interface{}{"last_minutes": 15, "plan_id": "a3-inspection"})
		if err != nil || !json.Valid([]byte(got)) || len(got) > aiagent.ToolOutputMaxBytes ||
			!strings.Contains(got, "next_position") || !strings.Contains(got, "history") || !strings.Contains(got, "shared") ||
			!strings.Contains(got, "not_configured") {
			t.Fatal(got, err)
		}
	}
	if strings.Join(calls, ",") != "start_cluster_inspection,get_inspection_status,get_inspection_brief" ||
		len(stream) != 2 || (<-stream).Type != aiagent.StreamTypeToolCall {
		t.Fatal(calls)
	}
}

func TestSRETrackingStops(t *testing.T) {
	s := &sreToolSource{}
	turn := &inspectionTurn{stream: make(chan *aiagent.StreamChunk, 4), interval: time.Minute}
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	for _, state := range []string{"running", "failed", "interrupted"} {
		got, err := s.trackInspection(ctx, turn, `{"task_id":"xyz","state":"`+state+`"}`)
		if err != nil || !strings.Contains(got, "xyz") || !strings.Contains(got, "do_not_resubmit") {
			t.Fatal(got, err)
		}
	}
}
