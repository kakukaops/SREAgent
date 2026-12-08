package router

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"os"
	"strings"
	"time"

	"github.com/ccfos/nightingale/v6/aiagent"
	"github.com/ccfos/nightingale/v6/models"
)

type sreToolSource struct {
	endpoint string
	token    string
	client   *http.Client
}

func SREToolSources(_ *models.AIAgent, user *models.User) []aiagent.ToolSource {
	endpoint := strings.TrimRight(os.Getenv("SRE_TOOLS_URL"), "/")
	token := os.Getenv("SRE_TOOLS_TOKEN")
	if user == nil || endpoint == "" || token == "" {
		return nil
	}
	for _, username := range strings.Split(os.Getenv("SRE_TOOLS_USERS"), ",") {
		if username = strings.TrimSpace(username); username != "" && username == user.Username {
			return []aiagent.ToolSource{&sreToolSource{
				endpoint: endpoint,
				token:    token,
				client: &http.Client{
					Timeout: 20 * time.Second,
					CheckRedirect: func(_ *http.Request, _ []*http.Request) error {
						return http.ErrUseLastResponse
					},
				},
			}}
		}
	}
	return nil
}

func (*sreToolSource) DiscoverTools(_ context.Context) ([]aiagent.AgentTool, error) {
	job := aiagent.ToolParameter{Name: "job_name", Type: "string", Required: true, Description: "Training job name in the configured namespace"}
	profile := []aiagent.ToolParameter{
		{Name: "cluster_id", Type: "string", Required: true},
		{Name: "namespace", Type: "string", Required: true},
		{Name: "run_id", Type: "string", Required: true},
		{Name: "attempt_id", Type: "string", Required: true},
		{Name: "step_id", Type: "string", Required: true, Description: "Step number in decimal"},
	}
	topology := append(append([]aiagent.ToolParameter{}, profile[:4]...),
		aiagent.ToolParameter{Name: "event_time", Type: "string", Required: true, Description: "Incident time in ISO 8601 with timezone"},
		aiagent.ToolParameter{Name: "rank", Type: "string", Required: true, Description: "Global rank in decimal"},
	)
	faultWindow := append(append([]aiagent.ToolParameter{}, profile...),
		aiagent.ToolParameter{Name: "event_time", Type: "string", Description: "ISO 8601 cutoff with timezone. When supplied, assemble the window from live evidence sources."},
	)
	return []aiagent.AgentTool{
		{Name: "get_training_context", Description: "Read Job, owned Pods, their execution attempts and failure evidence from Kubernetes.", Parameters: []aiagent.ToolParameter{job}},
		{Name: "query_k8s", Description: "Read Kubernetes events for the Job and its Pods.", Parameters: []aiagent.ToolParameter{job}},
		{Name: "start_faultdiag", Description: "Submit diagnosis for a verified failed Pod. ClusterOps results are job-scoped and may not cover the requested Pod.", Parameters: []aiagent.ToolParameter{
			job, {Name: "pod_uid", Type: "string", Required: true, Description: "UID of the failed Pod returned by get_training_context"},
		}},
		{Name: "get_faultdiag_result", Description: "Read diagnostic task status, source and coverage. Repeat after other queries if still running.", Parameters: []aiagent.ToolParameter{
			{Name: "task_id", Type: "string", Required: true},
		}},
		{Name: "get_training_topology", Description: "Read the registered physical device binding and communication groups at the incident time.", Parameters: topology},
		{Name: "analyze_fault_window", Description: "Analyze the exact Step. With event_time, assemble a read-only window from Prometheus, Elasticsearch, and historical topology. Without it, use a registered window.", Parameters: faultWindow},
		{Name: "get_fault_investigation", Description: "Read a persisted alert or patrol diagnosis and its read-only recovery review.", Parameters: []aiagent.ToolParameter{
			{Name: "task_id", Type: "string", Required: true, Description: "Alert or patrol investigation ID"},
		}},
		{Name: "list_fault_investigations", Description: "List the latest alert and patrol investigations in the configured namespace."},
		{Name: "get_training_profile", Description: "Read a registered profile summary for an exact training Step. This tool does not start profiling.", Parameters: profile},
		{Name: "analyze_training_profile", Description: "Start asynchronous offline analysis of a registered capture by MindStudio Profiler. Save the returned task_id and check get_profile_analysis later.", Parameters: profile},
		{Name: "get_profile_analysis", Description: "Read status or report for a MindStudio Profiler task.", Parameters: []aiagent.ToolParameter{
			{Name: "task_id", Type: "string", Required: true},
		}},
	}, nil
}

func (s *sreToolSource) CallTool(ctx context.Context, tool *aiagent.AgentTool, args map[string]interface{}) (string, error) {
	body, err := json.Marshal(args)
	if err != nil {
		return "", err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, s.endpoint+"/tools/"+tool.Name, bytes.NewReader(body))
	if err != nil {
		return "", fmt.Errorf("invalid SRE tool endpoint")
	}
	req.Header.Set("Authorization", "Bearer "+s.token)
	req.Header.Set("Content-Type", "application/json")
	res, err := s.client.Do(req)
	if err != nil {
		return "", fmt.Errorf("SRE tool service unavailable")
	}
	defer res.Body.Close()
	result, err := io.ReadAll(io.LimitReader(res.Body, 256*1024+1))
	if err != nil || len(result) > 256*1024 || !json.Valid(result) {
		return "", fmt.Errorf("invalid SRE tool response")
	}
	if res.StatusCode != http.StatusOK {
		return "", fmt.Errorf("SRE tool returned HTTP %d: %s", res.StatusCode, result)
	}
	return string(result), nil
}
