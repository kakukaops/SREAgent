package router

import (
	"bytes"
	"context"
	"encoding/hex"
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
	owner    string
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
				owner:    user.Username,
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
	inspection := aiagent.ToolParameter{Name: "task_id", Type: "string", Required: true, Description: "Task ID returned by start_cluster_inspection"}
	tools := []aiagent.AgentTool{
		{Name: "get_training_context", Description: "Read Job, owned Pods, their execution attempts and failure evidence from Kubernetes.", Parameters: []aiagent.ToolParameter{job}},
		{Name: "query_k8s", Description: "Read Kubernetes events for the Job and its Pods.", Parameters: []aiagent.ToolParameter{job}},
		{Name: "start_faultdiag", Description: "Submit diagnosis for a verified failed Pod. ClusterOps results are job-scoped and may not cover the requested Pod.", Parameters: []aiagent.ToolParameter{
			job, {Name: "pod_uid", Type: "string", Required: true, Description: "UID of the failed Pod returned by get_training_context"},
		}},
		{Name: "get_faultdiag_result", Description: "Read diagnostic task status, source and coverage. Repeat after other queries if still running.", Parameters: []aiagent.ToolParameter{
			{Name: "task_id", Type: "string", Required: true},
		}},
		{Name: "investigate_training_job", Description: "Resolve a training job within an authorized time window. If multiple attempts match, return candidates without submitting. Otherwise queue a read-only investigation.", Parameters: []aiagent.ToolParameter{
			job,
			{Name: "end_ms", Type: "integer", Required: true, Description: "Incident end in Unix milliseconds"},
			{Name: "start_ms", Type: "integer", Description: "Optional start in Unix milliseconds"},
			{Name: "symptom", Type: "string", Description: "User-reported symptom"},
			{Name: "plan_id", Type: "string", Description: "Only to disambiguate an authorized candidate"},
		}},
		{Name: "list_cluster_inspections", Description: "List current user's recent registered inspection runs.", Parameters: []aiagent.ToolParameter{
			{Name: "plan_id", Type: "string"},
			{Name: "offset", Type: "integer"},
		}},
		{Name: "get_inspection_diagnosis", Description: "Read node_findings first for per-node metrics, log signals and job relations. member_nodes counts only nodes with allocated-device signals, never total job members.", Parameters: []aiagent.ToolParameter{inspection}},
		{Name: "list_inspection_plans", Description: "List available inspection scopes, validity and server time. Never starts a task."},
		{Name: "start_cluster_inspection", Description: "Only on explicit manual request. For the synthetic A3 cards use plan_id a3-inspection and last_minutes only. Otherwise supply both absolute bounds or neither for fixed replay.", Parameters: []aiagent.ToolParameter{
			{Name: "plan_id", Type: "string", Required: true, Description: "Registered inspection plan ID"},
			{Name: "last_minutes", Type: "integer", Description: "Synthetic A3 demo only: 10 or 15 minutes ending at server time"},
			{Name: "start_ms", Type: "integer", Description: "Window start in Unix milliseconds"},
			{Name: "end_ms", Type: "integer", Description: "Window end in Unix milliseconds"},
		}},
		{Name: "get_inspection_status", Description: "Read inspection progress and planned requests. Processed batches may have gaps.", Parameters: []aiagent.ToolParameter{inspection}},
		{Name: "get_inspection_brief", Description: "First read for completed inspections. Scope, evidence gaps, shared domains, alerts and object findings. Pass next_position as position for more objects or a zero-based position for detailed evidence.", Parameters: []aiagent.ToolParameter{
			inspection,
			{Name: "position", Type: "integer", Description: "Optional detail page starting at this object-relation offset"},
		}},
		{Name: "get_inspection_summary", Description: "Read the bounded fleet summary after completion. Partial coverage is not health.", Parameters: []aiagent.ToolParameter{inspection}},
		{Name: "get_inspection_evidence", Description: "Read one scoped record from a batch, node event, network domain or baseline comparison. Use node_uid with a Prometheus ref to retrieve that node's health or counter signals.", Parameters: []aiagent.ToolParameter{
			inspection,
			{Name: "ref", Type: "string", Required: true, Description: "inspection-domains, joint, alerts, alert-sources, metric-checks, log-sources, log-checks, node-findings or a ref from this task"},
			{Name: "node_uid", Type: "string", Description: "Optional signal node UID"},
			{Name: "position", Type: "integer", Description: "Zero-based offset in the selected evidence, default 0"},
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
	}
	active := tools[:0]
	for _, tool := range tools {
		if sreToolEnabled(tool.Name) {
			active = append(active, tool)
		}
	}
	return active, nil
}

func sreToolEnabled(name string) bool {
	var module string
	switch name {
	case "get_inspection_brief", "list_inspection_plans", "investigate_training_job", "list_cluster_inspections", "get_inspection_diagnosis", "start_cluster_inspection", "get_inspection_status", "get_inspection_summary", "get_inspection_evidence":
		if os.Getenv("SRE_INSPECTION_REGISTRY") == "" {
			return false
		}
		module = "cluster_inspection"
	case "get_training_context", "query_k8s", "start_faultdiag", "get_faultdiag_result":
		module = "cluster_inspection"
	case "analyze_fault_window", "get_fault_investigation", "list_fault_investigations":
		module = "step_trace"
	default:
		return true
	}
	config, set := os.LookupEnv("SRE_DIAGNOSIS_MODULES")
	if !set {
		return true
	}
	for _, item := range strings.Split(config, ",") {
		if strings.TrimSpace(item) == module {
			return true
		}
	}
	return false
}

func (s *sreToolSource) CallTool(ctx context.Context, tool *aiagent.AgentTool, args map[string]interface{}) (string, error) {
	if !sreToolEnabled(tool.Name) {
		return "", fmt.Errorf("SRE module disabled")
	}
	turn, _ := ctx.Value(inspectionTurnKey{}).(*inspectionTurn)
	if _, preset := args["last_minutes"]; turn != nil && preset && tool.Name == "start_cluster_inspection" {
		// A model retry within this turn must never create a second inspection.
		turn.once.Do(func() {
			if turn.err != nil {
				return
			}
			var raw string
			raw, turn.err = s.requestTool(ctx, tool.Name, args)
			if turn.err == nil {
				turn.result, turn.err = s.trackInspection(ctx, turn, raw)
			}
		})
		return turn.result, turn.err
	}
	return s.requestTool(ctx, tool.Name, args)
}

func (s *sreToolSource) requestTool(ctx context.Context, name string, args map[string]interface{}) (string, error) {
	body, err := json.Marshal(args)
	if err != nil {
		return "", err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, s.endpoint+"/tools/"+name, bytes.NewReader(body))
	if err != nil {
		return "", fmt.Errorf("invalid SRE tool endpoint")
	}
	req.Header.Set("Authorization", "Bearer "+s.token)
	req.Header.Set("X-SRE-N9E-User", hex.EncodeToString([]byte(s.owner)))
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

// SREInspectionReport delivers the authorized attachment outside the LLM tool channel.
func SREInspectionReport(w http.ResponseWriter, r *http.Request, user *models.User, task string) {
	w.Header().Set("Cache-Control", "no-store")
	sources := SREToolSources(nil, user)
	_, err := hex.DecodeString(task)
	if len(sources) != 1 || !sreToolEnabled("get_inspection_summary") || len(task) != 32 || err != nil {
		http.NotFound(w, r)
		return
	}
	s := sources[0].(*sreToolSource)
	body, _ := json.Marshal(map[string]string{"task_id": task})
	req, err := http.NewRequestWithContext(r.Context(), http.MethodPost, s.endpoint+"/inspections/report", bytes.NewReader(body))
	if err != nil {
		http.Error(w, "invalid report endpoint", http.StatusBadGateway)
		return
	}
	req.Header.Set("Authorization", "Bearer "+s.token)
	req.Header.Set("X-SRE-N9E-User", hex.EncodeToString([]byte(s.owner)))
	req.Header.Set("Content-Type", "application/json")
	res, err := s.client.Do(req)
	if err != nil {
		http.Error(w, "inspection service unavailable", http.StatusBadGateway)
		return
	}
	defer res.Body.Close()
	if res.StatusCode != http.StatusOK {
		switch res.StatusCode {
		case 403, 404, 409, 413:
			http.Error(w, "inspection report unavailable", res.StatusCode)
		default:
			http.Error(w, "inspection service unavailable", http.StatusBadGateway)
		}
		return
	}
	const maxReport = 32 << 20
	data, err := io.ReadAll(io.LimitReader(res.Body, maxReport+1))
	if err != nil || len(data) > maxReport || !bytes.HasPrefix(data, []byte("<!doctype html>")) {
		http.Error(w, "invalid inspection report", http.StatusBadGateway)
		return
	}
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.Header().Set("Content-Disposition", "attachment; filename=inspection-"+task+".html")
	w.Header().Set("X-Content-Type-Options", "nosniff")
	_, _ = w.Write(data)
}
