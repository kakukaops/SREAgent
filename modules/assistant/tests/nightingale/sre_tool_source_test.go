package router

import (
	"context"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/ccfos/nightingale/v6/models"
)

func TestSREToolSources(t *testing.T) {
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
