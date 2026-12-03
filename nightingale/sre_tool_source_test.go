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
		if r.Method != http.MethodPost || r.URL.Path != "/tools/get_training_context" ||
			r.Header.Get("Authorization") != "Bearer local-test-token" {
			t.Errorf("unexpected request received by tool service")
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		_, _ = w.Write([]byte(`{"job_uid":"demo"}`))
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
	if err != nil || len(tools) != 7 {
		t.Fatalf("discover tools: %v, error: %v", tools, err)
	}
	result, err := sources[0].CallTool(ctx, &tools[0], map[string]interface{}{"job_name": "demo-train"})
	if err != nil || result != `{"job_uid":"demo"}` {
		t.Fatalf("unexpected tool result %q, error: %v", result, err)
	}
}
